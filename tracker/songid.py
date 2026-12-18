"""Song ID for Post from Archive: which song a clip is, so captions can name it once you confirm.

ShazamIO (an unofficial client for Shazam's public recognition; free, may break if Shazam changes it) hears up to
three 12-second, audio-only, metadata-free snippets per video: the middle of each analysed moment, else spread
over the recording. Its answer only becomes a suggestion if it agrees with that night: the song is on an act's
setlist.fm setlist, or the artist is on the bill. Anything else (a fan re-upload of the same song under another
name, a song from the speakers between sets) is dropped. A suggestion is named in copy only after you confirm it
on the card, which keeps the archive's rule: no song is stated from a guess.

    .venv\\Scripts\\python -m tracker.songid run --all
    .venv\\Scripts\\python -m tracker.songid run --rendition 12
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import sys
import tempfile
import time
import unicodedata
from collections import Counter
from contextlib import closing
from pathlib import Path

import requests

from . import clips, config, db, listening
from .store import now_iso

log = logging.getLogger(__name__)
PROVIDER = "shazamio"
SNIPPET_SECONDS = 12
MAX_SNIPPETS = 6


def norm(s: str | None) -> str:
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    s = re.sub(r"\(.*?\)|\[.*?\]|\bfeat\..*|\bft\..*|\bwith .*", "", s)
    return re.sub(r"[^a-z0-9]", "", s)


def _snippet_starts(conn, r) -> list[float]:
    """Snippet starts (seconds) covering the recording: about one per 10 s, at most MAX_SNIPPETS, the middle of the
    best analysis's moments first. Shazam misses talking, countdowns and crowd noise, so coverage matters more than
    aim (pilot: one snippet per moment found 4 songs in 23 videos; three spread ones 5; the Mac test's 0/20/50/80 %
    positions found 9 in 20)."""
    import math
    d = r["duration_ms"] / 1000
    last = max(0.0, d - SNIPPET_SECONDS)
    if last == 0:
        return [0.0]
    n = min(MAX_SNIPPETS, max(2, math.ceil(d / 10)))
    gap = min(SNIPPET_SECONDS / 2, last / (n - 1))
    moments = conn.execute("""SELECT start_ms, end_ms, origin FROM moments WHERE rendition_id=? AND fingerprint=?
                              AND origin != 'whole' ORDER BY CASE origin WHEN 'gemini' THEN 0 ELSE 1 END, start_ms""",
                           (r["id"], r["fingerprint"])).fetchall()
    best = moments[0]["origin"] if moments else None
    wanted = [(m["start_ms"] + m["end_ms"]) / 2000 - SNIPPET_SECONDS / 2 for m in moments if m["origin"] == best]
    wanted += [last * i / (n - 1) for i in range(n)]  # an even grid from the start to the end
    starts: list[float] = []
    for w in wanted:
        st = round(max(0.0, min(last, w)), 1)
        if all(abs(st - x) >= gap - 0.05 for x in starts):
            starts.append(st)
        if len(starts) >= n:
            break
    return sorted(starts)


def _bill(conn, uuid: str) -> list[dict]:
    rows = conn.execute("""SELECT a.artist, a.songs FROM media m JOIN shows s ON s.id = m.show_id AND s.status='confirmed'
                           JOIN show_acts a ON a.show_id = s.id WHERE m.uuid=?""", (uuid,)).fetchall()
    return [{"artist": r["artist"], "songs": json.loads(r["songs"] or "[]")} for r in rows]


def _act_for(bill: list[dict], artist: str | None) -> str | None:
    """The night's act a credit names ("A & B" and "A feat. B" credits count), or None."""
    k = listening.artist_key(artist or "")
    if not k:
        return None
    acts = {listening.artist_key(a["artist"]): a["artist"] for a in bill}
    if k in acts:
        return acts[k]
    return next((name for key, name in acts.items() if key and key in k), None)


def judge(hits: list[tuple[str, str]], bill: list[dict]) -> dict:
    """The answer from Shazam's hits [(artist, title)]: the most common hit that agrees with the night."""
    songs = {norm(s): (a["artist"], s) for a in bill for s in a["songs"]}

    def act_for(artist: str) -> str | None:
        return _act_for(bill, artist)

    best = None
    for (artist, title), n in Counter(hits).most_common():
        on_list = norm(title) in songs
        act = songs[norm(title)][0] if on_list else act_for(artist)
        if not on_list and act is None:
            continue  # disagrees with the night: a re-upload, the house music, someone else
        best = {"title": songs[norm(title)][1] if on_list else title, "artist": artist, "act": act,
                "on_setlist": on_list, "hits": n}
        break
    return best or {}


async def _recognise(paths: list[Path]) -> list[tuple[str, str] | None]:
    from shazamio import Shazam  # optional dependency: only needed when song ID runs
    shazam, out = Shazam(), []
    for p in paths:
        try:
            t = (await shazam.recognize(str(p))).get("track") or {}
            out.append((t.get("subtitle") or "", t.get("title") or "") if t.get("title") else None)
        except Exception as exc:  # network, rate limit, format change: this snippet only
            log.warning("shazam: %s", type(exc).__name__)
            out.append(None)
        await asyncio.sleep(1.5)  # be gentle with a free service
    return out


# --- ACRCloud (official, paid; ACRCLOUD_HOST / ACRCLOUD_ACCESS_KEY / ACRCLOUD_ACCESS_SECRET in .env) -------------

# ACRCloud accounts, tried in order: ACRCLOUD_HOST / _ACCESS_KEY / _ACCESS_SECRET, then ACR_HOST1 / ACR_ACCESS1 /
# ACR_SECRET1, ACR_HOST2 ... (trials of people working on this). One is used until ACRCloud says it's used up
# (or its keys stop working), then the next; when none are left, song ID stops without recording "no song".
ACR_USED_UP = {3001, 3003, 3014}  # invalid/expired key, limit exceeded, invalid signature (all: try the next)
_acr_skip: set[int] = set()  # accounts found used up in this process


class AcrExhausted(Exception):
    """Every ACRCloud account is used up (or failing): stop, so nothing is recorded as "no song"."""


def _acr_accounts() -> list[tuple[str, str, str]]:
    names = [("ACRCLOUD_HOST", "ACRCLOUD_ACCESS_KEY", "ACRCLOUD_ACCESS_SECRET")]
    names += [(f"ACR_HOST{n}", f"ACR_ACCESS{n}", f"ACR_SECRET{n}") for n in range(1, 10)]
    out = []
    for keys in names:
        host, access, secret = (os.getenv(k, "").strip() for k in keys)
        if host and access and secret:
            out.append((host.removeprefix("https://").removeprefix("http://").rstrip("/"), access, secret))
    return out


def acr_ready() -> bool:
    return any(i not in _acr_skip for i in range(len(_acr_accounts())))


def _acr_identify(path: Path) -> list[tuple[str, str]]:
    """Every (artist, title) ACRCloud returns for one snippet: exact fingerprint matches first, then cover-song
    (melody) matches, which is what tends to catch live versions. Signed per ACRCloud's identify API. Moves to the
    next account when one is used up."""
    for i, account in enumerate(_acr_accounts()):
        if i in _acr_skip:
            continue
        code, msg, out = _acr_call(account, path)
        if code in ACR_USED_UP:
            log.warning("acrcloud account %d used up or refused (%s: %s); trying the next", i + 1, code, msg)
            _acr_skip.add(i)
            continue
        if code == 1001:  # no result
            return []
        if code != 0:
            raise RuntimeError(f"ACRCloud status {code}: {msg}")
        return out
    raise AcrExhausted("every ACRCloud account is used up")


def _acr_call(account: tuple[str, str, str], path: Path) -> tuple[int | None, str | None, list[tuple[str, str]]]:
    host, access, secret = account
    ts = str(int(time.time()))
    signature = base64.b64encode(hmac.new(secret.encode(), f"POST\n/v1/identify\n{access}\naudio\n1\n{ts}".encode(),
                                          hashlib.sha1).digest()).decode()
    data = path.read_bytes()
    r = requests.post(f"https://{host}/v1/identify", files={"sample": ("s.wav", data, "audio/wav")}, timeout=30,
                      data={"access_key": access, "sample_bytes": str(len(data)), "timestamp": ts,
                            "signature": signature, "data_type": "audio", "signature_version": "1"})
    body = r.json()
    status = body.get("status") or {}
    meta = body.get("metadata") or {}
    out = []
    for kind in ("music", "humming"):
        for m in meta.get(kind) or []:
            artists = " & ".join(a.get("name", "") for a in m.get("artists") or [])
            if m.get("title"):
                out.append((artists, m["title"]))
    return status.get("code"), status.get("msg"), out


def _acr_recognise(paths: list[Path]) -> list[tuple[str, str] | None]:
    """Every candidate from every snippet (None for a snippet with nothing): judge() keeps the one the night agrees
    with, so a cover-song guess from the wrong artist can't win just by coming first."""
    out: list = []
    for p in paths:
        try:
            out.extend(_acr_identify(p) or [None])
        except (requests.RequestException, RuntimeError, ValueError) as exc:
            log.warning("acrcloud: %s", exc)
            out.append(None)
        time.sleep(1.0)
    return out


def run(conn, rendition_id: int, force: bool = False, provider: str = PROVIDER) -> dict:
    r = conn.execute("SELECT * FROM renditions WHERE id=?", (rendition_id,)).fetchone()
    if r is None:
        raise LookupError("no such rendition")
    done = conn.execute("SELECT * FROM clip_songs WHERE rendition_id=? AND fingerprint=?",
                        (rendition_id, r["fingerprint"])).fetchone()
    if done and not force and not (provider != done["provider"] and done["status"] == "none"):
        return {"cached": True, "status": done["status"], "title": done["title"]}  # (a miss can try another provider)
    if done and done["status"] in ("confirmed", "rejected"):
        return {"cached": True, "status": done["status"], "title": done["title"]}  # your answer stands
    src = clips.resolve(r["source_path"])
    if src is None or not r["has_audio"]:
        raise clips.MediaError("no source audio")
    with tempfile.TemporaryDirectory() as tmp:
        paths = []
        for i, start in enumerate(_snippet_starts(conn, r)):
            p = Path(tmp) / f"s{i}.wav"  # audio only, mono, no metadata
            clips._run([config.FFMPEG, "-nostdin", "-y", "-v", "error", "-ss", f"{start:.2f}", "-t", str(SNIPPET_SECONDS),
                        "-i", str(src), "-map", "0:a:0", "-ac", "1", "-ar", "16000", "-map_metadata", "-1", str(p)])
            paths.append(p)
        heard = _acr_recognise(paths) if provider == "acrcloud" else asyncio.run(_recognise(paths))
    hits = [h for h in heard if h]
    verdict = judge(hits, _bill(conn, r["uuid"]))
    conn.execute("""INSERT INTO clip_songs (rendition_id, fingerprint, title, artist, act, on_setlist, hits, tries,
                                            status, provider, checked_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT (rendition_id, fingerprint) DO UPDATE SET title=excluded.title, artist=excluded.artist,
                      act=excluded.act, on_setlist=excluded.on_setlist, hits=excluded.hits, tries=excluded.tries,
                      status=excluded.status, provider=excluded.provider, checked_at=excluded.checked_at""",
                 (rendition_id, r["fingerprint"], verdict.get("title"), verdict.get("artist"), verdict.get("act"),
                  int(verdict.get("on_setlist", False)), verdict.get("hits", 0), len(heard),
                  "suggested" if verdict else "none", provider, now_iso()))
    conn.commit()
    return {"cached": False, "status": "suggested" if verdict else "none", "heard": len(hits), "of": len(heard),
            **verdict}


def song_for(conn, rendition_id: int) -> dict | None:
    r = conn.execute("""SELECT s.* FROM clip_songs s JOIN renditions r ON r.id = s.rendition_id
                        AND r.fingerprint = s.fingerprint WHERE s.rendition_id=? AND s.title IS NOT NULL""",
                     (rendition_id,)).fetchone()
    return dict(r) if r else None


def decide(conn, rendition_id: int, confirm: bool) -> dict:
    """Your answer to "is this {song}?". Confirming also says who's in the clip if the card didn't know."""
    s = song_for(conn, rendition_id)
    if s is None:
        raise LookupError("no song suggestion for this video")
    conn.execute("UPDATE clip_songs SET status=? WHERE rendition_id=? AND fingerprint=?",
                 ("confirmed" if confirm else "rejected", rendition_id, s["fingerprint"]))
    if confirm and s["act"]:  # the clip had no artist yet: the confirmed song's act is it
        uuid = conn.execute("SELECT uuid FROM renditions WHERE id=?", (rendition_id,)).fetchone()["uuid"]
        pos = conn.execute("""SELECT a.position FROM media m JOIN show_acts a ON a.show_id = m.show_id AND a.artist = ?
                              WHERE m.uuid=? AND m.act_position IS NULL""", (s["act"], uuid)).fetchone()
        if pos:
            conn.execute("UPDATE media SET act_artist=?, act_position=? WHERE uuid=?", (s["act"], pos["position"], uuid))
    conn.commit()
    return {**s, "status": "confirmed" if confirm else "rejected"}


def identify_new(conn, rendition_ids: list[int]) -> dict:
    """On import: Shazam first (free), then ACRCloud only for what Shazam missed (paid, if its keys are set).
    Each step is skipped, not failed, when it can't run; one video's problem never stops the rest."""
    out = {"shazam": Counter(), "acrcloud": Counter(), "skipped": []}
    if not config.ARCHIVE_SONGID_ON_IMPORT or not rendition_ids:
        return {"skipped": ["song ID off"]} if not config.ARCHIVE_SONGID_ON_IMPORT else out
    try:
        import shazamio  # noqa: F401  (optional dependency)
        have_shazam = True
    except ImportError:
        have_shazam = False
        out["skipped"].append("shazamio isn't installed")
    for provider, ready in ((PROVIDER, have_shazam), ("acrcloud", acr_ready())):
        if not ready:
            if provider == "acrcloud":
                out["skipped"].append("ACRCloud keys not set")
            continue
        for rid in rendition_ids:
            try:
                res = run(conn, rid, provider=provider)
                out["shazam" if provider == PROVIDER else "acrcloud"][res["status"]] += 1
            except (clips.MediaError, LookupError) as exc:
                log.info("song ID skipped for %s: %s", rid, exc)
            except AcrExhausted:
                out["skipped"].append("ACRCloud accounts used up: the rest can try again later")
                break
    return {k: dict(v) if isinstance(v, Counter) else v for k, v in out.items()}


RELATIONS = ("cover", "feature", "guest")


def set_song(conn, rendition_id: int, title: str, artist: str | None = None, relation: str | None = None) -> dict:
    """You name the song yourself (nothing was detected, or it was wrong). It's your answer, so it's confirmed.
    `artist` is the song's artist when you picked a suggestion. The act is the clip's artist; if the clip has none
    yet, the act that artist names, else the act whose setlist has that song.
    A song by someone other than the act says how (`relation`): the act covering it (the default), the act's
    feature on it, or that artist came out as a guest for it (then they're added to the clip's artists too)."""
    if relation is not None and relation not in RELATIONS:
        raise ValueError(f"relation is one of {', '.join(RELATIONS)}")
    title = " ".join((title or "").split())[:120]
    artist = " ".join((artist or "").split())[:120] or None
    if not title:
        raise ValueError("type the song's name")
    r = conn.execute("SELECT * FROM renditions WHERE id=?", (rendition_id,)).fetchone()
    if r is None:
        raise LookupError("no such video")
    bill = _bill(conn, r["uuid"])
    if not bill:
        raise ValueError("confirm this night in My shows first")
    on_list = {norm(s): (a["artist"], s) for a in bill for s in a["songs"]}
    clip_act = _clip_act(conn, r["uuid"])
    named = _act_for(bill, artist)
    listed = on_list.get(norm(title))
    if listed and listed[0] == (clip_act or named or listed[0]):
        act, title = listed  # the setlist's spelling
    elif clip_act or named:
        act = clip_act or named
    elif len(bill) == 1:
        act = bill[0]["artist"]
    else:
        raise ValueError("say who's in the clip first (that song isn't on this night's setlists)")
    other = bool(artist) and _act_for([{"artist": act}], artist) is None  # someone else's song
    relation = (relation or "cover") if other else None
    conn.execute("""INSERT INTO clip_songs (rendition_id, fingerprint, title, artist, act, on_setlist, hits, tries, status,
                                            provider, checked_at, relation) VALUES (?,?,?,?,?,?,0,0,'confirmed','you',?,?)
                    ON CONFLICT (rendition_id, fingerprint) DO UPDATE SET title=excluded.title, artist=excluded.artist,
                      act=excluded.act, on_setlist=excluded.on_setlist, status='confirmed', provider='you',
                      checked_at=excluded.checked_at, relation=excluded.relation""",
                 (rendition_id, r["fingerprint"], title, artist or act, act, int(norm(title) in on_list), now_iso(),
                  relation))
    if relation == "guest":  # they were on stage: one of the clip's artists now
        conn.execute("INSERT OR IGNORE INTO media_artists (uuid, artist, role, added_at) VALUES (?,?,?,?)",
                     (r["uuid"], artist, "guest", now_iso()))
        conn.execute("UPDATE media_artists SET role='guest' WHERE uuid=? AND artist=?", (r["uuid"], artist))
    conn.commit()
    decide(conn, rendition_id, True)  # names the clip's artist too, if it had none
    return song_for(conn, rendition_id)


def _clip_act(conn, uuid: str) -> str | None:
    row = conn.execute("""SELECT a.artist FROM media m JOIN show_acts a ON a.show_id = m.show_id
                          AND a.position = m.act_position WHERE m.uuid=?""", (uuid,)).fetchone()
    return row["artist"] if row else None


_deezer = None
_search_cache: dict[tuple, list[dict]] = {}


def _deezer_client():
    global _deezer
    if _deezer is None:
        from .fetchers.deezer import DeezerClient
        _deezer = DeezerClient(min_interval=0.05)
    return _deezer


def _remote(kind: str, arg: str) -> list[dict]:
    """Deezer, cached for this process (typing the same letters again, or another card of the same act, is free)."""
    key = (kind, arg.casefold())
    if key not in _search_cache:
        client = _deezer_client()
        if kind == "top":
            found = client.find_artist(arg)
            _search_cache[key] = client.top_tracks(found["id"]) if found else []
        elif kind == "artists":
            _search_cache[key] = client.search_artists(arg)
        else:
            _search_cache[key] = client.search_tracks(arg)
        if len(_search_cache) > 500:
            _search_cache.pop(next(iter(_search_cache)))
    return _search_cache[key]


def search_songs(conn, rendition_id: int, q: str, limit: int = 12) -> list[dict]:
    """Suggestions as you type a song: [{title, artist, source}] where source is "setlist" (that night's setlist.fm)
    or "search" (Deezer). Clip's artist known: their setlist, then their songs matching what you typed (their top
    songs before you type). Unknown: the night's setlists, then any song, the night's acts first. A Deezer failure
    just leaves the setlist suggestions."""
    r = conn.execute("SELECT uuid FROM renditions WHERE id=?", (rendition_id,)).fetchone()
    if r is None:
        raise LookupError("no such video")
    q = " ".join((q or "").split())[:80]
    bill = _bill(conn, r["uuid"])
    act = _clip_act(conn, r["uuid"])
    want = norm(q)
    out: list[dict] = []
    for a in bill:
        if act and a["artist"] != act:
            continue
        for song in a["songs"]:
            n = norm(song)
            if not want or want in n:
                out.append({"title": song, "artist": a["artist"], "source": "setlist", "_rank": (not n.startswith(want))})
    out.sort(key=lambda x: x["_rank"])

    found: list[dict] = []
    try:
        if act:
            found = [t for t in (_remote("search", f"{act} {q}") if q else _remote("top", act))
                     if _act_for([{"artist": act}], t["artist"])]
            if len(want) >= 2:  # then anyone's: a cover, a feature, a guest's song
                found += _remote("search", q)
        elif len(want) >= 2:
            for a in bill[:3]:  # a night's acts first: "{act} {what you typed}"
                found += [t for t in _remote("search", f"{a['artist']} {q}") if _act_for([a], t["artist"])]
            found += _remote("search", q)
    except requests.RequestException as exc:
        log.info("song search failed for %r: %s", q, exc)
    out += [{**t, "source": "search"} for t in found]
    if act:  # the card asks how someone else's song is in this clip
        for item in out:
            item["other"] = _act_for([{"artist": act}], item["artist"]) is None

    seen, result = set(), []
    for item in out:
        k = (norm(item["title"]), listening.artist_key(item["artist"]))
        if k in seen or not item["title"]:
            continue
        seen.add(k)
        item.pop("_rank", None)
        result.append(item)
    return result[:limit]


def setlist_for(conn, uuid: str) -> list[str]:
    """Songs to suggest when you type one: the clip's act's setlist, else the whole night's."""
    act = conn.execute("""SELECT a.songs FROM media m JOIN show_acts a ON a.show_id = m.show_id
                          AND a.position = m.act_position WHERE m.uuid=?""", (uuid,)).fetchone()
    if act and json.loads(act["songs"] or "[]"):
        return json.loads(act["songs"])
    return list(dict.fromkeys(s for a in _bill(conn, uuid) for s in a["songs"]))


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--rendition", type=int)
    p.add_argument("--all", action="store_true")
    p.add_argument("--force", action="store_true", help="ask again (your confirmed/rejected answers stay)")
    p.add_argument("--provider", default=PROVIDER, choices=[PROVIDER, "acrcloud"],
                   help="acrcloud: only videos with nothing yet (or --force), needs the ACRCLOUD_* keys")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    for noisy in ("asyncio", "aiohttp_retry"):  # ShazamIO leaves its HTTP sessions for the loop to close
        logging.getLogger(noisy).setLevel(logging.CRITICAL)
    with closing(db.connect()) as conn:
        ids = [args.rendition] if args.rendition else [r["id"] for r in conn.execute("SELECT id FROM renditions ORDER BY id")]
        tally = Counter()
        for rid in ids:
            if args.provider == "acrcloud" and not acr_ready():
                sys.exit("no ACRCloud account left: set ACRCLOUD_* (or ACR_HOST1/ACR_ACCESS1/ACR_SECRET1...) in .env")
            try:
                res = run(conn, rid, args.force, args.provider)
            except (clips.MediaError, LookupError) as exc:
                print(rid, "skipped:", exc)
                continue
            except AcrExhausted as exc:
                print("stopped:", exc)
                break
            tally[res["status"]] += 1
            if not res.get("cached"):
                print(rid, res["status"], res.get("title") or "", f"({res.get('heard')}/{res.get('of')} snippets)")
        print(dict(tally))


if __name__ == "__main__":
    main()
