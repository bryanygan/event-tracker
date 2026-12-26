"""Post from Archive: your concert videos as playable picks, with captions and a clean clip to save.

    add      register a video file (a Photos original, or its edit as rendered) for a media uuid: fingerprint it,
             measure it with ffprobe, make a small preview and poster from that same file. Idempotent.
    picks    today's batch: the best moments across every ready video, one per trim/original group, spread
             over artists and shows. Stable for the day; "more" moves on to unseen ones.
    export   cut the chosen range from the full-quality file: H.264/AAC (HEVC for HDR, which H.264 can't
             carry), original sound and size, no metadata, no text burned in. Cached per range.
    act      record what you did: viewed, saved, skipped, exported, posted, or undo. A download is never a post.

Rules carried over from the archive: facts (artist, venue, year) come from confirmed shows only, and an artist is
named only when the clip is assigned to that act. The show's notes never become copy. Nothing posts.

Usage (from the project folder):
    .venv\\Scripts\\python -m tracker.clips add <uuid> <file> [--version edited]
    .venv\\Scripts\\python -m tracker.clips import <folder>      # a batch from the Mac (manifest.json inside)
    .venv\\Scripts\\python -m tracker.clips status
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid as uuidlib
from collections import deque
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from . import archive_ideas as ai, clip_copy, config, db, listening
from .store import now_iso

log = logging.getLogger(__name__)
TZ = ZoneInfo(config.TIMEZONE)
VERSIONS = ("original", "edited")
ACTIONS = ("viewed", "swiped", "saved", "skipped", "exported", "posted")  # swiped: passed in the full-screen feed


class MediaError(Exception):
    """A file ffmpeg/ffprobe can't use. The message is safe to show."""


# --- files -------------------------------------------------------------------------------------------------------

def root() -> Path:
    return Path(config.ARCHIVE_MEDIA_DIR)


def resolve(rel: str | None) -> Path | None:
    """A stored relative path, only if it's inside the media folder and exists. Never a caller's path."""
    if not rel:
        return None
    base = root().resolve()
    path = (base / rel).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        return None
    return path


def fingerprint(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _run(args: list[str], timeout: float | None = None) -> subprocess.CompletedProcess:
    try:
        out = subprocess.run(args, capture_output=True, timeout=timeout or config.ARCHIVE_FFMPEG_TIMEOUT)
    except FileNotFoundError:
        raise MediaError(f"{Path(args[0]).name} isn't installed (set FFMPEG / FFPROBE in .env)")
    except subprocess.TimeoutExpired:
        raise MediaError("took too long")
    if out.returncode:
        log.warning("%s failed: %s", Path(args[0]).name, out.stderr.decode(errors="replace")[-800:])
        raise MediaError("the video couldn't be read" if args[0] == config.FFPROBE else "ffmpeg failed")
    return out


def _ffmpeg(args: list[str], seconds: float, progress=None) -> None:
    """ffmpeg, telling progress(share done, 0-1) as it goes when given one (the card's progress bar)."""
    if progress is None:
        _run(args)
        return
    args = [args[0], "-progress", "pipe:1", "-nostats", *args[1:]]
    with tempfile.TemporaryFile() as err:
        try:
            p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=err)
        except FileNotFoundError:
            raise MediaError(f"{Path(args[0]).name} isn't installed (set FFMPEG / FFPROBE in .env)")
        timed_out = threading.Event()

        def stop() -> None:
            timed_out.set()
            p.kill()
        timer = threading.Timer(config.ARCHIVE_FFMPEG_TIMEOUT, stop)
        timer.start()
        try:
            for line in p.stdout:
                k, _, v = line.decode(errors="replace").strip().partition("=")
                if k in ("out_time_us", "out_time_ms") and v.isdigit():  # both are microseconds
                    progress(min(1.0, int(v) / 1e6 / max(seconds, 0.1)))
            p.wait()
        finally:
            timer.cancel()
        if timed_out.is_set():
            raise MediaError("took too long")
        if p.returncode:
            err.seek(0)
            tail = err.read().decode(errors="replace")[-800:]
            log.warning("ffmpeg failed: %s", tail)
            exc = MediaError("ffmpeg failed")
            exc.detail = " / ".join(x for x in tail.strip().splitlines()[-2:])  # for the job's note
            raise exc


def probe(path: Path) -> dict:
    """Duration, displayed size, audio, HDR. Rotation is applied: a portrait iPhone video is taller than wide."""
    out = _run([config.FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)])
    body = json.loads(out.stdout)
    video = next((s for s in body.get("streams", []) if s.get("codec_type") == "video"), None)
    if video is None:
        raise MediaError("no video stream")
    seconds = float(body.get("format", {}).get("duration") or video.get("duration") or 0)
    if seconds <= 0:
        raise MediaError("no duration")
    rotation = 0
    for side in video.get("side_data_list", []) or []:
        if "rotation" in side:
            rotation = int(float(side["rotation"]))
    rotation = rotation or int(float((video.get("tags") or {}).get("rotate", 0)))
    w, h = int(video.get("width") or 0), int(video.get("height") or 0)
    if abs(rotation) % 180 == 90:
        w, h = h, w
    return {"duration_ms": int(round(seconds * 1000)), "width": w, "height": h,
            "has_audio": any(s.get("codec_type") == "audio" for s in body.get("streams", [])),
            "hdr": video.get("color_transfer") in ("arib-std-b67", "smpte2084"),
            "codec": video.get("codec_name"), "fps": _rate(video.get("avg_frame_rate") or video.get("r_frame_rate"))}


def _rate(text) -> float:
    """"120/1" -> 120.0; 0 when ffprobe doesn't say."""
    num, _, den = str(text or "").partition("/")
    try:
        return float(num) / float(den or 1)
    except (ValueError, ZeroDivisionError):
        return 0.0


def _short_side_scale() -> str:
    n = config.ARCHIVE_PREVIEW_SHORT_SIDE
    return f"scale='if(gt(iw,ih),-2,min({n},iw))':'if(gt(iw,ih),min({n},ih),-2)'"


def _atomic(dest: Path, make) -> None:
    """make(tmp) writes the file; it's renamed into place only once complete."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + ".part" + dest.suffix)
    try:
        make(tmp)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


# HDR (iPhone HLG) to normal-range colour for previews and posters, which are 8-bit H.264 / JPEG. Needs ffmpeg
# with zscale (the Windows "full" builds have it); without it the preview is made anyway, just paler.
_TONEMAP = ("zscale=t=linear:npl=100,format=gbrpf32le,zscale=p=bt709,tonemap=hable:desat=0,"
            "zscale=t=bt709:m=bt709:r=tv,format=yuv420p")


def _video_filters(info: dict, tonemap: bool) -> str:
    """Shrink first, then convert: the tonemap works in 32-bit float per pixel, so at 540 wide it's ~4x cheaper.
    (Converting at full 1080p made a 2-minute preview overrun the timeout on the N95.)"""
    return _short_side_scale() + ("," + _TONEMAP if tonemap and info.get("hdr") else "")


def _with_tonemap(make, info: dict) -> None:
    """make(tonemap) with the HDR conversion, falling back to none if this ffmpeg can't do it."""
    if not info.get("hdr"):
        return make(False)
    try:
        make(True)
    except MediaError:
        log.warning("HDR tonemap unavailable in this ffmpeg; making the preview without it")
        make(False)


def make_preview(source: Path, dest: Path, info: dict) -> None:
    """A small phone copy with sound. Same start and length as the source; no location or other metadata."""
    audio = ["-c:a", "aac", "-b:a", "128k"] if info["has_audio"] else ["-an"]
    # slow-motion recordings (60-240 fps) drop to 30 first, so only those frames get scaled, converted and encoded
    fast = info.get("fps", 0) > 31
    _with_tonemap(lambda tm: _atomic(dest, lambda tmp: _run([
        config.FFMPEG, "-nostdin", "-y", "-i", str(source), "-map", "0:v:0",
        *(["-map", "0:a:0"] if info["has_audio"] else []),
        "-vf", ("fps=30," if fast else "") + _video_filters(info, tm), "-c:v", "libx264", "-preset", "veryfast",
        "-crf", "28", "-pix_fmt", "yuv420p", *audio, "-map_metadata", "-1",
        "-movflags", "+faststart", str(tmp)],
        # the N95 makes an HDR preview at ~1.3x the video's length: allow 3x for long recordings, and more for
        # high frame rates, where every frame still has to be decoded
        timeout=max(config.ARCHIVE_FFMPEG_TIMEOUT,
                    3 * info["duration_ms"] / 1000 * max(1.0, info.get("fps", 0) / 30)))), info)


def make_poster(source: Path, dest: Path, info: dict) -> None:
    at = min(1.0, info["duration_ms"] / 2000)
    _with_tonemap(lambda tm: _atomic(dest, lambda tmp: _run([
        config.FFMPEG, "-nostdin", "-y", "-ss", f"{at:.3f}", "-i", str(source), "-frames:v", "1",
        "-vf", _video_filters(info, tm), "-map_metadata", "-1", "-q:v", "4", str(tmp)])), info)


# --- add ---------------------------------------------------------------------------------------------------------

def add(conn, uuid: str, path: Path | str, version: str = "original") -> dict:
    """Register a file for a video in your album. Copies it under the media folder (named by fingerprint),
    measures it, makes the preview and poster, and suggests a first moment. Re-adding the same file does
    nothing; a different file (a new edit) replaces the rendition and retires its old moments."""
    if version not in VERSIONS:
        raise ValueError(f"version must be one of {VERSIONS}")
    media = conn.execute("SELECT kind FROM media WHERE uuid=?", (uuid,)).fetchone()
    if media is None or media["kind"] != "video":
        raise LookupError(f"no video {uuid} in the archive (ingest the manifest first)")
    path = Path(path)
    if not path.is_file():
        raise MediaError(f"no file at {path}")
    fp = fingerprint(path)
    old = conn.execute("SELECT * FROM renditions WHERE uuid=? AND version=?", (uuid, version)).fetchone()
    if old and old["fingerprint"] == fp and resolve(old["source_path"]) and resolve(old["preview_path"]):
        return {"rendition_id": old["id"], "changed": False}
    if old and old["fingerprint"] == fp and resolve(old["preview_path"]):  # set aside earlier, back from iCloud
        _atomic(root() / old["source_path"], lambda tmp: shutil.copyfile(path, tmp))
        conn.execute("UPDATE renditions SET keep_small=0, set_aside_at=NULL, wanted_at=NULL WHERE id=?", (old["id"],))
        conn.commit()
        return {"rendition_id": old["id"], "changed": False, "restored": True}
    # Slow work first, with no transaction open: copying, probing and encoding never hold the database.
    rel_source = f"sources/{fp[:20]}{path.suffix.lower() or '.mov'}"
    source = root() / rel_source
    if not source.is_file():
        _atomic(source, lambda tmp: shutil.copyfile(path, tmp))
    info = probe(source)
    rel_preview, rel_poster = f"previews/{fp[:20]}.mp4", f"previews/{fp[:20]}.jpg"
    if not (root() / rel_preview).is_file():
        make_preview(source, root() / rel_preview, info)
    if not (root() / rel_poster).is_file():
        make_poster(source, root() / rel_poster, info)
    values = (fp, rel_source, rel_preview, rel_poster, info["duration_ms"], info["width"], info["height"],
              int(info["has_audio"]), int(info["hdr"]))
    if old:
        conn.execute("""UPDATE renditions SET fingerprint=?, source_path=?, preview_path=?, poster_path=?,
                        duration_ms=?, width=?, height=?, has_audio=?, hdr=?, keep_small=0, set_aside_at=NULL,
                        wanted_at=NULL WHERE id=?""", (*values, old["id"]))
        rid = old["id"]
    else:
        rid = conn.execute("""INSERT INTO renditions (fingerprint, source_path, preview_path, poster_path, duration_ms,
                              width, height, has_audio, hdr, uuid, version, created_at)
                              VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""", (*values, uuid, version, now_iso())).lastrowid
    _suggest_whole(conn, rid, fp, info["duration_ms"])
    conn.commit()
    return {"rendition_id": rid, "changed": True, **info}


def _full_quality(conn, rendition_id: int) -> str:
    """here; icloud (set aside: saving a new range needs batch.sh --fetch first); asked (on that list)."""
    r = conn.execute("SELECT source_path, set_aside_at, wanted_at FROM renditions WHERE id=?", (rendition_id,)).fetchone()
    if not r["set_aside_at"] or resolve(r["source_path"]):
        return "here"
    return "asked" if r["wanted_at"] else "icloud"


def _playable(r) -> bool:
    """Can a card show this one? Its preview is here, and so is the full file (or it's set aside on purpose)."""
    return bool(resolve(r["preview_path"]) and (r["set_aside_at"] or resolve(r["source_path"])))


def set_aside(conn) -> dict:
    """Delete the full-quality file of each video marked keep_small that's completely processed; the preview stays,
    so its card works, and iCloud keeps the video itself. One is left whole while anything still needs the file:
    no usable preview, no Gemini answer, no song check, not known to be in iCloud, gone from Photos, or you want it."""
    from . import analysis, gemini
    out = {"set_aside": 0, "freed_gb": 0.0, "waiting": 0, "why": {}}
    freed = 0
    for r in conn.execute("""SELECT r.*, m.cloud_only, m.removed FROM renditions r JOIN media m ON m.uuid = r.uuid
                             WHERE r.keep_small=1 AND r.set_aside_at IS NULL ORDER BY r.id""").fetchall():
        source, preview = resolve(r["source_path"]), resolve(r["preview_path"])
        # the same video twice in Photos is one file here: it goes only when every one of them can let it go
        twins = conn.execute("SELECT id, keep_small, set_aside_at FROM renditions WHERE source_path=? AND id != ?",
                             (r["source_path"], r["id"])).fetchall()
        analysed = conn.execute("""SELECT 1 FROM analyses WHERE rendition_id=? AND fingerprint=? AND provider=?
                                   AND version=? AND status='ready'""",
                                (r["id"], r["fingerprint"], analysis.GEMINI, gemini.PROMPT_VERSION)).fetchone()
        heard = not r["has_audio"] or conn.execute("SELECT 1 FROM clip_songs WHERE rendition_id=? AND fingerprint=?",
                                                   (r["id"], r["fingerprint"])).fetchone()
        why = ("your Photos edit" if r["version"] != "original"  # rendered again each time: never the same file twice
               else "not known to be in iCloud" if not r["cloud_only"] or r["removed"] else "you want it" if r["wanted_at"]
               else "no Gemini answer yet" if not analysed else "song not checked yet" if not heard
               else "an identical video needs the file" if any(not t["keep_small"] for t in twins) else None)
        if why is None:
            try:
                ok = preview and abs(probe(preview)["duration_ms"] - r["duration_ms"]) < 1000
            except MediaError:
                ok = False
            why = None if ok else "its preview is missing or cut short"
        if why:
            out["waiting"] += 1
            out["why"][why] = out["why"].get(why, 0) + 1
            continue
        conn.execute("UPDATE renditions SET set_aside_at=? WHERE id=?", (now_iso(), r["id"]))
        conn.commit()  # first the record, then the file: a crash between them leaves an extra file, not a lost clip
        if source and all(t["set_aside_at"] for t in twins):
            freed += source.stat().st_size
            source.unlink()
        out["set_aside"] += 1
    out["freed_gb"] = round(freed / 1e9, 2)
    return out


def _suggest_whole(conn, rid: int, fp: str, duration_ms: int) -> None:
    """The unanalyzed suggestion: a short clip whole, a long one from the start (labelled, you set the range)."""
    whole = duration_ms <= config.ARCHIVE_WHOLE_CLIP_MAX_SECONDS * 1000
    end = duration_ms if whole else config.ARCHIVE_UNANALYZED_RANGE_SECONDS * 1000
    conn.execute("""INSERT OR IGNORE INTO moments (rendition_id, fingerprint, origin, start_ms, end_ms, reason, created_at)
                    VALUES (?,?,?,?,?,?,?)""",
                 (rid, fp, "whole", 0, end, "Short enough to post whole" if whole else
                  "Not analyzed yet: starts at the beginning, set the range yourself", now_iso()))


def import_folder(conn, folder: Path | str, light: bool = False) -> dict:
    """A batch from the Mac (scripts/mac/export_clips.py): manifest.json lists each file with its uuid, version and
    sha256. A file that's missing or doesn't match its checksum is skipped (re-send it), the rest go in.
    light: mark them to keep only the small copy once processed (set_aside), and don't pre-cut full-quality clips."""
    folder = Path(folder)
    body = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    done, failed = [], []
    for item in body.get("items", []):
        name = Path(item.get("file") or "").name  # a bare name inside this folder, nothing else
        path = folder / name
        try:
            if not name or not path.is_file():
                raise MediaError("file missing")
            if item.get("sha256") and fingerprint(path) != item["sha256"]:
                raise MediaError("checksum doesn't match (interrupted copy?)")
            res = add(conn, item["uuid"], path, item.get("version", "original"))
            if light and (res["changed"] or res.get("restored")):
                conn.execute("UPDATE renditions SET keep_small=1 WHERE id=?", (res["rendition_id"],))
                conn.commit()
            done.append(res | {"uuid": item["uuid"]})
        except (MediaError, LookupError, ValueError) as exc:
            failed.append({"uuid": item.get("uuid"), "file": name, "error": str(exc)})
    added = [d for d in done if d["changed"]]
    from . import analysis  # long recordings: find their moments before pre-cutting (analysis imports this module)
    ids = [d["rendition_id"] for d in added]
    analysed = analysis.run_long(conn, rendition_ids=ids)
    from . import songid  # Shazam, then ACRCloud for its misses (needs the analysed moments to aim at)
    songs = songid.identify_new(conn, ids)
    precut = prerender(conn, ids) if config.ARCHIVE_PRERENDER and not light else 0
    return {"added": added, "unchanged": sum(1 for d in done if not d["changed"]),
            "restored": sum(1 for d in done if d.get("restored")), "failed": failed,
            "analysed": analysed, "songs": songs, "pre_cut": precut}


# --- facts for a clip --------------------------------------------------------------------------------------------

def _clip_facts(conn, uuid: str) -> dict:
    """What's verified about this video: artist only if the clip is assigned to that act at a confirmed show,
    venue and year only from a confirmed show. Uncertain facts are left out, with the night's bill to pick from."""
    m = conn.execute("""SELECT m.show_id, m.act_position, m.act_artist, m.taken_local, s.status, s.venue, s.city,
                               s.show_date
                        FROM media m LEFT JOIN shows s ON s.id = m.show_id WHERE m.uuid=?""", (uuid,)).fetchone()
    if m is None or m["status"] != "confirmed":
        return {"verified": False}
    acts = [dict(r) for r in conn.execute("SELECT position, artist, role, tour FROM show_acts WHERE show_id=? "
                                          "ORDER BY position", (m["show_id"],))]
    for a in acts:
        a["role"] = a["role"] or ("headliner" if a["position"] == 0 else "opener")
    f = {"verified": True, "show_id": m["show_id"], "venue": m["venue"], "city": m["city"],
         "show_date": m["show_date"], "year": int(m["show_date"][:4]),
         "bill": [a["artist"] for a in acts]}  # the night's acts: tap one to say who this clip is
    act = next((a for a in acts if a["position"] == m["act_position"]), None)
    if act is None and len(acts) == 1:
        act = acts[0]
    extra = [dict(r) for r in conn.execute("SELECT artist, role FROM media_artists WHERE uuid=? ORDER BY added_at, rowid",
                                           (uuid,))]
    if act is not None:
        extra = [x for x in extra if listening.artist_key(x["artist"]) != listening.artist_key(act["artist"])]
    if extra:  # the others you said are in this clip
        f["with"] = [x["artist"] for x in extra]
        f["guests"] = [x["artist"] for x in extra if x["role"] == "guest"] or None
    if act is None:
        return f
    f["artist_source"] = "you" if m["act_artist"] else "split" if len(acts) > 1 else "only act"
    headliners = [a["artist"] for a in acts if a["role"] == "headliner" and a["artist"] != act["artist"]]
    f.update(artist=act["artist"], role=act["role"] if len(acts) > 1 else None, headliners=headliners or None,
             tour=act["tour"])
    return f


def _recent_lines(conn) -> set[str]:
    """Lines you saved or posted in the last ARCHIVE_REPEAT_DAYS, and your TikTok post titles: they sink in the list."""
    since = (datetime.now(timezone.utc) - timedelta(days=config.ARCHIVE_REPEAT_DAYS)).isoformat()
    texts = [t for r in conn.execute("SELECT overlay, description FROM clip_actions WHERE action IN ('saved','posted') "
                                     "AND undone_at IS NULL AND created_at >= ?", (since,)) for t in r if t]
    texts += [r["title"] for r in conn.execute("SELECT title FROM posts WHERE posted_at >= ?", (since,))]
    return {clip_copy._norm(t) for t in texts}


def _copy(conn, f: dict, *, seed: int = 0, duration_ms: int = 0) -> dict:
    """On-screen text options, descriptions and hashtags from the template bank (tracker/clip_copy.py). Without a
    verified artist, only lines that don't name anyone."""
    facts = {k: v for k, v in f.items() if v is not None}
    facts["long"] = duration_ms >= config.ARCHIVE_WHOLE_CLIP_MAX_SECONDS * 1000
    if f.get("artist"):
        acts = ai.seen_acts(conn)
        key = listening.artist_key(f["artist"])
        times = [a for a in acts if listening.artist_key(a["artist"]) == key]
        facts.update(format="archive_throwback", times_seen=len(times) or 1,
                     time_number=1 + sum(1 for a in times if a["show_date"] < f["show_date"]),
                     artists_seen=len({listening.artist_key(a["artist"]) for a in acts}),
                     night_videos=conn.execute(
                         "SELECT COUNT(*) FROM media m JOIN show_acts a ON a.show_id = m.show_id AND a.position = m.act_position "
                         "WHERE m.show_id=? AND a.artist=? AND m.kind='video' AND m.removed=0",
                         (f["show_id"], f["artist"])).fetchone()[0])
        tags = ai.hashtags(facts)
    else:
        tags = ["#concerts", *(["#philly"] if (f.get("city") or "").lower() == "philadelphia" else []), "#fyp"]
    recent = _recent_lines(conn)
    # lines with an insight about the song lead (when there are any), then the templates
    return {"overlays": clip_copy.arrange(clip_copy.insight_overlays(facts), seed, recent)
                        + clip_copy.arrange(clip_copy.overlays(facts), seed, recent),
            "descriptions": list(dict.fromkeys(
                clip_copy.arrange(clip_copy.insight_descriptions(facts), seed, recent, text=lambda x: x)
                + clip_copy.arrange(clip_copy.descriptions(facts), seed, recent, text=lambda x: x))),
            "hashtags": tags}


# --- picks -------------------------------------------------------------------------------------------------------

def _active(conn, action: str, since: str | None = None) -> dict[int, dict]:
    """moment_id -> latest not-undone action of this kind."""
    sql = "SELECT * FROM clip_actions WHERE action=? AND undone_at IS NULL"
    args: list = [action]
    if since:
        sql += " AND created_at >= ?"
        args.append(since)
    return {r["moment_id"]: dict(r) for r in conn.execute(sql + " ORDER BY id", args)}


ORIGIN_RANK = {"gemini": 0, "local-audio": 1, "fixture": 2, "whole": 9}


def _best_only(conn, rows: list) -> list:
    """Per video, only the best analysis's moments: a video model over audio-only over the unanalysed "whole" one.
    A video the best analysis rejected ("nothing worth posting") sits out."""
    best: dict[int, int] = {}
    for r in rows:
        best[r["rendition_id"]] = min(best.get(r["rendition_id"], 9), ORIGIN_RANK.get(r["origin"], 5))
    rejected = {a["rendition_id"] for a in conn.execute(
        """SELECT a.rendition_id FROM analyses a JOIN renditions r ON r.id = a.rendition_id AND r.fingerprint = a.fingerprint
           WHERE a.provider='gemini' AND a.status='ready' AND a.rejection_reason IS NOT NULL""")}
    return [r for r in rows if ORIGIN_RANK.get(r["origin"], 5) == best[r["rendition_id"]]
            and r["rendition_id"] not in rejected]


def _current_moments(conn) -> list:
    """The moments cards can show right now (each video's best analysis)."""
    return _best_only(conn, conn.execute(
        """SELECT mo.id, mo.rendition_id, mo.origin, mo.start_ms, mo.end_ms FROM moments mo
           JOIN renditions r ON r.id = mo.rendition_id AND r.fingerprint = mo.fingerprint""").fetchall())


def _candidates(conn, today: date) -> list[dict]:
    """Every current moment of every ready, active video, with what the picker needs."""
    rows = [dict(r) for r in conn.execute(
        """SELECT mo.*, r.uuid, r.version, r.duration_ms, r.poster_path, r.preview_path, r.source_path, r.hdr,
                  r.set_aside_at, me.favorite, me.edited, me.duplicate_of, me.show_id, me.cloud_only, me.duration AS media_duration
           FROM moments mo JOIN renditions r ON r.id = mo.rendition_id AND r.fingerprint = mo.fingerprint
           JOIN media me ON me.uuid = r.uuid
           WHERE me.removed = 0 AND me.kind = 'video'""")]
    # per video, only the best analysis's moments: a video model over audio-only over the unanalysed "whole" one.
    # A video the best analysis rejected ("nothing worth posting") sits out of picks.
    rows = _best_only(conn, rows)
    durations = {r["uuid"]: r["duration"] for r in conn.execute("SELECT uuid, duration FROM media")}
    for r in rows:
        parent = r["duplicate_of"]
        exact = parent in durations and abs((durations[parent] or 0) - (r["media_duration"] or 0)) \
            < config.ARCHIVE_EXACT_COPY_SECONDS
        r["exact_copy"] = exact
        r["group"] = parent if parent in durations else r["uuid"]
    return [r for r in rows if not r["exact_copy"]]


def _score(r: dict, viewed_recently: int) -> float:
    """The brief's first-pass standalone score out of 100. Unanalyzed moments get neutral quality, nudged by the
    same prior as the idea clips (favorite, deliberate trim, a postable length)."""
    q = json.loads(r["quality"]) if r["quality"] else None
    if q:
        parts = {k: max(0, min(10, q.get(k, 5))) / 10 for k in ("moment", "audio", "visual", "opening",
                                                                "caption_potential")}
    else:
        prior = ai.clip_score({"duration": r["duration_ms"] / 1000, "favorite": r["favorite"],
                               "trim": bool(r["duplicate_of"]), "edited": r["version"] == "edited"}) / 100
        parts = dict.fromkeys(("moment", "audio", "visual", "opening", "caption_potential"), 0.5)
        parts["moment"] = prior
    fresh = max(0.0, 1 - 0.34 * viewed_recently)
    # you kept filming: long recordings tend to be songs you love or popular ones (the user, 2026-12-16)
    long = config.ARCHIVE_LONG_RECORDING_BONUS if r["duration_ms"] > config.ARCHIVE_WHOLE_CLIP_MAX_SECONDS * 1000 else 0
    score = (25 * parts["moment"] + 20 * parts["audio"] + 15 * parts["visual"] + 15 * parts["opening"]
             + 10 * parts["caption_potential"] + 10 * fresh + 5 * bool(r["favorite"]) + long)
    # deliberate choices break ties: a trim you saved, and your edit over the original it was made from (both
    # renditions share the media row's "edited" flag, so only the edited version counts)
    return round(score + 0.5 * bool(r["duplicate_of"]) + 0.5 * (r["version"] == "edited"), 2)


def _eligible(conn, today: date) -> list[dict]:
    now = datetime.now(timezone.utc)
    posted_uuids = {r["uuid"] for r in conn.execute(
        """SELECT DISTINCT r.uuid FROM clip_actions a JOIN moments mo ON mo.id = a.moment_id
           JOIN renditions r ON r.id = mo.rendition_id WHERE a.action='posted' AND a.undone_at IS NULL""")}
    skipped = _active(conn, "skipped", (now - timedelta(days=config.ARCHIVE_SKIP_DAYS)).isoformat())
    views: dict[int, int] = {}
    for r in conn.execute("SELECT moment_id, COUNT(*) n FROM clip_actions WHERE action IN ('viewed','swiped') "
                          "AND undone_at IS NULL AND created_at >= ? "
                          "GROUP BY moment_id", ((now - timedelta(days=3)).isoformat(),)):
        views[r["moment_id"]] = r["n"]
    out = []
    for r in _candidates(conn, today):
        if r["uuid"] in posted_uuids or r["id"] in skipped:
            continue
        r["score"] = _score(r, views.get(r["id"], 0))
        out.append(r)
    out.sort(key=lambda r: (-r["score"], r["id"]))
    return out


def for_artists(conn, names: list[str], limit: int = 4) -> list[dict]:
    """Private suggestions for a story. A name on the bill alone never identifies a clip.
    Read the existing analysis and action history without creating a daily batch or marking a view.
    """
    keys = {listening.artist_key(name) for name in names} - {""}
    if not keys:
        return []
    shows = {r["show_id"] for r in conn.execute(
        """SELECT a.show_id, a.artist FROM show_acts a JOIN shows s ON s.id=a.show_id WHERE s.status='confirmed'
           UNION SELECT m.show_id, x.artist FROM media_artists x JOIN media m ON m.uuid=x.uuid
           JOIN shows s ON s.id=m.show_id WHERE s.status='confirmed'""")
        if listening.artist_key(r["artist"]) in keys}
    if not shows:
        return []
    # A posted trim also rules out its longer original and other edits.
    posted = {r[0] for r in conn.execute(
        """SELECT DISTINCT COALESCE(m.duplicate_of, m.uuid) FROM clip_actions a
           JOIN moments mo ON mo.id=a.moment_id JOIN renditions r ON r.id=mo.rendition_id
           JOIN media m ON m.uuid=r.uuid WHERE a.action='posted' AND a.undone_at IS NULL""")}
    matched, groups, pool = {}, set(), []
    for row in _eligible(conn, _today()):
        if row["show_id"] not in shows or row["group"] in posted or row["group"] in groups:
            continue
        uuid = row["uuid"]
        if uuid not in matched:
            facts = _clip_facts(conn, uuid)
            people = [facts.get("artist"), *facts.get("with", [])]
            matched[uuid] = next((p for p in people if p and listening.artist_key(p) in keys), None)
        if not matched[uuid] or not _playable(row):
            continue
        groups.add(row["group"])
        pool.append(row)
    # Prefer a different artist before suggesting a second cut of the same act.
    first = {}
    for row in pool:
        first.setdefault(listening.artist_key(matched[row["uuid"]]), row["id"])
    winners = set(first.values())
    pool.sort(key=lambda row: row["id"] not in winners)
    cards = []
    for row in pool[:limit]:
        card = _card(conn, row["id"])
        if card and not card["stale"]:
            cards.append({**card, "matched_artist": matched[row["uuid"]]})
    return cards


def _choose(conn, pool: list[dict], n: int) -> list[dict]:
    """Best first, one per trim/original group; first pass one per artist and show, then fill."""
    facts = {}
    for r in pool:
        facts[r["id"]] = _clip_facts(conn, r["uuid"])
    chosen, groups = [], set()
    for strict in (True, False):
        artists, shows = set(), set()
        for c in chosen:
            artists.add(listening.artist_key(facts[c["id"]].get("artist") or f"show{c['show_id']}"))
            shows.add(c["show_id"])
        for r in pool:
            if len(chosen) >= n:
                break
            if r["group"] in groups or r in chosen:
                continue
            artist = listening.artist_key(facts[r["id"]].get("artist") or f"show{r['show_id']}")
            if strict and (artist in artists or (r["show_id"] in shows and r["show_id"] is not None)):
                continue
            chosen.append(r)
            groups.add(r["group"])
            artists.add(artist)
            shows.add(r["show_id"])
    return chosen


def _batch_size() -> int:
    return max(5, min(10, config.ARCHIVE_PICKS_PER_BATCH))


def _today() -> date:
    return datetime.now(TZ).date()


def _make_batch(conn, day: date, batch: int) -> None:
    """The next batch: unseen moments from trim/original groups not already shown today."""
    shown = {r["moment_id"] for r in conn.execute("SELECT moment_id FROM clip_picks WHERE day=?", (day.isoformat(),))}
    pool = _eligible(conn, day)
    seen_groups = {r["group"] for r in pool if r["id"] in shown}
    pool = [r for r in pool if r["id"] not in shown and r["group"] not in seen_groups]
    chosen = _choose(conn, pool, _batch_size())
    for rank, r in enumerate(chosen):
        conn.execute("INSERT INTO clip_picks (day, batch, rank, moment_id, created_at) VALUES (?,?,?,?,?)",
                     (day.isoformat(), batch, rank, r["id"], now_iso()))
    conn.commit()


def _skip_since() -> str:
    return (datetime.now(timezone.utc) - timedelta(days=config.ARCHIVE_SKIP_DAYS)).isoformat()


def _state(conn, moment_id: int) -> dict:
    """What you last decided about a moment (a skip counts for ARCHIVE_SKIP_DAYS), and the range and text you saved."""
    rows = [dict(r) for r in conn.execute(
        """SELECT * FROM clip_actions WHERE moment_id=? AND undone_at IS NULL AND (action IN ('saved','posted')
           OR (action='skipped' AND created_at >= ?)) ORDER BY id""", (moment_id, _skip_since()))]
    saved = next((r for r in reversed(rows) if r["action"] == "saved"), None)
    return {"state": rows[-1]["action"] if rows else None,
            "saved": saved and {k: saved[k] for k in ("id", "start_ms", "end_ms", "overlay", "description")}}


def _card(conn, moment_id: int) -> dict | None:
    r = conn.execute("""SELECT mo.*, r.uuid, r.version, r.duration_ms, r.hdr, r.has_audio, r.fingerprint AS rfp,
                               me.cloud_only, me.duplicate_of, me.taken_local
                        FROM moments mo JOIN renditions r ON r.id = mo.rendition_id
                        JOIN media me ON me.uuid = r.uuid WHERE mo.id=?""", (moment_id,)).fetchone()
    if r is None:
        return None
    f = _clip_facts(conn, r["uuid"])
    group = [x["uuid"] for x in conn.execute(
        "SELECT uuid FROM media WHERE removed=0 AND kind='video' AND (uuid=? OR duplicate_of=? OR uuid=?)",
        (r["duplicate_of"] or r["uuid"], r["duplicate_of"] or r["uuid"], r["uuid"]))]
    others_r = [dict(x) for x in conn.execute(
        f"SELECT id, uuid, version, duration_ms FROM renditions WHERE uuid IN ({','.join('?' * len(group))}) "
        "AND id != ?", (*group, r["rendition_id"]))] if group else []
    from . import songid  # (imports clips)
    song = songid.song_for(conn, r["rendition_id"])
    if song and song["status"] == "confirmed" and f.get("artist") and \
            listening.artist_key(song["act"] or "") == listening.artist_key(f["artist"]):
        f = {**f, "song": song["title"]}  # named only once you confirmed it, and only for that act's clip
        if song.get("relation") and song["artist"]:  # someone else's song: whose, and how it's in the clip
            f.update(song_artist=song["artist"], song_relation=song["relation"])
        from . import song_insights  # release, awards, tour rarity...: cached facts, no network here
        ins = song_insights.for_clip(conn, r["rendition_id"])
        if ins:
            f = {**f, "insights": ins}
    copy = _copy(conn, f, seed=r["id"], duration_ms=r["duration_ms"])
    from . import clip_writer  # lines written from what happens in this clip: extra, listed first
    written = clip_writer.cached(conn, r["id"], f) if r["origin"] == "gemini" else None
    if written:
        copy["overlays"] = [{"key": f"clip_{i}", "text": o["text"], "why": f"this clip · {o['angle']}"}
                            for i, o in enumerate(written["overlays"])] + copy["overlays"]
        copy["descriptions"] = list(dict.fromkeys(written["descriptions"] + copy["descriptions"]))
    state = _state(conn, moment_id)
    mine = state["saved"] or {}  # the lines you saved stay on the list after a rewrite, or the card would swap them
    if mine.get("overlay") and mine["overlay"] not in [o["text"] for o in copy["overlays"]]:
        copy["overlays"] = [*copy["overlays"], {"key": "saved", "text": mine["overlay"], "why": "the line you saved"}]
    if mine.get("description") and mine["description"] not in copy["descriptions"]:
        copy["descriptions"] = [*copy["descriptions"], mine["description"]]
    # the recording's other analysed moments: one tap sets the range (a long song often has two or three)
    others = [dict(x) for x in conn.execute(
        """SELECT id, start_ms, end_ms, reason FROM moments WHERE rendition_id=? AND fingerprint=? AND origin = ?
           AND id != ? ORDER BY start_ms""", (r["rendition_id"], r["rfp"], r["origin"], r["id"]))]
    return {
        "moment_id": r["id"], "rendition_id": r["rendition_id"], "version": r["version"],
        "preview_url": f"/api/archive/media/{r['rendition_id']}/preview",
        "poster_url": f"/api/archive/media/{r['rendition_id']}/poster",
        "duration_ms": r["duration_ms"], "start_ms": r["start_ms"], "end_ms": r["end_ms"],
        "analyzed": r["origin"] != "whole", "reason": r["reason"], "evidence": r["evidence"],
        "stale": r["fingerprint"] != r["rfp"],
        "facts": {k: f.get(k) for k in ("artist", "venue", "year", "role", "headliners", "bill", "artist_source", "song",
                                        "song_artist", "song_relation", "with", "guests", "insights")
                  if f.get(k)},
        "song": song and {k: song.get(k) for k in ("title", "artist", "act", "on_setlist", "status", "provider", "relation")},
        "setlist": songid.setlist_for(conn, r["uuid"]) if f.get("bill") else [],  # suggestions when you type one
        "hdr": bool(r["hdr"]), "has_audio": bool(r["has_audio"]),
        "full_quality": _full_quality(conn, r["rendition_id"]),
        "alternatives": others_r,
        "other_moments": others,
        **state,
        **copy,
    }


def picks(conn, day: date | None = None, view: str = "today") -> dict:
    """Today's batch (made on first ask, then the same all day), or your saved picks."""
    day = day or _today()
    if view == "saved":
        ids = list(_active(conn, "saved"))
        cards = [c for c in (_card(conn, i) for i in reversed(ids)) if c and c["state"] == "saved"]
        return {"day": day.isoformat(), "view": "saved", "batch": None, "cards": cards,
                "note": None if cards else "Nothing saved yet. Tap Save for later on a pick to keep it here."}
    batch = conn.execute("SELECT MAX(batch) b FROM clip_picks WHERE day=?", (day.isoformat(),)).fetchone()["b"]
    if batch is None:
        batch = 1
        _make_batch(conn, day, batch)
    ids = [r["moment_id"] for r in conn.execute("SELECT moment_id FROM clip_picks WHERE day=? AND batch=? ORDER BY rank",
                                                (day.isoformat(), batch))]
    cards = [c for c in (_card(conn, i) for i in ids) if c]
    _add_posted(conn, cards, guesses=False)
    clip_copy.lead_with_new_angle(cards)
    return {"day": day.isoformat(), "view": "today", "batch": batch, "cards": cards, "note": _note(conn, cards)}


def edited_media(conn) -> list[dict]:
    """The videos you cut yourself: edited in Photos, or a shorter copy saved from a longer recording. The same video
    saved twice isn't a cut."""
    rows = [dict(r) for r in conn.execute(
        """SELECT m.uuid, m.edited, m.duplicate_of, m.duration, o.duration AS original FROM media m
           LEFT JOIN media o ON o.uuid = m.duplicate_of
           WHERE m.removed = 0 AND m.kind = 'video' AND (m.edited = 1 OR m.duplicate_of IS NOT NULL)
           ORDER BY m.taken_at, m.uuid""")]
    return [r for r in rows if r["edited"]
            or abs((r["original"] or 0) - (r["duration"] or 0)) >= config.ARCHIVE_EXACT_COPY_SECONDS]


def _decided(conn, action: str, since: str = "") -> dict[int, tuple[str, str]]:
    """action id -> (video, recording) for every live action of this kind. Includes moments an older analysis picked:
    analysing a video again mustn't forget what you decided about it."""
    return {r["id"]: (r["uuid"], r["grp"]) for r in conn.execute(
        """SELECT a.id, r.uuid, COALESCE(o.uuid, r.uuid) AS grp FROM clip_actions a
           JOIN moments mo ON mo.id = a.moment_id JOIN renditions r ON r.id = mo.rendition_id
           JOIN media me ON me.uuid = r.uuid LEFT JOIN media o ON o.uuid = me.duplicate_of
           WHERE a.action = ? AND a.undone_at IS NULL AND a.created_at >= ? ORDER BY a.id""", (action, since))}


def _edit_order(conn) -> tuple[list[dict], int, int]:
    """Your cuts that are on the PC, best first with the posted ones last; then how many are here and how many exist."""
    mine = {r["uuid"]: r for r in edited_media(conn)}
    best: dict[str, tuple] = {}
    ready = set()
    for r in conn.execute(
            """SELECT mo.*, r.uuid, r.version, r.duration_ms, me.favorite, me.edited, me.duplicate_of
               FROM moments mo JOIN renditions r ON r.id = mo.rendition_id AND r.fingerprint = mo.fingerprint
               JOIN media me ON me.uuid = r.uuid"""):
        # an edit made in Photos is only its edited file; the untouched original isn't your cut
        if r["uuid"] not in mine or (r["edited"] and r["version"] != "edited"):
            continue
        ready.add(r["uuid"])
        r = dict(r)
        rank = (ORIGIN_RANK.get(r["origin"], 5), -_score(r, 0), r["id"])
        if r["uuid"] not in best or rank < best[r["uuid"]][0]:
            best[r["uuid"]] = (rank, r)
    posted = {u for u, _ in _decided(conn, "posted").values()}  # by video: a newer analysis has other moments
    order = sorted((r for _, r in best.values()), key=lambda r: (r["uuid"] in posted, -_score(r, 0), r["id"]))
    for r in order:
        r["posted"] = r["uuid"] in posted
    return order, len(ready), len(mine)


def edits(conn, after: int | None = None, limit: int | None = None) -> dict:
    """"My edits": your own cuts, to post again with new words. Best first, the ones posted from here last. Unlike
    Today, they stay after posting, don't rotate daily, and open on the whole cut: you already chose the part.
    after: the last card you have (moment_id), for the next page."""
    limit = limit or _batch_size()
    order, ready, total = _edit_order(conn)
    ids = [r["id"] for r in order]
    start = ids.index(after) + 1 if after in ids else 0  # skipped ones keep their place, so pages never shift
    since = (datetime.now(timezone.utc) - timedelta(days=config.ARCHIVE_SKIP_DAYS)).isoformat()
    skipped = _active(conn, "skipped", since)
    left = [i for i in ids[start:] if i not in skipped]
    cards = [_whole_cut(c) for c in (_card(conn, i) for i in left[:limit]) if c]
    _add_posted(conn, cards)
    clip_copy.lead_with_new_angle(cards)
    waiting = total - ready
    note = f"{ready} of your cuts" + (f". {waiting} more aren't on the PC yet: new batches bring them first."
                                          if waiting else ".")
    return {"day": _today().isoformat(), "view": "edits", "batch": None, "cards": cards, "more": len(left) > limit,
            "note": note if ready or waiting else "No edited or trimmed videos in your concert album yet."}


def _add_posted(conn, cards: list[dict], guesses: bool = True) -> None:
    """Which TikToks each card's video already was; guesses only where they're wanted."""
    from . import post_match  # (imports clips)
    before = post_match.matches(conn)
    for c in cards:
        r = conn.execute("SELECT r.uuid FROM moments m JOIN renditions r ON r.id = m.rendition_id WHERE m.id=?",
                         (c["moment_id"],)).fetchone()
        c["maybe_posted"] = [p for p in before.get(r["uuid"], []) if guesses or p["exact"]]


def _whole_cut(card: dict) -> dict:
    """The card opened on the full video, with the analysed moment one tap away (too long to export: left alone)."""
    s, e, full = card["start_ms"], card["end_ms"], card["duration_ms"]
    if (s, e) == (0, full) or full > config.ARCHIVE_EXPORT_MAX_SECONDS * 1000:
        return card
    moment = {"id": card["moment_id"], "start_ms": s, "end_ms": e, "reason": card["reason"]}
    return {**card, "start_ms": 0, "end_ms": full, "other_moments": [moment, *card["other_moments"]]}


# --- the full-screen feed ------------------------------------------------------------------------------------------

FEED_VIEWS = ("all", "edits", "saved")


def _spread(rows: list[dict], gap: int) -> list[dict]:
    """Best first, but a night or an artist waits until `gap` others have been shown (when there are others)."""
    left, out, recent = list(rows), [], deque(maxlen=gap)
    while left:
        near = set().union(*recent)
        i = next((i for i, r in enumerate(left) if not near & r["keys"]), 0)
        r = left.pop(i)
        out.append(r)
        recent.append(r["keys"])
    return out


def feed(conn, view: str = "all") -> dict:
    """Every clip to scroll through, in order, as moment ids: the cards come a few at a time from feed_cards, so the
    order can't shift under you. Read live, so new imports join by themselves. Ones you haven't swiped past come first;
    the rest follow, longest ago first (in My edits, then the posted ones). One entry per recording (its trims included), showing the moment you've swiped
    past least. seen: how many ids at the end you've passed or posted before."""
    if view == "saved":  # a short list you chose: it keeps its order
        return {"view": view, "ids": [c["moment_id"] for c in picks(conn, view="saved")["cards"] if not c["stale"]],
                "seen": 0}
    # when you last passed something is its newest swipe's id: times are whole seconds, and flicking is faster
    passed, skipped = _decided(conn, "swiped"), _decided(conn, "skipped", _skip_since())
    if view == "edits":
        last = {uuid: i for i, (uuid, _) in passed.items()}  # (ids ascend: the newest stays)
        hidden = {uuid for uuid, _ in skipped.values()}
        order = [r for r in _edit_order(conn)[0] if r["uuid"] not in hidden]
        order.sort(key=lambda r: (r["posted"], last.get(r["uuid"], 0)))  # stable: unswiped ones keep best first
        return {"view": view, "ids": [r["id"] for r in order],
                "seen": sum(1 for r in order if r["posted"] or r["uuid"] in last)}

    last = {group: i for i, (_, group) in passed.items()}
    by_moment = {m: a["id"] for m, a in _active(conn, "swiped").items()}
    # skipping or posting one moment settles the recording and its trims
    settled = {g for _, g in skipped.values()} | {g for _, g in _decided(conn, "posted").values()}
    groups: dict[str, list[dict]] = {}
    for r in _candidates(conn, _today()):
        if r["group"] not in settled and _playable(r):
            groups.setdefault(r["group"], []).append(r)
    fresh, seen = [], []
    for group, rows in groups.items():
        best = min(rows, key=lambda r: (by_moment.get(r["id"], 0), -_score(r, 0), r["id"]))
        best["score"] = _score(best, 0)
        (seen if group in last else fresh).append(best)
    for r in fresh:
        artist = listening.artist_key(_clip_facts(conn, r["uuid"]).get("artist") or "")
        r["keys"] = {k for k in (r["show_id"] and f"show:{r['show_id']}", artist and f"artist:{artist}") if k}
    fresh.sort(key=lambda r: (-r["score"], r["id"]))
    seen.sort(key=lambda r: last[r["group"]])
    order = _spread(fresh, config.ARCHIVE_FEED_GAP) + seen
    return {"view": view, "ids": [r["id"] for r in order], "seen": len(seen)}


def feed_cards(conn, ids: list[int], view: str = "all") -> list[dict]:
    """The cards for part of the feed. One that's gone (replaced by a new edit, say) is left out."""
    cards = [c for c in (_card(conn, i) for i in ids) if c and not c["stale"]]
    if view == "edits":
        cards = [_whole_cut(c) for c in cards]
    _add_posted(conn, cards, guesses=view == "edits")
    clip_copy.lead_with_new_angle(cards)
    return cards


def _note(conn, cards: list[dict]) -> str | None:
    if not conn.execute("SELECT 1 FROM renditions LIMIT 1").fetchone():
        return ("No videos are ready yet. Export a few from the Mac (scripts/mac/export_clips.py) and import them "
                "on the PC with `python -m tracker.clips import`. Your shows are still in My shows.")
    if not cards:
        return "No fresh picks left. Try Saved, or come back tomorrow."
    if len(cards) < _batch_size():
        ready = conn.execute("SELECT COUNT(DISTINCT uuid) FROM renditions").fetchone()[0]
        if ready < _batch_size() * 2:
            return (f"Only {len(cards)} to show: {ready} video{'s' if ready != 1 else ''} imported so far. "
                    "Export more from the Mac for fuller batches.")
        return f"Only {len(cards)} worth showing right now: the rest are posted, skipped or already shown today."
    return None


def more(conn, day: date | None = None) -> dict:
    """The next batch of unseen moments. Saved picks keep their state; an empty pool says so."""
    day = day or _today()
    batch = (conn.execute("SELECT MAX(batch) b FROM clip_picks WHERE day=?", (day.isoformat(),)).fetchone()["b"] or 0) + 1
    _make_batch(conn, day, batch)
    out = picks(conn, day)
    if not out["cards"] or out["batch"] != batch:
        out["note"] = "That's every fresh pick for now. Try Saved, or come back tomorrow."
    return out


# --- actions -----------------------------------------------------------------------------------------------------

def _range(conn, moment_id: int, start_ms, end_ms) -> tuple[dict, int, int]:
    r = conn.execute("""SELECT mo.id, mo.start_ms, mo.end_ms, r.id AS rid, r.duration_ms, r.fingerprint, mo.fingerprint AS mfp
                        FROM moments mo JOIN renditions r ON r.id = mo.rendition_id WHERE mo.id=?""",
                     (moment_id,)).fetchone()
    if r is None:
        raise LookupError("no such moment")
    if r["fingerprint"] != r["mfp"]:
        raise ValueError("this video was edited since: its old range no longer lines up")
    s = r["start_ms"] if start_ms is None else start_ms
    e = r["end_ms"] if end_ms is None else end_ms
    if not all(isinstance(v, int) and not isinstance(v, bool) for v in (s, e)):
        raise ValueError("start and end are whole milliseconds")
    if not 0 <= s < e <= r["duration_ms"]:
        raise ValueError(f"range must be inside the video (0-{r['duration_ms']} ms)")
    if e - s < 500:
        raise ValueError("a clip needs at least half a second")
    if e - s > config.ARCHIVE_EXPORT_MAX_SECONDS * 1000:
        raise ValueError(f"a clip can be at most {config.ARCHIVE_EXPORT_MAX_SECONDS} seconds")
    return dict(r), s, e


def act(conn, moment_id: int, action: str, *, start_ms: int | None = None, end_ms: int | None = None,
        overlay: str | None = None, description: str | None = None, post_url: str | None = None,
        request_key: str | None = None) -> dict:
    """Record one action; answers with the row and the clip's state now. A repeated request_key returns the first
    result instead of a second row."""
    if action not in ACTIONS or action == "exported":
        raise ValueError(f"action must be one of viewed, swiped, saved, skipped, posted")
    if request_key:
        old = conn.execute("SELECT * FROM clip_actions WHERE request_key=?", (request_key,)).fetchone()
        if old:
            return {**dict(old), **_state(conn, old["moment_id"])}
    s = e = None
    if action in ("saved", "posted"):
        _, s, e = _range(conn, moment_id, start_ms, end_ms)
    elif not conn.execute("SELECT 1 FROM moments WHERE id=?", (moment_id,)).fetchone():
        raise LookupError("no such moment")
    if action in ("saved", "skipped"):  # one of each per moment (the newest range and copy; one undo is enough)
        conn.execute("UPDATE clip_actions SET undone_at=? WHERE moment_id=? AND action=? AND undone_at IS NULL",
                     (now_iso(), moment_id, action))
    cur = conn.execute("""INSERT INTO clip_actions (moment_id, action, start_ms, end_ms, overlay, description, post_url,
                          request_key, created_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                       (moment_id, action, s, e, (overlay or "")[:500] or None, (description or "")[:2200] or None,
                        (post_url or "")[:500] or None, request_key, now_iso()))
    conn.commit()
    return {**dict(conn.execute("SELECT * FROM clip_actions WHERE id=?", (cur.lastrowid,)).fetchone()),
            **_state(conn, moment_id)}


def undo(conn, action_id: int) -> dict:
    row = conn.execute("SELECT * FROM clip_actions WHERE id=?", (action_id,)).fetchone()
    if row is None:
        raise LookupError("no such action")
    if row["undone_at"] is None:
        conn.execute("UPDATE clip_actions SET undone_at=? WHERE id=?", (now_iso(), action_id))
        conn.commit()
    return {**dict(conn.execute("SELECT * FROM clip_actions WHERE id=?", (action_id,)).fetchone()),
            **_state(conn, row["moment_id"])}


def name_song(conn, moment_id: int, title: str, rewrite: bool = True, artist: str | None = None,
              relation: str | None = None) -> dict:
    """You type the song (none detected, or the suggestion was wrong), or pick a suggestion (with its artist; for
    someone else's song, how it's in the clip: cover, feature or guest). Returns the updated card."""
    from . import songid
    row = conn.execute("SELECT rendition_id FROM moments WHERE id=?", (moment_id,)).fetchone()
    if row is None:
        raise LookupError("no such moment")
    songid.set_song(conn, row["rendition_id"], title, artist, relation)
    if rewrite:
        _rewrite(conn, moment_id)
    return _card(conn, moment_id)


def song_search(conn, moment_id: int, q: str) -> list[dict]:
    """Suggestions for the card's song box (songid.search_songs)."""
    from . import songid
    row = conn.execute("SELECT rendition_id FROM moments WHERE id=?", (moment_id,)).fetchone()
    if row is None:
        raise LookupError("no such moment")
    return songid.search_songs(conn, row["rendition_id"], q)


def decide_song(conn, moment_id: int, confirm: bool, rewrite: bool = True) -> dict:
    """Your yes/no to the card's "is this {song}?". Returns the updated card."""
    from . import songid
    row = conn.execute("SELECT rendition_id FROM moments WHERE id=?", (moment_id,)).fetchone()
    if row is None:
        raise LookupError("no such moment")
    songid.decide(conn, row["rendition_id"], confirm)
    if rewrite:
        _rewrite(conn, moment_id)
    return _card(conn, moment_id)


def rewrite_later(moment_id: int) -> None:
    """After the response (the API's background task), on its own connection: look up insights for a confirmed song
    (song_insights.gather; cached), then write this clip's lines again. Your tap returns at once."""
    from . import song_insights
    with closing(db.connect()) as conn:
        row = conn.execute("SELECT rendition_id FROM moments WHERE id=?", (moment_id,)).fetchone()
        if row:
            try:
                song_insights.gather(conn, row["rendition_id"])
            except Exception:  # noqa: BLE001 - insights are extra; the rewrite still happens
                log.exception("song insights failed for moment %s", moment_id)
        _rewrite(conn, moment_id)


def _rewrite(conn, moment_id: int) -> None:
    """New facts (artist named, song confirmed): write this clip's extra lines again. Never blocks the change."""
    from . import analysis, clip_writer, gemini
    if not gemini.key():
        return
    try:
        clip_writer.write(conn, moment_id)
    except (ValueError, gemini.GeminiError, analysis.BudgetExceeded) as exc:
        log.info("clip lines not rewritten: %s", exc)


def assign_act(conn, moment_id: int, artist: str | None, rewrite: bool = True) -> dict:
    """You say which act this clip is (one of that night's bill), or None for "not sure". Kept by name on the video,
    so it survives My shows reordering the bill; returns the card with its new facts and captions."""
    r = conn.execute("""SELECT r.uuid, m.show_id, s.status FROM moments mo JOIN renditions r ON r.id = mo.rendition_id
                        JOIN media m ON m.uuid = r.uuid LEFT JOIN shows s ON s.id = m.show_id WHERE mo.id=?""",
                     (moment_id,)).fetchone()
    if r is None:
        raise LookupError("no such moment")
    if r["status"] != "confirmed":
        raise ValueError("confirm this night in My shows first")
    if artist is None:
        conn.execute("UPDATE media SET act_artist=NULL, act_position=NULL WHERE uuid=?", (r["uuid"],))
    else:
        acts = conn.execute("SELECT position, artist FROM show_acts WHERE show_id=?", (r["show_id"],)).fetchall()
        hit = next((a for a in acts if listening.artist_key(a["artist"]) == listening.artist_key(artist)), None)
        if hit is None:
            raise ValueError("that act isn't on this night's bill (add it in My shows)")
        conn.execute("UPDATE media SET act_artist=?, act_position=? WHERE uuid=?",
                     (hit["artist"], hit["position"], r["uuid"]))
    conn.commit()
    if rewrite:
        _rewrite(conn, moment_id)
    return _card(conn, moment_id)


def _moment_media(conn, moment_id: int):
    r = conn.execute("""SELECT r.uuid, m.show_id, s.status FROM moments mo JOIN renditions r ON r.id = mo.rendition_id
                        JOIN media m ON m.uuid = r.uuid LEFT JOIN shows s ON s.id = m.show_id WHERE mo.id=?""",
                     (moment_id,)).fetchone()
    if r is None:
        raise LookupError("no such moment")
    if r["status"] != "confirmed":
        raise ValueError("confirm this night in My shows first")
    return r


def add_artist(conn, moment_id: int, artist: str, role: str | None = None, rewrite: bool = True) -> dict:
    """Another artist in this clip besides its act: one of the night's other acts, or anyone (a guest brought out).
    role "guest" says they came out; otherwise they're just "with". Returns the card."""
    artist = " ".join((artist or "").split())[:120]
    if not artist:
        raise ValueError("type the artist's name")
    if role not in (None, "guest"):
        raise ValueError("role is guest or empty")
    r = _moment_media(conn, moment_id)
    hit = conn.execute("SELECT artist FROM show_acts WHERE show_id=?", (r["show_id"],)).fetchall()
    artist = next((a["artist"] for a in hit if listening.artist_key(a["artist"]) == listening.artist_key(artist)),
                  artist)  # the bill's spelling when it's one of the night's acts
    conn.execute("""INSERT INTO media_artists (uuid, artist, role, added_at) VALUES (?,?,?,?)
                    ON CONFLICT (uuid, artist) DO UPDATE SET role=excluded.role""",
                 (r["uuid"], artist, role, now_iso()))
    conn.commit()
    if rewrite:
        _rewrite(conn, moment_id)
    return _card(conn, moment_id)


def remove_artist(conn, moment_id: int, artist: str, rewrite: bool = True) -> dict:
    r = _moment_media(conn, moment_id)
    conn.execute("DELETE FROM media_artists WHERE uuid=? AND artist=?", (r["uuid"], artist))
    conn.commit()
    if rewrite:
        _rewrite(conn, moment_id)
    return _card(conn, moment_id)


def artist_search(conn, moment_id: int, q: str, limit: int = 8) -> list[dict]:
    """Suggestions for "+ add an artist": the night's other acts first, then Deezer. [{artist, source: bill|search}]"""
    from . import songid
    r = _moment_media(conn, moment_id)
    q = " ".join((q or "").split())[:80]
    want = listening.artist_key(q)
    f = _clip_facts(conn, r["uuid"])
    have = {listening.artist_key(a) for a in [f.get("artist") or "", *(f.get("with") or [])]}
    out = [{"artist": a, "source": "bill"} for a in f.get("bill") or []
           if listening.artist_key(a) not in have and (not want or want in listening.artist_key(a))]
    if len(want) >= 2:
        try:
            out += [{"artist": a, "source": "search"} for a in songid._remote("artists", q)]
        except requests.RequestException as exc:
            log.info("artist search failed for %r: %s", q, exc)
    seen, result = set(have), []
    for item in out:
        k = listening.artist_key(item["artist"])
        if k and k not in seen:
            seen.add(k)
            result.append(item)
    return result[:limit]


# --- export ------------------------------------------------------------------------------------------------------

def export(conn, moment_id: int, start_ms: int | None = None, end_ms: int | None = None, *, record: bool = True,
           progress=None, notes: list | None = None) -> dict:
    """The clean clip for this range, cut from the full-quality file. Made once per range, then reused.
    Accurate start (re-encoded, not keyframe-snapped), original sound and size, no metadata, no overlay.
    progress(0-1), if given, hears how far the cut is."""
    r, s, e = _range(conn, moment_id, start_ms, end_ms)
    rend = conn.execute("SELECT * FROM renditions WHERE id=?", (r["rid"],)).fetchone()
    done = conn.execute("SELECT * FROM clip_exports WHERE rendition_id=? AND start_ms=? AND end_ms=?",
                        (rend["id"], s, e)).fetchone()
    if done is None or resolve(done["path"]) is None:
        source = resolve(rend["source_path"])
        if source is None and rend["set_aside_at"]:
            conn.execute("UPDATE renditions SET wanted_at=COALESCE(wanted_at, ?) WHERE id=?", (now_iso(), rend["id"]))
            conn.commit()
            raise MediaError("the full-quality video is in iCloud. It's on the list to bring back: run "
                             "scripts/mac/batch.sh --fetch in Terminal on the Mac, then save it again")
        if source is None:
            raise MediaError("the full-quality file isn't on this PC: export it from the Mac again")
        rel = f"exports/{rend['fingerprint'][:20]}_{s}_{e}.mp4"
        audio = ["-c:a", "aac", "-b:a", "192k"] if rend["has_audio"] else ["-an"]

        seconds = (e - s) / 1000

        def cut(video):
            _atomic(root() / rel, lambda tmp: _ffmpeg([
                config.FFMPEG, "-nostdin", "-y", "-ss", f"{s / 1000:.3f}", "-i", str(source), "-t", f"{(e - s) / 1000:.3f}",
                "-map", "0:v:0", *(["-map", "0:a:0"] if rend["has_audio"] else []), *video, *audio,
                "-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart", str(tmp)], seconds, progress))

        whole = s == 0 and e == rend["duration_ms"]
        if whole:  # the whole recording: the original's own streams, untouched (first audio track only)
            _atomic(root() / rel, lambda tmp: _ffmpeg([
                config.FFMPEG, "-nostdin", "-y", "-i", str(source), "-map", "0:v:0",
                *(["-map", "0:a:0"] if rend["has_audio"] else []), "-c", "copy",
                *(["-tag:v", "hvc1"] if _codec(source) == "hevc" else []),
                "-map_metadata", "-1", "-map_chapters", "-1", "-movflags", "+faststart", str(tmp)], seconds, progress))
        hardware, software = _encoders(bool(rend["hdr"]), _mbps(source, rend["duration_ms"]))
        if whole:
            pass
        elif hardware and config.ARCHIVE_ENCODER != "software":
            try:
                cut(hardware)
            except MediaError as exc:
                log.warning("hardware encoder failed; cutting in software: %s", getattr(exc, "detail", exc))
                if notes is not None:
                    notes.append(f"Quick Sync failed ({getattr(exc, 'detail', exc)}); cut in software")
                cut(software)
        else:
            cut(software)
        size = (root() / rel).stat().st_size
        conn.execute("""INSERT INTO clip_exports (rendition_id, start_ms, end_ms, path, bytes, created_at)
                        VALUES (?,?,?,?,?,?) ON CONFLICT (rendition_id, start_ms, end_ms)
                        DO UPDATE SET path=excluded.path, bytes=excluded.bytes""",
                     (rend["id"], s, e, rel, size, now_iso()))
        done = conn.execute("SELECT * FROM clip_exports WHERE rendition_id=? AND start_ms=? AND end_ms=?",
                            (rend["id"], s, e)).fetchone()
    if record:
        conn.execute("INSERT INTO clip_actions (moment_id, action, start_ms, end_ms, created_at) VALUES (?,?,?,?,?)",
                     (moment_id, "exported", s, e, now_iso()))
    conn.commit()
    return {"export_id": done["id"], "url": f"/api/archive/exports/{done['id']}", "bytes": done["bytes"],
            "seconds": round((e - s) / 1000, 1)}


# Cuts the card asked for, run in the background so the card can show progress (POST, then poll). In memory: a
# restart forgets them, and the card just asks again. One cut at a time: the mini PC's encoder is the bottleneck.
_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()
_cut_lock = threading.Lock()
JOB_KEEP_SECONDS = 3600


def _job_view(job: dict) -> dict:
    return {k: job[k] for k in ("id", "state", "progress", "elapsed", "result", "error", "notes")} | {
        "elapsed": round(time.monotonic() - job["t0"], 1)}


def start_export(moment_id: int, start_ms: int | None = None, end_ms: int | None = None, *, connect=None) -> dict:
    """Start cutting this range; poll export_job(id) for {state: waiting|cutting|done|failed, progress 0-1, result}.
    connect: where the cut's own connection comes from (a test's database); a new one by default."""
    job = {"id": uuidlib.uuid4().hex, "state": "waiting", "progress": 0.0, "elapsed": 0, "result": None,
           "error": None, "notes": [], "t0": time.monotonic()}

    def tick(p: float) -> None:
        job["progress"] = round(p, 3)

    def work() -> None:
        try:
            with _cut_lock:
                conn = connect() if connect else db.connect()
                try:
                    job["state"] = "cutting"
                    job["result"] = export(conn, moment_id, start_ms, end_ms, progress=tick, notes=job["notes"])
                    try:
                        prune_exports(conn)
                    except OSError as exc:
                        log.warning("cut cache not tidied: %s", exc)
                finally:
                    if connect is None:
                        conn.close()
            job.update(progress=1.0, state="done")
        except (MediaError, LookupError, ValueError) as exc:
            job.update(state="failed", error=str(exc))
        except Exception:  # noqa: BLE001 - the card shows it; the log has the rest
            log.exception("cut failed")
            job.update(state="failed", error="the cut failed")

    with _jobs_lock:
        old = [k for k, j in _jobs.items() if time.monotonic() - j["t0"] > JOB_KEEP_SECONDS]
        for k in old:
            _jobs.pop(k, None)
        _jobs[job["id"]] = job
    job["thread"] = threading.Thread(target=work, daemon=True, name=f"cut-{moment_id}")
    job["thread"].start()
    return _job_view(job)


def export_job(job_id: str) -> dict | None:
    job = _jobs.get(job_id)
    return _job_view(job) if job else None


def _codec(path: Path) -> str | None:
    out = _run([config.FFPROBE, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=codec_name",
                "-of", "csv=p=0", str(path)])
    return out.stdout.decode().strip() or None


def _mbps(path: Path, duration_ms: int) -> int:
    """The source's overall bitrate, so a cut keeps its quality (a fixed quality level came out at half of it,
    visibly soft). Kept within 8-60 Mbps."""
    return max(8, min(60, round(path.stat().st_size * 8 / max(duration_ms, 1) / 1000)))


def _encoders(hdr: bool, mbps: int) -> tuple[list[str] | None, list[str]]:
    """(Intel Quick Sync, software) encoder arguments at the source's bitrate. HDR stays HDR: HEVC 10-bit with the
    HLG tags (H.264 can't carry it); everything else is H.264. Quick Sync is ~6x faster on the mini PC's N95
    (about 12 s vs 70 s for 7.5 s of 1080p HDR); where there isn't any (the Mac), the try fails at once and
    software takes over."""
    rate = ["-b:v", f"{mbps}M", "-maxrate", f"{round(mbps * 1.5)}M", "-bufsize", f"{mbps * 2}M"]
    if hdr:
        return (["-c:v", "hevc_qsv", "-tag:v", "hvc1", *rate, "-preset", "medium", "-pix_fmt",
                 "p010le", "-color_primaries", "bt2020", "-color_trc", "arib-std-b67", "-colorspace", "bt2020nc"],
                ["-c:v", "libx265", "-tag:v", "hvc1", "-crf", "16", "-preset", "veryfast", "-pix_fmt", "yuv420p10le"])
    return (["-c:v", "h264_qsv", *rate, "-preset", "medium", "-pix_fmt", "nv12", "-profile:v", "high"],
            ["-c:v", "libx264", "-crf", "16", "-preset", "fast", "-pix_fmt", "yuv420p", "-profile:v", "high"])


def prerender(conn, rendition_ids: list[int] | None = None) -> int:
    """Cut the suggested ranges of the moments cards show now (each video's best analysis), so "Save video" on an
    unchanged pick is instant. Not recorded as an export (nobody downloaded anything)."""
    have = {(x["rendition_id"], x["start_ms"], x["end_ms"]) for x in conn.execute(
        "SELECT rendition_id, start_ms, end_ms FROM clip_exports")}
    made = 0
    for m in _current_moments(conn):
        if rendition_ids is not None and m["rendition_id"] not in rendition_ids:
            continue
        if (m["rendition_id"], m["start_ms"], m["end_ms"]) in have:
            continue
        try:
            export(conn, m["id"], record=False)
            made += 1
        except (MediaError, ValueError) as exc:
            log.warning("pre-cut of moment %s skipped: %s", m["id"], exc)
    return made


def prune_exports(conn, keep_days: float = 2, max_gb: float | None = None) -> dict:
    """Exports are a cache (any range is cut again in seconds when asked). Delete the ones that aren't a current
    moment's range (a later analysis replaced it, or you saved a custom range), unless made in the last keep_days;
    then, oldest first, whatever takes the rest over max_gb (ARCHIVE_EXPORT_CACHE_GB), sparing the last hour's."""
    max_gb = config.ARCHIVE_EXPORT_CACHE_GB if max_gb is None else max_gb
    current = {(m["rendition_id"], m["start_ms"], m["end_ms"]) for m in _current_moments(conn)}
    now = datetime.now(timezone.utc)
    cutoff = (now - timedelta(days=keep_days)).replace(microsecond=0).isoformat()
    in_use = (now - timedelta(hours=1)).replace(microsecond=0).isoformat()
    removed, freed = 0, 0

    def drop(x) -> int:
        path = resolve(x["path"])
        size = path.stat().st_size if path is not None else 0
        if path is not None:
            path.unlink()
        conn.execute("DELETE FROM clip_exports WHERE id=?", (x["id"],))
        return size

    kept = []
    for x in conn.execute("SELECT * FROM clip_exports ORDER BY created_at, id").fetchall():
        if (x["rendition_id"], x["start_ms"], x["end_ms"]) in current or x["created_at"] > cutoff:
            kept.append(x)
            continue
        freed += drop(x)
        removed += 1
    total = sum(x["bytes"] or 0 for x in kept)
    for x in kept:  # oldest first
        if total <= max_gb * 1e9:
            break
        if x["created_at"] > in_use:
            continue
        total -= x["bytes"] or 0
        freed += drop(x)
        removed += 1
    conn.commit()
    return {"removed": removed, "freed_gb": round(freed / 1e9, 2), "cache_gb": round(total / 1e9, 2)}


def export_file(conn, export_id: int) -> tuple[Path, str] | None:
    """(file, download name) for a finished export."""
    row = conn.execute("""SELECT x.*, r.uuid FROM clip_exports x JOIN renditions r ON r.id = x.rendition_id
                          WHERE x.id=?""", (export_id,)).fetchone()
    path = resolve(row["path"]) if row else None
    if path is None:
        return None
    f = _clip_facts(conn, row["uuid"])
    label = " ".join(str(x) for x in (f.get("artist") or "concert", f.get("year") or "") if x)
    label = re.sub(r"[^\w .&-]+", "", label).strip() or "concert"
    return path, f"{label} {row['start_ms'] // 1000}-{row['end_ms'] // 1000}s.mp4"


_UUID = re.compile(r"^[0-9A-Fa-f-]{36}$")


def thumb_path(uuid: str) -> Path | None:
    """The small preview image of any Photos item (photo or video), if the Mac sent one."""
    if not _UUID.match(uuid or ""):
        return None
    return resolve(f"thumbs/{uuid.upper()}.jpg")


def import_thumbs(conn, folder: Path | str) -> dict:
    """A folder from scripts/mac/export_thumbs.py: {uuid}.jpg files for items already in the archive."""
    folder = Path(folder)
    body = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    added, skipped = 0, []
    for t in body.get("thumbs", []):
        uuid, name = t.get("uuid") or "", Path(t.get("file") or "").name
        src = folder / name
        if not _UUID.match(uuid) or not src.is_file() or not conn.execute("SELECT 1 FROM media WHERE uuid=?", (uuid,)).fetchone():
            skipped.append(uuid)
            continue
        _atomic(root() / f"thumbs/{uuid.upper()}.jpg", lambda tmp: shutil.copyfile(src, tmp))
        added += 1
    return {"added": added, "skipped": skipped}


def media_file(conn, rendition_id: int, kind: str) -> Path | None:
    col = {"preview": "preview_path", "poster": "poster_path"}[kind]
    row = conn.execute(f"SELECT {col} AS p FROM renditions WHERE id=?", (rendition_id,)).fetchone()
    return resolve(row["p"]) if row else None


# --- CLI ---------------------------------------------------------------------------------------------------------

def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("add", help="register one video file")
    p.add_argument("uuid")
    p.add_argument("file")
    p.add_argument("--version", default="original", choices=VERSIONS)
    p = sub.add_parser("import", help="register a folder exported by scripts/mac/export_clips.py")
    p.add_argument("folder")
    p = sub.add_parser("thumbs", help="add preview images exported by scripts/mac/export_thumbs.py")
    p.add_argument("folder")
    sub.add_parser("status", help="what's ready")
    sub.add_parser("edits", help="Photos ids of the videos you cut yourself (scripts/mac/edits_album.py reads this)")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    with closing(db.connect()) as conn:
        try:
            if args.cmd == "add":
                print(json.dumps(add(conn, args.uuid, args.file, args.version), indent=1))
            elif args.cmd == "import":
                print(json.dumps(import_folder(conn, args.folder), indent=1))
            elif args.cmd == "thumbs":
                print(json.dumps(import_thumbs(conn, args.folder)))
            elif args.cmd == "edits":
                for r in edited_media(conn):
                    print(r["uuid"])
            else:
                n = conn.execute("SELECT COUNT(*) n, COALESCE(SUM(duration_ms), 0) ms FROM renditions").fetchone()
                m = conn.execute("SELECT COUNT(*) FROM moments").fetchone()[0]
                print(f"{n['n']} videos ready ({n['ms'] / 60000:.1f} min), {m} moments. Media folder: {root()}")
        except (MediaError, LookupError, ValueError) as exc:
            sys.exit(f"error: {exc}")


if __name__ == "__main__":
    main()
