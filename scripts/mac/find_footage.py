"""Look through the whole Photos library for footage from concert nights, not just the concert album. Run in Terminal
on the Mac (Photos access). Nothing in Photos changes and nothing leaves the Mac.

    ~/osxphotos-venv/bin/python scripts/mac/find_footage.py            # everything
    ~/osxphotos-venv/bin/python scripts/mac/find_footage.py --list     # only the list: no downloads, about a minute

It reads data/archive/find/plan.json: {"nights": [{"show", "from", "to", "lat", "lon"}], "look_at": [photos ids]}, times
as local wall-clock. It writes to the same folder (all git-ignored):

    library.json      every photo, video, Live Photo and screen recording from those nights, hidden and recently deleted
                      ones included, with how it got into Photos (camera, Messages, another app). Also "Shared with You",
                      and video files from those nights in Messages, Movies, Downloads, Desktop and Documents
    look/<id>.mp4     a small copy of each video worth checking, .jpg for a photo

A video that's only in iCloud is downloaded, shrunk, and the download deleted, one at a time. Stop with Ctrl-C and run
it again any time: it carries on where it was.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from export_clips import export_one, osxphotos  # noqa: E402

FOLDER = Path(__file__).resolve().parents[2] / "data" / "archive" / "find"
FREE_GB = 6         # stop before the Mac gets this full
NEAR_METERS = 1500  # a photo with a location further than this from the venue is something else
LONGEST = 300       # seconds of a new video to keep in its small copy
SHARED_WITH_YOU = Path.home() / "Library/Photos/Libraries/Syndication.photoslibrary"
FILE_PLACES = ("Library/Messages/Attachments", "Movies", "Downloads", "Desktop", "Documents")


def meters(a, b) -> float:
    return math.hypot((a[0] - b[0]) * 111_000, (a[1] - b[1]) * 111_000 * math.cos(math.radians(a[0])))


def safe(get, default=None):
    """Some properties fail on some libraries or Photos versions: a missing detail never stops the search."""
    try:
        return get()
    except Exception:
        return default


def night_of(photo, nights):
    when = photo.date.replace(tzinfo=None)  # wall-clock where it was taken
    where = photo.location if photo.location and photo.location[0] is not None else None
    for n in nights:
        if n["from"] <= when <= n["to"] and (not where or n["lat"] is None
                                             or meters(where, (n["lat"], n["lon"])) <= NEAR_METERS):
            return n
    return None


def row(photo, show: int) -> dict:
    where = photo.location or (None, None)
    return {"uuid": photo.uuid, "show": show, "filename": photo.original_filename,
            "taken_local": photo.date.replace(tzinfo=None).isoformat(timespec="seconds"),
            "kind": "video" if photo.ismovie else "photo", "live": bool(safe(lambda: photo.live_photo)),
            "seconds": safe(lambda: round(float(photo.exif_info.duration), 1)) if photo.ismovie else None,
            "width": photo.width, "height": photo.height, "lat": where[0], "lon": where[1],
            "hidden": photo.hidden, "deleted": photo.intrash, "favorite": photo.favorite,
            "screen_recording": bool(safe(lambda: photo.screen_recording)), "screenshot": bool(photo.screenshot),
            "shared": bool(safe(lambda: photo.shared)), "from_app": safe(lambda: photo.imported_by[0]),
            "saved_at": safe(lambda: photo.date_added.isoformat()), "albums": safe(lambda: photo.albums, []),
            "labels": safe(lambda: photo.labels, []), "caption": photo.description,
            "bytes": safe(lambda: photo.original_filesize), "in_icloud_only": bool(photo.ismissing)}


def loose_files(nights) -> list[dict]:
    """Video files outside Photos whose own recording time falls on one of those nights (a message's date says when it
    was sent, so it's not used)."""
    first = min(n["from"] for n in nights).timestamp()
    out = []
    for place in FILE_PLACES:
        for p in (Path.home() / place).rglob("*"):
            if p.suffix.lower() not in (".mov", ".mp4", ".m4v") or "event-tracker" in p.parts \
                    or safe(lambda: p.stat().st_mtime, 0) < first or safe(lambda: p.stat().st_blocks, 0) == 0:
                continue  # (no blocks: the file itself is only in iCloud)
            probe = safe(lambda: json.loads(subprocess.run(
                ["ffprobe", "-v", "error", "-print_format", "json", "-show_format", str(p)], capture_output=True,
                timeout=30).stdout)["format"], {})
            tags = probe.get("tags", {})
            made = tags.get("com.apple.quicktime.creationdate") or tags.get("creation_time")
            when = safe(lambda: datetime.fromisoformat(made.replace("Z", "+00:00")).astimezone().replace(tzinfo=None))
            n = when and next((n for n in nights if n["from"] <= when <= n["to"]), None)
            if n:
                out.append({"uuid": "file-" + hashlib.sha1(str(p).encode()).hexdigest()[:12], "show": n["show"],
                            "filename": p.name, "path": str(p), "taken_local": when.isoformat(timespec="seconds"),
                            "kind": "video", "seconds": safe(lambda: round(float(probe["duration"]), 1)),
                            "from_app": place, "bytes": p.stat().st_size})
    return out


def small_video(src, to: Path) -> None:
    part = to.with_suffix(".part.mp4")
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-hwaccel", "videotoolbox", "-i", str(src), "-t",
                    str(LONGEST), "-vf", "scale=540:540:force_original_aspect_ratio=increase:force_divisible_by=2,"
                    "fps=30,format=yuv420p", "-c:v", "h264_videotoolbox", "-b:v", "1500k", "-c:a", "aac", "-b:a",
                    "128k", "-map_metadata", "-1", str(part)], check=True, timeout=900)
    part.replace(to)


def shrink(photo, to: Path) -> None:
    """A small copy to look at. The full-size export only lives in a temporary folder."""
    with tempfile.TemporaryDirectory(dir=FOLDER) as tmp:
        if photo.ismovie:
            small_video(Path(tmp) / export_one(photo, "original", Path(tmp), download=True)["file"], to)
            return
        ready = [p for p in safe(lambda: photo.path_derivatives, []) or [] if str(p).lower().endswith((".jpeg", ".jpg"))]
        src = ready[0] if ready else str(Path(tmp) / export_one(photo, "original", Path(tmp), download=True)["file"])
        subprocess.run(["sips", "-s", "format", "jpeg", "-Z", "1200", str(src), "--out", str(to)], check=True,
                       capture_output=True, timeout=120)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--list", action="store_true", help="only write the list, make no copies")
    args = ap.parse_args(argv)
    plan = json.loads((FOLDER / "plan.json").read_text(encoding="utf-8"))
    nights = [{**n, "from": datetime.fromisoformat(n["from"]), "to": datetime.fromisoformat(n["to"])}
              for n in plan["nights"]]
    print("Reading the Photos library (up to a minute)...", flush=True)
    library = osxphotos.PhotosDB()
    everything = {p.uuid: p for p in [*library.photos(intrash=True), *library.photos()]}
    if SHARED_WITH_YOU.exists():
        shared = safe(lambda: osxphotos.PhotosDB(dbfile=str(SHARED_WITH_YOU)).photos(), [])
        everything = {**{p.uuid: p for p in shared}, **everything}
    rows = {u: row(p, n["show"]) for u, p in everything.items() if (n := night_of(p, nights))}
    print("Checking Messages and video files outside Photos...", flush=True)
    files = {f["uuid"]: f for f in loose_files(nights)}
    (FOLDER / "library.json").write_text(json.dumps([*rows.values(), *files.values()], indent=1), encoding="utf-8")
    known = set(plan["known"])
    new = [u for u, r in rows.items() if u not in known]
    print(f"{len(rows)} items from {len(nights)} nights; {len(new)} aren't in the concert album. "
          f"{len(files)} video files outside Photos.")
    if args.list:
        return

    look = FOLDER / "look"
    look.mkdir(exist_ok=True)
    order = [*[u for u in plan["look_at"] if u in everything], *[u for u in new if not rows[u]["screenshot"]]]
    todo = [u for u in dict.fromkeys(order)
            if not (look / f"{u}{'.mp4' if everything[u].ismovie else '.jpg'}").exists()]
    for u, f in files.items():
        if not (look / f"{u}.mp4").exists():
            safe(lambda: small_video(f["path"], look / f"{u}.mp4"))
    print(f"{len(todo)} to copy small. Ctrl-C stops; running this again carries on.")
    failed = []
    for i, u in enumerate(todo, 1):
        if shutil.disk_usage(FOLDER).free < FREE_GB * 1e9:
            sys.exit(f"Stopped: the Mac has less than {FREE_GB} GB free. Free some space and run this again.")
        photo = everything[u]
        try:
            shrink(photo, look / f"{u}{'.mp4' if photo.ismovie else '.jpg'}")
            print(f"  {i} of {len(todo)}  {photo.original_filename}", flush=True)
        except Exception as exc:  # one bad item never stops the rest
            failed.append({"uuid": u, "error": f"{type(exc).__name__}: {exc}"[:300]})
            print(f"  {i} of {len(todo)}  {photo.original_filename}  skipped ({type(exc).__name__})", flush=True)
    (FOLDER / "failed.json").write_text(json.dumps(failed, indent=1), encoding="utf-8")
    print(f"Done: {len(todo) - len(failed)} copied, {len(failed)} skipped.")


if __name__ == "__main__":
    main()
