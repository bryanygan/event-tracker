"""Import a TikTok analytics export (CSV) into `posts` and `post_metrics`.

What it's for:
- your real numbers next to the videos the tracker suggests (Posts tab, format analytics), and
- your real captions: the archive's daily throwback skips artists you posted recently (from the hashtags), and
  the captions are the style examples for drafting.

Re-importing a newer export adds a new metrics reading to each video (numbers over time) and never duplicates a
post: videos are matched by their link. Columns used: video_url, description, published_at (Unix seconds),
duration ("27s"), views, likes, comments, shares, favorites (= saves).

    .venv\\Scripts\\python -m tracker.tiktok_import data\\archive\\tiktok_export.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import re
from contextlib import closing
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from . import config, db, posts

log = logging.getLogger(__name__)
FORMAT = "imported"  # posts that didn't come from an idea in the tracker


def _int(value) -> int | None:
    try:
        return int(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _seconds(value) -> int | None:
    n = _int(str(value or "").rstrip("s"))
    return n if n and n > 0 else None


def import_rows(conn, rows: list[dict], observed_at: str | None = None) -> dict:
    """Upsert posts by URL and add one metrics reading per post. observed_at: when the export was taken
    (default now)."""
    observed = observed_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    added = readings = skipped = 0
    for r in rows:
        url = (r.get("video_url") or "").strip()
        ts = _int(r.get("published_at"))
        if not url or ts is None:
            skipped += 1
            continue
        posted_at = datetime.fromtimestamp(ts, timezone.utc).isoformat()
        existing = conn.execute("SELECT id FROM posts WHERE url=?", (url,)).fetchone()
        if existing:
            post_id = existing["id"]
        else:
            post_id = posts.create_post(conn, title=(r.get("description") or "").strip() or url, url=url,
                                        posted_at=posted_at, format=FORMAT,
                                        video_style="footage", length_seconds=_seconds(r.get("duration")))
            added += 1
        if conn.execute("SELECT 1 FROM post_metrics WHERE post_id=? AND observed_at=?", (post_id, observed)).fetchone():
            continue
        values = {"views": _int(r.get("views")), "likes": _int(r.get("likes")), "comments": _int(r.get("comments")),
                  "shares": _int(r.get("shares")), "saves": _int(r.get("favorites"))}
        if any(v is not None for v in values.values()) and observed >= posted_at:
            mid = posts.add_metrics(conn, post_id, observed_at=observed, notes="TikTok export", **values)
            conn.execute("UPDATE post_metrics SET source='tiktok_export' WHERE id=?", (mid,))
            readings += 1
    conn.commit()
    return {"posts_added": added, "metrics_added": readings, "skipped": skipped}


def observed_from_name(path) -> str | None:
    """The export's own timestamp: "account_20261215_173742.csv" is Dec 15 2026, 5:37:42 PM local time."""
    m = re.search(r"_(\d{8})_(\d{6})\.csv$", str(path))
    if not m:
        return None
    local = datetime.strptime(m.group(1) + m.group(2), "%Y%m%d%H%M%S").replace(tzinfo=ZoneInfo(config.TIMEZONE))
    return local.astimezone(timezone.utc).isoformat()


def read_csv(path) -> list[dict]:
    with open(path, encoding="utf-8-sig", newline="") as f:  # utf-8-sig: the export starts with a BOM
        return list(csv.DictReader(f))


def main(argv=None) -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    ap = argparse.ArgumentParser(prog="python -m tracker.tiktok_import", description=__doc__.splitlines()[0])
    ap.add_argument("csv")
    ap.add_argument("--observed-at", help="when the export was downloaded (ISO); default: the time in the file's "
                    "name, else now")
    args = ap.parse_args(argv)
    with closing(db.connect()) as conn:
        observed = args.observed_at or observed_from_name(args.csv)
        print(json.dumps(import_rows(conn, read_csv(args.csv), observed), indent=1))


if __name__ == "__main__":
    main()
