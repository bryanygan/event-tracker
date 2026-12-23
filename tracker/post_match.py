"""Which TikTok posts each video was. Found for certain in the videos themselves when the post's video is in your TikTok
backup (post_videos.py). For the rest there's a guess for your own cuts, always worded as one: the caption names an
artist in the video, you posted it within a week of filming them, and the lengths agree.

How good the guess is was measured on 2026-12-23 by matching again with wrong lengths (shift), which only finds
coincidences. The one video that fits: 13 posts, ~87% right ("probably"). The one cut among other recordings that fit:
17 more, about two in three right ("might"). Checked against the videos themselves the same day: of the 10 "probably"
guesses whose recording was found, 5 were that very cut, 3 fit its original's posted stretch to the second, 2 were wrong;
all 8 "might" ones were right. Matching raw recordings or older shows was mostly coincidence, so it isn't done.

Used by the clip cards (clips.py) and the catalog for other tools (catalog_export.py). Reads only; nothing is stored.
"""
from __future__ import annotations

import re
from collections import defaultdict
from datetime import datetime, timedelta

from . import post_videos
from .listening import artist_key

LONGER_BY = 1.0      # TikTok rounds lengths down: a 15.7 s video says 15
WITHIN_DAYS = 7      # of filming
WHOLE = 0.9          # a post using this much of a recording used all of it
OTHER_TOPICS = {"vinyl", "vinylrecords", "vinylcollection", "recordcollection", "unboxing", "cd"}  # not footage


def _videos(conn) -> list[dict]:
    """Every video from a confirmed show with a known length, and the artists it could be posted as."""
    bill, extra = defaultdict(list), defaultdict(list)
    for a in conn.execute("SELECT show_id, position, artist FROM show_acts ORDER BY show_id, position"):
        bill[a["show_id"]].append(a)
    for a in conn.execute("SELECT uuid, artist FROM media_artists"):
        extra[a["uuid"]].append(a["artist"])
    measured = {(r["uuid"], r["version"]): r["duration_ms"] / 1000
                for r in conn.execute("SELECT uuid, version, duration_ms FROM renditions")}
    from .clips import edited_media
    cuts = {r["uuid"] for r in edited_media(conn)}
    out = []
    for m in conn.execute("""SELECT m.uuid, m.taken_at, m.duration, m.edited, m.show_id, m.act_position, m.act_artist
                             FROM media m JOIN shows s ON s.id = m.show_id
                             WHERE m.kind='video' AND m.removed=0 AND s.status='confirmed'"""):
        # Photos lists an edited video at its original length, so an edit counts once its file has been measured
        seconds = measured.get((m["uuid"], "edited")) if m["edited"] else \
            measured.get((m["uuid"], "original"), m["duration"])
        if not seconds:
            continue
        acts = bill[m["show_id"]]
        mine = [m["act_artist"]] if m["act_artist"] else [a["artist"] for a in acts if a["position"] == m["act_position"]]
        names = (mine or [a["artist"] for a in acts]) + extra[m["uuid"]]
        out.append({"uuid": m["uuid"], "taken_at": datetime.fromisoformat(m["taken_at"]), "seconds": seconds,
                    "show_id": m["show_id"], "cut": m["uuid"] in cuts, "keys": {artist_key(n) for n in names} - {""}})
    return out


def _named(title: str) -> tuple[set[str], str]:
    """(hashtags, the caption as spaced words), both comparable with artist keys."""
    return ({artist_key(t) for t in re.findall(r"#(\w+)", title)},
            f" {' '.join(filter(None, (artist_key(w) for w in title.split())))} ")


def matches(conn) -> dict[str, list[dict]]:
    """uuid -> the posts it was, certain ones first, then newest: {url, posted_at, caption, views, sure, exact}. An exact
    one also has start and end, the seconds of the recording that were posted (None: all of it)."""
    exact = post_videos.found(conn)
    posts = {p["id"]: p for p in conn.execute("SELECT id, url, title, posted_at FROM posts")}
    views = _views(conn)
    out: dict[str, dict] = defaultdict(dict)
    for post, recordings in exact.items():
        for r in recordings:
            if r["uuid"] in out and post in out[r["uuid"]] and r["version"] != "edited":
                continue  # an edit speaks for the video, not the original it was made from
            whole = r["end"] - r["start"] >= WHOLE * r["seconds"]
            out[r["uuid"]][post] = {**_post(posts[post], views), "sure": True, "exact": True,
                                    "start": None if whole else round(r["start"], 1),
                                    "end": None if whole else round(r["end"], 1)}
    original = {r["uuid"]: r["duplicate_of"] for r in conn.execute("SELECT uuid, duplicate_of FROM media")}
    here = {r["uuid"] for r in conn.execute("SELECT uuid FROM renditions")}
    for uuid, guesses in guess(conn).items():
        for g in guesses:
            post = g.pop("post_id")
            # the post's recording is known: a cut of it may still be the file you posted, if that cut isn't on the PC to
            # compare and the post wasn't found in another cut
            if post in exact and (uuid in here or {r["uuid"] for r in exact[post]} != {original[uuid]}):
                continue
            out[uuid].setdefault(post, {**g, "exact": False})
    newest = {u: sorted(p.values(), key=lambda x: x["posted_at"], reverse=True) for u, p in out.items() if p}
    return {u: sorted(p, key=lambda x: not x["exact"]) for u, p in newest.items()}


def _views(conn) -> dict:
    return {r["post_id"]: r["v"] for r in conn.execute("SELECT post_id, MAX(views) v FROM post_metrics GROUP BY post_id")}


def _post(p, views: dict) -> dict:
    return {"url": p["url"], "posted_at": p["posted_at"], "caption": p["title"], "views": views.get(p["id"])}


def guess(conn, shift: float = 0.0) -> dict[str, list[dict]]:
    """uuid -> the posts it probably was, newest first: {post_id, url, posted_at, caption, views, sure}.
    shift: seconds added to every post's length, to measure how often a wrong length matches anyway."""
    videos = _videos(conn)
    views = _views(conn)
    out = defaultdict(list)
    for p in conn.execute("""SELECT id, url, title, posted_at, length_seconds FROM posts
                             WHERE length_seconds IS NOT NULL ORDER BY posted_at DESC, id DESC"""):
        tags, words = _named(p["title"] or "")
        if tags & OTHER_TOPICS:
            continue
        posted = datetime.fromisoformat(p["posted_at"])
        # a short name ("Ye") must be a hashtag; a longer one may also be a word in the caption
        fits = [v for v in videos if timedelta(0) <= posted - v["taken_at"] <= timedelta(days=WITHIN_DAYS)
                and 0 <= v["seconds"] - p["length_seconds"] - shift < LONGER_BY
                and any(k in tags or (len(k) >= 5 and f" {k} " in words) for k in v["keys"])]
        cuts = [v for v in fits if v["cut"]]
        if len(cuts) == 1:
            out[cuts[0]["uuid"]].append({"post_id": p["id"], **_post(p, views), "sure": len(fits) == 1})
    return dict(out)
