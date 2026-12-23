"""One file that says what every concert video is, to hand to another tool or AI agent along with the videos.

    .venv\\Scripts\\python -m tracker.catalog_export              # data/archive/concert_videos.json and .csv
    .venv\\Scripts\\python -m tracker.catalog_export --edits      # only the videos you cut yourself

Private: it lists your concerts, so it stays in data/archive (git-ignored). Left out on purpose: GPS, your notes and
ratings, file paths on this PC. Anything uncertain says so ("suggested", "probably") instead of reading as a fact.
"""
from __future__ import annotations

import argparse
import csv
import json
from contextlib import closing
from pathlib import Path

from . import clips, config, db, post_match, song_insights
from .store import now_iso

READ_ME = {
    "what": "Every video in my concert album and the show it was filmed at. videos[].show points into shows.",
    "matching_a_file": "Match on filename (ignore the extension) AND recorded_at (local time) AND length. iPhone names "
                       "repeat, and a trimmed copy often shares its original's name and start time: length tells them apart. "
                       "photos_id is Apple Photos' id, the surest match when you have it.",
    "seconds": "The recording's length. edited_seconds is the length after an edit in Photos (null: not measured yet).",
    "my_cut": "edited: I edited it in Photos. trimmed_copy: a shorter copy I saved from trimmed_from. null: raw recording. "
              "My cuts are usually the ones worth posting.",
    "artist": "Who is on stage, confirmed. null means not confirmed, usually a night with several acts: the show's lineup "
              "says who played, so ask me instead of picking one.",
    "artist_guess": "Only when artist is null: whose song was recognised in the video. Likely, but check with me before posting.",
    "song": "confirmed: I checked it. suggested: song recognition's guess, so don't name it in a post until I confirm it.",
    "moments": "Good parts, in seconds from the start of the file named by moments_of (original or edited).",
    "posted": "TikToks made from it. yes: found by comparing the videos; from and to are the seconds of the recording that "
              "were posted (null: all of it). probably and might: guessed from artist, date and length. No entry doesn't "
              "mean unposted.",
    "rules": "Use only facts in this file. Never claim sold out, first time, best ever or a surprise guest unless it's here.",
}
COLUMNS = ("filename", "photos_id", "recorded_at", "seconds", "edited_seconds", "my_cut", "artist", "artist_guess",
           "also_in_it", "role", "date", "venue", "city", "tour", "lineup", "song", "song_artist", "song_status", "summary",
           "posted", "posted_url")


def build(conn, only_edits: bool = False) -> dict:
    acts: dict[int, list] = {}
    for a in conn.execute("SELECT * FROM show_acts ORDER BY show_id, position"):
        acts.setdefault(a["show_id"], []).append(a)
    cuts = {r["uuid"]: r for r in clips.edited_media(conn)}
    posted = post_match.matches(conn)
    renditions: dict[str, dict] = {}
    for r in conn.execute("SELECT * FROM renditions"):
        renditions.setdefault(r["uuid"], {})[r["version"]] = r
    songs = {(s["rendition_id"], s["fingerprint"]): s for s in conn.execute(
        "SELECT * FROM clip_songs WHERE title IS NOT NULL AND status IN ('confirmed', 'suggested')")}
    summaries = {(a["rendition_id"], a["fingerprint"]): a for a in conn.execute(
        "SELECT * FROM analyses WHERE provider='gemini' AND status='ready' ORDER BY version")}
    moments: dict[tuple, list] = {}
    for m in conn.execute("SELECT * FROM moments WHERE origin='gemini' ORDER BY start_ms"):
        moments.setdefault((m["rendition_id"], m["fingerprint"]), []).append(
            {"from": m["start_ms"] / 1000, "to": m["end_ms"] / 1000, "why": m["reason"],
             "tags": json.loads(m["tags"] or "[]")})
    videos, shows = [], {}
    for m in conn.execute("SELECT * FROM media WHERE kind='video' AND removed=0 ORDER BY taken_at, uuid"):
        if only_edits and m["uuid"] not in cuts:
            continue
        f = clips._clip_facts(conn, m["uuid"])
        if f["verified"] and f["show_id"] not in shows:
            shows[f["show_id"]] = {
                "date": f["show_date"], "venue": f["venue"], "city": f["city"],
                "lineup": [{"artist": a["artist"], "role": a["role"] or ("headliner" if a["position"] == 0 else "opener"),
                            "tour": a["tour"], "setlist": json.loads(a["songs"] or "[]"),
                            "setlist_source": a["setlistfm_url"]} for a in acts.get(f["show_id"], [])]}
        files = renditions.get(m["uuid"], {})
        # an edited video is its edit; the untouched original only stands in for a raw recording
        main = files.get("edited") or (None if m["edited"] else files.get("original"))
        k = (main["id"], main["fingerprint"]) if main else None
        song, about = songs.get(k), summaries.get(k)
        sure = song is not None and song["status"] == "confirmed"
        videos.append({
            "filename": m["filename"], "photos_id": m["uuid"], "recorded_at": m["taken_local"],
            "seconds": round(m["duration"], 1) if m["duration"] else None,
            "edited_seconds": round(files["edited"]["duration_ms"] / 1000, 1) if "edited" in files else None,
            "my_cut": None if m["uuid"] not in cuts else "edited" if m["edited"] else "trimmed_copy",
            "trimmed_from": m["duplicate_of"], "favorite": bool(m["favorite"]),
            "show": f.get("show_id"), "artist": f.get("artist"), "role": f.get("role"),
            "artist_guess": song["act"] if song and not f.get("artist") else None,
            "also_in_it": f.get("with") or [], "tour": f.get("tour"),
            "song": song and {"title": song["title"], "artist": song["artist"], "status": song["status"],
                              "relation": song["relation"]},
            "song_facts": (song_insights.for_clip(conn, main["id"]) or None) if sure else None,
            "summary": about["summary"] if about else None,
            "moments": moments.get(k, []), "moments_of": main["version"] if main else None,
            "posted": [{"how_sure": "yes" if p["exact"] else "probably" if p["sure"] else "might",
                        "from": p.get("start"), "to": p.get("end"), "posted_at": p["posted_at"], "url": p["url"],
                        "caption": p["caption"], "views": p["views"]} for p in posted.get(m["uuid"], [])]})
    return {"read_me": READ_ME, "made_at": now_iso(), "videos": videos, "shows": {str(k): v for k, v in shows.items()}}


def rows(data: dict) -> list[dict]:
    """The same videos flat, one line each, for a spreadsheet."""
    out = []
    for v in data["videos"]:
        s, song, p = data["shows"].get(str(v["show"]), {}), v["song"] or {}, (v["posted"] or [{}])[0]
        out.append({**{c: v.get(c) for c in COLUMNS}, "also_in_it": "; ".join(v["also_in_it"]), "date": s.get("date"),
                    "venue": s.get("venue"), "city": s.get("city"),
                    "lineup": "; ".join(a["artist"] for a in s.get("lineup", [])), "song": song.get("title"),
                    "song_artist": song.get("artist"), "song_status": song.get("status"),
                    "posted": p.get("how_sure"), "posted_url": p.get("url")})
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--edits", action="store_true", help="only the videos you cut yourself")
    ap.add_argument("--out", help="where to write the .json (the .csv goes next to it)")
    args = ap.parse_args(argv)
    out = Path(args.out or config.DATA_DIR / "archive" / ("concert_edits.json" if args.edits else "concert_videos.json"))
    with closing(db.connect()) as conn:
        data = build(conn, args.edits)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    with open(out.with_suffix(".csv"), "w", encoding="utf-8-sig", newline="") as f:  # the BOM: Excel reads it as UTF-8
        w = csv.DictWriter(f, COLUMNS)
        w.writeheader()
        w.writerows(rows(data))
    v = data["videos"]
    print(json.dumps({"videos": len(v), "shows": len(data["shows"]), "cuts": sum(bool(x["my_cut"]) for x in v),
                      "artist_known": sum(bool(x["artist"]) for x in v), "artist_guessed": sum(bool(x["artist_guess"]) for x in v),
                      "songs": sum(bool(x["song"]) for x in v),
                      "posted": sum(bool(x["posted"]) for x in v), "file": out.name}))


if __name__ == "__main__":
    main()
