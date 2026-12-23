"""Which recording each TikTok was made from, found in the videos themselves. Your post and your recording share the
same live sound, so the post's sound is looked up in every recording's; then the picture at that point must agree.
Sound alone isn't enough: a touring show plays the same backing track every night, and a friend's angle has the same
crowd noise.

It can't find a post that is silent or has music laid over it, or one whose recording isn't on the PC yet. So "not
found" never means "not posted". Measured on 2026-12-23 (164 posts, 978 recordings, 3 minutes): 44 posts found. Their
weakest sound was 144 and weakest picture 0.50. Posts with more than 100 for sound but another recording's picture (the
same song from another angle or night) had a picture score of 0.24 at most. A search by picture alone found 2 more in 78
posts and took longer, so it isn't done.

    .venv\\Scripts\\python -m tracker.post_videos import data\\<backup>.zip   # TikTok backup: videos and its CSV
    .venv\\Scripts\\python -m tracker.post_videos match                      # look again (a batch does this itself)

Results go to post_videos; post_match.py reads them for the cards and the catalog. The posts' videos are kept in the media
folder (git-ignored) so recordings imported later can be compared.
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import logging
import re
import shutil
import subprocess
import zipfile
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import clips, config, db, tiktok_import
from .store import now_iso

log = logging.getLogger(__name__)
RATE, WIN, HOP = 8000, 1024, 256
MIN_SOUND = 100     # sound landmarks lined up at one offset
MIN_PICTURE = 0.45  # best agreement of the sampled frames, -1 to 1
FRAMES = (.1, .3, .5, .7, .9)   # how far into the shared stretch to compare pictures
W, H, SLACK_X, SLACK_Y = 90, 160, 8, 12   # frames are compared small, allowing this much shift (a crop or a caption bar)
GROUP = 100         # recordings compared at a time, to keep memory small
WORKERS = 3


def folder() -> Path:
    return clips.root() / "tiktok"


# --- the backup ------------------------------------------------------------------------------------------------

def _plain(text: str) -> str:
    return "".join(c for c in (text or "").lower() if c.isalnum())


def _row_for(name: str, rows: list[dict]) -> dict | None:
    """The CSV row a backup file belongs to: "<date>_<account>_<caption, cut short>.mp4" (or the video's id instead of
    a caption). None unless exactly one post fits."""
    m = re.match(r"(\d{4}-\d\d-\d\d)_(.+)\.mp4$", Path(name).name, re.S)
    if not m:
        return None
    day, parts = m[1], m[2].split("_")
    said = ["_".join(parts[i:]) for i in range(1, len(parts))]  # the account name can have underscores too

    def days(r):
        return {datetime.fromtimestamp(int(r["published_at"]), z).date().isoformat()
                for z in (timezone.utc, ZoneInfo(config.TIMEZONE))}
    fits = [r for r in rows if (r.get("published_at") or "").isdigit() and day in days(r)
            and (r.get("video_id") in said or any(_plain(x) and _plain(r.get("description")).startswith(_plain(x))
                                                   for x in said))]
    return fits[0] if len(fits) == 1 else None


def import_backup(conn, path: Path | str) -> dict:
    """Posts and today's numbers from the backup's CSV (tiktok_import), and each post's video into the media folder."""
    out = {"videos": 0, "already": 0, "unplaced": []}
    folder().mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path) as z:
        sheets = [i for i in z.infolist() if i.filename.lower().endswith(".csv")]
        if len(sheets) != 1:
            raise ValueError("expected one CSV in the backup")
        rows = list(csv.DictReader(io.StringIO(z.read(sheets[0]).decode("utf-8-sig"), newline="")))
        observed = tiktok_import.observed_from_name(sheets[0].filename) or \
            tiktok_import.observed_from_name(Path(path).with_suffix(".csv"))
        out["stats"] = tiktok_import.import_rows(conn, rows, observed)
        ids = {r["url"]: r["id"] for r in conn.execute("SELECT id, url FROM posts WHERE url IS NOT NULL")}
        for i in z.infolist():
            if not i.filename.lower().endswith(".mp4"):
                continue
            row = _row_for(i.filename, rows)
            post = ids.get((row or {}).get("video_url", "").strip())
            if post is None:
                out["unplaced"].append(Path(i.filename).name)
                continue
            to = folder() / f"{post}.mp4"  # our own name: nothing in the zip decides where a file goes
            if to.is_file() and to.stat().st_size == i.file_size:
                out["already"] += 1
                continue
            part = to.with_suffix(".part")
            with z.open(i) as src, open(part, "wb") as dst:
                shutil.copyfileobj(src, dst)
            part.replace(to)
            out["videos"] += 1
    return out


# --- sound -----------------------------------------------------------------------------------------------------

def _pipe(args: list[str]) -> bytes:
    """ffmpeg's output; nothing if it can't (a silent video has no sound to give)."""
    try:
        return subprocess.run([config.FFMPEG, "-nostdin", "-v", "error", *args], capture_output=True,
                              timeout=config.ARCHIVE_FFMPEG_TIMEOUT).stdout
    except subprocess.TimeoutExpired:
        return b""


def sound(path: Path):
    import numpy as np
    raw = _pipe(["-i", str(path), "-vn", "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"])
    return np.frombuffer(raw[:len(raw) // 2 * 2], "<i2").astype(np.float32)


def landmarks(x):
    """Pairs of loud spots in the spectrogram, as (what the pair looks like, when): the same recording gives the same
    pairs even after TikTok's compression, music apps work the same way. None when there's too little sound."""
    import numpy as np
    from numpy.lib.stride_tricks import sliding_window_view as windows
    if len(x) < WIN * 4:
        return None
    m = np.log1p(np.abs(np.fft.rfft(windows(x, WIN)[::HOP] * np.hanning(WIN), axis=1))[:, 8:420])
    m -= m.mean(0)
    dt, df = 6, 12  # a spot is the loudest within about 0.2 s and 100 Hz each way
    top = windows(windows(np.pad(m, ((dt, dt), (df, df)), constant_values=-9), 2 * dt + 1, axis=0).max(-1),
                  2 * df + 1, axis=1).max(-1)
    t, f = np.nonzero((m >= top) & (m > 0.3))
    keys, times = [], []
    for k in range(1, 13):
        d = t[k:] - t[:-k]
        ok = (d >= 2) & (d < 64)
        keys.append((f[:-k][ok].astype(np.int64) << 16) | (f[k:][ok] << 6) | d[ok])
        times.append(t[:-k][ok])
    return np.concatenate(keys), np.concatenate(times)


def line_up(posts: dict, recordings: dict) -> dict[int, list[tuple[int, int, float]]]:
    """post -> [(landmarks that agree, recording, seconds into the recording where the post starts)]. Below zero:
    the post starts with something else."""
    import numpy as np
    recordings = {k: v for k, v in recordings.items() if v is not None and len(v[0])}
    if not recordings:
        return {}
    keys, times = (np.concatenate([v[i] for v in recordings.values()]) for i in (0, 1))
    which = np.concatenate([np.full(len(v[0]), k) for k, v in recordings.items()])
    order = np.argsort(keys, kind="stable")
    keys, times, which = keys[order], times[order], which[order]
    out = {}
    for post, marks in posts.items():
        if marks is None:
            continue
        lo = np.searchsorted(keys, marks[0], "left")
        n = np.searchsorted(keys, marks[0], "right") - lo
        keep = (n > 0) & (n < 400)  # a pair found everywhere says nothing
        lo, n, at = lo[keep], n[keep], marks[1][keep]
        if not len(n):
            continue
        hit = np.repeat(lo - np.concatenate(([0], np.cumsum(n)[:-1])), n) + np.arange(n.sum())
        votes = which[hit].astype(np.int64) * 10**7 + (times[hit] - np.repeat(at, n) + 10**6) // 2
        found, count = np.unique(votes, return_counts=True)
        best: dict[int, tuple] = {}
        for j in np.argsort(-count)[:400]:
            rec, off = divmod(int(found[j]), 10**7)
            best.setdefault(rec, (int(count[j]), rec, (off * 2 - 10**6) * HOP / RATE))
        out[post] = [b for b in best.values() if b[0] >= MIN_SOUND]
    return out


# --- picture ---------------------------------------------------------------------------------------------------

def frame(path: Path, seconds: float):
    import numpy as np
    raw = _pipe(["-ss", f"{max(0.0, seconds):.2f}", "-i", str(path), "-frames:v", "1",
                 "-vf", f"scale={W}:{H},format=gray", "-f", "rawvideo", "-"])
    return np.frombuffer(raw, np.uint8).reshape(H, W).astype(np.float32) if len(raw) == W * H else None


def alike(a, b) -> float:
    """How alike two frames are (1 = the same), at the shift that suits them best. Brightness doesn't matter."""
    def flat(x):
        return (x - x.mean()) / (x.std() + 1e-6)
    middle = flat(b[SLACK_Y + 4:H - SLACK_Y - 4, SLACK_X + 1:W - SLACK_X - 1])
    h, w = middle.shape
    return max(float((flat(a[4 + y:4 + y + h, 1 + x:1 + x + w]) * middle).mean())
               for y in range(0, 2 * SLACK_Y + 1, 2) for x in range(0, 2 * SLACK_X + 1, 2))


def shared(post_seconds: float, offset: float, seconds: float) -> tuple[float, float]:
    """The stretch of the post (from, to) that a recording can cover."""
    return max(0.0, -offset), min(post_seconds, seconds - offset)


def picture(post: Path, recording: Path, offset: float, span: tuple[float, float]) -> float:
    best = -1.0
    for share in FRAMES:
        t = span[0] + share * (span[1] - span[0])
        a, b = frame(post, t), frame(recording, t + offset)
        if a is not None and b is not None:
            best = max(best, alike(a, b))
        if best >= 0.8:  # plainly the same
            break
    return best


# --- all of it -------------------------------------------------------------------------------------------------

def _done_file() -> Path:
    return folder() / "compared.json"


def match(conn, again: bool = False) -> dict:
    """Compare what hasn't been compared: new posts with every recording, new recordings with every post."""
    known = {r["id"] for r in conn.execute("SELECT id FROM posts")}
    posts = {int(p.stem): p for p in sorted(folder().glob("*.mp4")) if p.stem.isdigit() and int(p.stem) in known}
    recs = {r["id"]: dict(r) for r in conn.execute("SELECT id, fingerprint, preview_path, duration_ms FROM renditions "
                                                   "WHERE has_audio=1 AND preview_path IS NOT NULL ORDER BY id")}
    recs = {k: {**r, "path": p} for k, r in recs.items() if (p := clips.resolve(r["preview_path"]))}
    if not posts or not recs:
        return {"posts": len(posts), "compared": 0, "found": 0}
    done = {"posts": [], "recordings": []}
    if not again and _done_file().is_file():
        done = json.loads(_done_file().read_text(encoding="utf-8"))
    old_posts, old_recs = set(done["posts"]), set(done["recordings"])
    new_posts = set(posts) - old_posts
    todo = [k for k, r in recs.items() if new_posts or r["fingerprint"] not in old_recs]
    if not todo:
        return {"posts": len(posts), "compared": 0, "found": 0}
    found = 0
    with ThreadPoolExecutor(WORKERS) as pool:
        marks = dict(zip(posts, pool.map(lambda p: landmarks(sound(p)), posts.values())))
        length = {k: clips.probe(p)["duration_ms"] / 1000 for k, p in posts.items()}
        for i in range(0, len(todo), GROUP):
            group = todo[i:i + GROUP]
            heard = dict(zip(group, pool.map(lambda k: landmarks(sound(recs[k]["path"])), group)))
            pairs = []
            fresh = {k: v for k, v in heard.items() if recs[k]["fingerprint"] not in old_recs}
            seen = {k: v for k, v in heard.items() if k not in fresh}
            for some_posts, some_recs in ((marks, fresh), ({k: marks[k] for k in new_posts}, seen)):
                for post, hits in line_up(some_posts, some_recs).items():
                    for score, rec, off in hits:
                        span = shared(length[post], off, recs[rec]["duration_ms"] / 1000)
                        if span[1] - span[0] >= 1:
                            pairs.append((post, rec, off, score, span))
            looks = pool.map(lambda p: picture(posts[p[0]], recs[p[1]]["path"], p[2], p[4]), pairs)
            rows = [(post, rec, recs[rec]["fingerprint"], round(off * 1000), round(span[0] * 1000), round(span[1] * 1000),
                     score, round(look, 2), now_iso())
                    for (post, rec, off, score, span), look in zip(pairs, looks) if look >= MIN_PICTURE]
            conn.executemany("""INSERT OR REPLACE INTO post_videos (post_id, rendition_id, fingerprint, offset_ms, from_ms,
                                to_ms, sound, picture, found_at) VALUES (?,?,?,?,?,?,?,?,?)""", rows)
            conn.commit()
            found += len(rows)
    _done_file().write_text(json.dumps({"posts": sorted(posts), "recordings": sorted(r["fingerprint"] for r in recs.values())}),
                            encoding="utf-8")
    return {"posts": len(posts), "compared": len(todo), "found": found}


def found(conn) -> dict[int, list[dict]]:
    """post -> the recordings it was made from: {uuid, version, seconds, start, end} (start and end: the part of the
    recording that was posted, in seconds)."""
    out = defaultdict(list)
    for r in conn.execute("""SELECT v.*, r.uuid, r.version, r.duration_ms FROM post_videos v
                             JOIN renditions r ON r.id = v.rendition_id AND r.fingerprint = v.fingerprint
                             ORDER BY v.post_id, v.from_ms, r.duration_ms, r.version"""):
        out[r["post_id"]].append({"uuid": r["uuid"], "version": r["version"], "seconds": r["duration_ms"] / 1000,
                                  "start": max(0, r["from_ms"] + r["offset_ms"]) / 1000,
                                  "end": min(r["duration_ms"], r["to_ms"] + r["offset_ms"]) / 1000})
    return dict(out)


def main(argv=None) -> None:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(message)s")
    ap = argparse.ArgumentParser(prog="python -m tracker.post_videos", description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("import", help="take in a TikTok backup (.zip), then match").add_argument("zip")
    p = sub.add_parser("match", help="compare new posts and recordings")
    p.add_argument("--again", action="store_true", help="compare everything again")
    args = ap.parse_args(argv)
    with closing(db.connect(timeout=600)) as conn:
        out = {"backup": import_backup(conn, args.zip)} if args.cmd == "import" else {}
        out["match"] = match(conn, getattr(args, "again", False))
        print(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
