"""Export your concert album's metadata for tracker/archive.py. Run this on the Mac, not the PC.

It reads the Photos library's database through osxphotos. Nothing is downloaded from iCloud and nothing in
Photos changes, so it takes seconds even when most of the videos only live in iCloud.

One-time setup (Terminal):
    python3 -m venv ~/osxphotos-venv
    ~/osxphotos-venv/bin/pip install osxphotos

Each export:
    ~/osxphotos-venv/bin/python export_manifest.py --album allconcerts --out concerts_manifest.json

The first run may ask for Full Disk Access for Terminal (System Settings > Privacy & Security), because the
Photos library is protected. Copy the JSON to the PC's event-tracker/data/archive/ folder, then run
`python -m tracker.archive ingest data/archive/concerts_manifest.json` there.

Each item's `uuid` is Apple's id for the photo or video. It stays the same across exports, so re-exporting after
you add clips keeps everything you've already confirmed on the PC.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone

try:
    import osxphotos
except ImportError:
    sys.exit("osxphotos isn't installed in this Python. See the setup lines at the top of this file.")


def _place(photo) -> dict:
    """Apple's own reverse-geocoded place for the item (often the venue or the block it's on)."""
    out = {"place": None, "city": None, "state": None, "country": None}
    try:
        place = photo.place
        if place is None:
            return out
        out["place"] = place.name
        addr = place.address
        out["city"] = getattr(addr, "city", None)
        out["state"] = getattr(addr, "state_province", None)
        out["country"] = getattr(addr, "iso_country_code", None)
    except Exception:  # older libraries or items Apple never geocoded
        pass
    return out


def _duration(photo) -> float | None:
    try:
        exif = photo.exif_info
        return round(float(exif.duration), 2) if exif and exif.duration else None
    except Exception:
        return None


def item(photo) -> dict:
    lat, lon = photo.location if photo.location else (None, None)
    return {
        "uuid": photo.uuid,
        "filename": photo.original_filename,
        "kind": "video" if photo.ismovie else "photo",
        "taken_at": photo.date.isoformat(),          # with the UTC offset where it was taken
        "lat": lat,
        "lon": lon,
        **_place(photo),
        "duration": _duration(photo),
        "width": photo.width,
        "height": photo.height,
        "edited": bool(photo.hasadjustments),        # trimmed or otherwise edited inside Photos
        "cloud_only": bool(photo.ismissing),         # the original isn't on this Mac yet
        "bytes": photo.original_filesize,
        "favorite": bool(photo.favorite),
        "labels": list(photo.labels or []),          # Apple's own image labels, e.g. "Concert", "Crowd"
        "albums": list(photo.albums or []),
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--album", action="append", required=True,
                    help='Photos album to export, e.g. allconcerts (repeat for several albums)')
    ap.add_argument("--out", default="concerts_manifest.json")
    ap.add_argument("--library", help="path to a .photoslibrary other than the system library")
    args = ap.parse_args(argv)

    photosdb = osxphotos.PhotosDB(dbfile=args.library) if args.library else osxphotos.PhotosDB()
    # Photos keeps album names exactly as typed, trailing spaces included ("allconcerts "), so match loosely:
    # same name once spaces at the ends and capitals are ignored.
    by_loose = {a.strip().casefold(): a for a in photosdb.albums}
    albums = [by_loose.get(a.strip().casefold()) for a in args.album]
    missing = [a for a, real in zip(args.album, albums) if real is None]
    if missing:
        sys.exit(f"No album named {missing}. Albums in this library: {sorted(photosdb.albums)}")

    photos = [p for p in photosdb.photos(albums=albums) if not p.intrash]
    items = sorted((item(p) for p in photos), key=lambda i: i["taken_at"])
    manifest = {
        "exported_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "albums": albums,
        "osxphotos_version": getattr(osxphotos, "__version__", None),
        "items": items,
    }
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=1)

    videos = sum(1 for i in items if i["kind"] == "video")
    located = sum(1 for i in items if i["lat"] is not None)
    cloud = sum(1 for i in items if i["cloud_only"])
    print(f"Wrote {len(items)} items to {args.out}: {videos} videos, {len(items) - videos} photos; "
          f"{located} with a location; {cloud} only in iCloud (fine, nothing is downloaded).")


if __name__ == "__main__":
    main()
