"""Small preview images of chosen Photos items, for My shows (e.g. the "Probably not shows" section). Run on the Mac.

Uses the thumbnails Photos already keeps on the Mac, so nothing is downloaded from iCloud and nothing in Photos
changes. Each is re-encoded to 480 px with all metadata (location included) stripped.

    ~/osxphotos-venv/bin/python export_thumbs.py --out ~/thumbs UUID [UUID ...]
    ~/osxphotos-venv/bin/python export_thumbs.py --out ~/thumbs --uuids-file tiny.txt

Then copy the folder to the PC's data/archive/incoming/ and run `python -m tracker.clips thumbs <folder>` there.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

try:
    import osxphotos
except ImportError:
    sys.exit("osxphotos isn't installed in this Python. See the setup lines in export_manifest.py.")


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("uuids", nargs="*")
    ap.add_argument("--uuids-file")
    ap.add_argument("--out", required=True)
    args = ap.parse_args(argv)
    uuids = list(args.uuids)
    if args.uuids_file:
        uuids += [line.strip() for line in open(args.uuids_file) if line.strip() and not line.startswith("#")]
    out = Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    photosdb = osxphotos.PhotosDB()
    done, failed = [], []
    for uuid in dict.fromkeys(uuids):
        photo = photosdb.get_photo(uuid)
        derivatives = photo.path_derivatives if photo else []
        if not derivatives:
            failed.append({"uuid": uuid, "error": "no local thumbnail"})
            continue
        dest = out / f"{uuid}.jpg"
        r = subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", derivatives[0], "-frames:v", "1",
                            "-vf", "scale='if(gt(iw,ih),480,-2)':'if(gt(iw,ih),-2,480)'", "-map_metadata", "-1",
                            "-q:v", "4", str(dest)], capture_output=True, text=True)
        if r.returncode:
            failed.append({"uuid": uuid, "error": r.stderr[-200:]})
        else:
            done.append({"uuid": uuid, "file": dest.name})
    (out / "manifest.json").write_text(json.dumps({"thumbs": done, "failed": failed}, indent=1), encoding="utf-8")
    print(f"{len(done)} thumbnails in {out}, {len(failed)} failed")


if __name__ == "__main__":
    main()
