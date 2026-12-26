"""Local dashboard API + static file server for the React app in dashboard/dist.

Start with:  .venv\\Scripts\\python -m tracker.api
Then open:   http://127.0.0.1:8765
Bound to 127.0.0.1 only, so nothing on your network can reach it.
"""
from __future__ import annotations

import json
import logging
import sys
import threading
import time
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

from . import (angles, archive_ideas, archive_review, clips, config, context, db, discovery, drafts, health, instagram, listening, llm, manual_events,
               music, news, opportunities, planner, posters, posts, publish, recaps, redraft, remote, scoring, search,
               research, setlist_ideas, trends, vinyl, watchlist)
from .scoring import upcoming_events

log = logging.getLogger(__name__)
app = FastAPI(title="Philly Events Tracker")


@app.exception_handler(OverflowError)
def _number_too_big(_request, _exc):
    """A number SQLite or a date can't hold (an id with 20 digits, days=10**9): a bad request, not a crash."""
    return JSONResponse({"detail": "that number is too large"}, status_code=400)


def _log_to_file() -> None:
    """The dashboard runs windowless (pythonw): keep the tracker's warnings in logs/api.log (a cut that fell back to
    software, a fetch that failed), or they're lost."""
    from logging.handlers import RotatingFileHandler
    pkg = logging.getLogger("tracker")
    if any(isinstance(h, RotatingFileHandler) for h in pkg.handlers):
        return
    config.LOG_DIR.mkdir(parents=True, exist_ok=True)
    h = RotatingFileHandler(config.LOG_DIR / "api.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    h.setLevel(logging.WARNING)
    pkg.addHandler(h)
    if pkg.level == logging.NOTSET or pkg.level > logging.WARNING:
        pkg.setLevel(logging.WARNING)


if sys.stderr is None or Path(sys.executable).stem.lower() == "pythonw":  # the scheduled task: no console at all
    _log_to_file()
DIST = config.ROOT / "dashboard" / "dist"

# This API is only for the dashboard on this PC. Without these checks any website open in your browser could
# POST to it (run the pipeline, publish, spend web lookups) or, via DNS rebinding, read it.
# (tests/conftest.py adds "testserver", the name FastAPI's TestClient sends.)
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}
MAX_BODY_BYTES = 1_000_000


def _hostname(value: str) -> str:
    try:
        return urlsplit(value if "//" in value else f"//{value}").hostname or ""
    except ValueError:  # e.g. "Host: [" -> refused as unknown, not a 500
        return ""


@app.middleware("http")
async def local_only(request: Request, call_next):
    host = _hostname(request.headers.get("host", ""))
    # Your phone, through the Cloudflare Tunnel: only with a valid Cloudflare Access login (see tracker/remote.py).
    phone = remote.enabled() and host == config.REMOTE_HOST
    if host not in LOCAL_HOSTS and not phone:
        return JSONResponse({"detail": "unknown host"}, status_code=403)
    email = None
    if phone:
        try:  # off the event loop: the first request after a key rotation fetches the keys from Cloudflare
            email = await run_in_threadpool(remote.verify, request.headers.get(remote.HEADER, ""))
        except remote.RemoteAuthError as exc:
            log.warning("Refused a request for %s: %s", host, exc)
            return JSONResponse({"detail": "Cloudflare Access login required"}, status_code=403)
    write = request.method not in ("GET", "HEAD", "OPTIONS")
    if write:
        origin = request.headers.get("origin")
        allowed = {config.REMOTE_HOST} if phone else LOCAL_HOSTS
        # Through the tunnel the browser always sends Origin on a write; require it there.
        if (phone and not origin) or (origin and _hostname(origin) not in allowed) \
                or request.headers.get("sec-fetch-site") == "cross-site":
            return JSONResponse({"detail": "cross-site request refused"}, status_code=403)
        # Every write the dashboard makes is a small JSON body. No length
        # header means no body (e.g. DELETE), unless it's chunked, which the dashboard never sends.
        size = request.headers.get("content-length", "0")
        if "transfer-encoding" in request.headers or not size.isdigit() or int(size) > MAX_BODY_BYTES:
            return JSONResponse({"detail": "request body too large"}, status_code=413)
    response = await call_next(request)
    if phone and write:
        try:
            with closing(conn()) as c:
                remote.record(c, email, request.method, request.url.path, response.status_code)
        except Exception:  # the edit itself already happened; don't turn it into an error
            log.exception("Couldn't record a phone edit")
    return response

# One background job at a time (a pipeline run or a draft regeneration), so the
# N95 never runs two LLM generations at once.
_job_lock = threading.Lock()
_job = {"name": None, "started": None, "error": None, "finished": None,
        "alert_id": None, "step": None, "estimate": None}  # draft jobs: which alert, what's happening, ~seconds
_job_t0 = 0.0
# How long one model generation took last time (per provider), so the progress bar's estimate matches this PC
_gen_seconds = {"ollama": 60.0, "claude": 8.0}
OLLAMA_START_SECONDS = 15


def conn():
    return db.connect()


def get_db():
    """One connection per request, always closed (open SQLite handles lock the file on Windows)."""
    c = conn()
    try:
        yield c
    finally:
        c.close()


def _start_job(name: str, fn, alert_id: int | None = None, step: str | None = None,
               estimate: float | None = None) -> dict:
    global _job_t0
    if not _job_lock.acquire(blocking=False):
        raise HTTPException(409, f"Busy: {_job['name']} is still running")
    _job_t0 = time.monotonic()
    _job.update(name=name, started=datetime.now().isoformat(timespec="seconds"), error=None, finished=None,
                alert_id=alert_id, step=step, estimate=estimate)

    def worker():
        try:
            fn()
        except Exception as exc:
            log.exception("Job %s failed", name)
            _job["error"] = str(exc)
        finally:
            _job["finished"] = datetime.now().isoformat(timespec="seconds")
            _job_lock.release()

    threading.Thread(target=worker, daemon=True).start()
    return {**_job, "running": True, "elapsed": 0.0}  # even if a quick job already finished; the next poll says so


@app.get("/api/job")
def job_status():
    running = _job_lock.locked()
    # elapsed from the server's clock, so the bar is right even if the phone's clock or time zone differs
    return {**_job, "running": running, "elapsed": round(time.monotonic() - _job_t0, 1) if running else None}


@app.get("/api/summary")
def summary(c=Depends(get_db)):
    today = datetime.now(ZoneInfo(config.TIMEZONE)).date().isoformat()
    last = c.execute("SELECT * FROM runs WHERE source != 'news' ORDER BY id DESC LIMIT 1").fetchone()
    week_ago = (datetime.now(timezone.utc) - timedelta(days=7)).replace(microsecond=0).isoformat()  # same format as posted_at
    return {
        "upcoming_events": c.execute("SELECT COUNT(*) FROM events WHERE active=1 AND local_date>=?",
                                     (today,)).fetchone()[0],
        "open_alerts": c.execute("SELECT COUNT(*) FROM alerts WHERE status!='dismissed'").fetchone()[0],
        "pending_drafts": c.execute("SELECT COUNT(*) FROM drafts WHERE status='pending'").fetchone()[0],
        "last_run": dict(last) if last else None,
        "model": config.CLAUDE_MODEL if llm.uses_claude() else config.OLLAMA_MODEL,
        "drafting": llm.claude_usage(c),
        "has_tm_key": bool(config.TICKETMASTER_API_KEY),
        # None = Pages not configured (UI hides the publish button); {} = configured, never published
        "publish": (publish.last_status() or {}) if publish.configured() else None,
        "source_problems": source_problems(c),
        "posts_this_week": c.execute("SELECT COUNT(*) FROM posts WHERE posted_at >= ?", (week_ago,)).fetchone()[0],
        "metrics_due": sum(1 for p in posts.list_posts(c) if p["due"]),
    }


def source_problems(c) -> list[dict]:
    """Sources whose latest read failed or found nothing, and scheduled runs that stopped, so a broken reader
    doesn't fail silently (tracker/health.py)."""
    return health.problems(c)


@app.get("/api/health")
def source_health(c=Depends(get_db)):
    """One line per source for the Runs tab: last good read, what it found, and any problem."""
    return health.checks(c)


@app.get("/api/alerts")
def list_alerts(status: str = "open", limit: int = 1000, kind: str = "", ids: str = "", c=Depends(get_db)):
    """Ideas for the Alerts tab. Vinyl ideas live on the Vinyl tab, recaps on the Recaps tab and archive ideas (your
    footage) on What to post: they're left out unless kind=vinyl / recap / archive. kind=any is every idea. `ids`
    (comma-separated): just these, of any kind, for "What to post" and Recaps, which open whichever cards they list."""
    where = {"open": "a.status != 'dismissed'", "dismissed": "a.status = 'dismissed'", "all": "1=1"}.get(status)
    if where is None:
        raise HTTPException(400, "status must be open, dismissed or all")
    pillar, args = {config.VINYL_KIND: ("a.kind = ?", [config.VINYL_KIND]), "recap": ("a.kind = 'recap'", []),
                    config.ARCHIVE_KIND: ("a.kind = ?", [config.ARCHIVE_KIND]), "any": ("1=1", [])}.get(
        kind, ("a.kind NOT IN (?, ?, 'recap')", [config.VINYL_KIND, config.ARCHIVE_KIND]))
    if ids:
        try:
            wanted = [int(x) for x in ids.split(",") if x.strip()]
        except ValueError:
            raise HTTPException(400, "ids must be numbers separated by commas")
        pillar, args, limit = f"a.id IN ({','.join('?' * len(wanted)) or 'NULL'})", wanted, len(wanted)
    alerts = [dict(r) for r in c.execute(
        f"SELECT * FROM alerts a WHERE {where} AND {pillar} ORDER BY a.created_at DESC, a.score DESC LIMIT ?",
        (*args, limit))]
    posted = posts.posts_by_alert(c)
    news = music.news_index(c)  # cross-pillar (M8): the acts' recent music stories, shown on event cards
    for a in alerts:
        a["facts"] = json.loads(a["facts"])
        a["posts"] = posted.get(a["id"], [])
        a["music_news"] = [] if a["kind"] in config.MUSIC_KINDS else music.news_for_event(news, a["facts"])
        a["angles"] = angles.angles_for(a["facts"])
        a["context"] = context.cached(c, context.subject(a["facts"]))
        a["context_supported"] = context.subject(a["facts"]) is not None
        # Only the newest draft explains its changes (that reads the events table); older ones just list them
        a["drafts"] = [drafts.draft_row(d, a["facts"], c if i == 0 else None) for i, d in enumerate(c.execute(
            "SELECT * FROM drafts WHERE alert_id=? ORDER BY id DESC", (a["id"],)))]
    return alerts


class AlertUpdate(BaseModel):
    status: str | None = None
    shortlisted: bool | None = None
    snoozed_until: str | None = None  # UTC ISO; send null to un-snooze
    note: str | None = None
    planned_for: str | None = None    # ISO with timezone; null takes it off the calendar
    series: str | None = None         # null/blank = the format's default series


@app.patch("/api/alerts/{alert_id}")
def update_alert(alert_id: int, body: AlertUpdate, c=Depends(get_db)):
    fields = body.model_dump(exclude_unset=True)
    if "status" in fields and fields["status"] not in ("new", "drafted", "dismissed"):
        raise HTTPException(400, "bad status")
    for k in ("snoozed_until", "planned_for"):
        if fields.get(k):
            fields[k] = _post_call(posts._utc, fields[k])
    if "series" in fields:
        fields["series"] = (fields["series"] or "").strip()[:60] or None
    if "shortlisted" in fields:
        fields["shortlisted"] = int(bool(fields["shortlisted"]))
    if not c.execute("SELECT 1 FROM alerts WHERE id=?", (alert_id,)).fetchone():
        raise HTTPException(404)
    if fields:
        c.execute(f"UPDATE alerts SET {', '.join(f'{k}=?' for k in fields)} WHERE id=?", [*fields.values(), alert_id])
        c.commit()
    return {"ok": True}


@app.get("/api/queue")
def queue(section: str = "main", c=Depends(get_db)):
    """Video ideas ranked by the experimental opportunity score (tracker/opportunities.py). section=recaps: only
    the recaps (recaps.py), every one; the main list has the rest plus the recaps picked for it (`on_queue`)."""
    if section not in ("main", "recaps"):
        raise HTTPException(400, "section must be main or recaps")
    items = [i for i in opportunities.queue(c)
             if (i["kind"] == "recap" if section == "recaps" else i["on_queue"])]
    now = datetime.now(timezone.utc)
    soon = (now + timedelta(hours=48)).isoformat()
    active = [i for i in items if i["stage"] in opportunities.ACTIVE_STAGES]
    return {
        "items": items,
        "counts": {
            "new": sum(i["stage"] in ("new", "shortlisted") for i in active),
            "time_sensitive": sum(bool(i["post_by"]) and i["post_by"] <= soon for i in active),
            "to_review": sum(i["stage"] in ("review", "needs_refresh") for i in active),
            "ready_to_film": sum(i["stage"] == "approved" for i in active),
            "needs_refresh": sum(i["stage"] == "needs_refresh" for i in active),
        },
        "weights": config.OPPORTUNITY_WEIGHTS,
        "rules_version": config.OPPORTUNITY_RULES_VERSION,
        "recap_types": recaps.TYPE_LABEL,
        "video_series": config.VIDEO_SERIES,
    }


@app.get("/api/calendar")
def calendar(start: str | None = None, c=Depends(get_db)):
    """This week and next: planned, posted and due videos, with balance warnings (tracker/planner.py)."""
    try:
        first = date.fromisoformat(start) if start else None
    except ValueError:
        raise HTTPException(400, "start must be YYYY-MM-DD")
    return planner.calendar(c, start=first)


@app.get("/api/alerts/{alert_id}/posters")
def alert_posters(alert_id: int, c=Depends(get_db)):
    """The idea's show posters (tracker/posters.py): labelled, saved locally, with why one may be out of date."""
    try:
        return posters.for_alert(c, alert_id)
    except KeyError:
        raise HTTPException(404)


@app.get("/api/posters/{event_id}")
def poster_image(event_id: str, download: bool = False, c=Depends(get_db)):
    """The saved poster; `download` names the file after the show, for your video editor."""
    found = posters.file_for(c, event_id)
    if not found:
        raise HTTPException(404, "No saved poster for this show")
    name = posters.download_name(c, event_id, found[0]) if download else None
    return FileResponse(found[0], media_type=found[1], filename=name,
                        headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/instagram/{media_id}")
def instagram_image(media_id: str, download: bool = False, event_id: str | None = None, c=Depends(get_db)):
    """A saved Instagram poster (tracker/instagram.py); `download` names it after the show when event_id is given."""
    found = instagram.file_for(c, media_id)
    if not found:
        raise HTTPException(404, "No saved image for this post")
    path, ctype, handle, day = found
    name = None
    if download:
        name = posters.download_name(c, event_id, path) if event_id and posters._event(c, event_id) \
            else f"{day} @{handle}{Path(path).suffix}"
    return FileResponse(path, media_type=ctype, filename=name, headers={"Cache-Control": "private, max-age=86400"})


@app.post("/api/alerts/{alert_id}/context")
def web_context(alert_id: int, refresh: bool = False, c=Depends(get_db)):
    """Web context for one idea (a few seconds; reuses a fresh lookup for free)."""
    try:
        found = context.lookup(c, alert_id, refresh=refresh)
    except context.ContextError as exc:
        raise HTTPException(exc.status, str(exc))
    return {"context": found, "usage": context.usage(c)}


# --- Setlist ideas (setlist_ideas.py): likely songs and fan wishes for a card's shows. Lookups run in their own
# thread, one at a time (setlist.fm and MusicBrainz want spaced requests), so drafts and pipeline runs aren't blocked.
_setlist_lock = threading.Lock()
_setlist_jobs: dict[str, dict] = {}  # attraction id -> {step, error}; step None = done


class SetlistPicks(BaseModel):
    attraction_id: str
    likely: list[str] = []
    hopes: list[str] = []


def _setlist_show(c, alert_id: int, attraction_id: str | None) -> tuple[list[dict], dict | None]:
    try:
        shows = setlist_ideas.shows_for(c, alert_id)
    except KeyError:
        raise HTTPException(404)
    if attraction_id and not any(s["attraction_id"] == attraction_id for s in shows):
        raise HTTPException(404, "That artist isn't on this card any more")
    return shows, next((s for s in shows if not attraction_id or s["attraction_id"] == attraction_id), None)


@app.get("/api/alerts/{alert_id}/setlist")
def setlist(alert_id: int, attraction_id: str | None = None, c=Depends(get_db)):
    """What's saved for one of the card's shows, and how a running lookup is going. Never waits on the network."""
    shows, show = _setlist_show(c, alert_id, attraction_id)
    job = _setlist_jobs.get(show["attraction_id"], {}) if show else {}
    return {"shows": [{k: s[k] for k in ("attraction_id", "artist", "date", "venue")} for s in shows],
            "attraction_id": show and show["attraction_id"], "found": show and setlist_ideas.read(c, show),
            "step": job.get("step"), "error": job.get("error"), "record": setlist_ideas.track_record(c)}


@app.post("/api/alerts/{alert_id}/setlist", status_code=202)
def setlist_lookup(alert_id: int, attraction_id: str, c=Depends(get_db)):
    _, show = _setlist_show(c, alert_id, attraction_id)
    job = _setlist_jobs.get(attraction_id)
    if job and job["step"]:
        return {"step": job["step"]}  # already looking
    job = _setlist_jobs[attraction_id] = {"step": "Waiting for another lookup" if _setlist_lock.locked() else "Starting",
                                          "error": None}

    def work():
        with _setlist_lock:
            try:
                with closing(conn()) as own:
                    setlist_ideas.gather(own, show, step=lambda s: job.update(step=s))
            except setlist_ideas.NotFound as exc:
                job["error"] = str(exc)
            except Exception as exc:  # the type only: request errors can carry a key in their URL
                log.warning("Setlist lookup failed: %s", type(exc).__name__)
                job["error"] = "The lookup failed. Try again in a few minutes."
            finally:
                job["step"] = None
    threading.Thread(target=work, daemon=True).start()
    return {"step": job["step"]}


@app.post("/api/alerts/{alert_id}/setlist/draft")
def setlist_draft(alert_id: int, body: SetlistPicks, c=Depends(get_db)):
    """The songs you picked as a draft. Written by Python from the saved lookup; no model."""
    _setlist_show(c, alert_id, body.attraction_id)
    try:
        return {"draft_id": setlist_ideas.save_draft(c, alert_id, body.attraction_id, body.likely, body.hopes)}
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/context/usage")
def web_context_usage(c=Depends(get_db)):
    return context.usage(c)


class DraftRequest(BaseModel):
    """'New draft with notes': your note to the model and the shows to add (event ids) or leave out (show keys)."""
    note: str | None = None
    add: list[str] = []
    drop: list[str] = []
    deep: bool = False  # vinyl: add a web-search pass to the research ("Dig deeper", ~10-20 cents)


@app.post("/api/alerts/{alert_id}/draft", status_code=202)
def regenerate(alert_id: int, angle: str | None = None, body: DraftRequest | None = None, c=Depends(get_db)):
    row = c.execute("SELECT kind, facts FROM alerts WHERE id=?", (alert_id,)).fetchone()
    if not row:
        raise HTTPException(404)
    facts = json.loads(row["facts"])
    if row["kind"] == config.VINYL_KIND:
        return _vinyl_draft(alert_id, body)
    if angle and not angles.find(facts, angle):
        raise HTTPException(400, "This angle is no longer available. Refresh to see the current options.")
    try:
        instructions = redraft.validate(body.note, body.add, body.drop, facts) if body else None
    except redraft.RedraftError as exc:
        raise HTTPException(400, str(exc))
    use_llm = drafts.needs_llm(facts, angle)
    if instructions and not use_llm:
        raise HTTPException(400, "This angle is drafted from a template with no model, so notes would be ignored")

    provider = "claude" if llm.uses_claude() else "ollama"
    cold = use_llm and provider == "ollama" and not llm.ollama_up()
    retried = []

    def progress(step: str, extra_generation: bool = False):
        _job["step"] = step
        if extra_generation:  # the fact-check retry: one more generation
            retried.append(step)
            _job["estimate"] = (_job["estimate"] or 0) + _gen_seconds[provider]

    def work():
        with closing(conn()) as job_conn:
            if use_llm:
                with llm.model_session():
                    progress("Writing the draft")
                    started = time.monotonic()
                    drafts.draft_alert(job_conn, alert_id, angle=angle, progress=progress, instructions=instructions)
                    if not retried:  # remember a clean single generation's time for the next estimate
                        _gen_seconds[provider] = min(max(time.monotonic() - started, 2.0), 300.0)
            else:  # templated format + chosen angle: no model, done in a moment
                drafts.draft_alert(job_conn, alert_id, angle=angle, progress=progress, instructions=instructions)
    estimate = (OLLAMA_START_SECONDS if cold else 0) + _gen_seconds[provider] if use_llm else 2
    return _start_job(f"draft for alert {alert_id}" + (f" ({angle} angle)" if angle else "")
                      + (" with your notes" if instructions else ""), work,
                      alert_id=alert_id, step="Starting the model" if cold else "Writing the draft",
                      estimate=round(estimate))


def _vinyl_draft(alert_id: int, body: DraftRequest | None):
    """A vinyl draft: sources gathered, written and claim-checked by Claude (vinyl_research.py)."""
    if not llm.uses_claude():
        raise HTTPException(400, "Vinyl drafts are written by Claude, and ANTHROPIC_API_KEY isn't set")
    note = (body.note or "").strip()[:redraft.MAX_NOTE] if body and body.note else None
    instructions = {"note": note} if note else None
    deep = bool(body and body.deep)

    def progress(step: str, extra_generation: bool = False):
        _job["step"] = step

    def work():
        with closing(conn()) as job_conn:
            drafts.draft_alert(job_conn, alert_id, progress=progress, instructions=instructions, deep=deep)
    return _start_job(f"vinyl draft for idea {alert_id}" + (" (dig deeper)" if deep else ""), work,
                      alert_id=alert_id, step="Gathering sources", estimate=150 if deep else 60)


@app.get("/api/alerts/{alert_id}/candidates")
def draft_candidates(alert_id: int, q: str | None = None, c=Depends(get_db)):
    """Shows you could add to a list idea's next draft, each with why the idea left it out (redraft.py)."""
    row = c.execute("SELECT * FROM alerts WHERE id=?", (alert_id,)).fetchone()
    if not row:
        raise HTTPException(404)
    return redraft.candidates(c, dict(row), (q or "").strip() or None)


class DraftUpdate(BaseModel):
    status: str | None = None
    notes: str | None = None
    hook: str | None = None
    script: str | None = None
    caption: str | None = None
    hashtags: str | None = None


@app.patch("/api/drafts/{draft_id}")
def update_draft(draft_id: int, body: DraftUpdate, c=Depends(get_db)):
    fields = body.model_dump(exclude_none=True)
    if "status" in fields and fields["status"] not in ("pending", "approved", "filmed", "rejected"):
        raise HTTPException(400, "bad status")
    if not fields:
        return {"ok": True}
    sets = ", ".join(f"{k}=?" for k in fields)
    if not c.execute(f"UPDATE drafts SET {sets} WHERE id=?", [*fields.values(), draft_id]).rowcount:
        raise HTTPException(404)
    c.commit()
    return {"ok": True}


# ---------- posted videos + their numbers (all typed in by you; see tracker/posts.py) ----------

class PostFields(BaseModel):
    url: str | None = None
    title: str | None = None
    posted_at: str | None = None    # ISO with timezone; the browser sends UTC
    format: str | None = None
    video_style: str | None = None
    hook: str | None = None
    length_seconds: int | None = None
    notes: str | None = None
    series: str | None = None


class PostCreate(PostFields):
    alert_id: int | None = None
    draft_id: int | None = None


class MetricsCreate(BaseModel):
    observed_at: str | None = None  # default: now
    views: int | None = None
    likes: int | None = None
    comments: int | None = None
    shares: int | None = None
    saves: int | None = None
    followers_gained: int | None = None
    avg_watch_seconds: float | None = None
    completion_rate: float | None = None
    notes: str | None = None


def _post_call(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except posts.PostError as exc:
        raise HTTPException(400, str(exc))
    except LookupError:
        raise HTTPException(404)


@app.get("/api/posts")
def list_posts(c=Depends(get_db)):
    return posts.list_posts(c)


@app.post("/api/posts", status_code=201)
def create_post(body: PostCreate, c=Depends(get_db)):
    return {"id": _post_call(posts.create_post, c, **body.model_dump(exclude_none=True))}


@app.patch("/api/posts/{post_id}")
def update_post(post_id: int, body: PostFields, c=Depends(get_db)):
    _post_call(posts.update_post, c, post_id, **body.model_dump(exclude_unset=True))  # explicit null clears a field
    return {"ok": True}


@app.delete("/api/posts/{post_id}")
def delete_post(post_id: int, c=Depends(get_db)):
    _post_call(posts.delete_post, c, post_id)
    return {"ok": True}


@app.post("/api/posts/{post_id}/metrics", status_code=201)
def add_metrics(post_id: int, body: MetricsCreate, c=Depends(get_db)):
    return {"id": _post_call(posts.add_metrics, c, post_id, **body.model_dump(exclude_none=True))}


@app.delete("/api/metrics/{metrics_id}")
def delete_metrics(metrics_id: int, c=Depends(get_db)):
    _post_call(posts.delete_metrics, c, metrics_id)
    return {"ok": True}


@app.get("/api/analytics")
def analytics(group_by: str = "format", c=Depends(get_db)):
    return _post_call(posts.analytics, c, group_by)


class TrendFields(BaseModel):
    kind: str | None = None
    text: str | None = None
    terms: list[str] | None = None
    scope: str | None = None
    confidence: str | None = None
    momentum: str | None = None
    source_url: str | None = None
    notes: str | None = None
    observed_at: str | None = None  # ISO with timezone; default now
    expires_at: str | None = None   # default observed_at + TREND_NOTE_DAYS


def _trend_call(fn, *args, **kw):
    try:
        return fn(*args, **kw)
    except trends.TrendError as exc:
        raise HTTPException(400, str(exc))
    except LookupError:
        raise HTTPException(404)


@app.get("/api/trends")
def list_trends(c=Depends(get_db)):
    return trends.list_notes(c)


@app.post("/api/trends", status_code=201)
def create_trend(body: TrendFields, c=Depends(get_db)):
    return {"id": _trend_call(trends.create_note, c, **body.model_dump(exclude_none=True))}


@app.patch("/api/trends/{note_id}")
def update_trend(note_id: int, body: TrendFields, c=Depends(get_db)):
    _trend_call(trends.update_note, c, note_id, **body.model_dump(exclude_unset=True))
    return {"ok": True}


@app.delete("/api/trends/{note_id}")
def delete_trend(note_id: int, c=Depends(get_db)):
    _trend_call(trends.delete_note, c, note_id)
    return {"ok": True}


EVENT_KINDS = {"music": scoring.is_music, "sports": scoring.is_game, "comedy": scoring.is_comedy,
               "local": scoring.is_experience}


@app.get("/api/events")
def list_events(q: str = "", genre: str = "", kind: str = "", days: int = 60, limit: int = 2000, c=Depends(get_db)):
    today = datetime.now(ZoneInfo(config.TIMEZONE)).date()
    end = (today + timedelta(days=max(0, min(days, 40_000)))).isoformat()
    rows = upcoming_events(c, today.isoformat())
    if q.strip():  # a search looks at every upcoming date, not just the next `days`
        rows = [e for e in rows if search.matches(e, q)]
    else:
        rows = [e for e in rows if e["local_date"] <= end]
    if genre:
        rows = [e for e in rows if e["genre"] == genre]
    if kind in EVENT_KINDS:
        rows = [e for e in rows if EVENT_KINDS[kind](e)]
    rows.sort(key=lambda e: (e["local_date"], e["local_time"] or ""))
    keep = ["id", "name", "headliner", "support", "local_date", "local_time", "status", "venue_name", "genre",
            "subgenre", "price_min", "price_max", "onsale_start", "url", "image_url", "score", "popularity", "fans", "my_plays", "niche",
            "first_seen", "genre_source", "ticketmaster_genre", "segment", "end_date", "source"]
    return [{k: e.get(k) for k in keep} for e in rows[:limit]]


class ManualEventFields(BaseModel):
    name: str | None = None
    category: str | None = None
    start_date: str | None = None
    end_date: str | None = None
    start_time: str | None = None
    venue: str | None = None
    city: str | None = None
    price_min: float | None = None
    price_max: float | None = None
    free: bool | None = None
    url: str | None = None
    notes: str | None = None


def _manual_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except manual_events.ManualEventError as exc:
        raise HTTPException(400, str(exc)) from None
    except KeyError:
        raise HTTPException(404, "No such event") from None


@app.get("/api/manual-events")
def list_manual_events(c=Depends(get_db)):
    return {"events": manual_events.list_events(c), "categories": config.EXPERIENCE_CATEGORIES}


@app.post("/api/manual-events", status_code=201)
def create_manual_event(body: ManualEventFields, c=Depends(get_db)):
    return {"id": _manual_call(manual_events.create, c, **body.model_dump(exclude_none=True))}


@app.patch("/api/manual-events/{event_id}")
def update_manual_event(event_id: int, body: ManualEventFields, c=Depends(get_db)):
    _manual_call(manual_events.update, c, event_id, **body.model_dump(exclude_unset=True))
    return {"ok": True}


@app.delete("/api/manual-events/{event_id}")
def delete_manual_event(event_id: int, c=Depends(get_db)):
    _manual_call(manual_events.archive, c, event_id)
    return {"ok": True}


# --- My shows: confirming your concert footage (archive_review.py). Local only: nothing here is in the snapshot. ---

class ArchiveAct(BaseModel):
    artist: str
    role: str = "opener"   # headliner, opener, guest
    starts: str = ""       # "HH:MM": clips from then on are this act's; blank = not split


class ArchiveSave(BaseModel):
    acts: list[ArchiveAct]
    venue: str | None = None
    rating: int | None = None   # 1-5, yours; null clears it
    notes: str | None = None


def _archive_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except LookupError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/archive/shows")
def archive_shows(which: str = "waiting", c=Depends(get_db)):
    return _archive_call(archive_review.overview, c, which)


@app.get("/api/archive/shows/{show_id}")
def archive_show(show_id: int, c=Depends(get_db)):
    return _archive_call(archive_review.detail, c, show_id)


@app.post("/api/archive/shows/{show_id}/confirm")
def archive_confirm(show_id: int, body: ArchiveSave, c=Depends(get_db)):
    result = _archive_call(archive_review.save, c, show_id, [a.model_dump() for a in body.acts], body.venue,
                           body.rating, body.notes)
    result["ideas"] = archive_ideas.refresh(c)  # never raises: new footage ideas show up on What to post now
    return result


@app.post("/api/archive/shows/{show_id}/skip")
def archive_skip(show_id: int, c=Depends(get_db)):
    _archive_call(archive_review.skip, c, show_id)
    return {"ok": True}


@app.post("/api/archive/shows/{show_id}/unskip")
def archive_unskip(show_id: int, c=Depends(get_db)):
    _archive_call(archive_review.unskip, c, show_id)
    return {"ok": True}


# --- Post from Archive (clips.py): picks, previews, clean exports. Private like My shows: opaque ids only, every
# file resolved server-side under the media folder, never a static directory, never in the snapshot. ---

class ClipRange(BaseModel):
    start_ms: int | None = None
    end_ms: int | None = None


class ClipAction(ClipRange):
    action: str                  # viewed, swiped, saved, skipped, posted
    overlay: str | None = None
    description: str | None = None
    post_url: str | None = None
    request_key: str | None = None


def _clip_call(fn, *args, **kwargs):
    try:
        return _archive_call(fn, *args, **kwargs)
    except clips.MediaError as exc:
        raise HTTPException(422, str(exc))


@app.get("/api/research")
def research_material(alert_id: int | None = None, c=Depends(get_db)):
    """The general reading list or an idea's private matches. Never included in snapshot exports."""
    if alert_id is None:
        return {"reading": research.reading(c), "clips": []}
    row = c.execute("SELECT facts, event_ids FROM alerts WHERE id=?", (alert_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Idea not found")
    names = research.subjects(c, json.loads(row["facts"]), json.loads(row["event_ids"] or "[]"))
    return {"reading": research.reading(c, names), "clips": clips.for_artists(c, names)}


@app.get("/api/archive/picks")
def archive_picks(view: str = "today", after: int | None = None, c=Depends(get_db)):
    if view == "edits":
        return clips.edits(c, after=after)
    if view not in ("today", "saved"):
        raise HTTPException(400, "view is today, saved or edits")
    return clips.picks(c, view=view)


@app.post("/api/archive/picks/next")
def archive_more_picks(c=Depends(get_db)):
    return clips.more(c)


@app.get("/api/archive/feed")
def archive_feed(view: str = "all", c=Depends(get_db)):
    """The full-screen feed's order (moment ids); its cards come from /api/archive/feed/cards."""
    if view not in clips.FEED_VIEWS:
        raise HTTPException(400, "view is all, edits or saved")
    return clips.feed(c, view)


@app.get("/api/archive/feed/cards")
def archive_feed_cards(ids: str, view: str = "all", c=Depends(get_db)):
    if view not in clips.FEED_VIEWS:
        raise HTTPException(400, "view is all, edits or saved")
    try:
        wanted = [int(i) for i in ids.split(",")]
    except ValueError:
        raise HTTPException(400, "ids are numbers separated by commas")
    if len(wanted) > 20:
        raise HTTPException(400, "at most 20 cards at a time")
    return clips.feed_cards(c, wanted, view)


@app.get("/api/archive/media/{rendition_id}/{kind}")
def archive_media(rendition_id: int, kind: str, c=Depends(get_db)):
    """The phone preview (range requests, so it seeks) or its poster frame."""
    if kind not in ("preview", "poster"):
        raise HTTPException(404)
    path = clips.media_file(c, rendition_id, kind)
    if path is None:
        raise HTTPException(404, "not on this PC")
    return FileResponse(path, media_type="video/mp4" if kind == "preview" else "image/jpeg",
                        headers={"Cache-Control": "private, max-age=3600"})


@app.get("/api/archive/thumbs/{uuid}")
def archive_thumb(uuid: str):
    """A small preview image of one Photos item (location stripped on the Mac), for My shows."""
    path = clips.thumb_path(uuid)
    if path is None:
        raise HTTPException(404, "no preview for this item")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.post("/api/archive/moments/{moment_id}/export")
def archive_export(moment_id: int, body: ClipRange, c=Depends(get_db)):
    """Cut the clean clip (a few seconds; the same range again is instant). Downloading never marks it posted."""
    return _clip_call(clips.export, c, moment_id, body.start_ms, body.end_ms)


@app.post("/api/archive/moments/{moment_id}/export-job")
def archive_export_job(moment_id: int, body: ClipRange):
    """Start the cut in the background; poll /api/archive/export-jobs/{id} for its progress (the card's bar)."""
    return clips.start_export(moment_id, body.start_ms, body.end_ms)


@app.get("/api/archive/export-jobs/{job_id}")
def archive_export_job_status(job_id: str):
    job = clips.export_job(job_id)
    if job is None:
        raise HTTPException(404, "that cut isn't running any more: try again")
    return job


@app.get("/api/archive/exports/{export_id}")
def archive_export_file(export_id: int, c=Depends(get_db)):
    found = clips.export_file(c, export_id)
    if found is None:
        raise HTTPException(404, "export not found")
    return FileResponse(found[0], media_type="video/mp4", filename=found[1],
                        headers={"Cache-Control": "private, no-store"})


@app.post("/api/archive/moments/{moment_id}/feedback")
def archive_feedback(moment_id: int, body: ClipAction, c=Depends(get_db)):
    return _clip_call(clips.act, c, moment_id, body.action, start_ms=body.start_ms, end_ms=body.end_ms,
                      overlay=body.overlay, description=body.description, post_url=body.post_url,
                      request_key=body.request_key)


class ClipSong(BaseModel):
    confirm: bool | None = None  # yes: the card's suggested song is right (captions may name it); no: it isn't
    title: str | None = None     # or: you type the song yourself
    artist: str | None = None    # the song's artist, when you picked a suggestion
    relation: str | None = None  # someone else's song: cover / feature / guest


@app.get("/api/archive/moments/{moment_id}/song-search")
def archive_song_search(moment_id: int, q: str = "", c=Depends(get_db)):
    """Autofill for the song box: that night's setlist first, then Deezer (the clip's artist's songs if known)."""
    return _clip_call(clips.song_search, c, moment_id, q)


@app.post("/api/archive/moments/{moment_id}/song")
def archive_clip_song(moment_id: int, body: ClipSong, background: BackgroundTasks, c=Depends(get_db)):
    """Saved at once; this clip's written captions are redone after the response (they need a model call)."""
    if body.title is not None:
        card = _clip_call(clips.name_song, c, moment_id, body.title, rewrite=False, artist=body.artist,
                          relation=body.relation)
    elif body.confirm is not None:
        card = _clip_call(clips.decide_song, c, moment_id, body.confirm, rewrite=False)
    else:
        raise HTTPException(400, "send confirm or title")
    background.add_task(clips.rewrite_later, moment_id)
    return card


class ClipArtist(BaseModel):
    artist: str | None = None    # one of that night's acts; null = "not sure"


@app.post("/api/archive/moments/{moment_id}/act")
def archive_clip_act(moment_id: int, body: ClipArtist, background: BackgroundTasks, c=Depends(get_db)):
    """You say who's in this clip (one tap on the card). Returns the card with its new facts and template captions
    at once; the lines written from this clip are redone in the background and show on the next load."""
    card = _clip_call(clips.assign_act, c, moment_id, body.artist, rewrite=False)
    background.add_task(clips.rewrite_later, moment_id)
    return card


class ClipExtraArtist(BaseModel):
    artist: str
    role: str | None = None      # guest (came out) or null (just "with")


@app.get("/api/archive/moments/{moment_id}/artist-search")
def archive_artist_search(moment_id: int, q: str = "", c=Depends(get_db)):
    """Autofill for "+ add an artist": the night's other acts first, then Deezer."""
    return _clip_call(clips.artist_search, c, moment_id, q)


@app.post("/api/archive/moments/{moment_id}/artists")
def archive_add_artist(moment_id: int, body: ClipExtraArtist, background: BackgroundTasks, c=Depends(get_db)):
    """Another artist in this clip. Returns the card; its written lines are redone in the background."""
    card = _clip_call(clips.add_artist, c, moment_id, body.artist, body.role, rewrite=False)
    background.add_task(clips.rewrite_later, moment_id)
    return card


@app.delete("/api/archive/moments/{moment_id}/artists")
def archive_remove_artist(moment_id: int, artist: str, background: BackgroundTasks, c=Depends(get_db)):
    card = _clip_call(clips.remove_artist, c, moment_id, artist, rewrite=False)
    background.add_task(clips.rewrite_later, moment_id)
    return card


@app.post("/api/archive/actions/{action_id}/undo")
def archive_undo(action_id: int, c=Depends(get_db)):
    return _clip_call(clips.undo, c, action_id)


@app.get("/api/genres")
def genres(c=Depends(get_db)):
    """Genres of upcoming events, most common first: the same genres the events list filters on,
    including ones filled in from the artist (genres.py)."""
    today = datetime.now(ZoneInfo(config.TIMEZONE)).date().isoformat()
    counts = Counter(e["genre"] for e in upcoming_events(c, today) if e["genre"])
    return [g for g, _ in counts.most_common()]


@app.get("/api/runs")
def runs(limit: int = 20, source: str | None = None, c=Depends(get_db)):
    """Pipeline runs. The 30-minute news checks are left out unless asked for (source=news): the Music news tab
    shows them, and 48 a day would bury the pipeline's own runs."""
    where, args = ("source = ?", (source,)) if source else ("source != 'news'", ())
    return [dict(r) for r in c.execute(f"SELECT * FROM runs WHERE {where} ORDER BY id DESC LIMIT ?", (*args, limit))]


@app.get("/api/news")
def news_articles(days: int = 3, source: str | None = None, mine: bool = False, limit: int = 500, c=Depends(get_db)):
    """Recent music-news articles, newest first (tracker/news.py), with the watchlist artists they mention
    (tracker/watchlist.py). `mine`: only those. `seen_at` is the feed's date, or when we first read it if the feed
    has none."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).replace(microsecond=0).isoformat()
    rows = c.execute("""SELECT a.id, a.url, a.title, a.excerpt, a.published_at, a.fetched_at, a.categories,
                               a.first_read, s.key AS source_key, s.name AS source_name,
                               COALESCE(a.published_at, a.fetched_at) AS seen_at
                        FROM articles a JOIN news_sources s ON s.id = a.source_id
                        WHERE COALESCE(a.published_at, a.fetched_at) >= ? AND (? IS NULL OR s.key = ?)
                          AND (? = 0 OR EXISTS (SELECT 1 FROM article_artists aa WHERE aa.article_id = a.id))
                        -- undated items from a source's first read could be any age: after the dated ones
                        ORDER BY (a.published_at IS NULL AND a.first_read), seen_at DESC, a.id DESC
                        LIMIT ?""", (since, source, source, int(mine), limit)).fetchall()
    taste = listening.load()
    tags: dict[int, list] = {}
    ids = [r["id"] for r in rows]
    for i in range(0, len(ids), 500):
        chunk = ids[i:i + 500]
        for t in c.execute(f"""SELECT aa.article_id, aa.match, aa.location, aa.confidence, w.id, w.name, w.key, w.tier
                               FROM article_artists aa JOIN artist_identities w ON w.id = aa.artist_id
                               WHERE aa.article_id IN ({','.join('?' * len(chunk))})""", chunk):
            tags.setdefault(t["article_id"], []).append(
                {"id": t["id"], "name": t["name"], "tier": t["tier"], "match": t["match"], "location": t["location"],
                 "confidence": t["confidence"], "plays": taste.plays.get(t["key"], 0)})
    return [{**dict(r), "categories": json.loads(r["categories"] or "[]"), "first_read": bool(r["first_read"]),
             "artists": sorted(tags.get(r["id"], []), key=lambda t: -t["plays"])}
            for r in rows]


@app.get("/api/news/stories")
def news_stories(days: int = 7, origin: str | None = None, sort: str = "score", c=Depends(get_db)):
    """Watchlist stories (tracker/stories.py), each with its sources, evidence and music score (tracker/music.py).
    `origin`: news (from articles) or catalog (releases no feed covered, tracker/catalog.py). `sort`: score (For you:
    unhandled stories first, best first) or recent (newest activity first)."""
    if origin not in (None, "news", "catalog"):
        raise HTTPException(400, "origin must be news or catalog")
    if sort not in ("score", "recent"):
        raise HTTPException(400, "sort must be score or recent")
    since = (datetime.now(timezone.utc) - timedelta(days=days)).replace(microsecond=0).isoformat()
    # Stories made only of undated items from before tracking began have an unknown time: after the dated ones
    rows = c.execute("""SELECT * FROM stories WHERE last_seen >= ? AND (? IS NULL OR origin = ?)
                        ORDER BY dated DESC, last_seen DESC, id DESC""", (since, origin, origin)).fetchall()
    if not rows:
        return []
    ctx = music.context(c)
    artists = {i: {k: a[k] for k in ("id", "name", "tier", "plays", "seen_live")} for i, a in ctx["artists"].items()}
    ids = [r["id"] for r in rows]
    marks = ",".join("?" * len(ids))
    sources: dict[int, list] = {}
    for a in c.execute(f"""SELECT x.story_id, a.id, a.title, a.url, s.name AS source_name,
                                  COALESCE(a.published_at, a.fetched_at) AS seen_at
                           FROM story_articles x JOIN articles a ON a.id = x.article_id
                           JOIN news_sources s ON s.id = a.source_id
                           WHERE x.story_id IN ({marks}) ORDER BY seen_at""", ids):
        sources.setdefault(a["story_id"], []).append({k: a[k] for k in ("id", "title", "url", "source_name", "seen_at")})
    evidence: dict[int, list] = {}
    for e in c.execute(f"SELECT * FROM story_evidence WHERE story_id IN ({marks}) ORDER BY observed_at", ids):
        evidence.setdefault(e["story_id"], []).append(
            {k: e[k] for k in ("kind", "provider", "url", "claim", "value", "excerpt", "observed_at")})
    out = []
    for r in rows:
        d = dict(r)
        d["primary_artist"] = artists.get(r["primary_artist_id"])
        d["other_artists"] = [artists[i] for i in json.loads(r["other_artist_ids"] or "[]") if i in artists]
        d["sources"] = sources.get(r["id"], [])
        d["source_count"] = len({x["source_name"] for x in d["sources"]})
        d["sensitive"], d["dated"] = bool(d["sensitive"]), bool(d["dated"])
        d["evidence"] = evidence.get(r["id"], [])
        d.update(music.evaluate(d, ctx))
        out.append(d)
    if sort == "score":
        out.sort(key=music.rank_key)
    return out


class StoryFeedback(BaseModel):
    feedback: str | None  # interested, not_my_lane, already_covered; null clears it


@app.post("/api/news/stories/{story_id}/feedback")
def story_feedback(story_id: int, body: StoryFeedback, c=Depends(get_db)):
    try:
        music.set_feedback(c, story_id, body.feedback)
    except KeyError:
        raise HTTPException(404)
    except music.MusicError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True, "feedback": body.feedback}


@app.post("/api/news/stories/{story_id}/send", status_code=201)
def story_send(story_id: int, c=Depends(get_db)):
    """Send to queue: a music_story idea built from the story's evidence (nothing posts by itself)."""
    try:
        return {"alert_id": music.send(c, story_id)}
    except KeyError:
        raise HTTPException(404)


@app.get("/api/discover")
def get_discover(status: str = "new", c=Depends(get_db)):
    """Artists you don't follow yet, with their evidence and momentum (tracker/discovery.py, M7, experimental)."""
    if status not in ("new", "accepted", "dismissed"):
        raise HTTPException(400, "status must be new, accepted or dismissed")
    return discovery.listing(c, status)


class DiscoverDecision(BaseModel):
    action: str  # watch, adjacent, dismiss, restore


@app.post("/api/discover/{candidate_id}/decide")
def discover_decide(candidate_id: int, body: DiscoverDecision, c=Depends(get_db)):
    try:
        return discovery.decide(c, candidate_id, body.action)
    except KeyError:
        raise HTTPException(404)
    except (discovery.DiscoveryError, watchlist.WatchlistError) as exc:
        raise HTTPException(400, str(exc))


class DiscoverIdea(BaseModel):
    ids: list[int]


@app.post("/api/discover/idea", status_code=201)
def discover_idea(body: DiscoverIdea, c=Depends(get_db)):
    """An "Artists to watch" video idea from the ones you picked."""
    try:
        return {"alert_id": discovery.make_idea(c, body.ids)}
    except KeyError:
        raise HTTPException(404)
    except discovery.DiscoveryError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/watchlist")
def get_watchlist(c=Depends(get_db)):
    """Watchlist artists with live play counts (never stored) and articles about them in the last 30 days."""
    return watchlist.listing(c)


class WatchlistAdd(BaseModel):
    name: str
    tier: str = "watch"
    aliases: list[str] = []


@app.post("/api/watchlist", status_code=201)
def add_watchlist(body: WatchlistAdd, c=Depends(get_db)):
    try:
        return {"id": watchlist.add(c, body.name, body.tier, body.aliases)}
    except watchlist.WatchlistError as exc:
        raise HTTPException(400, str(exc))


@app.patch("/api/watchlist/{artist_id}")
def patch_watchlist(artist_id: int, body: dict, c=Depends(get_db)):
    allowed = {"tier", "muted", "aliases", "common_word_override", "seen_live"}
    if not body or set(body) - allowed:
        raise HTTPException(400, f"can change: {', '.join(sorted(allowed))}")
    try:
        watchlist.update(c, artist_id, body)
        return next(r for r in watchlist.listing(c) if r["id"] == artist_id)  # same shape as GET /api/watchlist
    except KeyError:
        raise HTTPException(404, "no such artist")
    except watchlist.WatchlistError as exc:
        raise HTTPException(400, str(exc))


@app.get("/api/news/sources")
def news_sources(c=Depends(get_db)):
    """Feed health for the Sources panel, plus the latest news checks."""
    day_ago = (datetime.now(timezone.utc) - timedelta(days=1)).replace(microsecond=0).isoformat()
    rows = c.execute("""SELECT s.*, COUNT(a.id) AS articles,
                               SUM(COALESCE(a.published_at, a.fetched_at) >= ?) AS last_24h
                        FROM news_sources s LEFT JOIN articles a ON a.source_id = s.id
                        GROUP BY s.id ORDER BY s.enabled DESC, s.name""", (day_ago,))
    sources = [{k: r[k] for k in ("key", "name", "url", "kind", "origin", "enabled", "poll_minutes", "last_fetched_at",
                                  "last_ok_at", "last_not_modified_at", "last_error", "failures", "terms_note",
                                  "articles")}
               | {"enabled": bool(r["enabled"]), "niches": json.loads(r["niches"] or "[]"),
                  "last_24h": r["last_24h"] or 0, "official": r["artist_id"] is not None,
                  "needs_key": r["kind"] == "youtube" and not config.YOUTUBE_API_KEY}
               for r in rows]
    youtube = {"enabled": bool(config.YOUTUBE_API_KEY), "units_today": news.youtube_units(c, datetime.now(timezone.utc)),
               "daily_cap": config.YOUTUBE_DAILY_UNITS}
    return {"sources": sources, "checks": runs(limit=10, source="news", c=c), "youtube": youtube}


@app.get("/api/remote-edits")
def remote_edits(c=Depends(get_db)):
    """Changes made from your phone through the tunnel (empty when phone editing is off)."""
    return {"enabled": remote.enabled(), "host": config.REMOTE_HOST or None, "edits": remote.recent(c)}


@app.post("/api/publish", status_code=202)
def trigger_publish():
    if not publish.configured():
        raise HTTPException(400, "Cloudflare Pages isn't configured (PAGES_PROJECT in .env)")

    def work():
        with closing(conn()) as job_conn:
            result = publish.publish(job_conn)
        if not result.startswith("published"):
            raise RuntimeError(result)
    return _start_job("publish snapshot", work)


# ---------- vinyl (tracker/vinyl.py) ----------

@app.get("/api/vinyl")
def vinyl_overview(c=Depends(get_db)):
    return vinyl.overview(c)


@app.post("/api/vinyl/sync", status_code=202)
def vinyl_sync():
    """Read the collection from Discogs now (the daily runs do this too), then raise this period's ideas."""
    if not config.DISCOGS_TOKEN:
        raise HTTPException(400, "DISCOGS_TOKEN isn't set in .env")

    def work():
        with closing(conn()) as job_conn:
            result = vinyl.refresh(job_conn)
        if result.get("sync_error") or result.get("ideas_error"):
            raise RuntimeError(result.get("sync_error") or result.get("ideas_error"))
    return _start_job("Discogs sync", work)


class VinylIdea(BaseModel):
    format: str


@app.post("/api/vinyl/{instance_id}/idea", status_code=201)
def vinyl_idea(instance_id: int, body: VinylIdea, c=Depends(get_db)):
    try:
        return {"alert_id": vinyl.make_idea(c, instance_id, body.format)}
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from None
    except KeyError:
        raise HTTPException(404, "No such record in your collection") from None


@app.post("/api/run", status_code=202)
def trigger_run(drafts_too: bool = True):
    from . import run as pipeline  # local import: avoids a cycle at startup
    return _start_job("pipeline run", lambda: pipeline.run(make_drafts=drafts_too))


# ---------- static React app ----------
if (DIST / "assets").exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def spa(path: str):
    file = (DIST / path).resolve()
    if path and file.is_file() and file.is_relative_to(DIST.resolve()):  # favicon etc.; no ../ escapes
        return FileResponse(file)
    index = DIST / "index.html"
    if not index.exists():
        return {"message": "Dashboard not built yet. Run: cd dashboard && npm install && npm run build"}
    return FileResponse(index)


def main():
    import uvicorn
    from .run import setup_logging
    setup_logging()
    # log_config=None: use our handlers (logs/pipeline.log) instead of uvicorn's console setup
    uvicorn.run(app, host=config.DASHBOARD_HOST, port=config.DASHBOARD_PORT, log_level="warning", log_config=None)


if __name__ == "__main__":
    main()
