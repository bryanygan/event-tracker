"""Export specific videos from Photos for Post from Archive (tracker/clips.py). Run this on the Mac, not the PC.

Given Photos ids (uuids), writes each video's original and, when it was edited in Photos, the edit as Photos
renders it (an edit has its own timeline, so it's a separate file), plus manifest.json with a sha256 per file.
Videos only in iCloud are downloaded through Photos first (--download); nothing in Photos changes.

    ~/osxphotos-venv/bin/python export_clips.py --out ~/clips-batch --download UUID [UUID ...]
    ~/osxphotos-venv/bin/python export_clips.py --out ~/clips-batch --download --uuids-file pilot.txt

Then copy the folder to the PC's data/archive/incoming/ and run
`python -m tracker.clips import data/archive/incoming/<folder>` there. Each item is independent: a failure is
listed in the manifest's "failed" and the rest still go. Re-running skips files already in the folder.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

try:
    import osxphotos
    from osxphotos import ExportOptions, PhotoExporter
except ImportError:
    sys.exit("osxphotos isn't installed in this Python. See the setup lines in export_manifest.py.")


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def export_one(photo, version: str, out: Path, download: bool) -> dict:
    """One rendition. Returns its manifest entry (with timing and whether it came from iCloud)."""
    ext = Path(photo.original_filename).suffix.lower() or ".mov"
    name = f"{photo.uuid}_{version}{ext if version == 'original' else '.mov'}"
    done = out / name
    started = time.monotonic()
    from_cloud = bool(photo.ismissing) if version == "original" else not photo.path_edited
    if not done.exists():
        if from_cloud and not download:
            raise RuntimeError("only in iCloud (run with --download)")
        def attempt(via_photokit: bool):
            # PhotoKit only when Photos must download it: for a file already on the Mac it can hand back nothing
            # after a long wait, while a plain copy takes a second.
            options = ExportOptions(edited=version == "edited", download_missing=via_photokit,
                                    use_photokit=via_photokit, overwrite=True, timeout=300)
            # osxphotos uses the filename exactly as given, extension included
            results = PhotoExporter(photo).export(str(out), filename=name, options=options)
            return results, [Path(f) for f in results.exported if Path(f).is_file()]

        results, files = attempt(download and from_cloud)
        if not files and from_cloud and not photo.ismissing:  # it came down after all: copy it directly
            results, files = attempt(False)
        if not files:
            errors = getattr(results, "error", None) or "nothing exported"
            raise RuntimeError(f"export failed: {errors}")
        if files[0] != done:
            files[0].replace(done)
    return {"uuid": photo.uuid, "version": version, "file": name, "sha256": sha256(done),
            "bytes": done.stat().st_size, "from_icloud": from_cloud,
            "seconds": round(time.monotonic() - started, 1)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("uuids", nargs="*")
    ap.add_argument("--uuids-file", help="one uuid per line")
    ap.add_argument("--out", required=True)
    ap.add_argument("--download", action="store_true", help="download videos that are only in iCloud")
    ap.add_argument("--originals-only", action="store_true", help="skip Photos edits")
    ap.add_argument("--library", help="path to a .photoslibrary other than the system library")
    args = ap.parse_args(argv)
    uuids = list(args.uuids)
    if args.uuids_file:
        uuids += [line.strip() for line in open(args.uuids_file) if line.strip() and not line.startswith("#")]
    if not uuids:
        sys.exit("no uuids given")
    out = Path(args.out).expanduser()
    out.mkdir(parents=True, exist_ok=True)

    photosdb = osxphotos.PhotosDB(dbfile=args.library) if args.library else osxphotos.PhotosDB()
    items, failed = [], []
    for uuid in dict.fromkeys(uuids):
        photo = photosdb.get_photo(uuid)
        if photo is None or not photo.ismovie or photo.intrash:
            failed.append({"uuid": uuid, "error": "not a video in this library"})
            continue
        versions = ["original"] + (["edited"] if photo.hasadjustments and not args.originals_only else [])
        for version in versions:
            try:
                entry = export_one(photo, version, out, args.download)
                items.append(entry)
                print(f"{uuid[:8]} {version}: {entry['bytes'] / 1e6:.1f} MB in {entry['seconds']}s"
                      f"{' (from iCloud)' if entry['from_icloud'] else ''}")
            except Exception as exc:  # one bad item never stops the batch
                failed.append({"uuid": uuid, "version": version, "error": str(exc)[:300]})
                print(f"{uuid[:8]} {version}: FAILED {exc}")
    manifest = {"exported_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
                "osxphotos_version": getattr(osxphotos, "__version__", None), "items": items, "failed": failed}
    tmp = out / "manifest.json.part"
    tmp.write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    tmp.replace(out / "manifest.json")
    print(f"{len(items)} files ready in {out}, {len(failed)} failed.")


if __name__ == "__main__":
    main()
