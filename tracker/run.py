"""Pipeline entry point: fetch → store/diff → enrich (Deezer) → detect → draft.

Usage (from the project folder):
    .venv\\Scripts\\python -m tracker.run              # full run (what Task Scheduler calls)
    .venv\\Scripts\\python -m tracker.run --no-drafts  # data + alerts only, skip the LLM
    .venv\\Scripts\\python -m tracker.run --from-cache # replay the last raw pull, no API calls
    .venv\\Scripts\\python -m tracker.run --midday     # quick 11:30 check: fetch + detect, no LLM/web lookups

Only one run at a time across processes (scheduled tasks and the dashboard's "Run pipeline now"): a second one
logs that it was skipped and exits.
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from contextlib import closing, contextmanager
from datetime import datetime
from logging.handlers import RotatingFileHandler

from . import (archive_ideas, config, context, db, detectors, drafts, genres, instagram, posters, publish, recaps,
               setlist_ideas, showcase, store, vinyl, watchlist)
from .fetchers import deezer, setlistfm
from .fetchers import ticketmaster as tm
from .fetchers import experiences, venue_calendars

log = logging.getLogger("tracker")
RAW_CACHE = config.CACHE_DIR / "tm_last_pull.json"


def setup_logging():
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    if sys.stdout is None or sys.stderr is None:
        # pythonw.exe (Task Scheduler) has no console: libraries that print or call isatty()
        # would crash, so give them a file instead.
        console_log = open(config.LOG_DIR / "console.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or console_log
        sys.stderr = sys.stderr or console_log
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to cp1252 and choke on emoji
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    file = RotatingFileHandler(config.LOG_DIR / "pipeline.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    file.setFormatter(fmt)
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.handlers = [file]
    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(fmt)
    root.handlers.append(console)


def fetch_calendars(conn, run_id: int, tm_events: list[dict], from_cache: bool = False):
    """Venue-calendar shows not already on Ticketmaster. Returns (events, first-seen id prefixes,
    failed-source id prefixes) for upsert_events. Each source's outcome is recorded in source_runs."""
    if from_cache:  # replays are for Ticketmaster data; don't hit venue sites, and don't drop their shows
        return [], (), tuple(f"cal:{v['key']}:" for v in config.VENUE_CALENDARS)
    venue_ids = {r["name"].casefold(): r["id"] for r in conn.execute("SELECT id, name FROM venues")}
    out, first_seen, failed = [], [], []
    for venue in config.VENUE_CALENDARS:
        prefix = f"cal:{venue['key']}:"
        venue = {**venue, "venue_id": venue_ids.get(venue["name"].casefold())}  # one venues row per room
        try:
            shows = venue_calendars.fetch_venue(venue)
        except venue_calendars.SourceError as exc:
            log.warning("Venue calendar %s failed: %s", venue["name"], exc)
            store.record_source(conn, run_id, venue["key"], ok=False, count=0, error=str(exc))
            failed.append(prefix)
            continue
        kept, dupes = venue_calendars.drop_duplicates(shows, tm_events)
        if venue.get("posters_only"):  # read for its posters (set on the Ticketmaster twins above), not its shows
            store.record_source(conn, run_id, venue["key"], ok=True, count=dupes)
            log.info("Venue calendar %s: posters for %d Ticketmaster shows", venue["name"], dupes)
            continue
        if not conn.execute("SELECT 1 FROM events WHERE id LIKE ? LIMIT 1", (prefix + "%",)).fetchone():
            first_seen.append(prefix)  # first read of this venue: its shows aren't "just announced"
        store.record_source(conn, run_id, venue["key"], ok=True, count=len(kept))
        log.info("Venue calendar %s: %d shows, %d already on Ticketmaster", venue["name"], len(shows), dupes)
        out += kept
    return out, tuple(first_seen), tuple(failed)


def _feed(e: dict):
    """Which Ticketmaster feed an event came from, for the ones added after the first run: a team, or comedy."""
    if e.get("segment") == "Sports" and e.get("attractions"):
        return ("team", e["attractions"][0]["name"])
    if e.get("segment") == "Arts & Theatre" and e.get("genre") == "Comedy":
        return ("comedy", None)
    return None


def new_feed_ids(conn, events: list[dict]) -> set[str]:
    """Events from a feed this database has never stored (a team or comedy added to config later). Their first
    read is a baseline, like a new venue calendar's: otherwise 160 comedy shows already on sale would all look
    "just announced"."""
    have = {("team", r["name"]) for r in conn.execute(
        """SELECT DISTINCT a.name FROM events e JOIN event_attractions ea ON ea.event_id = e.id AND ea.position = 0
           JOIN attractions a ON a.id = ea.attraction_id WHERE e.segment = 'Sports'""")}
    if conn.execute("SELECT 1 FROM events WHERE segment = 'Arts & Theatre' AND genre = 'Comedy' LIMIT 1").fetchone():
        have.add(("comedy", None))
    return {e["id"] for e in events if _feed(e) and _feed(e) not in have}


def fetch_experiences(conn, run_id: int, from_cache: bool = False):
    """Markets, festivals and seasonal events (config.EXPERIENCE_SOURCES), plus the events you added yourself.
    Same return shape as fetch_calendars. Hand-added events need no network, so replays keep them too."""
    out = [experiences.manual_event(r) for r in conn.execute("SELECT * FROM manual_events WHERE archived=0")]
    if from_cache:
        return out, ("man:",), tuple(f"{s['key']}:" for s in config.EXPERIENCE_SOURCES)
    first_seen, failed = ["man:"], []  # a hand-added event isn't "just announced": you know about it
    for source in config.EXPERIENCE_SOURCES:
        prefix = f"{source['key']}:"
        try:
            found = experiences.fetch_source(source)
        except venue_calendars.SourceError as exc:
            log.warning("Experience source %s failed: %s", source["name"], exc)
            store.record_source(conn, run_id, source["key"], ok=False, count=0, error=str(exc))
            failed.append(prefix)
            continue
        if not conn.execute("SELECT 1 FROM events WHERE id LIKE ? LIMIT 1", (prefix + "%",)).fetchone():
            first_seen.append(prefix)
        store.record_source(conn, run_id, source["key"], ok=True, count=len(found))
        log.info("Experience source %s: %d listings", source["name"], len(found))
        out += found
    return out, tuple(first_seen), tuple(failed)


class RunBusy(Exception):
    pass


@contextmanager
def single_run():
    """Hold an OS file lock for the whole run. The OS drops it if the process dies, so it never goes stale."""
    config.RUN_LOCK.parent.mkdir(parents=True, exist_ok=True)
    f = open(config.RUN_LOCK, "a+")
    try:
        try:
            if os.name == "nt":
                import msvcrt
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise RunBusy("another pipeline run is in progress") from None
        yield
    finally:
        f.close()  # closing the handle releases the lock


def run(from_cache: bool = False, make_drafts: bool = True, conn=None, midday: bool = False) -> dict:
    """One pipeline run. `midday`: the quick late-morning check for tours and presales announced after the
    6:30 run. Same fetch and detectors, but no drafting (Ollama never starts), no paid web lookups, and only a
    few setlist.fm history checks (new artists first), so it takes about a minute."""
    if conn is None:
        with single_run(), closing(db.connect()) as own:
            return run(from_cache, make_drafts and not midday, own, midday)
    make_drafts = make_drafts and not midday
    baseline = store.is_first_run(conn, "ticketmaster")
    run_id = store.start_run(conn, "ticketmaster")
    calls = 0
    try:
        if from_cache:
            raw = json.loads(RAW_CACHE.read_text(encoding="utf-8"))
        else:
            client = tm.TicketmasterClient()
            raw = client.fetch_events()
            for classification in config.SPORTS_CLASSIFICATIONS:
                raw += [r for r in client.fetch_events(classification) if tm.is_tracked_team_event(r)]
            raw += [r for r in client.fetch_events(config.COMEDY_CLASSIFICATION) if tm.is_comedy_event(r)]
            calls = client.calls
            tm.save_raw(raw, RAW_CACHE)
        events = [tm.normalize(r) for r in raw if not tm.is_junk(r)]
        log.info("Fetched %d raw events, %d after filtering (%d API calls)%s",
                 len(raw), len(events), calls, " [baseline run]" if baseline else "")
        calendar, first_seen, failed = fetch_calendars(conn, run_id, events, from_cache=from_cache)
        # the midday check is for tours and presales; these sites change slowly, so twice a day is plenty
        local, local_first, local_failed = fetch_experiences(conn, run_id, from_cache=from_cache or midday)
        counts = store.upsert_events(conn, run_id, events + calendar + local, baseline=baseline,
                                     baseline_prefixes=first_seen + local_first,
                                     protected_prefixes=failed + local_failed,
                                     baseline_ids=new_feed_ids(conn, events))
        log.info("Changes: %s", counts or "none")

        if not from_cache:  # genres for venue-calendar acts, from Ticketmaster's attraction search (capped)
            try:
                genres.fill_from_ticketmaster(conn, client)
            except Exception as exc:  # never fail the run over a nice-to-have
                log.warning("Genre lookups failed: %s", exc)
            calls = client.calls

        try:
            deezer.enrich_headliners(conn)
        except Exception as exc:  # enrichment is a nice-to-have; never fail the run over it
            log.warning("Deezer enrichment failed: %s", exc)
        if not midday:  # music watchlist (roadmap M2): re-seed from listening, rematch news, a few id lookups
            try:
                log.info("Watchlist: %s", watchlist.refresh(conn))
                if not from_cache:
                    log.info("Watchlist ids looked up: %d", watchlist.resolve_ids(conn, limit=config.WATCHLIST_IDS_PER_RUN))
            except Exception as exc:  # never fail the run over the music pillar
                log.warning("Watchlist refresh failed: %s", exc)
        if not (midday or from_cache):  # vinyl pillar: Discogs sync within budget, then this period's ideas
            log.info("Vinyl: %s", vinyl.refresh(conn))  # never raises
            log.info("Archive ideas: %s", archive_ideas.refresh(conn))  # never raises; nothing until shows are confirmed
            try:
                log.info("Posters: %d saved or retried", posters.prefetch(conn))
            except Exception as exc:
                log.warning("Posters failed: %s", exc)
            try:
                log.info("Instagram posters: %s", instagram.refresh(conn))
            except Exception as exc:  # refresh catches its own; this is for a bug, never the token (it's in a header)
                log.warning("Instagram posters failed: %s", type(exc).__name__)
        try:
            setlistfm.enrich_history(conn, limit=config.MIDDAY_SETLIST_ARTISTS if midday else setlistfm.MAX_ARTISTS_PER_RUN)
        except Exception as exc:
            log.warning("setlist.fm history failed: %s", exc)
        if not (midday or from_cache):  # likely songs and fan wishes for the strongest coming shows
            log.info("Setlist ideas: %s", setlist_ideas.refresh(conn))  # never raises

        alerts = detectors.run_all(conn, run_id)
        new_alert_ids = detectors.save_alerts(conn, alerts)
        detectors.retire_cancelled(conn, alerts)
        log.info("Recaps: %d old untouched ones removed", recaps.prune(conn))
        detectors.refresh_genres(conn, datetime.now(detectors.TZ).date().isoformat())
        log.info("Detectors raised %d alerts, %d new", len(alerts), len(new_alert_ids))
        store.finish_run(conn, run_id, fetched=len(events), api_calls=calls, ok=True)
    except Exception as exc:
        log.exception("Run failed")
        conn.rollback()  # finish_run commits: a half-written pull mustn't be saved with it
        store.finish_run(conn, run_id, fetched=0, api_calls=calls, ok=False, error=str(exc))
        raise

    if not (from_cache or midday):  # replays don't spend money; the caps in context.py keep real runs to cents a month
        try:
            looked_up = context.auto_lookup(conn)
            if looked_up:
                log.info("Looked up web context for %d ideas", looked_up)
        except Exception as exc:
            log.warning("Web context lookups failed: %s", exc)

    made = []
    if make_drafts:
        try:
            made = drafts.draft_pending(conn)
            log.info("Generated %d drafts", len(made))
        except Exception as exc:
            log.exception("Drafting failed: %s", exc)  # data is saved; drafts can be retried from the dashboard
    if not midday:
        published = publish.publish(conn)  # no-op unless Cloudflare Pages is configured; never raises
        log.info("Web snapshot: %s", published)
        log.info("Showcase: %s", showcase.publish_showcase(conn))  # no-op unless SHOWCASE_PROJECT is set; never raises
    return {"run_id": run_id, "events": len(events), "changes": counts, "new_alerts": len(new_alert_ids),
            "drafts": len(made)}


def main(argv=None):
    p = argparse.ArgumentParser(description="Philly events pipeline")
    p.add_argument("--from-cache", action="store_true", help="replay last raw Ticketmaster pull (no API calls)")
    p.add_argument("--no-drafts", action="store_true", help="skip LLM drafting")
    p.add_argument("--midday", action="store_true", help="quick check: no drafts, web lookups or publish")
    p.add_argument("--redraft-local", action="store_true",
                   help="one-off: new Claude drafts for live alerts whose newest draft came from Ollama")
    args = p.parse_args(argv)
    setup_logging()
    if args.redraft_local:
        with closing(db.connect()) as conn:
            made = drafts.redraft_local(conn)
        log.info("Redrafted %d alerts with Claude", len(made))
        return
    started = datetime.now()
    try:
        result = run(from_cache=args.from_cache, make_drafts=not args.no_drafts, midday=args.midday)
    except RunBusy as exc:
        log.info("Skipped this %srun: %s", "midday " if args.midday else "", exc)
        return
    log.info("Done in %ss%s: %s", (datetime.now() - started).seconds, " (midday)" if args.midday else "", result)


if __name__ == "__main__":
    main()
