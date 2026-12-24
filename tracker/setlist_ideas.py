"""Songs to talk about before a show: what they'll probably play, and what fans hope they play (What to post).

**Likely** comes from the artist's recent sets on setlist.fm. Each song's odds are the share of recent sets it was in,
with newer shows and the current tour counting most (predict()). Backtested 2026-12-23 on 12 touring artists, ~450
shows: the five likeliest songs were played 97% of the time using sets up to the day before, 94% using sets at least a
month old, and the odds match how often songs were really played. `check_past` keeps scoring real Philly shows.

**Hopes** are opinion, so nothing here says "fans want this" without showing why. Three signals, none enough alone:
  - fans asking for it: YouTube comments on the artist's own channel that ask for a song live. The video a comment sits
    on says which song it means ("now add this to the setlist");
  - fans replaying it: Last.fm plays per listener (ListenBrainz without a Last.fm key) against the artist's other songs. A deep cut few people know but
    those who do play over and over is what "underrated" looks like in data;
  - how long it's been: logged shows and time since it was last played.
Each hope also says what counts against it (nothing from that era in the set, a guest it needs, a small audience), and
how likely it is: could happen, long shot, miracle. "Never" is only ever "no logged performance": setlist.fm is written
by fans and misses shows.

Everything is looked up in the background (gather) and cached in song_insights; cards only read the cache. Comments are
kept as counts plus one short quote with its link, never who wrote it, and looked up again within YouTube's 30 days.
"""
from __future__ import annotations

import difflib
import json
import logging
import re
import statistics
from bisect import bisect_left
from datetime import date, datetime, timedelta, timezone

import requests

from . import config, templates
from .search import fold
from .song_insights import _get, _put, _why
from .store import now_iso

log = logging.getLogger(__name__)

# --- likely (the numbers the backtest picked) ---
HALF_LIFE_SHOWS = 4      # a set four shows ago counts half as much as the latest
OTHER_TOUR = 0.2         # a set from an earlier tour
SHORT_SET = 0.6          # under this share of the usual length (a festival slot, a TV taping)...
SHORT_SET_WEIGHT = 0.4   # ...counts less: songs missing from it say little
PRIOR = 0.5              # a little doubt, so two shows in a row isn't "100%"
WINDOW = 30
MIN_SONGS = 5            # fewer logged songs isn't a full setlist
MIN_SHOWS = 3
STALE_DAYS = 550         # nothing logged for this long: no prediction
OLD_DAYS = 90            # say so when the newest set is older than this
LIKELY_MIN = 0.5
SHOW_LIKELY = 10

# --- hopes ---
HOPE_MAX_ODDS = 0.25     # above this it isn't a wish, it's a rotation song
SHOW_HOPES = 12
COMEBACK_SHOWS, COMEBACK_DAYS, COMEBACK_PLAYS = 20, 365, 3
GRAIL_SHOWS, GRAIL_DAYS = 60, 5 * 365
MIN_LISTENERS = {"Last.fm": 200, "ListenBrainz": 25}  # plays per listener means little with a handful of listeners
SAME_ARTIST = 0.5        # this share of Last.fm's top songs must be theirs, or it's another artist of that name
FEW_LISTENERS = 0.25     # the bottom quarter of the artist's songs
SAME_SONG = 0.88         # spelling this close is the same song
ERA_DAYS = 400           # songs released this close together count as the same era

HISTORY_DAYS, CATALOG_DAYS, ASKS_DAYS = 2, 30, 14
MAX_PAGES = 40           # 800 shows per artist, 20 a page
MB_PAGES = 15
MB_WAITS = (1.5, 2, 3, 4, 6, 10, 15)  # it turns away about half of requests when busy, then answers the next one
KIND_HISTORY, KIND_CATALOG, KIND_PAGES, KIND_ASKS, KIND_CALLS, KIND_PREDICTION = \
    "live_history", "live_catalog", "live_catalog_pages", "live_asks", "live_calls", "live_prediction"

VERSION = re.compile(r"\b(live|remix(es|ed)?|mix|demo|instrumental|acoustic|karaoke|a ?cappella|edit|version|session|"
                     r"rehearsal|interview|commentary|sped up|slowed|reprise|voice memo|snippet|stems?|"
                     r"intro|outro|interlude|skit|medley)\b", re.I)


def song_key(title: str | None) -> str:
    """One key per song whatever the punctuation or suffix: "Lanterns (Over the River)" == "Lanterns"."""
    short = re.sub(r"\s*[(\[][^)\]]*[)\]]", "", title or "")
    return fold(short) or fold(title)


# --- setlist.fm history --------------------------------------------------------------------------------------------

def _show(raw: dict) -> dict | None:
    """A setlist.fm setlist, cut down to what's needed. Tape (intros played over the speakers) isn't performed."""
    try:
        day = datetime.strptime(raw["eventDate"], "%d-%m-%Y").date()
    except (KeyError, ValueError):
        return None
    songs = [{"t": x["name"], **({"c": x["cover"]["name"]} if (x.get("cover") or {}).get("name") else {})}
             for s in (raw.get("sets") or {}).get("set", []) for x in s.get("song", []) if x.get("name") and not x.get("tape")]
    return {"id": raw.get("id"), "date": day.isoformat(), "tour": (raw.get("tour") or {}).get("name"), "songs": songs,
            "url": raw.get("url")}


def _calls_left(conn, today: str) -> int:
    return config.SETLIST_IDEAS_DAILY_CALLS - ((_get(conn, KIND_CALLS, today) or {}).get("n", 0))


def fetch_history(conn, client, mbid: str, today: date, step=lambda s: None) -> dict | None:
    """Every logged show, newest first, up to MAX_PAGES. Later visits only read the pages with new shows. Edits to older
    setlists are missed until then, except on the newest page, which is always read again."""
    old = _get(conn, KIND_HISTORY, mbid)
    if old and _get(conn, KIND_HISTORY, mbid, HISTORY_DAYS):
        return old
    known = {s["id"]: s for s in (old or {}).get("shows", [])}
    fresh, total, reached_known, page = {}, 0, False, 0
    left = _calls_left(conn, today.isoformat())
    before = client.calls
    try:
        while page < min(MAX_PAGES, left):
            page += 1
            body = client._get(f"/artist/{mbid}/setlists", {"p": page})
            batch = [s for s in map(_show, (body or {}).get("setlist", [])) if s]
            total = int((body or {}).get("total") or total)
            fresh.update({s["id"]: s for s in batch})
            step(f"Reading past setlists ({min(page * 20, total)} of {min(total, MAX_PAGES * 20)})")
            reached_known = any(s["id"] in known for s in batch)
            if not batch or page * 20 >= total or reached_known:
                break
    finally:
        _put(conn, KIND_CALLS, today.isoformat(),
             {"n": config.SETLIST_IDEAS_DAILY_CALLS - left + client.calls - before})
    if not fresh:
        return old
    shows = {**(known if reached_known else {}), **fresh}
    out = {"shows": sorted(shows.values(), key=lambda s: s["date"], reverse=True),
           "complete": len(shows) >= total, "total": total}
    _put(conn, KIND_HISTORY, mbid, out)
    return out


def _full(history: dict, before: str) -> list[dict]:
    return [s for s in history["shows"] if s["date"] < before and len(s["songs"]) >= MIN_SONGS]


def predict(shows: list[dict]) -> dict[str, float]:
    """song key -> odds of being played next, from full sets newest first. {} with too few to say."""
    shows = shows[:WINDOW]
    if len(shows) < MIN_SHOWS:
        return {}
    usual = statistics.median(len(s["songs"]) for s in shows[:10])
    total, played = 0.0, {}
    for i, s in enumerate(shows):
        w = 0.5 ** (i / HALF_LIFE_SHOWS)
        if s["tour"] != shows[0]["tour"]:
            w *= OTHER_TOUR
        if len(s["songs"]) < SHORT_SET * usual:
            w *= SHORT_SET_WEIGHT
        total += w
        for k in {song_key(x["t"]) for x in s["songs"]}:
            played[k] = played.get(k, 0.0) + w
    return {k: (w + PRIOR / 2) / (total + PRIOR) for k, w in played.items()}


# --- the artist's songs: release dates (MusicBrainz) and how fans play them (Last.fm or ListenBrainz) -------------------------------

def _lastfm_counts(lastfm, artist: str, songs: dict[str, dict]) -> dict[str, tuple[int, int]]:
    """song key -> (plays, listeners) on Last.fm, or {} when it can't be used. One source for every song: counts from
    two sites can't be compared."""
    try:
        tracks = lastfm.top_tracks(artist)
    except (requests.RequestException, ValueError) as exc:
        log.warning("Last.fm: %s", _why(exc))
        return {}
    out: dict[str, tuple[int, int]] = {}
    for t in tracks:  # the version most people play, as with ListenBrainz
        k = song_key(t["title"])
        if k and t["listeners"] > out.get(k, (0, 0))[1]:
            out[k] = (t["plays"], t["listeners"])
    top = list(out)[:20]
    if not top or sum(k in songs for k in top) < SAME_ARTIST * len(top):
        if top:
            log.info("Last.fm's top songs don't match this artist's: not used")
        return {}
    return out


def fetch_catalog(conn, mb, lb, mbid: str, step=lambda s: None, lastfm=None, artist: str = "") -> dict:
    """{songs: {song key: {title, released, listens, listeners, feat}}, plays_from}: songs they lead, studio versions only.
    Pages are kept as they come, so a lookup MusicBrainz cuts short is used as far as it got ("incomplete") and
    finished next time."""
    cached = _get(conn, KIND_CATALOG, mbid, CATALOG_DAYS)
    if cached and not cached.get("incomplete"):
        return cached
    got = _get(conn, KIND_PAGES, mbid, CATALOG_DAYS) or {"rows": [], "next": 0, "pages": 1}
    incomplete = False
    try:
        while got["next"] < min(got["pages"], MB_PAGES):
            step(f"Looking up their songs (page {got['next'] + 1}" + (f" of {min(got['pages'], MB_PAGES)})" if got["next"] else ")"))
            try:
                rows, got["pages"] = mb.recordings_page(mbid, got["next"])
            except requests.ConnectionError:  # dropped mid-answer: one more try
                rows, got["pages"] = mb.recordings_page(mbid, got["next"])
            got["rows"] += [r for r in rows if r["lead"]]
            got["next"] += 1
            _put(conn, KIND_PAGES, mbid, got)
    except requests.RequestException as exc:
        log.warning("MusicBrainz songs: %s", _why(exc))
        incomplete = True
    recordings = got["rows"]
    step("Checking which songs fans replay")
    try:
        counts = lb.recordings([r["id"] for r in recordings])
    except requests.RequestException as exc:
        log.warning("ListenBrainz: %s", _why(exc))
        counts = None
    songs: dict[str, dict] = {}
    for r in recordings:
        if VERSION.search(r["disambiguation"] or "") or \
                any(VERSION.search(p) for p in re.findall(r"[(\[]([^)\]]*)[)\]]", r["title"])) or \
                VERSION.search(r["title"].rsplit(" - ", 1)[1] if " - " in r["title"] else "") or \
                VERSION.fullmatch(r["title"].strip()):
            continue
        k = song_key(r["title"])
        if not k:
            continue
        s = songs.setdefault(k, {"title": r["title"], "released": None, "listens": 0, "listeners": 0, "feat": r["feat"]})
        if r["released"] and (s["released"] is None or r["released"] < s["released"]):
            s["released"] = r["released"]
        listens, listeners = (counts or {}).get(r["id"], (0, 0))
        if listeners > s["listeners"]:  # the version most people play; others are live cuts and re-releases
            s.update(title=r["title"], listens=listens, listeners=listeners, feat=r["feat"])
    # ListenBrainz still picks each song's title above; Last.fm has far more listeners, so its counts win
    fm = _lastfm_counts(lastfm, artist, songs) if lastfm and songs else {}
    for k, s in songs.items() if fm else ():
        s["listens"], s["listeners"] = fm.get(k, (0, 0))
    incomplete = incomplete or (counts is None and not fm)
    out = {"songs": songs, "incomplete": incomplete, "plays_from": "Last.fm" if fm else "ListenBrainz"}
    _put(conn, KIND_CATALOG, mbid, out)
    if not incomplete:
        conn.execute("DELETE FROM song_insights WHERE kind=? AND key=?", (KIND_PAGES, mbid))
        conn.commit()
    return out


# --- fans asking, in comments on the artist's own videos -------------------------------------------------------------

SEARCHES = ("setlist", "play this live", "please play", "hope play tour", "never played live", "hear this live", "perform this")
_WISH = (r"(hop(e|es|ing)|wish(es|ing)?|pray(ing)?|manifest(ing)?|pl(ea)?[sz]+e*|pls+|needs?|wants?|wanna|beg(ging)?|"
         r"better|gotta|should|would (love|kill|die)|if)")
_WHO = r"(she|he|they|you|u|y'?all|yall|the band|the boys|the girls)"
_PLAY = r"(play(s|ed|ing)?|perform(s|ed|ing)?|sings?|sang)"
_THIS = r"(this|it|that|these)( (one|song|track))?"
_LIVE = r"(live|on tour|in concert|(on|at|in|for|during) (the|your|their|her|his|this|my) [\w ]{0,15}(tour|concert|show|set)|in person|set ?list|tonight)"
ASKS = [re.compile(p, re.I) for p in (
    rf"\b{_WISH}\b.{{0,50}}\b{_WHO}( \w+)?( to)? {_PLAY} {_THIS}\b",
    rf"\b{_WISH}\b.{{0,50}}\b{_PLAY} {_THIS}\b.{{0,25}}\b{_LIVE}\b",
    rf"\b(add|put|bring|include|{_WISH[1:-1]})\b.{{0,40}}\b{_THIS}\b.{{0,30}}\bset ?list",
    rf"\bnever (been )?(play|played|perform|performed|sang|sung)\b.{{0,20}}\b{_THIS}\b.{{0,20}}\b{_LIVE}\b",
    rf"\b(yet|want|need|love|dying|hope|hoping|wait|waiting) to (hear|see) {_THIS}\b.{{0,12}}\b{_LIVE}\b",
)]
NOT_ASKS = re.compile(r"music video|\bvideo\b|releas|spotify|stream|playlist|guitar|\bbass\b|\bcover\b|on repeat|tutorial|radio|\btabs?\b|"
                      r"upload|vinyl|funeral|wedding|my (brother|sister|mom|dad|son|daughter|kid)|\bgame\b", re.I)
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


def ask_in(text: str) -> str | None:
    """The sentence of a comment that asks for a song live, or None."""
    for part in SENTENCE.split(text or ""):
        part = part.strip().replace("’", "'")
        if 8 <= len(part) <= 220 and not NOT_ASKS.search(part) and any(p.search(part) for p in ASKS):
            return part
    return None


def _named(text: str, titles: dict[str, str]) -> list[str]:
    """Songs named right after "play", "hear" or "perform" in a comment that wishes for something."""
    out = []
    for part in SENTENCE.split(text or ""):
        part = part.replace("’", "'")
        if NOT_ASKS.search(part) or not re.search(rf"\b{_WISH}\b", part, re.I):
            continue
        for m in re.finditer(r"\b(?:play|plays|played|playing|hear|perform|performs|performed)\s+[\"“'‘]?(.{3,60})", part, re.I):
            rest = m.group(1).split()
            for n in range(min(len(rest), 8), 0, -1):  # the longest title that fits
                words = " ".join(rest[:n])
                k = song_key(words)
                # A one-word title must be capitalised: "play Change" is the song, "play change" may not be
                if len(k) >= 4 and k in titles and (n > 1 or words[:1].isupper()):
                    out.append(k)
                    break
    return out


def video_song(title: str, artist: str, titles: dict[str, str]) -> str | None:
    """The one song a video is of: "Artist - Song (Official Video)". Exact titles only; None when unsure."""
    parts = [p for p in re.split(r"\s+[-–—|:]\s+|\s*\|\s*", re.sub(r"[\"“”]", "", title or "")) if fold(p) != fold(artist)]
    for p in parts:
        p = re.split(r"\s+(?:ft|feat|featuring)\.?\s+", p, flags=re.I)[0]
        p = re.sub(r"\b(official|music|lyric|lyrics|audio|video|visuali[sz]er|hd|4k|live)\b.*$", "", p, flags=re.I)
        k = song_key(p)
        if k in titles:
            return k
    return None


def fetch_asks(conn, yt, mb, mbid: str, artist: str, titles: dict[str, str], step=lambda s: None,
               incomplete: bool = False) -> dict:
    """{songs: {key: {n, likes, latest, quote, url}}, read, channels}. A few of the day's 10,000 free units per artist."""
    cached = _get(conn, KIND_ASKS, mbid, ASKS_DAYS)
    if cached:
        return cached
    from .fetchers.youtube import channel_ref
    step("Reading what fans ask for on YouTube")
    # "ended" links too: MusicBrainz lists some working channels as closed, and YouTube says whether one exists
    refs = [r for r in (channel_ref(x["url"]) for x in mb.links(mbid, ended=True) if x["type"] == "youtube") if r]
    comments, channels = {}, []
    for ref in refs[:2]:
        ch = yt.channel(ref)
        if ch:
            channels.append(ch["title"])
            for q in SEARCHES:
                comments.update({c["id"]: c for c in yt.comments(ch["id"], q)})
    names = yt.video_titles(sorted({c["video"] for c in comments.values() if c["video"]}))
    songs: dict[str, dict] = {}
    for c in comments.values():
        keys = [(k, True) for k in dict.fromkeys(_named(c["text"], titles))]
        quote = ask_in(c["text"])
        if not keys and quote:
            k = video_song(names.get(c["video"], ""), artist, titles)
            keys = [(k, False)] if k else []
        for k, _ in keys:
            s = songs.setdefault(k, {"n": 0, "likes": 0, "latest": "", "quote": None, "url": None, "_top": -1})
            s["n"] += 1
            s["likes"] += c["likes"]
            s["latest"] = max(s["latest"], c["at"][:10])
            if quote and len(quote) <= 140 and c["likes"] > s["_top"]:
                s.update(quote=quote, _top=c["likes"], url=f"https://www.youtube.com/watch?v={c['video']}&lc={c['id']}")
    for s in songs.values():
        s.pop("_top")
    # incomplete: read before all their songs were known, so some comments couldn't be tied to one
    out = {"songs": songs, "read": len(comments), "channels": channels, "incomplete": incomplete}
    _put(conn, KIND_ASKS, mbid, out)
    return out


# --- putting it together ---------------------------------------------------------------------------------------------

def _share(value: float, ordered: list[float]) -> float:
    """The share of songs strictly below this one, so ties don't make every song special."""
    return bisect_left(ordered, value) / len(ordered) if ordered else 0.0


def _month(iso: str) -> str:
    return datetime.strptime(iso[:7], "%Y-%m").strftime("%b %Y")


def _count(n: int, one: str) -> str:
    return f"{n:,} {one}{'' if n == 1 else 's'}"


def ideas(history: dict, songs: dict | None, asks: dict | None, before: str) -> dict:
    """The panel for a show on or after `before` (ISO date): {basis, likely, hopes, notes}. Pure: cache in, lists out."""
    catalog = (songs or {}).get("songs", {})
    shows = _full(history, before)
    day = date.fromisoformat(before)
    notes = []
    recent = shows if shows and (day - date.fromisoformat(shows[0]["date"])).days <= STALE_DAYS else []
    odds = predict(recent)
    names, covers, last, plays = {}, {}, {}, {}
    for i, s in enumerate(shows):  # newest first, so the first hit is the latest
        for k, x in {song_key(x["t"]): x for x in s["songs"]}.items():
            names.setdefault(k, x["t"])
            last.setdefault(k, (i, s["date"]))
            plays[k] = plays.get(k, 0) + 1
            if x.get("c"):
                covers.setdefault(k, x["c"])
    window, on_tour = recent[:20], False
    if window and window[0]["tour"]:  # this tour's shows, once there are a few: last year's sets blur the count
        tour = [s for s in window if s["tour"] == window[0]["tour"]]
        if len(tour) >= MIN_SHOWS:
            window, on_tour = tour, True

    def seen(k: str) -> int:
        return sum(any(song_key(x["t"]) == k for x in s["songs"]) for s in window)

    likely = [{"key": k, "title": names[k], "cover_of": covers.get(k), "odds": min(99, round(p * 100)), "played": seen(k),
               "of": len(window), "why": f"In {seen(k)} of {'this tour’s' if on_tour else 'the'} last {len(window)} logged sets"}
              for k, p in sorted(odds.items(), key=lambda kp: -kp[1]) if p >= LIKELY_MIN][:SHOW_LIKELY]

    expected = [catalog[k]["released"] for k, p in odds.items() if p >= LIKELY_MIN and catalog.get(k, {}).get("released")]
    newest = recent[0]["date"] if recent else None
    if newest:
        since = (day - date.fromisoformat(newest)).days
        if since > OLD_DAYS:
            notes.append(f"The latest logged set is from {_month(newest)}, so a new tour could look different.")
        new = [s for k, s in catalog.items() if (s["released"] or "") > newest and len(s["released"]) == 10
               and s["released"] <= before and k not in plays]
        if len(new) >= 3:
            notes.append(f"They've put out {len(new)} songs since that set. Expect some of those, which past sets can't show.")
    elif shows:
        notes.append(f"No full set logged since {_month(shows[0]['date'])}, so there's no fair prediction.")
    else:
        notes.append("No full setlists logged on setlist.fm, so there's nothing to predict from.")

    # "Paper Party" on MusicBrainz may be "Paper Prty" on setlist.fm: a near match to a played song is that song, spelled
    # differently, so it's never called unplayed
    twins = {k for k in catalog if k not in plays and difflib.get_close_matches(k, plays, 1, SAME_SONG)}
    own = {k: s for k, s in catalog.items() if s["listeners"] > 0 and k not in twins}
    top = max((s["listeners"] for s in own.values()), default=0)
    plays_from = (songs or {}).get("plays_from", "ListenBrainz")
    floor = max(MIN_LISTENERS[plays_from], top * 0.01)
    solid = {k: s for k, s in own.items() if s["listeners"] >= floor}
    ratios = sorted(s["listens"] / s["listeners"] for s in solid.values())
    sizes = sorted(s["listeners"] for s in solid.values())
    asked = (asks or {}).get("songs", {})
    first_logged = shows[-1]["date"] if shows else None
    hopes = []
    for k in set(solid) | set(asked) | {k for k, n in plays.items() if n >= COMEBACK_PLAYS and k not in covers}:
        s, a, p = catalog.get(k, {}), asked.get(k), odds.get(k, 0.0)
        if p > HOPE_MAX_ODDS or k in covers or k in twins or not (k in catalog or k in plays):
            continue
        released = s.get("released") or ""
        if released and released[:10] > before:
            continue
        replay = _share(s["listens"] / s["listeners"], ratios) if k in solid else None
        size = _share(s["listeners"], sizes) if k in solid else None
        ask = min(1.0, (a["n"] + a["likes"] / 25) / 5) if a else 0.0
        gap, when = last.get(k, (None, None))
        away = (day - date.fromisoformat(when)).days if when else None
        age = (day - date.fromisoformat((released + "-01-01")[:10] if len(released) == 4 else
                                        (released + "-01")[:10])).days if released else None
        # Shows they could have played it at: those after it came out
        chances = sum(x["date"] >= released for x in shows) if released else len(shows)
        never = when is None
        if (never and chances >= GRAIL_SHOWS and (age or 0) > 365) or \
                (not never and gap >= GRAIL_SHOWS and away >= GRAIL_DAYS):
            label = "grail"
        elif not never and plays[k] >= COMEBACK_PLAYS and gap >= COMEBACK_SHOWS and away >= COMEBACK_DAYS:
            label = "comeback"
        elif a and (a["n"] >= 2 or a["likes"] >= 10):
            label = "asked"
        elif replay is not None and replay >= 0.7 and size <= 0.7 and shows:
            label = "deep_cut"
        else:
            continue
        want = 0.45 * ask + 0.35 * (replay or 0) + 0.2 * (size or 0)
        if label != "asked" and ask < 0.4 and (replay or 0) < 0.6 and (size or 0) < 0.75:
            continue  # gone, but no sign that anyone misses it
        why, against = [], []
        if a:
            why.append(f"{_count(a['n'], 'comment')} on their YouTube {'asks' if a['n'] == 1 else 'ask'} for it live (latest {_month(a['latest'])})"
                       + (f", with {_count(a['likes'], 'like')}" if a["likes"] else ""))
        if replay is not None and replay >= 0.6:
            why.append(f"Fans replay it: {s['listens'] / s['listeners']:.1f} plays per listener, more than "
                       f"{min(99, round(replay * 100))}% of their songs")
        elif size is not None and size >= 0.75:
            why.append(f"One of their most played songs (top {max(1, round((1 - size) * 100))}% on {plays_from})")
        if never:
            if shows:
                back = max(first_logged, released[:10] if len(released) == 10 else first_logged)
                why.append(f"No logged performance in {_count(chances, 'show')} since {_month(back)}")
        elif gap == 0:
            why.append("Played at the latest logged show")
        else:
            why.append(f"Last logged {_month(when)}, {_count(gap, 'show')} ago")
        same_era = any(released and abs((date.fromisoformat((r + '-01-01')[:10]) - date.fromisoformat((released + '-01-01')[:10])).days)
                       <= ERA_DAYS for r in expected if len(r) in (4, 10) and len(released) in (4, 10))
        if released and expected and not same_era and (never or gap >= COMEBACK_SHOWS):
            against.append(f"Nothing else from around {released[:4]} is in their recent sets")
        if s.get("feat"):
            against.append(f"It features {s['feat']}, who may not be there")
        if size is not None and size <= FEW_LISTENERS:
            against.append("Fewer people know it than most of their songs")
        chance = ("could happen" if not never and (gap < COMEBACK_SHOWS or p >= 0.05) else
                  "miracle" if label == "grail" and not same_era or never and chances >= 2 * GRAIL_SHOWS else "long shot")
        hopes.append({"key": k, "title": s.get("title") or names.get(k), "label": label, "chance": chance, "why": why,
                      "against": against, "quote": a and a["quote"], "quote_url": a and a["url"], "released": released[:4] or None,
                      "last": when, "gap": gap, "never": never, "score": round(want * 100)})
    hopes.sort(key=lambda h: -h["score"])
    picked = []
    for label in ("grail", "comeback", "asked", "deep_cut"):  # a mix: the best few of each kind, then the rest
        picked += [h for h in hopes if h["label"] == label][:3]
    keep = sorted(picked + [h for h in hopes if h not in picked][:max(0, SHOW_HOPES - len(picked))], key=lambda h: -h["score"])
    if shows and (songs is None or songs.get("incomplete")):
        notes.append("Only part of their song list loaded (MusicBrainz was busy), so some hopes are missing. Look it up again later.")
    if shows and not history["complete"]:
        notes.append(f"Counts go back to {_month(first_logged)}: {len(shows)} full setlists.")
    return {"likely": likely, "hopes": keep[:SHOW_HOPES], "notes": notes,
            "basis": {"shows": len(window), "newest": newest, "tour": recent[0]["tour"] if recent else None,
                      "logged": len(shows), "since": None if history["complete"] else first_logged, "url": recent[0]["url"] if recent else None,
                      "comments": (asks or {}).get("read", 0), "plays_from": plays_from}}


# --- which shows a card is about -------------------------------------------------------------------------------------

def shows_for(conn, alert_id: int, today: str | None = None) -> list[dict]:
    """The card's upcoming concerts: [{attraction_id, artist, mbid, date, venue}], soonest first, one per artist."""
    row = conn.execute("SELECT event_ids FROM alerts WHERE id=?", (alert_id,)).fetchone()
    if row is None:
        raise KeyError(alert_id)
    ids = json.loads(row["event_ids"] or "[]")
    today = today or datetime.now(_tz()).date().isoformat()
    out, seen = [], set()
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        out += conn.execute(
            f"""SELECT a.id AS attraction_id, a.name AS artist, a.setlistfm_mbid AS mbid, e.local_date AS date, v.name AS venue
                FROM events e JOIN event_attractions ea ON ea.event_id = e.id AND ea.position = 0
                JOIN attractions a ON a.id = ea.attraction_id LEFT JOIN venues v ON v.id = e.venue_id
                WHERE e.id IN ({','.join('?' * len(part))}) AND e.active = 1 AND e.local_date >= ?
                AND (e.segment IS NULL OR e.segment = 'Music') AND COALESCE(e.status, '') NOT IN ('cancelled', 'postponed')""",
            (*part, today)).fetchall()
    return [dict(r) for r in sorted(out, key=lambda r: (r["date"], r["artist"]))
            if not (r["attraction_id"] in seen or seen.add(r["attraction_id"]))]


def _tz():
    from zoneinfo import ZoneInfo
    return ZoneInfo(config.TIMEZONE)


def read(conn, show: dict) -> dict | None:
    """The cached panel for one show, or None when it hasn't been looked up."""
    history = show["mbid"] and _get(conn, KIND_HISTORY, show["mbid"])
    if not history:
        return None
    out = ideas(history, _get(conn, KIND_CATALOG, show["mbid"]), _get(conn, KIND_ASKS, show["mbid"]), show["date"])
    stamp = conn.execute("SELECT checked_at FROM song_insights WHERE kind=? AND key=?", (KIND_HISTORY, show["mbid"])).fetchone()
    return {**out, "checked_at": stamp["checked_at"]}


class NotFound(Exception):
    """Shown as-is."""


def gather(conn, show: dict, step=lambda s: None, setlistfm=None, mb=None, lb=None, yt=None, lastfm=None) -> dict:
    """Look the artist up (about a minute the first time). setlist.fm is needed; the other sources only add to hopes,
    so one being down is a note rather than a failure."""
    from .fetchers.lastfm import LastfmClient
    from .fetchers.listenbrainz import ListenBrainzClient
    from .fetchers.musicbrainz import MusicBrainzClient
    from .fetchers.news_rss import FeedError
    from .fetchers.setlistfm import SetlistFmClient
    from .fetchers.youtube import YouTubeClient
    client = setlistfm or SetlistFmClient()
    if not client.configured:
        raise NotFound("setlist.fm isn't set up (SETLISTFM_API_KEY in .env)")
    today = datetime.now(_tz()).date()
    if _calls_left(conn, today.isoformat()) <= 0:
        raise NotFound("Today's setlist.fm lookups are used up. Try again tomorrow.")
    mbid = show["mbid"]
    if not mbid:
        step("Finding them on setlist.fm")
        mbid = client.find_mbid(show["artist"])
        if not mbid:
            raise NotFound(f"setlist.fm has no artist called exactly “{show['artist']}”")
        conn.execute("UPDATE attractions SET setlistfm_mbid=? WHERE id=?", (mbid, show["attraction_id"]))
        conn.commit()
        show = {**show, "mbid": mbid}
    history = fetch_history(conn, client, mbid, today, step)
    if history is None:
        raise NotFound(f"setlist.fm has no shows logged for {show['artist']}")
    mb = mb or MusicBrainzClient(retry_waits=MB_WAITS)
    lastfm = lastfm or (LastfmClient() if config.LAST_FM_API_KEY else None)
    found = fetch_catalog(conn, mb, lb or ListenBrainzClient(), mbid, step, lastfm, show["artist"])
    yt = yt or YouTubeClient()
    if yt.key:
        titles = {k: s["title"] for k, s in found["songs"].items()}
        for s in history["shows"]:
            for x in s["songs"]:
                titles.setdefault(song_key(x["t"]), x["t"])
        try:
            fetch_asks(conn, yt, mb, mbid, show["artist"], titles, step, found["incomplete"])
        except (requests.RequestException, FeedError) as exc:
            log.warning("Comments about %s: %s", show["artist"], _why(exc))
    out = read(conn, show)
    remember(conn, show, out)
    return out


# --- did it come true ------------------------------------------------------------------------------------------------

def remember(conn, show: dict, found: dict) -> None:
    """Keep the prediction for a coming show, so check_past can score it. The latest one before the show stands."""
    if found["likely"]:
        _put(conn, KIND_PREDICTION, f"{show['mbid']}|{show['date']}",
             {"artist": show["artist"], "venue": show["venue"], "at": now_iso(),
              "likely": [{"key": s["key"], "title": s["title"], "odds": s["odds"]} for s in found["likely"]],
              "hopes": [{"key": h["key"], "title": h["title"]} for h in found["hopes"]]})


def check_past(conn, client, today: date) -> int:
    """Score predictions for shows that have happened, once their setlist is logged (looked for up to 21 days)."""
    from .fetchers.setlistfm import in_area
    done = 0
    for r in conn.execute("SELECT key, data FROM song_insights WHERE kind=?", (KIND_PREDICTION,)).fetchall():
        mbid, day = r["key"].split("|")
        data, when = json.loads(r["data"]), date.fromisoformat(day)
        if "result" in data or not (when < today <= when + timedelta(days=21)):
            continue
        body = client._get("/search/setlists", {"artistMbid": mbid, "date": when.strftime("%d-%m-%Y")})
        real = next((s for raw in (body or {}).get("setlist", [])
                     if in_area(((raw.get("venue") or {}).get("city") or {}).get("coords")) and (s := _show(raw))
                     and len(s["songs"]) >= MIN_SONGS), None)
        if real is None:
            continue
        played = {song_key(x["t"]) for x in real["songs"]}
        data["result"] = {"url": real["url"], "songs": len(real["songs"]),
                          "top5": [s["title"] for s in data["likely"][:5] if s["key"] in played],
                          "top5_of": len(data["likely"][:5]),
                          "hopes": [h["title"] for h in data["hopes"] if h["key"] in played]}
        _put(conn, KIND_PREDICTION, r["key"], data)
        done += 1
    return done


def track_record(conn) -> dict:
    """How past predictions did: {shows, hit, of, recent: [...]}, newest first."""
    rows = []
    for r in conn.execute("SELECT key, data FROM song_insights WHERE kind=?", (KIND_PREDICTION,)):
        data = json.loads(r["data"])
        if "result" in data:
            rows.append({"artist": data["artist"], "date": r["key"].split("|")[1], **data["result"]})
    rows.sort(key=lambda x: x["date"], reverse=True)
    return {"shows": len(rows), "hit": sum(len(r["top5"]) for r in rows), "of": sum(r["top5_of"] for r in rows),
            "recent": rows[:5]}


def refresh(conn, limit: int | None = None) -> dict:
    """The daily run: score past shows, then look up the strongest coming shows that aren't cached. Never raises."""
    from .fetchers.setlistfm import SetlistFmClient
    from .scoring import upcoming_events
    out = {"checked": 0, "looked_up": 0}
    client = SetlistFmClient()
    if not client.configured:
        return out
    today = datetime.now(_tz()).date()
    try:
        out["checked"] = check_past(conn, client, today)
        soon = (today + timedelta(days=config.SETLIST_IDEAS_DAYS_AHEAD)).isoformat()
        for e in upcoming_events(conn, today.isoformat()):
            if out["looked_up"] >= (config.SETLIST_IDEAS_PER_RUN if limit is None else limit):
                break
            if e["local_date"] > soon or (e["segment"] or "Music") != "Music" or e["status"] in ("cancelled", "postponed"):
                continue
            a = conn.execute("""SELECT a.id, a.name, a.setlistfm_mbid FROM event_attractions ea JOIN attractions a
                                ON a.id = ea.attraction_id WHERE ea.event_id=? AND ea.position=0""", (e["id"],)).fetchone()
            if not a or not a["setlistfm_mbid"] or _get(conn, KIND_HISTORY, a["setlistfm_mbid"], 7):
                continue
            out["looked_up"] += 1  # counted before the lookup, so a failing one can't use up the run
            gather(conn, {"attraction_id": a["id"], "artist": a["name"], "mbid": a["setlistfm_mbid"],
                          "date": e["local_date"], "venue": e["venue_name"]}, setlistfm=client)
    except Exception as exc:
        log.warning("Setlist ideas: %s", _why(exc))
    return out


# --- the draft -------------------------------------------------------------------------------------------------------

def _listed(titles: list[str]) -> str:
    quoted = [f"“{t}”" for t in titles]
    return quoted[0] if len(quoted) == 1 else ", ".join(quoted[:-1]) + f" and {quoted[-1]}"


def plan(show: dict, found: dict, likely: list[str], hopes: list[str]) -> dict:
    """The picked songs as a ready draft, no model. Only songs in `found` count; the wishes are yours, so the script
    leaves the reasons you want them to you."""
    sure = [s for s in found["likely"] if s["key"] in likely]
    want = [h for h in found["hopes"] if h["key"] in hopes]
    if not sure and not want:
        raise ValueError("Pick at least one song")
    artist = show["artist"]
    when = datetime.strptime(show["date"], "%Y-%m-%d")
    day = f"{when:%A}, {when:%B} {when.day}"
    hook = f"Songs you'll probably hear at {artist} in Philly" if sure else f"Songs I need {artist} to play in Philly"
    if len(hook.split()) > templates.MAX_HOOK_WORDS:
        hook = "What will they play in Philly?"
    lines = [f"{artist} plays {show['venue'] or 'Philly'} on {day}."]
    screen = [f"{artist} · {show['venue'] or 'Philly'} · {when:%b} {when.day}"]
    if sure:
        low = min(s["played"] for s in sure)
        one, of = len(sure) == 1, sure[0]["of"]
        lines.append(f"Expect {_listed([s['title'] for s in sure])}. " + (
            f"{'It was' if one else 'They were'} in every one of the last {of} logged sets." if low == of else
            f"{'It was in' if one else 'Each one was in at least'} {low} of the last {of} logged sets."))
        screen += [f"Likely · {s['title']} · {s['played']} of last {s['of']} sets" for s in sure]
    if want:
        lines.append(f"Now what I'm hoping for: {_listed([h['title'] for h in want])}.")
        for h in want:
            if h["never"]:
                since = found["basis"].get("since")  # their older shows weren't read, so don't claim more than was
                lines.append(f"I couldn't find a logged performance of “{h['title']}”"
                             + (f" since {datetime.strptime(since[:7], '%Y-%m'):%B %Y}." if since else "."))
            elif h["gap"]:
                lines.append(f"“{h['title']}” was last logged in {datetime.strptime(h['last'], '%Y-%m-%d'):%B %Y}.")
            screen.append(f"Hoping for · {h['title']}")
        lines.append("YOUR TAKE: Say why you want " + ("this one." if len(want) == 1 else "these, and which one would make your night."))
    cta = "What song do you need to hear?"
    tag = "".join(c for c in artist if c.isalnum())
    return {"hook": hook, "script": "\n\n".join([templates.speakable("\n".join(lines)), cta]), "onscreen": screen,
            "caption": "\n".join([f"{artist} at {show['venue'] or 'Philly'}, {when:%b} {when.day}", cta, "Setlist data: setlist.fm"]),
            "hashtags": ["#Philly", "#PhillyConcerts", "#setlist", *([f"#{tag}"] if tag and len(tag) <= 30 else [])],
            "model": "template"}


def save_draft(conn, alert_id: int, attraction_id: str, likely: list[str], hopes: list[str]) -> int:
    from . import drafts
    show = next((s for s in shows_for(conn, alert_id) if s["attraction_id"] == attraction_id), None)
    found = show and read(conn, show)
    if not found:
        raise ValueError("Look up this show's songs first")
    out = plan(show, found, likely, hopes)
    alert = conn.execute("SELECT * FROM alerts WHERE id=?", (alert_id,)).fetchone()
    return drafts._save(conn, alert, json.loads(alert["facts"]), out,
                        ["Setlists come from setlist.fm, which fans write: check anything you say as fact"], "Setlist predictor")
