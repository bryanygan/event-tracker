"""Publish a public, read-only showcase of the dashboard (for a resume) to its own Cloudflare Pages project.

    .venv\\Scripts\\python -m tracker.showcase            # export + deploy (what the pipeline does)
    .venv\\Scripts\\python -m tracker.showcase --export   # just write data/showcase/ (no network)
    .venv\\Scripts\\python -m tracker.showcase --create   # one-time: create the Pages project

Same static build as the private snapshot (tracker/publish.py), but meant to be public, so the data is
cleaned first: no listening history (play counts, "seen live", watchlist), no private notes or trends, no
costs, no run errors, no link to the editable dashboard. Lists your taste picked (stories, new releases, music
ideas, artists' own channels) are left out whole. Before uploading, `leaks` scans every file for
anything that must stay on this PC (.env values, the phone-editing host, local paths, play counts) and
refuses to upload if it finds one. Leave SHOWCASE_PROJECT empty to turn it off.
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import shutil
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import api, config, db, detectors, listening, music, opportunities, posts, publish, scoring, vinyl

log = logging.getLogger(__name__)

SITE_DIR = config.DATA_DIR / "showcase"
STATUS_FILE = config.DATA_DIR / "showcase_status.json"

# Keys dropped wherever they appear: listening history, private notes, costs
PRIVATE_KEYS = {"my_plays", "your_plays", "plays", "seen_live", "my_bucket", "tier", "notes", "cost_usd",
                "note", "instructions", "trend_notes",
                "month_cost_usd", "drafting", "publish", "edit_url", "error", "metrics_due",
                "image_url",  # show posters and artist photos belong to their owners: not on the public site
                "niche",  # an event in your genres, or by an artist you play
                "feedback",  # the buttons you pressed on a story
                "music_news",  # on an event idea: only there when one of its acts is on your watchlist
                "your_notes", "clips"}  # archive (backstop: drop_archive removes archive items whole)
# Score parts that say what you listen to, watch, marked or noted: "in your rotation", "Core watchlist artist"
_PRIVATE_COMPONENTS = {"search", "local", "relevance"}
# Event ideas that list many shows: scored by the average show
_ROUNDUPS = ("weekend", "stacked_month", "things_to_do", "recap")
# Play counts written into reason lines and titles ("in your rotation (412 plays)", ", 88 plays", "🎧 ")
_SCRUB = [(re.compile(r"\s*\(\d[\d,]* plays?\)"), ""), (re.compile(r",\s*\d[\d,]* plays?\b"), ""),
          (re.compile(r"🎧\s?\d*"), ""), (re.compile(r"Tour by an artist you've seen live"), "Tour news"),
          (re.compile(r"You've seen them live: what the show is like, the setlist, the crowd\."), music.ANGLE["tour"]),
          (re.compile(r", your taste\)"), ")"), (re.compile(r": your top kind of story"), "")]
_LEAK_PATTERNS = [re.compile(r"\b\d[\d,]* plays?\b", re.I), re.compile(r"[A-Za-z]:\\\\?Users", re.I),
                  re.compile(r"plays\.db", re.I),
                  re.compile(r"your rotation\b|core watchlist|on your watch list|artist you've seen live|"
                             r"\byou've seen them live:|from your watch ?list|artists you play a lot", re.I)]


# .env settings that aren't secret and may legitimately show (the model name on the header)
_PUBLIC_SETTINGS = {"OLLAMA_MODEL", "OLLAMA_URL", "DASHBOARD_PORT", "SHOWCASE_PROJECT", "SHOWCASE_REPO_URL"}


class ShowcaseError(RuntimeError):
    pass


def configured() -> bool:
    return bool(config.SHOWCASE_PROJECT)


def _is_archive(value, alert_ids: frozenset = frozenset()) -> bool:
    """An idea, draft or post from your own footage (archive_ideas.py): it says which nights you were where.
    A post is caught by its idea (alert_ids) or the facts frozen into it, even if you changed its format."""
    if not isinstance(value, dict):
        return False
    if (value.get("kind") == config.ARCHIVE_KIND or value.get("pillar") == "archive" or value.get("lane") == "archive"
            or str(value.get("group") or "").startswith("archive")):
        return True
    if value.get("alert_id") is not None and value.get("alert_id") in alert_ids:
        return True
    for facts in (value, value.get("facts"), value.get("facts_snapshot"), value.get("opportunity_snapshot")):
        if isinstance(facts, str):
            try:
                facts = json.loads(facts)
            except ValueError:
                continue
        if isinstance(facts, dict) and (str(facts.get("format") or "").startswith("archive_")
                                        or facts.get("lane") == "archive"):
            return True
    return False


def drop_archive(value, alert_ids: frozenset = frozenset()):
    """A copy with every archive item taken out of every list, however deep. Nothing from the archive is public.
    alert_ids: the archive ideas' ids, so posts made from them go too."""
    if isinstance(value, dict):
        return {k: drop_archive(v, alert_ids) for k, v in value.items()}
    if isinstance(value, list):
        return [drop_archive(v, alert_ids) for v in value if not _is_archive(v, alert_ids)]
    return value


def _is_taste(value) -> bool:
    """An idea whose artists were picked by what you play or watch: music news, release roundups, records to look
    into. Leaving the reason out isn't enough, the list itself is the answer. A video you posted is public already."""
    if not isinstance(value, dict) or value.get("posted_at"):
        return False
    facts = value.get("facts") if isinstance(value.get("facts"), dict) else {}
    return (value.get("kind") in config.MUSIC_KINDS or value.get("lane") == "music"
            or "vinyl_look_into" in (value.get("format"), facts.get("format")))


def drop_taste(value):
    """A copy without the ideas `_is_taste` finds, in any list however deep."""
    if isinstance(value, dict):
        return {k: drop_taste(v) for k, v in value.items()}
    if isinstance(value, list):
        return [drop_taste(v) for v in value if not _is_taste(v)]
    return value


def _public_score(value: dict) -> dict:
    """The score worked out again from the public parts alone: the full score and `coverage` next to the remaining
    parts would give the removed ones back by arithmetic."""
    parts = [c for c in value["components"] if isinstance(c, dict)]
    private = {c.get("why") for c in parts if c.get("key") in _PRIVATE_COMPONENTS}
    public = []
    for c in parts:
        if c.get("key") in _PRIVATE_COMPONENTS:
            continue
        if "you've seen live" in (c.get("why") or "") and c.get("value") is not None:  # music.content scores it higher
            base = music.CONTENT["tour"][0]
            c = {**c, "value": base + 10 if "Philly date" in c["why"] else base}
        public.append(c)
    out = {**value, "components": public, "reasons": [r for r in value.get("reasons") or [] if r not in private]}
    if len(public) < len(parts) and "score" in value:
        known = [c for c in public if c.get("value") is not None and c.get("weight")]
        weight, total = sum(c["weight"] for c in known), sum(c.get("weight") or 0 for c in public)
        score = round(sum(c["weight"] * c["value"] for c in known) / weight, 1) if weight else None
        out.update(score=score, band=music._band(score), coverage=round(weight / total, 2) if total else 0.0)
    return out


def _without_taste(conn) -> sqlite3.Connection:
    """An in-memory copy of the database with every event idea scored as if you had no listening history. Ideas
    that were only raised because you play the artist are gone from it. Call inside listening.hidden()."""
    copy = sqlite3.connect(":memory:", check_same_thread=False)
    conn.backup(copy)
    copy.row_factory = conn.row_factory
    today = datetime.now(ZoneInfo(config.TIMEZONE)).date().isoformat()
    scores = {e["id"]: e["score"] for e in scoring.upcoming_events(copy, today)}
    posted = {r[0] for r in copy.execute("SELECT alert_id FROM posts WHERE alert_id IS NOT NULL")}
    floor = {"new_tour": config.NEW_TOUR_MIN_SCORE, "status_change": config.NEW_TOUR_MIN_SCORE,
             "presale_soon": config.PRESALE_MIN_SCORE}
    for a in copy.execute("SELECT id, key, kind, facts, event_ids FROM alerts").fetchall():
        if a["kind"] not in floor and a["kind"] not in _ROUNDUPS:
            continue
        facts = json.loads(a["facts"])
        shows = [scores[i] for i in json.loads(a["event_ids"] or "[]") if i in scores]
        if a["kind"] in floor:
            score = max(shows, default=0)
            drop = score < floor[a["kind"]]
            score += 10 if a["kind"] == "new_tour" and not facts.get("already_had_philly_dates") else 0
            score += detectors.comeback_bonus(facts.get("history")) if a["kind"] != "status_change" else 0
        else:
            score = round(sum(shows) / len(shows), 1) if shows else 0
            drop = a["key"].startswith("weekend_lane:")  # the weekend cut to your genres and artists
        if drop and a["id"] not in posted:  # a video you posted is public already
            copy.execute("DELETE FROM alerts WHERE id=?", (a["id"],))
        else:
            copy.execute("UPDATE alerts SET score=? WHERE id=?", (score, a["id"]))
    copy.commit()
    return copy


def _public_queue(queue: dict) -> dict:
    """In the order of the public scores: the original order would still show which ideas your taste lifted."""
    items = sorted(queue["items"], key=lambda i: (i.get("stage") not in opportunities.ACTIVE_STAGES,
                                                  not i.get("shortlisted"), -(i.get("score") or 0)))
    return {**queue, "items": items}


def clean(value):
    """A copy with the private keys and score parts removed and play counts scrubbed out of every string."""
    if isinstance(value, dict):
        # A private part's explanation is often repeated word for word in the top reasons.
        if isinstance(value.get("components"), list):
            value = _public_score(value)
        if value.get("lane") in ("lane", "other"):  # "lane" = your genres or artists; the page doesn't show it
            value = {**value, "lane": "other"}
        return {k: clean(v) for k, v in value.items() if k not in PRIVATE_KEYS}
    if isinstance(value, list):
        return [clean(v) for v in value]
    if isinstance(value, str):
        for pattern, repl in _SCRUB:
            value = pattern.sub(repl, value)
        return value
    return value


def _secrets() -> list[str]:
    """Values that must never be published: every .env value long enough to be a key, host or path."""
    found = [str(config.ROOT)]
    env = config.ROOT / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                v = v.strip().strip('"').strip("'")
                if k.strip() not in _PUBLIC_SETTINGS and len(v) >= 6 and not v.isdigit():
                    found.append(v)
    if config.REMOTE_HOST:  # the phone-editing host and its domain
        found += [config.REMOTE_HOST, config.REMOTE_HOST.split(".", 1)[-1]]
    return found


def leaks(site_dir: Path) -> list[str]:
    """What in the exported files must not go public (a description, never the secret itself)."""
    secrets = _secrets()
    problems = []
    for f in sorted((site_dir / "data").glob("*.json")):
        text = f.read_text(encoding="utf-8")
        if any(s in text for s in secrets):
            problems.append(f"{f.name}: contains a value from .env")
        for p in _LEAK_PATTERNS:
            m = p.search(text)
            if m:
                problems.append(f"{f.name}: matches {p.pattern!r} near {text[max(0, m.start() - 40):m.end() + 10]!r}")
    return problems


def _runs(conn) -> list[dict]:
    return [{k: r[k] for k in ("id", "started_at", "finished_at", "source", "events_fetched", "api_calls", "ok")}
            for r in api.runs(limit=20, c=conn)]


def export(conn, out_dir: Path = SITE_DIR) -> Path:
    """Write the showcase: the read-only React build plus cleaned JSON, all of it worked out without your
    listening history."""
    with listening.hidden(), closing(_without_taste(conn)) as public:
        return _export(public, out_dir)


def _export(conn, out_dir: Path) -> Path:
    if not (publish.STATIC_BUILD / "index.html").exists():
        raise ShowcaseError("Static dashboard not built. Run: cd dashboard && npm run build:static")
    if out_dir.exists():
        shutil.rmtree(out_dir)
    shutil.copytree(publish.STATIC_BUILD, out_dir)
    data = out_dir / "data"
    data.mkdir()

    summary = api.summary(c=conn)
    summary.update(generated_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), showcase=True,
                   repo_url=config.SHOWCASE_REPO_URL or None, source_problems=[])
    last = summary.get("last_run")
    summary["last_run"] = next((r for r in _runs(conn) if last and r["id"] == last["id"]), None)
    alerts = api.list_alerts(status="open", limit=200, c=conn)
    vinyl_ideas = api.list_alerts(status="open", limit=100, kind="vinyl", c=conn)
    queue = api.queue(c=conn)  # the main list: the recaps picked for it, not the whole Recaps tab
    recap_ids = ",".join(str(i["alert_id"]) for i in queue["items"] if i["kind"] == "recap")
    recap_ideas = api.list_alerts(status="open", ids=recap_ids, c=conn) if recap_ids else []
    # News: the general feeds only. Stories, new releases, the artist tags and the artists' own channels are your
    # watchlist by another name, so none of them leave the PC (`general_only` tells the page to hide those tabs).
    news_sources = api.news_sources(c=conn)
    own_channels = {s["key"] for s in news_sources["sources"] if s["official"]}
    files = {
        "summary": summary,
        "alerts": alerts + vinyl_ideas + recap_ideas,
        "events": api.list_events(q="", genre="", days=config.LOOKAHEAD_DAYS, limit=5000, c=conn),
        "genres": api.genres(c=conn),
        "runs": _runs(conn),
        "posts": [{**p, "opportunity_snapshot": None} for p in api.list_posts(c=conn)],  # its score had your taste in it
        "queue": queue,
        "calendar": api.calendar(c=conn),
        "analytics": {g: api.analytics(group_by=g, c=conn) for g in posts.GROUP_BY},
        "trends": [],  # your own notes
        "vinyl": vinyl.overview(conn),
        "news": [{**a, "artists": []} for a in api.news_articles(days=14, limit=5000, c=conn)
                 if a["source_key"] not in own_channels][:500],
        "news_sources": {"general_only": True,
                         "sources": [s for s in news_sources["sources"] if not s["official"]],
                         "checks": [{k: r[k] for k in ("id", "started_at", "finished_at", "events_fetched", "ok")}
                                    for r in news_sources["checks"]]},
        "stories": [],
    }
    archive_ids = frozenset(r["id"] for r in conn.execute("SELECT id FROM alerts WHERE kind=?", (config.ARCHIVE_KIND,)))
    for name, payload in files.items():
        public = clean(drop_taste(drop_archive(payload, archive_ids)))
        if name == "queue":
            public = _public_queue(public)
        (data / f"{name}.json").write_text(json.dumps(public, ensure_ascii=False), encoding="utf-8")
    (out_dir / "_headers").write_text(publish.HEADERS_FILE, encoding="utf-8")
    (out_dir / "robots.txt").write_text("User-agent: *\nDisallow: /\n", encoding="utf-8")
    log.info("Exported showcase to %s (%d ideas, %d events)", out_dir, len(files["alerts"]), len(files["events"]))
    return out_dir


def create_project() -> str:
    """Create the Pages project through the API (wrangler's create silently does nothing in CI mode)."""
    name = config.SHOWCASE_PROJECT
    try:
        return f"already exists: {publish.cf_api('GET', f'/pages/projects/{name}')['subdomain']}"
    except publish.PublishError:
        pass
    result = publish.cf_api("POST", "/pages/projects", json={"name": name, "production_branch": "main"})
    return f"created: {result['subdomain']}"


def deploy(site_dir: Path = SITE_DIR) -> str:
    return publish.run_wrangler("pages", "deploy", str(site_dir), "--project-name", config.SHOWCASE_PROJECT,
                                "--branch", "main", "--commit-dirty=true")


def _save_status(ok: bool, message: str):
    STATUS_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATUS_FILE.write_text(json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "ok": ok,
                                       "message": message}), encoding="utf-8")


def publish_showcase(conn) -> str:
    """Export, check for leaks, deploy. Never raises; returns a status line."""
    if not configured():
        return "skipped (SHOWCASE_PROJECT not set)"
    try:
        site = export(conn)
        problems = leaks(site)
        if problems:
            raise ShowcaseError("refusing to upload, private data in the export: " + "; ".join(problems[:5]))
        deploy(site)
        msg = "showcase published"
        _save_status(True, msg)
    except Exception as exc:
        msg = f"showcase failed: {exc}"
        _save_status(False, str(exc)[:300])
        log.warning(msg)
    return msg


def main(argv=None):
    from .run import setup_logging
    p = argparse.ArgumentParser(description="Publish the public read-only showcase to Cloudflare Pages")
    p.add_argument("--export", action="store_true", help="only write data/showcase/ and check it, don't deploy")
    p.add_argument("--create", action="store_true", help="one-time: create the Pages project")
    args = p.parse_args(argv)
    setup_logging()
    if args.create:
        print(create_project())
        return
    with closing(db.connect()) as conn:
        if args.export:
            site = export(conn)
            print(site)
            print("\n".join(leaks(site)) or "no leaks found")
        else:
            print(publish_showcase(conn))


if __name__ == "__main__":
    main()
