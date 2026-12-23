"""Find the moments worth posting inside a video (Post from Archive step 3). Providers return the brief's moment
contract; everything is validated here before it becomes a `moments` row.

    local-audio   no network, no cost: overall, bass and high-band levels every half second (ffmpeg astats),
                  each against the recording's own typical level. Picks up to three stretches where they rise
                  and stay up, starting just before the build and ending on a dip, so the payoff isn't cut. It
                  hears energy, not content: it can't tell a singalong from a drop, and says so. The default.
    fixture       a JSON file per rendition fingerprint, for tests and hand-made ranges.

A model provider (a video model, opt-in, with a spend cap) plugs in the same way and goes through validate().
Results are cached per rendition fingerprint + provider + version: re-running costs nothing, a new edit of the
video gets analysed fresh, and changing caption templates never re-analyses video.

    .venv\\Scripts\\python -m tracker.analysis run --long        # every ready video over a minute
    .venv\\Scripts\\python -m tracker.analysis run --rendition 12
"""
from __future__ import annotations

import argparse
import json
import logging
import re
import statistics
import time
from contextlib import closing
from pathlib import Path

from . import clips, config, db, gemini
from .store import now_iso

log = logging.getLogger(__name__)
SCHEMA_VERSION = 1
USES = {"standalone", "b_roll"}
QUALITY_KEYS = ("moment", "audio", "visual", "opening", "caption_potential")
OVERSHOOT_MS = 1500  # models round a payoff at the very end slightly past it (seen: 70-620 ms)
LOCAL = "local-audio"
LOCAL_VERSION = 2


class AnalysisError(Exception):
    """A response that breaks the contract: a failed job, not a rejection."""


class BudgetExceeded(Exception):
    """The next paid call could take spending past ARCHIVE_ANALYSIS_BUDGET_USD: nothing was sent."""


GEMINI = "gemini"
# best first: a video model's moments replace the audio-only ones, which replace the unanalysed "whole" suggestion
PREFERENCE = (GEMINI, LOCAL, "fixture")


def spent(conn, provider: str = GEMINI) -> float:
    """All-time paid spend: video analysis, plus the caption writing calls (clip_writer.py) for Gemini."""
    total = conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM analyses WHERE provider=?", (provider,)).fetchone()[0]
    if provider == GEMINI:
        total += conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM moment_copy").fetchone()[0]
    return total


# --- the contract -----------------------------------------------------------------------------------------------

def validate(body: dict, duration_ms: int) -> dict:
    """The provider's response, checked. Never trusts ids, paths or durations from it: the caller attaches source
    identity. Overlapping moments (two windows of one payoff) are merged into the stronger one."""
    if not isinstance(body, dict) or body.get("schema_version") != SCHEMA_VERSION:
        raise AnalysisError("wrong or missing schema_version")
    moments = body.get("moments")
    if not isinstance(moments, list) or len(moments) > 3:
        raise AnalysisError("moments must be a list of at most three")
    out, dropped = [], []
    for m in moments:
        s, e = m.get("start_ms"), m.get("end_ms")
        if not all(isinstance(x, int) and not isinstance(x, bool) for x in (s, e)):
            raise AnalysisError(f"bad range {s}-{e}: not whole milliseconds")
        if duration_ms < e <= duration_ms + OVERSHOOT_MS:  # a payoff that runs to the very end: trim, don't reject
            e = duration_ms
        if not 0 <= s < e <= duration_ms:  # a range outside the video: drop that moment, keep the others
            dropped.append(f"{s}-{e}")
            continue
        q = m.get("quality") or {}
        if not isinstance(q, dict) or any(k not in QUALITY_KEYS for k in q) \
                or any(not isinstance(v, (int, float)) or isinstance(v, bool) or not 0 <= v <= 10 for v in q.values()):
            raise AnalysisError("quality values are 0-10 for known keys")
        uses = m.get("uses") or ["standalone"]
        if not set(uses) <= USES:
            raise AnalysisError(f"unknown use {uses}")
        out.append({"start_ms": s, "end_ms": e, "evidence": str(m.get("evidence") or "")[:500],
                    "reason": str(m.get("reason") or "")[:300], "uses": list(uses),
                    "tags": [str(t)[:40] for t in (m.get("tags") or [])][:8], "quality": q,
                    "issues": [str(i)[:200] for i in (m.get("issues") or [])][:5]})
    out.sort(key=lambda m: -sum(m["quality"].values()))
    kept: list[dict] = []
    for m in out:
        if all(m["end_ms"] <= k["start_ms"] or m["start_ms"] >= k["end_ms"] for k in kept):
            kept.append(m)
    if not kept and dropped:
        raise AnalysisError(f"bad range {', '.join(dropped)} for a {duration_ms} ms video")
    if not kept and not body.get("rejection_reason"):
        raise AnalysisError("no moments and no rejection_reason")
    return {"summary": str(body.get("summary") or "")[:300], "moments": kept,
            "rejection_reason": body.get("rejection_reason") if not kept else None}


# --- local audio --------------------------------------------------------------------------------------------------

STEP = 0.5  # seconds per sample
WARMUP = 2  # samples to ignore at the start: the meters read silence while they fill
BANDS = {   # name: ffmpeg filter before measuring. Phone limiters keep overall loudness nearly flat at concerts
            # (about 3 dB over a whole song), so the bands carry the signal: bass jumps at drops, highs at crowd
            # screams, cheering and cymbals.
    "full": "",
    "bass": "lowpass=f=150,",
    "high": "highpass=f=3000,",
}


def band_series(path: Path, band: str, timeout: float | None = None) -> list[float]:
    """RMS level (dB) every STEP seconds of the first audio track, after the band's filter."""
    # resample inside the chain: the "-ar" output option would apply after the filters, at the source's 48 kHz
    out = clips._run([config.FFMPEG, "-nostdin", "-v", "info", "-i", str(path), "-map", "0:a:0", "-vn", "-af",
                      f"aresample=16000,aformat=channel_layouts=mono,{BANDS[band]}"
                      f"asetnsamples=n={int(16000 * STEP)},astats=metadata=1:reset=1,"
                      "ametadata=print:key=lavfi.astats.Overall.RMS_level", "-f", "null", "-"],
                     timeout=timeout).stderr.decode(errors="replace")
    buckets: dict[int, list[float]] = {}
    t = None  # ffmpeg prints "... pts_time:12.5" then "... lavfi.astats...=-18.2" on the next line
    for line in out.splitlines():
        if (m := re.search(r"pts_time:([\d.]+)", line)):
            t = float(m.group(1))
        elif t is not None and (m := re.search(r"RMS_level=(-?[\d.]+|-inf)", line)):
            level = -90.0 if m.group(1) == "-inf" else max(-90.0, float(m.group(1)))
            buckets.setdefault(int(t / STEP + 1e-6), []).append(level)
            t = None
    if not buckets:
        raise clips.MediaError("no audio")
    series, last = [], -90.0
    for k in range(max(buckets) + 1):
        last = statistics.fmean(buckets[k]) if k in buckets else last
        series.append(last)
    return series


def features(path: Path, timeout: float | None = None) -> dict[str, list[float]]:
    return {b: band_series(path, b, timeout) for b in BANDS}


def _z(series: list[float]) -> list[float]:
    """How far above its own typical level each sample is, in robust units (median / median absolute deviation)."""
    body = series[WARMUP:] or series
    med = statistics.median(body)
    mad = statistics.median([abs(v - med) for v in body]) or 0.5
    z = [(v - med) / (1.4826 * mad) for v in series]
    return [0.0] * min(WARMUP, len(z)) + z[WARMUP:]


def local_moments(feats: dict[str, list[float]], duration_ms: int, lengths=(12, 15, 18, 22)) -> dict:
    """The contract's JSON: up to three stretches where bass and highs rise and stay up, phrase-snapped."""
    n = min(len(v) for v in feats.values())
    if n * STEP < 6:
        return {"schema_version": 1, "summary": "too short to analyse", "moments": [],
                "rejection_reason": "shorter than 6 seconds"}
    z = {b: _z(v[:n]) for b, v in feats.items()}
    energy = [0.5 * z["full"][i] + z["bass"][i] + z["high"][i] for i in range(n)]
    cands = []
    for L in lengths:
        w = int(L / STEP)
        if w >= n:
            continue
        for i in range(0, n - w + 1):
            win = energy[i:i + w]
            level = statistics.fmean(win)
            sustain = sum(1 for v in win if v > 0) / w
            rise = (statistics.fmean(energy[i:i + 6]) - statistics.fmean(energy[i - 6:i])) if i >= 6 else 0.0
            cands.append((level + 0.6 * sustain + 0.25 * max(0.0, min(rise, 4.0)) + 0.01 * L, i, w, level, rise))
    if not cands:  # shorter than every window: the whole thing
        return {"schema_version": 1, "summary": "short recording", "rejection_reason": None,
                "moments": [{"start_ms": 0, "end_ms": duration_ms, "uses": ["standalone"],
                             "evidence": "short enough to use whole", "reason": "the whole recording", "quality": {}}]}
    cands.sort(reverse=True)
    best = cands[0][0]
    taken: list[tuple[int, int]] = []
    moments = []
    for score, i, w, level, rise in cands:
        if len(moments) >= 3 or score < best - 1.5:
            break
        # start back to the calmest point in the 2 s before (a lead-in), end forward to a dip in the 2 s after
        s0 = min(range(max(0, i - 4), i + 1), key=lambda k: energy[k])
        e0 = min(range(i + w, min(n, i + w + 5)), key=lambda k: energy[k], default=i + w)
        if any(not (e0 <= a or s0 >= b) for a, b in taken):
            continue
        taken.append((s0, e0))
        bass = statistics.fmean(z["bass"][i:i + w])
        high = statistics.fmean(z["high"][i:i + w])
        q = max(0, min(10, round(5 + 2 * level)))
        what = [x for x, v in (("bass", bass), ("highs (crowd, cheering, cymbals)", high)) if v > 0.5]
        moments.append({
            "start_ms": int(s0 * STEP * 1000), "end_ms": min(duration_ms, int(e0 * STEP * 1000)),
            "uses": ["standalone"], "tags": ["high_energy"] if level > 1 else [],
            "evidence": ("Above this recording's usual level in " + (" and ".join(what) if what else "overall energy")
                         + (f"; builds into it ({rise:+.1f})" if rise > 1 else "")
                         + ". Audio only: not checked for what's on screen."),
            "reason": "The most intense stretch of the recording" if not moments else "Another intense stretch",
            "quality": {"moment": q, "audio": q, "opening": max(0, min(10, round(5 + rise)))},
        })
    return {"schema_version": 1, "summary": f"{len(moments)} intense stretch(es) by audio", "moments": moments,
            "rejection_reason": None if moments else "no stretch stood out"}


# --- running ------------------------------------------------------------------------------------------------------

def run(conn, rendition_id: int, provider: str = LOCAL, fixture_dir: Path | None = None) -> dict:
    """Analyse one rendition (cached). Stores validated moments with origin = provider. Slow work runs with no
    transaction open."""
    r = conn.execute("SELECT * FROM renditions WHERE id=?", (rendition_id,)).fetchone()
    if r is None:
        raise LookupError("no such rendition")
    version = LOCAL_VERSION if provider == LOCAL else gemini.PROMPT_VERSION if provider == GEMINI else 1
    done = conn.execute("SELECT * FROM analyses WHERE rendition_id=? AND fingerprint=? AND provider=? AND version=?",
                        (rendition_id, r["fingerprint"], provider, version)).fetchone()
    if done and done["status"] == "ready":
        return {"cached": True, "analysis_id": done["id"]}
    cost = 0.0
    if provider == GEMINI:
        if spent(conn) + gemini.estimate(r["duration_ms"]) > config.ARCHIVE_ANALYSIS_BUDGET_USD:
            raise BudgetExceeded(f"${spent(conn):.2f} of ${config.ARCHIVE_ANALYSIS_BUDGET_USD:.2f} spent")
    try:
        if provider == LOCAL:
            src = clips.resolve(r["source_path"])
            if src is None:
                raise clips.MediaError("source file missing")
            body = local_moments(features(src, timeout=max(config.ARCHIVE_FFMPEG_TIMEOUT, r["duration_ms"] / 1000)),
                                 r["duration_ms"])
        elif provider == GEMINI:
            preview = clips.resolve(r["preview_path"])  # the stripped phone copy, never the original
            if preview is None:
                raise clips.MediaError("preview file missing")
            for attempt in range(3):
                try:
                    body, c, _ = gemini.analyse(preview)
                    cost += c
                    break
                except gemini.GeminiError as exc:
                    cost += exc.cost
                    if not exc.transient or attempt == 2:
                        raise
                    time.sleep(10 * (attempt + 1))
        elif provider == "fixture":
            body = json.loads((Path(fixture_dir) / f"{r['fingerprint']}.json").read_text(encoding="utf-8"))
        else:
            raise ValueError(f"unknown provider {provider}")
        result = validate(body, r["duration_ms"])
        status, error = "ready", None
    except (AnalysisError, clips.MediaError, gemini.GeminiError, OSError, json.JSONDecodeError) as exc:
        result, status, error = None, "failed", str(exc)[:300]
    conn.execute("""INSERT INTO analyses (rendition_id, fingerprint, provider, version, status, error, summary,
                                          rejection_reason, cost_usd, created_at)
                    VALUES (?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT (rendition_id, fingerprint, provider, version) DO UPDATE SET
                      status=excluded.status, error=excluded.error, summary=excluded.summary,
                      rejection_reason=excluded.rejection_reason,
                      cost_usd=COALESCE(analyses.cost_usd, 0) + excluded.cost_usd, created_at=excluded.created_at""",
                 (rendition_id, r["fingerprint"], provider, version, status, error,
                  result and result["summary"], result and result["rejection_reason"], cost, now_iso()))
    aid = conn.execute("SELECT id FROM analyses WHERE rendition_id=? AND fingerprint=? AND provider=? AND version=?",
                       (rendition_id, r["fingerprint"], provider, version)).fetchone()["id"]
    for m in (result or {}).get("moments", []):
        conn.execute("""INSERT OR IGNORE INTO moments (rendition_id, fingerprint, origin, start_ms, end_ms, reason,
                        evidence, tags, uses, quality, issues, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                     (rendition_id, r["fingerprint"], provider, m["start_ms"], m["end_ms"], m["reason"], m["evidence"],
                      json.dumps(m["tags"]), json.dumps(m["uses"]), json.dumps(m["quality"]), json.dumps(m["issues"]),
                      now_iso()))
    conn.commit()
    return {"cached": False, "analysis_id": aid, "status": status, "error": error, "cost_usd": round(cost, 4),
            "moments": len((result or {}).get("moments", []))}


def run_many(conn, rendition_ids: list[int], provider: str) -> dict:
    """Several renditions, stopping cleanly at the budget."""
    out = {"analysed": 0, "cached": 0, "failed": [], "stopped": None, "cost_usd": 0.0}
    for rid in rendition_ids:
        try:
            res = run(conn, rid, provider)
        except BudgetExceeded as exc:
            out["stopped"] = f"budget: {exc}"
            break
        out["cost_usd"] += res.get("cost_usd", 0)
        if res.get("cached"):
            out["cached"] += 1
        elif res["status"] == "ready":
            out["analysed"] += 1
        else:
            out["failed"].append({"rendition_id": rid, "error": res["error"]})
    out["cost_usd"] = round(out["cost_usd"], 4)
    out["spent_total"] = round(spent(conn, provider), 4)
    return out


def run_long(conn, provider: str = LOCAL, rendition_ids: list[int] | None = None) -> dict:
    """Every ready video longer than ARCHIVE_WHOLE_CLIP_MAX_SECONDS (or the ones given)."""
    rows = conn.execute("SELECT id FROM renditions WHERE duration_ms > ? ORDER BY id",
                        (config.ARCHIVE_WHOLE_CLIP_MAX_SECONDS * 1000,)).fetchall()
    out = {"analysed": 0, "cached": 0, "failed": []}
    for row in rows:
        if rendition_ids is not None and row["id"] not in rendition_ids:
            continue
        res = run(conn, row["id"], provider)
        if res.get("cached"):
            out["cached"] += 1
        elif res["status"] == "ready":
            out["analysed"] += 1
        else:
            out["failed"].append({"rendition_id": row["id"], "error": res["error"]})
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--rendition", type=int)
    p.add_argument("--long", action="store_true", help="every ready video over a minute")
    p.add_argument("--all", action="store_true", help="every ready video")
    p.add_argument("--provider", default=LOCAL)
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    with closing(db.connect()) as conn:
        if args.rendition:
            print(json.dumps(run(conn, args.rendition, args.provider)))
        elif args.all:
            ids = [r["id"] for r in conn.execute("SELECT id FROM renditions ORDER BY id")]
            print(json.dumps(run_many(conn, ids, args.provider)))
        else:
            print(json.dumps(run_long(conn, args.provider)))
        print("pre-cut", clips.prerender(conn), "new ranges")


if __name__ == "__main__":
    main()
