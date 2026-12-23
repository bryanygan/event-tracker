"""Facts about a clip's confirmed song, for captions with something to say (Post from Archive).

Every insight comes from data, never from a model:
  - MusicBrainz: when the song first came out, and its album ("can't believe it's 6 years old", "only out 3 weeks
    when i saw this");
  - Wikidata: Grammys it won or was nominated for;
  - Deezer: where it sits in the artist's most popular songs ("their biggest song" / "underrated");
  - setlist.fm: the rest of that tour's setlists ("first time on the tour", "only played at 4 of 31 shows",
    "back after 9 shows without it");
  - the night's own setlist (already stored): opened or closed the set with it.

gather() does the lookups (after you confirm or name a song, in the background; `backfill` for older ones) and
caches them; for_clip() only reads the cache, so cards never wait on the network. A source that's down or doesn't
know the song just leaves its insights out.

    .venv\\Scripts\\python -m tracker.song_insights backfill     # every clip with a confirmed song
"""
from __future__ import annotations

import argparse
import json
import logging
import re
from contextlib import closing
from datetime import date, datetime, timedelta, timezone

import requests

from . import db, listening
from .store import now_iso

log = logging.getLogger(__name__)

SONG_TTL_DAYS = 30           # release dates and awards barely change; popularity ranks drift slowly
RETRY_DAYS = 1               # a lookup where a source failed
TOUR_TTL_DAYS = 7            # a running tour gets new setlists; a finished one is kept SONG_TTL_DAYS
MIN_BEFORE_FOR_FIRST = 3     # "first time on the tour" needs at least this many earlier full setlists
RARE_MIN_SHOWS, RARE_MAX_SHARE = 8, 0.3
BACK_AFTER_MIN = 5           # "brought it back after N shows" from this many shows without it
TOP_BIGGEST, TOP_UNDERRATED = 3, 25  # Deezer rank: 1-3 = one of their biggest; outside the top 25 = underrated
FRESH_WEEKS = 12             # "only out N weeks when i saw this"


def _why(exc: Exception) -> str:
    """An error for the log without its URL: Last.fm and setlist.fm keys travel in the request."""
    status = getattr(getattr(exc, "response", None), "status_code", None)
    return f"{type(exc).__name__}{f' {status}' if status else ''}"


def _base(title: str) -> str:
    return _norm(re.sub(r"\s*[(\[][^)\]]*[)\]]|\s+-\s+.*$", "", title or "")) or _norm(title)


def _norm(s: str | None) -> str:
    from .songid import norm
    return norm(s)


def _get(conn, kind: str, key: str, ttl_days: float | None = None):
    r = conn.execute("SELECT data, checked_at FROM song_insights WHERE kind=? AND key=?", (kind, key)).fetchone()
    if r is None:
        return None
    data = json.loads(r["data"])
    if ttl_days is not None:
        if isinstance(data, dict) and data.get("incomplete"):
            ttl_days = min(ttl_days, RETRY_DAYS)  # a source was down: try it again soon, not in a month
        age = datetime.now(timezone.utc) - datetime.fromisoformat(r["checked_at"])
        if age > timedelta(days=ttl_days):
            return None
    return data


def _put(conn, kind: str, key: str, data) -> None:
    conn.execute("""INSERT INTO song_insights (kind, key, data, checked_at) VALUES (?,?,?,?)
                    ON CONFLICT (kind, key) DO UPDATE SET data=excluded.data, checked_at=excluded.checked_at""",
                 (kind, key, json.dumps(data, default=str), now_iso()))
    conn.commit()


def _song_key(artist: str, title: str) -> str:
    return f"{listening.artist_key(artist)}|{_norm(title)}"


def _context(conn, rendition_id: int) -> dict | None:
    """The confirmed song and the night it was played: {title, artist (the song's), act (who played it), show_date,
    mbid, tour, setlist}. None without a confirmed song at a confirmed show."""
    from . import songid
    song = songid.song_for(conn, rendition_id)
    if not song or song["status"] != "confirmed" or not song["act"]:
        return None
    r = conn.execute("""SELECT s.show_date, a.mbid, a.tour, a.songs FROM renditions r JOIN media m ON m.uuid = r.uuid
                        JOIN shows s ON s.id = m.show_id AND s.status = 'confirmed'
                        JOIN show_acts a ON a.show_id = s.id AND a.artist = ? WHERE r.id = ?""",
                     (song["act"], rendition_id)).fetchone()
    if r is None:
        return None
    return {"title": song["title"], "artist": song["artist"] or song["act"], "act": song["act"],
            "show_date": date.fromisoformat(r["show_date"][:10]), "mbid": r["mbid"], "tour": r["tour"],
            "setlist": json.loads(r["songs"] or "[]")}


# --- lookups -------------------------------------------------------------------------------------------------------

_clients: dict = {}


def _client(kind: str):
    """One client per source for the whole process, so each one's request spacing holds across songs (a new
    MusicBrainz client per song got 503s)."""
    if kind not in _clients:
        if kind == "mb":
            from .fetchers.musicbrainz import MusicBrainzClient
            _clients[kind] = MusicBrainzClient()
        elif kind == "setlistfm":
            from .fetchers.setlistfm import SetlistFmClient
            _clients[kind] = SetlistFmClient()
        else:
            from .fetchers.deezer import DeezerClient
            _clients[kind] = DeezerClient()
    return _clients[kind]


def _deezer_top(artist: str) -> list[str] | None:
    """The artist's most popular songs on Deezer, most first (Last.fm's top tracks now need a paid key)."""
    client = _client("deezer")
    found = client.find_artist(artist)
    return [t["title"] for t in client.top_tracks(found["id"], limit=50)] if found else None


def gather(conn, rendition_id: int, *, mb=None, ranks=None, setlistfm=None, grammys=None, force: bool = False) -> dict:
    """Fill the cache for this clip's song (and its tour). Returns what's known now (for_clip)."""
    ctx = _context(conn, rendition_id)
    if ctx is None:
        return {}
    key = _song_key(ctx["artist"], ctx["title"])
    if force or _get(conn, "song", key, SONG_TTL_DAYS) is None:
        data: dict = dict(_get(conn, "song", key) or {})  # a source that fails now keeps what it said last time
        data.pop("incomplete", None)
        try:
            rec = (mb or _client("mb")).find_recording(ctx["artist"], ctx["title"])
            data.pop("released", None), data.pop("album", None)
            if rec:
                data.update(released=rec["first_release_date"], album=rec["album"])
        except requests.RequestException as exc:
            log.info("MusicBrainz: %s", _why(exc))
            data["incomplete"] = True
        try:
            if grammys is None:
                from .fetchers.wikidata import song_grammys as grammys
            data["grammys"] = grammys(ctx["title"], ctx["artist"])
        except requests.RequestException as exc:
            log.info("Wikidata: %s", _why(exc))
            data["incomplete"] = True
        try:
            top = (ranks or _deezer_top)(ctx["artist"])
            if top:
                data["top"] = top
        except requests.RequestException as exc:
            log.info("Deezer: %s", _why(exc))
            data["incomplete"] = True
        _put(conn, "song", key, data)
    if ctx["mbid"] and ctx["tour"]:
        tkey = f"{ctx['mbid']}|{ctx['tour']}"
        running = (date.today() - ctx["show_date"]).days < 365
        if force or _get(conn, "tour", tkey, TOUR_TTL_DAYS if running else SONG_TTL_DAYS) is None:
            try:
                client = setlistfm or _client("setlistfm")
                if client.configured:
                    _put(conn, "tour", tkey, [{"date": s["date"].isoformat(), "songs": s["songs"]}
                                              for s in client.tour_setlists(ctx["mbid"], ctx["tour"])])
            except requests.RequestException as exc:
                log.info("setlist.fm: %s", _why(exc))
    return for_clip(conn, rendition_id)


# --- what the card says ---------------------------------------------------------------------------------------------

def for_clip(conn, rendition_id: int, today: date | None = None) -> dict:
    """Insights for this clip's confirmed song, from the cache only (empty until gather() ran)."""
    ctx = _context(conn, rendition_id)
    if ctx is None:
        return {}
    today = today or date.today()
    out: dict = {}
    want = _norm(ctx["title"])
    song = _get(conn, "song", _song_key(ctx["artist"], ctx["title"])) or {}

    released = song.get("released") or ""
    if len(released) >= 4:
        out["release_year"] = int(released[:4])
        if len(released) == 10:
            d = date.fromisoformat(released)
            years = (today - d).days // 365  # whole years since it came out
            if years >= 2:
                out["age_years"] = years
            weeks = (ctx["show_date"] - d).days // 7
            if 0 <= weeks <= FRESH_WEEKS:
                out["weeks_old_at_show"] = weeks
        elif today.year - out["release_year"] >= 3:  # only the year known: round down a year to be safe
            out["age_years"] = today.year - out["release_year"] - 1
    if song.get("album"):
        out["album"] = song["album"]
    g = song.get("grammys") or {}
    if g.get("won"):
        out["grammy_won"] = g["won"][0]
        out["grammy_wins"] = len(g["won"])
    elif g.get("nominated"):
        out["grammy_nominated"] = g["nominated"][0]
    if song.get("top") and _base(ctx["title"]):
        base = _base(ctx["title"])  # "SONG (from X)", "SONG - Remastered": the same song
        ranks = [i for i, t in enumerate(song["top"], 1) if _base(t) == base]
        if ranks and ranks[0] <= TOP_BIGGEST:
            out["top_rank"] = ranks[0]
        elif (not ranks or ranks[0] > TOP_UNDERRATED) and len(song["top"]) >= TOP_UNDERRATED:
            out["underrated"] = True

    setlist = [_norm(s) for s in ctx["setlist"]]
    if want in setlist and len(setlist) >= 5:
        if setlist[0] == want:
            out["opened"] = True
        elif setlist[-1] == want:
            out["closed"] = True

    tour = _get(conn, "tour", f"{ctx['mbid']}|{ctx['tour']}") if ctx["mbid"] and ctx["tour"] else None
    full = [s for s in tour or [] if s["songs"]]
    night = next((s for s in full if s["date"] == ctx["show_date"].isoformat()), None)
    if night and want in {_norm(x) for x in night["songs"]}:
        before = [s for s in full if s["date"] < night["date"]]
        played = [s for s in full if want in {_norm(x) for x in s["songs"]}]
        played_before = [s for s in played if s["date"] < night["date"]]
        out["tour"] = ctx["tour"]
        if len(before) >= MIN_BEFORE_FOR_FIRST and not played_before:
            out["first_on_tour"] = True
        elif played_before:
            gap = 0
            for s in reversed(before):
                if want in {_norm(x) for x in s["songs"]}:
                    break
                gap += 1
            if gap >= BACK_AFTER_MIN:
                out["back_after"] = gap
        if len(full) >= RARE_MIN_SHOWS and len(played) / len(full) <= RARE_MAX_SHARE:
            out["tour_plays"], out["tour_shows"] = len(played), len(full)
        elif len(full) >= RARE_MIN_SHOWS and len(played) == len(full):
            out["every_show"] = len(full)  # a staple: in every setlist logged for the tour
    return out


def backfill(conn, force: bool = False) -> dict:
    """gather() for every clip with a confirmed song."""
    rows = conn.execute("""SELECT DISTINCT s.rendition_id FROM clip_songs s JOIN renditions r ON r.id = s.rendition_id
                           AND r.fingerprint = s.fingerprint WHERE s.status='confirmed'""").fetchall()
    found = 0
    for r in rows:
        if gather(conn, r["rendition_id"], force=force):
            found += 1
    return {"songs": len(rows), "with_insights": found}


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("backfill", help="look up every confirmed song").add_argument("--force", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    with closing(db.connect()) as conn:
        print(json.dumps(backfill(conn, args.force)))


if __name__ == "__main__":
    main()
