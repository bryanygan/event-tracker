"""Put the concert videos you cut yourself in their own Photos album, which iCloud syncs to your phone.

Run in Terminal on the Mac (macOS asks once whether Terminal may control Photos: allow it):

    ~/osxphotos-venv/bin/python scripts/mac/edits_album.py --dry-run   # just count
    ~/osxphotos-venv/bin/python scripts/mac/edits_album.py             # make or update "Concert edits"

    ~/osxphotos-venv/bin/python scripts/mac/edits_album.py --ids FILE --album NAME   # any list of photos ids

The PC says which videos they are (tracker.clips edits): edited in Photos, or a shorter copy saved from a longer
recording. An album only points at videos, so nothing is copied or re-encoded: full quality, no extra space. This
only ever adds. Run it again after new cuts reach the PC; videos already in the album are left alone.
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys

PC_DIR = r"C:\Users\Admin\Documents\events-tracker"
UUID = re.compile(r"^[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}$")


def cuts() -> list[str]:
    out = subprocess.run(["ssh", "minipc", rf"cd /d {PC_DIR} && .venv\Scripts\python -m tracker.clips edits"],
                         capture_output=True, text=True, timeout=120)
    ids = [line.strip() for line in out.stdout.splitlines() if UUID.match(line.strip())]
    if out.returncode or not ids:
        sys.exit(f"The PC didn't return any cuts (exit {out.returncode}). Is it on and reachable?")
    return ids


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--album", default="Concert edits")
    ap.add_argument("--ids", help="a file with one photos id per line, instead of your cuts (with --album)")
    ap.add_argument("--dry-run", action="store_true", help="count, change nothing")
    args = ap.parse_args(argv)
    if args.ids and args.album == "Concert edits":
        ap.error("--ids needs its own --album name")
    if args.ids:
        with open(args.ids, encoding="utf-8") as f:
            ids = [line.strip() for line in f if UUID.match(line.strip())]
        print(f"{len(ids)} in the list.")
    else:
        ids = cuts()
        print(f"{len(ids)} videos you cut yourself.")
    if args.dry_run:
        return

    import photoscript  # opens Photos: only when there's something to add
    library = photoscript.PhotosLibrary()
    album = library.album(args.album)
    have = {p.uuid.upper() for p in album.photos()} if album else set()
    todo = [u for u in ids if u.upper() not in have]
    if not todo:
        print(f'"{args.album}" already has all of them.')
        return
    print(f"Finding {len(todo)} in Photos (a minute or so)...", flush=True)
    found, missing = [], []
    for u in todo:
        try:
            found.append(photoscript.Photo(u))
        except ValueError:  # deleted from Photos since the last album export
            missing.append(u)
    if not found:
        sys.exit("None of them are in this Photos library, so no album was made.")
    album = album or library.create_album(args.album)
    for i in range(0, len(found), 25):
        album.add(found[i:i + 25])
        print(f"  {min(i + 25, len(found))} of {len(found)}", flush=True)
    now = {p.uuid.upper() for p in album.photos()}
    failed = [p.uuid for p in found if p.uuid.upper() not in now]
    print(f'"{args.album}" now has {len(now)} videos ({len(found) - len(failed)} added'
          + (f", {len(missing)} no longer in Photos" if missing else "")
          + (f", {len(failed)} Photos didn't add: run this again" if failed else "") + ").")


if __name__ == "__main__":
    main()
