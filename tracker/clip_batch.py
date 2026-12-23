"""One batch from the Mac, start to finish, on the PC: import, Gemini moments, clip lines, pre-cuts, then delete the
batch folder's copies once each file is safely in the media folder. Safe to run again after an interruption (each
step skips what's done). Progress goes to data/archive/incoming/<batch>.log, which scripts/mac/batch.sh watches;
its last line is "DONE {...}" or "FAILED ...".

    .venv\\Scripts\\python -m tracker.clip_batch pick 100             # the next videos to export (uuid lines)
    .venv\\Scripts\\python -m tracker.clip_batch run data\\archive\\incoming\\batch3     # here, in this window
    .venv\\Scripts\\python -m tracker.clip_batch start data\\archive\\incoming\\batch3   # detached: outlives SSH
    .venv\\Scripts\\python -m tracker.clip_batch prune data\\archive\\incoming\\pilot
    .venv\\Scripts\\python -m tracker.clip_batch tidy                # delete cached cuts no card shows any more
"""
from __future__ import annotations

import argparse
import json
import logging
import os
import shutil
import subprocess
import sys
import traceback
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from . import analysis, clip_writer, clips, config, db, gemini

log = logging.getLogger(__name__)
LOCK_WAIT_SECONDS = 600  # the daily pipeline can hold the database for minutes; a batch waits instead of failing


def pick(conn, n: int = 100) -> tuple[list[dict], dict]:
    """The next videos worth importing: on confirmed nights, not imported yet, not an exact copy of another (a trim
    is kept: it's its own edit). Your own cuts go first (edited in Photos, or a saved trim: the My edits tab), then
    favorites and the longest, taking turns across nights so one show doesn't fill the batch. Returns (picked, summary)."""
    rows = conn.execute("""
        SELECT m.uuid, m.duration, m.favorite, m.edited, m.duplicate_of, m.bytes, s.id AS show_id, s.show_date
        FROM media m JOIN shows s ON s.id = m.show_id AND s.status = 'confirmed'
        WHERE m.kind = 'video' AND m.removed = 0 AND COALESCE(m.duration, 0) >= 5
          AND m.uuid NOT IN (SELECT uuid FROM renditions)""").fetchall()
    length = {r["uuid"]: r["duration"] for r in conn.execute("SELECT uuid, duration FROM media")}
    rows = [r for r in rows if not (r["duplicate_of"] and abs((length.get(r["duplicate_of"]) or 0) - r["duration"])
                                    < config.ARCHIVE_EXACT_COPY_SECONDS)]
    picked: list[dict] = []
    for cuts in (True, False):
        by_show = defaultdict(list)
        for r in sorted(rows, key=lambda r: (-r["favorite"], -r["duration"])):
            if bool(r["edited"] or r["duplicate_of"]) == cuts:
                by_show[r["show_id"]].append(dict(r))
        order = sorted(by_show, key=lambda s: (-by_show[s][0]["favorite"], -by_show[s][0]["duration"]))
        while len(picked) < n and any(by_show.values()):
            for s in order:
                if by_show[s] and len(picked) < n:
                    picked.append(by_show[s].pop(0))
    summary = {"picked": len(picked), "available": len(rows), "nights": len({r["show_id"] for r in picked}),
               "favorites": sum(r["favorite"] for r in picked), "edited": sum(bool(r["edited"] or r["duplicate_of"]) for r in picked),
               "minutes": round(sum(r["duration"] for r in picked) / 60), "gb": round(sum(r["bytes"] or 0 for r in picked) / 1e9, 1)}
    return picked, summary


def _items(folder: Path) -> list[dict]:
    return json.loads((folder / "manifest.json").read_text(encoding="utf-8")).get("items", [])


def rendition_ids(conn, folder: Path) -> list[int]:
    """The renditions this batch's files became (whether added now or by an earlier, interrupted run)."""
    out = []
    for it in _items(folder):
        row = conn.execute("SELECT id FROM renditions WHERE uuid=? AND version=? AND fingerprint=?",
                           (it.get("uuid"), it.get("version", "original"), it.get("sha256"))).fetchone()
        if row:
            out.append(row["id"])
    return out


def prune(conn, folder: Path | str) -> dict:
    """Delete the batch's copy of each file that's in the media folder as the same file (same checksum on record,
    same size on disk). Anything not safely imported stays, and so does the folder then."""
    folder = Path(folder)
    kept, freed, removed = [], 0, 0
    for it in _items(folder):
        name = Path(it.get("file") or "").name
        path = folder / name
        if not name or not path.is_file():
            continue
        row = conn.execute("SELECT source_path, fingerprint FROM renditions WHERE uuid=? AND version=?",
                           (it.get("uuid"), it.get("version", "original"))).fetchone()
        stored = clips.root() / row["source_path"] if row else None
        if row and row["fingerprint"] == it.get("sha256") and stored.is_file() \
                and stored.stat().st_size == path.stat().st_size:
            freed += path.stat().st_size
            path.unlink()
            removed += 1
        else:
            kept.append(name)
    if not kept and not [p for p in folder.iterdir() if p.name != "manifest.json"]:
        (folder / "manifest.json").unlink()
        folder.rmdir()
    return {"removed": removed, "kept": kept, "freed_gb": round(freed / 1e9, 2)}


def write_lines(conn, ids: list[int]) -> dict:
    """Clip lines for every Gemini moment of these videos (cached ones cost nothing)."""
    marks = ",".join("?" * len(ids)) or "NULL"
    mids = [r["id"] for r in conn.execute(
        f"""SELECT mo.id FROM moments mo JOIN renditions r ON r.id = mo.rendition_id AND r.fingerprint = mo.fingerprint
            WHERE mo.origin = ? AND mo.rendition_id IN ({marks}) ORDER BY mo.id""", (analysis.GEMINI, *ids))]
    out = {"moments": len(mids), "written": 0, "failed": 0, "cost_usd": 0.0, "stopped": None}
    for mid in mids:
        try:
            res = clip_writer.write(conn, mid)
        except analysis.BudgetExceeded as exc:
            out["stopped"] = f"budget: {exc}"
            break
        except gemini.GeminiError as exc:
            log.warning("lines for moment %s failed: %s", mid, exc)
            out["failed"] += 1
            continue
        out["written"] += 0 if res.get("cached") else 1
        out["cost_usd"] += res.get("cost_usd", 0)
    out["cost_usd"] = round(out["cost_usd"], 4)
    return out


class NoRoom(RuntimeError):
    pass


def room(conn, folder: Path, say=print) -> None:
    """Enough free space on the media drive to copy this batch in (plus ARCHIVE_FREE_MARGIN_GB)? If not, tidy the
    cut cache down to nothing old first; still not: stop before copying anything, saying how much is needed."""
    need = sum(p.stat().st_size for p in folder.rglob("*") if p.is_file()) + config.ARCHIVE_FREE_MARGIN_GB * 1e9
    clips.root().mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(clips.root()).free
    if free >= need:
        return
    tidied = clips.prune_exports(conn, keep_days=0, max_gb=0)
    say(f"low on space: cleared {tidied['freed_gb']} GB of cached cuts")
    free = shutil.disk_usage(clips.root()).free
    if free < need:
        raise NoRoom(f"not enough space on the PC: this batch needs {need / 1e9:.1f} GB free (with a "
                     f"{config.ARCHIVE_FREE_MARGIN_GB:.0f} GB margin), there's {free / 1e9:.1f} GB")


def run(conn, folder: Path | str, say=print) -> dict:
    folder = Path(folder)
    room(conn, folder, say)
    say("importing (song ID included)...")
    imp = clips.import_folder(conn, folder)
    say(f"imported: {len(imp['added'])} new, {imp['unchanged']} already in, {len(imp['failed'])} failed;"
        f" songs {json.dumps(imp['songs'])}")
    ids = rendition_ids(conn, folder)
    result = {"added": len(imp["added"]), "unchanged": imp["unchanged"], "failed": imp["failed"], "songs": imp["songs"]}
    if gemini.key():
        say(f"Gemini moments for {len(ids)} videos...")
        result["gemini"] = analysis.run_many(conn, ids, analysis.GEMINI)
        say(f"gemini: {json.dumps(result['gemini'])}")
        say("writing clip lines...")
        result["lines"] = write_lines(conn, ids)
        say(f"lines: {json.dumps(result['lines'])}")
    else:
        say("GEMINI_API_KEY isn't set: local moments only")
    try:  # song facts for captions: new confirmations, and lookups a source was down for (cached otherwise)
        from . import song_insights
        result["song_insights"] = song_insights.backfill(conn)
    except Exception as exc:  # noqa: BLE001 - extra; never fails the batch
        log.warning("song insights: %s", type(exc).__name__)
    try:  # were any of these already posted? (compared with your TikTok backup, if you've imported one)
        from . import post_videos
        result["posted"] = post_videos.match(conn)
        say(f"already posted: {json.dumps(result['posted'])}")
    except Exception as exc:  # noqa: BLE001 - extra; never fails the batch
        log.warning("matching posts: %s", exc)
    result["spent_total_usd"] = round(analysis.spent(conn), 4)
    result["budget_usd"] = config.ARCHIVE_ANALYSIS_BUDGET_USD
    result["prune"] = prune(conn, folder)
    result["exports"] = clips.prune_exports(conn)  # cached cuts of moments a later analysis replaced
    say(f"freed {result['prune']['freed_gb']} GB from the batch folder and {result['exports']['freed_gb']} GB of old cuts"
        + (f"; kept {len(result['prune']['kept'])} file(s) not safely imported" if result["prune"]["kept"] else ""))
    return result


def start(folder: Path) -> int:
    """`run` in its own process, outside this console and (where Windows allows) outside the SSH session's job, so
    a dropped connection doesn't stop it. Returns its pid; progress is in the batch's log."""
    cmd = [sys.executable, "-m", "tracker.clip_batch", "run", str(folder)]
    kw = dict(cwd=Path(__file__).resolve().parents[1], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
              stderr=subprocess.DEVNULL, close_fds=True)
    if os.name != "nt":
        return subprocess.Popen(cmd, start_new_session=True, **kw).pid
    flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        return subprocess.Popen(cmd, creationflags=flags | subprocess.CREATE_BREAKAWAY_FROM_JOB, **kw).pid
    except OSError:  # the job doesn't allow breaking away: detached is still enough for sshd on this PC
        return subprocess.Popen(cmd, creationflags=flags, **kw).pid


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pick", help="print the next videos to export, one uuid per line (summary on stderr)")
    p.add_argument("n", type=int, nargs="?", default=100)
    for name, what in (("run", "import a batch folder and finish it"), ("prune", "only delete safely imported copies"),
                       ("start", "run, detached (keeps going if the SSH session that started it drops)")):
        sub.add_parser(name, help=what).add_argument("folder")
    p = sub.add_parser("tidy", help="delete cached cuts of moments no card shows any more (re-cut on demand)")
    p.add_argument("--keep-days", type=float, default=2, help="keep cuts made this recently (default 2)")
    args = ap.parse_args(argv)
    if args.cmd == "tidy":
        with closing(db.connect()) as conn:
            print(json.dumps(clips.prune_exports(conn, args.keep_days)))
        return
    if args.cmd == "pick":
        with closing(db.connect()) as conn:
            picked, summary = pick(conn, args.n)
        print(json.dumps(summary), file=sys.stderr)
        for r in picked:
            tags = " ".join(t for t, on in (("favorite", r["favorite"]), ("edited", r["edited"])) if on)
            print(f"# night {r['show_date']} | {r['duration']:.0f}s{' | ' + tags if tags else ''}\n{r['uuid']}")
        return
    folder = Path(args.folder).resolve()
    logfile = folder.parent / f"{folder.name}.log"
    logging.basicConfig(level=logging.WARNING, filename=logfile, encoding="utf-8",
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    for noisy in ("asyncio", "aiohttp_retry"):  # ShazamIO leaves its HTTP sessions for the loop to close
        logging.getLogger(noisy).setLevel(logging.CRITICAL)

    def say(line: str) -> None:
        with open(logfile, "a", encoding="utf-8") as f:
            f.write(line + "\n")
        print(line, flush=True)

    if not (folder / "manifest.json").is_file():
        say(f"FAILED no manifest.json in {folder}")
        sys.exit(1)
    if args.cmd == "start":
        logfile.write_text("", encoding="utf-8")  # a fresh log: whoever watches it waits for this run's last line
        print("started", start(folder))
        return
    try:
        with closing(db.connect(timeout=LOCK_WAIT_SECONDS)) as conn:
            result = run(conn, folder, say) if args.cmd == "run" else {"prune": prune(conn, folder)}
        say("DONE " + json.dumps(result))
    except Exception as exc:  # the Mac is watching the log: say why, then fail
        log.error(traceback.format_exc())
        say("FAILED " + "".join(traceback.format_exception_only(exc)).strip())  # last: the watcher reads the last line
        sys.exit(1)


if __name__ == "__main__":
    main()
