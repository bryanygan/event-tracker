"""Concert archive, step 1: your camera roll grouped into shows, matched to setlist.fm, confirmed by you.

    1. ingest   the manifest your Mac exports (scripts/mac/export_manifest.py). Metadata only: the videos stay in
                iCloud until you pick one to post.
    2. group    clips into shows by night, time gaps and distance (runs after every ingest).
    3. match    each show to the setlists logged that night nearby on setlist.fm. These are candidates only.
    4. confirm  a whole show at once: pick a candidate (or type the acts yourself) and optionally split the clips
                between opener and headliner by time.

Rules carried over from the rest of the tracker:
- Facts come from data: artist, venue, tour and songs are setlist.fm's or yours, never a model's.
- Only you confirm a show. Re-ingesting and re-grouping never undo a confirmation.
- Nothing is deleted: clips gone from the album are marked removed.
- setlist.fm is crowd-sourced. A small show nobody logged gets "no_match", which means "type it in", not
  "this wasn't a concert". Credit setlist.fm wherever its data is shown.

Usage (from the project folder):
    .venv\\Scripts\\python -m tracker.archive ingest data\\archive\\concerts_manifest.json
    .venv\\Scripts\\python -m tracker.archive match              # setlist.fm candidates for new shows
    .venv\\Scripts\\python -m tracker.archive review             # shows waiting for you
    .venv\\Scripts\\python -m tracker.archive show 12            # one show's clips and candidates
    .venv\\Scripts\\python -m tracker.archive confirm 12                          # take candidate 1
    .venv\\Scripts\\python -m tracker.archive confirm 12 --pick 2 --headliner "Velvet Static" --split "Velvet Static=21:10"
    .venv\\Scripts\\python -m tracker.archive confirm 12 --artist "Moth Parade" --venue "PhilaMOCA"   # not on setlist.fm
    .venv\\Scripts\\python -m tracker.archive skip 12             # not a concert
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import sys
from collections import Counter
from contextlib import closing
from datetime import date, datetime, time, timedelta, timezone
from statistics import median
from zoneinfo import ZoneInfo

import requests

from . import archive_list, config, db, listening
from .fetchers import setlistfm
from .search import fold
from .store import now_iso

log = logging.getLogger(__name__)

STATUSES = ("unmatched", "suggested", "no_match", "confirmed", "not_a_show")
WAITING = ("unmatched", "suggested", "no_match")  # shows that still need you

# Words too common in venue names to say two names are the same place.
_PLACE_STOPWORDS = {"the", "at", "of", "and", "philadelphia", "philly", "pa", "nj", "ny", "presented", "by",
                    "music", "hall", "theatre", "theater", "center", "centre", "arena", "club", "stage", "live",
                    "pavilion", "house", "room", "venue", "street", "st", "ave", "avenue"}


# --- 1. ingest -------------------------------------------------------------------------------------------------

def parse_taken(value: str) -> tuple[datetime, datetime]:
    """(UTC, local wall clock) from the manifest's ISO time. A time with no offset is taken as Philly time."""
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo(config.TIMEZONE))
    return dt.astimezone(timezone.utc), dt.replace(tzinfo=None)


def show_night(local: datetime) -> date:
    """The night a clip belongs to: 1:30 AM on Sunday is still Saturday's show."""
    return (local - timedelta(hours=config.ARCHIVE_NIGHT_STARTS_HOUR)).date()


def load_manifest(path) -> list[dict]:
    with open(path, encoding="utf-8") as f:
        body = json.load(f)
    return body["items"] if isinstance(body, dict) else body


_MEDIA_COLS = ("filename", "kind", "taken_at", "taken_local", "lat", "lon", "place", "city", "state", "country",
               "duration", "width", "height", "edited", "cloud_only", "bytes", "favorite", "labels")


def _media_row(item: dict) -> dict:
    utc, local = parse_taken(item["taken_at"])
    return {
        "filename": item.get("filename") or item["uuid"],
        "kind": "video" if item.get("kind") == "video" else "photo",
        "taken_at": utc.replace(microsecond=0).isoformat(),
        "taken_local": local.replace(microsecond=0).isoformat(),
        "lat": item.get("lat"), "lon": item.get("lon"),
        "place": item.get("place"), "city": item.get("city"), "state": item.get("state"),
        "country": item.get("country"),
        "duration": item.get("duration"), "width": item.get("width"), "height": item.get("height"),
        "edited": int(bool(item.get("edited"))), "cloud_only": int(bool(item.get("cloud_only"))),
        "bytes": item.get("bytes"), "favorite": int(bool(item.get("favorite"))),
        "labels": json.dumps(item.get("labels") or []),
    }


def ingest(conn, items: list[dict], *, full_album: bool = True) -> dict:
    """Upsert the manifest's items into `media`, then regroup into shows.
    full_album: the manifest is the whole album, so items missing from it are marked removed (never deleted)."""
    ts = now_iso()
    seen: set[str] = set()
    added = updated = skipped = 0
    for item in items:
        if not item.get("uuid") or not item.get("taken_at"):
            skipped += 1
            continue
        try:
            row = _media_row(item)
        except ValueError:
            log.warning("archive: unreadable time %r on %s; skipped", item.get("taken_at"), item.get("filename"))
            skipped += 1
            continue
        uuid = item["uuid"]
        seen.add(uuid)
        values = [row[c] for c in _MEDIA_COLS]
        if conn.execute("SELECT 1 FROM media WHERE uuid=?", (uuid,)).fetchone():
            conn.execute(f"UPDATE media SET {', '.join(f'{c}=?' for c in _MEDIA_COLS)}, removed=0, last_seen=? "
                         "WHERE uuid=?", [*values, ts, uuid])
            updated += 1
        else:
            conn.execute(f"INSERT INTO media (uuid, {', '.join(_MEDIA_COLS)}, first_seen, last_seen) "
                         f"VALUES (?, {', '.join('?' * len(_MEDIA_COLS))}, ?, ?)", [uuid, *values, ts, ts])
            added += 1
    removed = 0
    if full_album and seen:
        for r in conn.execute("SELECT uuid FROM media WHERE removed=0").fetchall():
            if r["uuid"] not in seen:
                conn.execute("UPDATE media SET removed=1 WHERE uuid=?", (r["uuid"],))
                removed += 1
    conn.commit()
    result = {"added": added, "updated": updated, "removed": removed, "skipped": skipped}
    result.update(group(conn))
    return result


# --- 2. group --------------------------------------------------------------------------------------------------

def _cluster(rows: list) -> list[list]:
    """Split clips (sorted by time) into shows. A new show starts when the night changes, the gap since the last
    clip passes ARCHIVE_MAX_GAP_HOURS, or a located clip is ARCHIVE_MAX_MILES from the show's located clips.
    Clips with no location join by time alone."""
    gap = timedelta(hours=config.ARCHIVE_MAX_GAP_HOURS)
    groups: list[list] = []
    cur: list = []
    night = prev = None
    lat_sum = lon_sum = 0.0
    located = 0
    for r in rows:
        utc = datetime.fromisoformat(r["taken_at"])
        r_night = show_night(datetime.fromisoformat(r["taken_local"]))
        new = not cur or r_night != night or utc - prev > gap
        if not new and r["lat"] is not None and located:
            far = setlistfm.miles_between(lat_sum / located, lon_sum / located, r["lat"], r["lon"])
            new = far > config.ARCHIVE_MAX_MILES
        if new:
            if cur:
                groups.append(cur)
            cur, night, lat_sum, lon_sum, located = [], r_night, 0.0, 0.0, 0
        cur.append(r)
        prev = utc
        if r["lat"] is not None:
            lat_sum, lon_sum, located = lat_sum + r["lat"], lon_sum + r["lon"], located + 1
    if cur:
        groups.append(cur)
    return _merge_same_night(groups)


def _centroid(cluster: list) -> tuple[float, float] | None:
    """Median, not mean: two drifted clips 8 mi off shouldn't drag a cluster away from the grounds it's at."""
    located = [r for r in cluster if r["lat"] is not None]
    if not located:
        return None
    return median(r["lat"] for r in located), median(r["lon"] for r in located)


def _belong_together(a: list, b: list) -> bool:
    """Two neighbouring clusters from the same night: one show that got split, or two shows?
    Real data: a festival day split into 8 because a few clips (GPS drift, the walk out) sat ~2 mi from the grounds.
    So a small cluster (ARCHIVE_SMALL_CLUSTER clips or fewer) rejoins its neighbour within ARCHIVE_MERGE_MILES,
    and two big ones rejoin only within ARCHIVE_MAX_MILES. Never across a gap longer than ARCHIVE_MAX_GAP_HOURS."""
    if show_night(datetime.fromisoformat(a[0]["taken_local"])) != show_night(datetime.fromisoformat(b[0]["taken_local"])):
        return False
    gap = datetime.fromisoformat(b[0]["taken_at"]) - datetime.fromisoformat(a[-1]["taken_at"])
    if gap > timedelta(hours=config.ARCHIVE_MAX_GAP_HOURS):
        return False
    ca, cb = _centroid(a), _centroid(b)
    if ca is None or cb is None:
        return True  # nothing says they're apart
    miles = setlistfm.miles_between(ca[0], ca[1], cb[0], cb[1])
    small = min(len(a), len(b)) <= config.ARCHIVE_SMALL_CLUSTER
    return miles <= (config.ARCHIVE_MERGE_MILES if small else config.ARCHIVE_MAX_MILES)


def _merge_same_night(groups: list[list]) -> list[list]:
    """Rejoin neighbouring clusters that _belong_together, smallest first, until nothing changes. Smallest first
    so a stray clip between two halves of a festival day is absorbed, and the two halves can then meet."""
    groups = [g for g in groups]
    while True:
        pairs = [i for i in range(len(groups) - 1) if _belong_together(groups[i], groups[i + 1])]
        if not pairs:
            return groups
        i = min(pairs, key=lambda k: min(len(groups[k]), len(groups[k + 1])))
        groups[i:i + 2] = [groups[i] + groups[i + 1]]


def is_tiny(show) -> bool:
    """A show this small is probably not a concert (a photo from the walk home, a saved screenshot)."""
    return show["media_count"] <= config.ARCHIVE_TINY_SHOW


def _duplicates(cluster: list) -> dict[str, str]:
    """uuid -> uuid of the longer video it was trimmed from (both start within ARCHIVE_DUPLICATE_SECONDS).
    Photos' "Duplicate" and "Save as new clip" keep the original's start time; two separate recordings can't."""
    videos = [r for r in cluster if r["kind"] == "video"]
    out: dict[str, str] = {}
    for v in videos:
        t = datetime.fromisoformat(v["taken_at"])
        best = None
        for other in videos:
            if other["uuid"] == v["uuid"]:
                continue
            if abs((datetime.fromisoformat(other["taken_at"]) - t).total_seconds()) > config.ARCHIVE_DUPLICATE_SECONDS:
                continue
            longer = (other["duration"] or 0, other["uuid"] < v["uuid"]) > (v["duration"] or 0, False)
            if longer and (best is None or (other["duration"] or 0) > (best["duration"] or 0)):
                best = other
        if best is not None:
            out[v["uuid"]] = best["uuid"]
    return out


def _most_common(values) -> str | None:
    counts = Counter(v for v in values if v)
    return counts.most_common(1)[0][0] if counts else None


def group(conn) -> dict:
    """Regroup every clip into shows. A group keeps the show id most of its clips already had (a confirmed show
    wins), so confirmations, ratings and notes survive re-exports and setting changes."""
    rows = conn.execute("""SELECT uuid, kind, taken_at, taken_local, lat, lon, place, city, state, country,
                                  duration, show_id FROM media WHERE removed=0 ORDER BY taken_at, uuid""").fetchall()
    shows = {r["id"]: r for r in conn.execute("SELECT * FROM shows")}
    ts = now_iso()
    claimed: set[int] = set()
    created = kept = reset = 0
    dup_count = 0
    for cluster in _cluster(rows):
        votes = Counter(r["show_id"] for r in cluster if r["show_id"] in shows and r["show_id"] not in claimed)
        show_id = max(votes, key=lambda sid: (shows[sid]["status"] == "confirmed", votes[sid]), default=None)
        first, last = cluster[0], cluster[-1]
        located = [r for r in cluster if r["lat"] is not None]
        summary = {
            "show_date": show_night(datetime.fromisoformat(first["taken_local"])).isoformat(),
            "starts_at": first["taken_at"], "ends_at": last["taken_at"],
            "lat": sum(r["lat"] for r in located) / len(located) if located else None,
            "lon": sum(r["lon"] for r in located) / len(located) if located else None,
            "place": _most_common(r["place"] for r in cluster),
            "city": _most_common(r["city"] for r in cluster),
            "state": _most_common(r["state"] for r in cluster),
            "country": _most_common(r["country"] for r in cluster),
            "media_count": len(cluster),
            "video_count": sum(1 for r in cluster if r["kind"] == "video"),
        }
        cols = list(summary)
        if show_id is None:
            cur = conn.execute(f"INSERT INTO shows ({', '.join(cols)}, created_at) VALUES "
                               f"({', '.join('?' * len(cols))}, ?)", [*summary.values(), ts])
            show_id = cur.lastrowid
            created += 1
        else:
            old = shows[show_id]
            moved = (old["show_date"], old["city"]) != (summary["show_date"], summary["city"])
            if moved and old["status"] in ("suggested", "no_match"):
                # Different night or city: the setlist.fm candidates were for somewhere else. Look again.
                conn.execute("UPDATE shows SET status='unmatched', candidates=NULL, candidates_checked_at=NULL "
                             "WHERE id=?", (show_id,))
                reset += 1
            conn.execute(f"UPDATE shows SET {', '.join(f'{c}=?' for c in cols)}, updated_at=? WHERE id=?",
                         [*summary.values(), ts, show_id])
            kept += 1
        claimed.add(show_id)
        dups = _duplicates(cluster)
        dup_count += len(dups)
        for r in cluster:
            # A clip that moved to another show loses its opener/headliner split and your per-clip act.
            conn.execute("""UPDATE media SET act_position = CASE WHEN show_id IS ? THEN act_position END,
                                             act_artist = CASE WHEN show_id IS ? THEN act_artist END,
                                             show_id=?, duplicate_of=? WHERE uuid=?""",
                         (show_id, show_id, show_id, dups.get(r["uuid"]), r["uuid"]))
    deleted, orphaned = 0, []
    for sid, show in shows.items():
        if sid in claimed:
            continue
        if show["status"] == "confirmed":
            conn.execute("UPDATE shows SET media_count=0, video_count=0, updated_at=? WHERE id=?", (ts, sid))
            orphaned.append(sid)
            log.warning("archive: confirmed show %s (%s) has no clips left after regrouping", sid, show["show_date"])
        else:
            conn.execute("DELETE FROM shows WHERE id=?", (sid,))
            deleted += 1
    conn.commit()
    return {"shows": len(claimed), "new_shows": created, "kept_shows": kept, "deleted_shows": deleted,
            "rematch": reset, "duplicates": dup_count, "orphaned_confirmed": orphaned}


# --- 3. match --------------------------------------------------------------------------------------------------

def _songs(setlist: dict) -> list[str]:
    out = []
    for part in (setlist.get("sets") or {}).get("set") or []:
        for song in part.get("song") or []:
            name = (song.get("name") or "").strip()
            if name and not song.get("tape"):  # tape = walk-on music, not played live
                out.append(name)
    return out


def _place_words(name: str | None) -> set[str]:
    words = {fold(w) for w in re.split(r"[^\w']+", name or "")}
    return {w for w in words if len(w) >= 3 and w not in _PLACE_STOPWORDS}


def same_place(apple: str | None, venue: str | None) -> bool:
    """Apple's place name vs setlist.fm's venue name: "Union Transfer" ~ "Union Transfer, Philadelphia"."""
    a, b = fold(apple), fold(venue)
    if not a or not b:
        return False
    return a in b or b in a or bool(_place_words(apple) & _place_words(venue))


def search_city(show) -> str | None:
    """City name to ask setlist.fm for. Apple's own city first; a located show in the Philly area without one
    asks for Philadelphia (the fuzzy match covers Camden and the rest)."""
    if show["city"]:
        return show["city"]
    if show["lat"] is not None and setlistfm.in_area({"lat": show["lat"], "long": show["lon"]}):
        return "Philadelphia"
    return None


def candidates_for(conn, show, client: setlistfm.SetlistFmClient, list_acts: set[str] | None = None) -> list[dict]:
    """setlist.fm setlists that night near the show, one entry per venue with its acts, best guess first.
    Acts are ordered by songs logged (the headliner usually played the most); you can override on confirm.
    list_acts: artist keys your own list puts on this night (archive_list), the strongest hint there is."""
    city = search_city(show)
    if not city:
        return []
    venues: dict[str, dict] = {}
    for s in client.setlists_on(date.fromisoformat(show["show_date"]), city):
        venue = s.get("venue") or {}
        coords = (venue.get("city") or {}).get("coords") or {}
        if show["lat"] is not None and coords.get("lat") is not None:
            if setlistfm.miles_between(show["lat"], show["lon"], coords["lat"], coords["long"]) > config.ARCHIVE_MATCH_MILES:
                continue
        key = venue.get("id") or venue.get("name") or "?"
        entry = venues.setdefault(key, {"venue": venue.get("name"), "venue_id": venue.get("id"),
                                        "city": (venue.get("city") or {}).get("name"), "acts": []})
        artist = s.get("artist") or {}
        entry["acts"].append({"artist": artist.get("name"), "mbid": artist.get("mbid"), "setlist_id": s.get("id"),
                              "url": s.get("url"), "tour": (s.get("tour") or {}).get("name"), "songs": _songs(s)})
    known = {r["key"]: r["seen_live"] for r in conn.execute("SELECT key, seen_live FROM artist_identities")}
    out = list(venues.values())
    for entry in out:
        entry["acts"].sort(key=lambda a: -len(a["songs"]))
        score, why = 0.0, []
        if same_place(show["place"], entry["venue"]):
            score += 3
            why.append(f"Apple places the clips at {show['place']}")
        for act in entry["acts"]:
            k = listening.artist_key(act["artist"])
            if list_acts and k in list_acts:
                score += 5
                why.append(f"{act['artist']} is on your list around this night")
            elif k in known:
                score += 2 if known[k] else 1
                why.append(f"{act['artist']} is on your watchlist" + (" (seen live)" if known[k] else ""))
        if len(entry["acts"]) >= 5:
            why.append(f"{len(entry['acts'])} acts: a festival or a multi-act bill")
        entry["score"], entry["why"] = score, why
    out.sort(key=lambda e: (-e["score"], -sum(len(a["songs"]) for a in e["acts"])))
    return out


def match(conn, client: setlistfm.SetlistFmClient | None = None, *, limit: int = config.ARCHIVE_MATCH_SHOWS_PER_RUN,
          redo: bool = False) -> int:
    """Look up candidates for shows that haven't been looked up (redo: every show still waiting on you),
    newest first. Stops for the run on a setlist.fm error; the rest are picked up next time."""
    client = client or setlistfm.SetlistFmClient()
    if not client.configured:
        log.info("setlist.fm not configured (SETLISTFM_API_KEY); skipping archive matching")
        return 0
    statuses = WAITING if redo else ("unmatched",)
    rows = conn.execute(f"SELECT * FROM shows WHERE status IN ({', '.join('?' * len(statuses))}) "
                        "ORDER BY show_date DESC LIMIT ?", [*statuses, limit]).fetchall()
    done = 0
    guesses = archive_list.guesses(conn)
    for show in rows:
        try:
            cands = candidates_for(conn, show, client, archive_list.act_keys(guesses.get(show["id"])))
        except requests.RequestException as exc:
            log.warning("setlist.fm lookup failed for show %s: %s (stopping for this run)", show["id"], exc)
            break
        conn.execute("UPDATE shows SET candidates=?, candidates_checked_at=?, status=? WHERE id=?",
                     (json.dumps(cands), now_iso(), "suggested" if cands else "no_match", show["id"]))
        conn.commit()
        done += 1
    log.info("archive: matched %d shows (%d setlist.fm calls)", done, client.calls)
    return done


# --- 4. confirm ------------------------------------------------------------------------------------------------

def split_time(show_date: str, hhmm: str) -> str:
    """"21:10" on the night of show_date → local timestamp. Times before 6 AM are after midnight."""
    try:
        h, m = (int(x) for x in hhmm.strip().split(":"))
        t = time(h, m)
    except ValueError:
        raise ValueError(f"split time {hhmm!r} isn't HH:MM") from None
    at = datetime.combine(date.fromisoformat(show_date), t)
    if h < config.ARCHIVE_NIGHT_STARTS_HOUR:
        at += timedelta(days=1)
    return at.isoformat(timespec="minutes")


def _find_act(acts: list[dict], name: str) -> int:
    key = listening.artist_key(name)
    for i, act in enumerate(acts):
        if listening.artist_key(act["artist"]) == key:
            return i
    raise ValueError(f"{name!r} isn't one of this show's acts: {[a['artist'] for a in acts]}")


ROLES = ("headliner", "opener", "guest")  # in billing order: positions follow it


def _apply_roles(acts: list[dict], roles: dict[str, str] | None) -> list[dict]:
    """Each act's role: the one you gave, else first = headliner and the rest openers. Acts are then reordered
    headliners, openers, guests (keeping their order within each), so position 0 is always a headliner."""
    given = {}
    for name, role in (roles or {}).items():
        role = role.strip().lower().replace("co-headliner", "headliner").replace("special guest", "guest")
        if role not in ROLES:
            raise ValueError(f"role for {name!r} must be one of {', '.join(ROLES)}")
        given[_find_act(acts, name)] = role
    for i, act in enumerate(acts):
        act["role"] = given.get(i, "headliner" if i == 0 else "opener")
    if not any(a["role"] == "headliner" for a in acts):
        raise ValueError("at least one act has to be the headliner")
    return sorted(acts, key=lambda a: ROLES.index(a["role"]))


def _typed_act(name: str) -> dict:
    return {"artist": name.strip(), "mbid": None, "setlist_id": None, "url": None, "tour": None, "songs": []}


def _in_candidates(show) -> dict[str, tuple[dict, str]]:
    """setlist.fm's acts near this show by artist key: (the act with its setlist, its venue)."""
    found: dict[str, tuple[dict, str]] = {}
    for cand in json.loads(show["candidates"] or "[]"):
        for act in cand["acts"]:
            found.setdefault(listening.artist_key(act["artist"]), (act, cand["venue"]))
    return found


def _acts_from_list(conn, show, number: int) -> tuple[list[dict], str | None]:
    """Acts from a night in your list, headliner first (your list has the headliner last). Where setlist.fm's
    candidates for this show have the same artist, its setlist comes along, and so does its venue."""
    if number:
        block = archive_list.find_block(number)
    else:
        guess = archive_list.guesses(conn).get(show["id"])
        if guess is None:
            raise ValueError("your list has no night lined up with this show: name one with --from-list N")
        if len(guess.blocks) > 1:
            raise ValueError("your list could be any of " + "; ".join(b.describe() for b in guess.blocks)
                             + ". Pick one with --from-list N")
        block = guess.blocks[0]
    found = _in_candidates(show)
    acts, venues, seen = [], Counter(), set()
    for name in reversed(block.acts):
        if listening.artist_key(name) in seen:  # "Name x2 (DJ Set)" at the afterparty: one act per artist
            continue
        seen.add(listening.artist_key(name))
        hit = found.get(listening.artist_key(name))
        if hit:
            acts.append({**hit[0], "artist": name})  # your spelling, setlist.fm's setlist
            venues[hit[1]] += 1
        else:
            acts.append(_typed_act(name))
    return acts, (venues.most_common(1)[0][0] if venues else None)


def confirm(conn, show_id: int, *, pick: int | None = None, artists: list[str] | None = None,
            venue: str | None = None, headliner: str | None = None, splits: dict[str, str] | None = None,
            rating: int | None = None, notes: str | None = None, from_list: int | None = None,
            roles: dict[str, str] | None = None) -> dict:
    """Confirm a whole show. Either pick a setlist.fm candidate (1 = the first listed), take a night from your own
    list (from_list: its L number, or 0 for the one night it can only be), or name the acts yourself, headliner
    first. roles: {act: headliner|opener|guest} where the billing isn't "first headlines, the rest open" (a joint
    show, a surprise guest). splits: {act: "HH:MM"} = clips from that time on are that act's; without splits, a
    one-act show gets every clip and a multi-act show leaves them unassigned until you split it."""
    show = conn.execute("SELECT * FROM shows WHERE id=?", (show_id,)).fetchone()
    if show is None:
        raise ValueError(f"no show {show_id}")
    if rating is not None and not 1 <= rating <= 5:
        raise ValueError("rating is 1-5")
    if from_list is not None:
        acts, venue_name = _acts_from_list(conn, show, from_list)
        venue_name = venue or venue_name
    elif artists:
        found = _in_candidates(show)  # your names, with setlist.fm's setlist for any act it has that night
        acts = [{**found[k][0], "artist": n.strip()} if (k := listening.artist_key(n)) in found else _typed_act(n)
                for n in artists if n.strip()]
        venue_name = venue
    else:
        cands = json.loads(show["candidates"] or "[]")
        if not cands and show["status"] == "unmatched":
            raise ValueError("not looked up on setlist.fm yet: run `match` first, or name the acts with --artist")
        if not cands:
            raise ValueError("setlist.fm had nothing for this show: name the acts with --artist (headliner first)")
        n = pick or 1
        if not 1 <= n <= len(cands):
            raise ValueError(f"pick 1-{len(cands)}")
        acts = [dict(a) for a in cands[n - 1]["acts"]]
        venue_name = venue or cands[n - 1]["venue"]
    if headliner:
        acts.insert(0, acts.pop(_find_act(acts, headliner)))
    acts = _apply_roles(acts, roles)
    starts = {_find_act(acts, name): split_time(show["show_date"], hhmm) for name, hhmm in (splits or {}).items()}

    conn.execute("DELETE FROM show_acts WHERE show_id=?", (show_id,))
    for pos, act in enumerate(acts):
        conn.execute("""INSERT INTO show_acts (show_id, position, artist, mbid, setlistfm_id, setlistfm_url, tour,
                        songs, starts_local, role) VALUES (?,?,?,?,?,?,?,?,?,?)""",
                     (show_id, pos, act["artist"], act.get("mbid"), act.get("setlist_id"), act.get("url"),
                      act.get("tour"), json.dumps(act.get("songs") or []), starts.get(pos), act["role"]))

    assigned = unassigned = 0
    order = sorted(starts.items(), key=lambda kv: kv[1])
    named = {listening.artist_key(a["artist"]): pos for pos, a in enumerate(acts)}
    for m in conn.execute("SELECT uuid, taken_local, act_artist FROM media WHERE show_id=? AND removed=0",
                          (show_id,)).fetchall():
        if order:
            pos = None
            for p, start in order:
                if m["taken_local"][:16] >= start:
                    pos = p
        else:
            pos = 0 if len(acts) == 1 else None
        if m["act_artist"]:  # you said which act this clip is: that wins over split times while they're on the bill
            mine = named.get(listening.artist_key(m["act_artist"]))
            if mine is None:
                conn.execute("UPDATE media SET act_artist=NULL WHERE uuid=?", (m["uuid"],))
            else:
                pos = mine
        conn.execute("UPDATE media SET act_position=? WHERE uuid=?", (pos, m["uuid"]))
        if pos is None:
            unassigned += 1
        else:
            assigned += 1

    conn.execute("""UPDATE shows SET status='confirmed', venue=?, rating=COALESCE(?, rating),
                    notes=COALESCE(?, notes), confirmed_at=?, updated_at=? WHERE id=?""",
                 (venue_name, rating, notes, now_iso(), now_iso(), show_id))
    # Music news scores tours higher for artists you've seen (music.py), so a confirmed show feeds that too.
    marked = 0
    for act in acts:
        marked += conn.execute("UPDATE artist_identities SET seen_live=1 WHERE key=? AND seen_live=0",
                               (listening.artist_key(act["artist"]),)).rowcount
    conn.commit()
    return {"acts": [a["artist"] + ("" if a["role"] == "opener" or (a["role"] == "headliner" and i == 0) else f" ({a['role']})")
                     for i, a in enumerate(acts)], "venue": venue_name, "assigned": assigned,
            "unassigned": unassigned, "seen_live_marked": marked}


def skip(conn, show_id: int) -> None:
    """Not a concert (a dinner before the show that grouped on its own, a random video in the album)."""
    if not conn.execute("UPDATE shows SET status='not_a_show', updated_at=? WHERE id=?", (now_iso(), show_id)).rowcount:
        raise ValueError(f"no show {show_id}")
    conn.commit()


# --- command line ----------------------------------------------------------------------------------------------

def _clock(iso_local: str) -> str:
    return datetime.fromisoformat(iso_local).strftime("%-I:%M %p" if sys.platform != "win32" else "%#I:%M %p")


def print_review(conn, statuses=WAITING) -> None:
    rows = conn.execute(f"SELECT * FROM shows WHERE status IN ({', '.join('?' * len(statuses))}) "
                        "ORDER BY show_date DESC", list(statuses)).fetchall()
    if not rows:
        print("Nothing waiting.")
        return
    rows = sorted(rows, key=is_tiny)  # stable: tiny "shows" go last, each part still newest first
    listed = archive_list.guesses(conn)
    for i, s in enumerate(rows):
        if is_tiny(s) and (i == 0 or not is_tiny(rows[i - 1])):
            print(f"\nProbably not shows ({config.ARCHIVE_TINY_SHOW} items or fewer): `skip ID` if not.")
        cands = json.loads(s["candidates"] or "[]")
        top = cands[0] if cands else None
        guess = (f"{top['venue']}: " + ", ".join(a["artist"] for a in top["acts"][:3])
                 + (f" (+{len(cands) - 1} other venues)" if len(cands) > 1 else "")) if top else ""
        where = s["place"] or s["city"] or "no location"
        print(f"#{s['id']:<4} {s['show_date']}  {s['video_count']:>3} videos / {s['media_count']:>3} items  "
              f"{where[:28]:<28} {s['status']:<10} {guess}")
        g = listed.get(s["id"])
        if g:
            print(f"      your list: {g.blocks[0].describe()[:110]}" if g.exact
                  else f"      your list: one of L{g.blocks[0].number}-L{g.blocks[-1].number}")
    print(f"\n{len(rows)} shows. `show ID` for details, `confirm ID` to take candidate 1, "
          "`confirm ID --from-list` to take your list's night.")


def print_show(conn, show_id: int) -> None:
    s = conn.execute("SELECT * FROM shows WHERE id=?", (show_id,)).fetchone()
    if s is None:
        print(f"No show {show_id}")
        return
    media = conn.execute("SELECT * FROM media WHERE show_id=? AND removed=0 ORDER BY taken_at", (show_id,)).fetchall()
    print(f"Show #{s['id']}  {s['show_date']}  [{s['status']}]")
    print(f"  Where (Apple): {s['place'] or '?'}, {s['city'] or '?'} {s['state'] or ''}")
    if media:
        print(f"  {len(media)} items, {_clock(media[0]['taken_local'])} to {_clock(media[-1]['taken_local'])}")
        dups = sum(1 for m in media if m["duplicate_of"])
        if dups:
            print(f"  {dups} look like trimmed copies of a longer video")
    acts = conn.execute("SELECT * FROM show_acts WHERE show_id=? ORDER BY position", (show_id,)).fetchall()
    if acts:
        print(f"  Confirmed at {s['venue'] or '?'}:")
        for a in acts:
            n = sum(1 for m in media if m["act_position"] == a["position"])
            print(f"    {a['position']}. {a['artist']}" + (f" (from {a['starts_local'][11:]})" if a["starts_local"] else "")
                  + f": {n} clips")
    for i, c in enumerate(json.loads(s["candidates"] or "[]"), 1):
        print(f"\n  [{i}] {c['venue']} ({c['city']})" + (f": {'; '.join(c['why'])}" if c["why"] else ""))
        for a in c["acts"]:
            tour = f", {a['tour']}" if a["tour"] else ""
            print(f"      {a['artist']}: {len(a['songs'])} songs{tour}  {a['url'] or ''}")
    if s["candidates"]:
        print("\n  Setlists from setlist.fm.")
    g = archive_list.guesses(conn).get(show_id)
    if g:
        print("\n  Your list " + ("puts this night at:" if g.exact else "could be any of:"))
        for b in g.blocks:
            print(f"    {b.describe()}")


def _pairs(values: list[str] | None, flag: str, what: str) -> dict[str, str]:
    out = {}
    for v in values or []:
        name, sep, value = v.rpartition("=")
        if not sep or not name.strip():
            raise SystemExit(f'{flag} takes "Artist={what}", got {v!r}')
        out[name.strip()] = value
    return out


def _splits(values: list[str] | None) -> dict[str, str]:
    return _pairs(values, "--split", "HH:MM")


def main(argv=None) -> None:
    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to cp1252 and choke on artist names
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    ap = argparse.ArgumentParser(prog="python -m tracker.archive", description="Concert archive, step 1")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("ingest", help="read the Mac's manifest, then regroup")
    p.add_argument("manifest", nargs="?", default=str(config.ARCHIVE_DIR / "concerts_manifest.json"))
    p.add_argument("--partial", action="store_true", help="the manifest isn't the whole album: mark nothing removed")
    sub.add_parser("regroup", help="regroup without a new manifest (after changing ARCHIVE_* settings)")
    p = sub.add_parser("match", help="setlist.fm candidates for shows not looked up yet")
    p.add_argument("--limit", type=int, default=config.ARCHIVE_MATCH_SHOWS_PER_RUN)
    p.add_argument("--redo", action="store_true", help="also look again at suggested / no_match shows")
    p = sub.add_parser("review", help="list shows")
    p.add_argument("--all", action="store_true", help="include confirmed and skipped shows")
    p = sub.add_parser("show", help="one show's clips and candidates")
    p.add_argument("id", type=int)
    p = sub.add_parser("confirm", help="confirm a whole show")
    p.add_argument("id", type=int)
    p.add_argument("--pick", type=int, help="candidate number from `show` (default 1)")
    p.add_argument("--artist", action="append", help="name the acts yourself, headliner first (repeat)")
    p.add_argument("--from-list", type=int, nargs="?", const=0, metavar="N",
                   help="take the acts from your list (data/archive/artistlist.txt): night LN, or the only one it can be")
    p.add_argument("--venue")
    p.add_argument("--headliner", help="which candidate act headlined, if not the one listed first")
    p.add_argument("--split", action="append", help='"Artist=HH:MM": clips from then on are that act\'s (repeat)')
    p.add_argument("--role", action="append",
                   help='"Artist=headliner|opener|guest" when it isn\'t first-headlines-rest-open: a joint show '
                        '(two headliners), a special guest (repeat)')
    p.add_argument("--rating", type=int, help="your 1-5")
    p.add_argument("--note", help="your words about the night")
    p = sub.add_parser("skip", help="not a concert")
    p.add_argument("id", type=int)
    args = ap.parse_args(argv)

    with closing(db.connect()) as conn:
        try:
            if args.cmd == "ingest":
                result = ingest(conn, load_manifest(args.manifest), full_album=not args.partial)
                print(json.dumps(result, indent=1))
            elif args.cmd == "regroup":
                print(json.dumps(group(conn), indent=1))
            elif args.cmd == "match":
                print(f"Matched {match(conn, limit=args.limit, redo=args.redo)} shows.")
            elif args.cmd == "review":
                print_review(conn, STATUSES if args.all else WAITING)
            elif args.cmd == "show":
                print_show(conn, args.id)
            elif args.cmd == "confirm":
                result = confirm(conn, args.id, pick=args.pick, artists=args.artist, venue=args.venue,
                                 headliner=args.headliner, splits=_splits(args.split), rating=args.rating,
                                 notes=args.note, from_list=args.from_list,
                                 roles=_pairs(args.role, "--role", "headliner|opener|guest"))
                print(json.dumps(result, indent=1, ensure_ascii=False))
            elif args.cmd == "skip":
                skip(conn, args.id)
                print(f"Show {args.id} marked not a show.")
        except ValueError as exc:
            raise SystemExit(str(exc)) from None


if __name__ == "__main__":
    main()
