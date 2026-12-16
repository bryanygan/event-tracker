"""Caption-on-clip ideas from your own concert footage (the archive pillar, next to events, music and vinyl).

Only confirmed shows feed this (tracker/archive.py), so every artist, venue and year comes from setlist.fm or from
you. Three kinds of idea, all raised as alerts of kind "archive" and shown in "What to post":

    archive_anniversary   you went to a show on this date in a past year ("3 years ago today")
    archive_returning     an artist you've filmed has an upcoming Philly date (Ticketmaster / venue calendars)
    archive_throwback     one pick a day for when there's nothing else to post: an artist you haven't posted lately

Each idea carries caption options (angles in the dashboard, see captions()) and the clips to pull from Photos.
Drafts are templated: no model, nothing invented. Opinions ("best performance") only appear when your rating
says so, and your own words only from the show's notes. Songs aren't named until song ID can confirm one
(phase 2): a setlist says what was played that night, not what's in a given clip.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from . import config, listening
from .detectors import event_facts, fmt_date, save_alerts
from .scoring import upcoming_events
from .store import now_iso

log = logging.getLogger(__name__)
TZ = ZoneInfo(config.TIMEZONE)
KIND = config.ARCHIVE_KIND
FORMATS = ("archive_anniversary", "archive_returning", "archive_throwback")


# --- what you've seen ------------------------------------------------------------------------------------------

def seen_acts(conn) -> list[dict]:
    """Every act at every confirmed show, oldest first, with that show's facts."""
    rows = conn.execute("""SELECT a.show_id, a.position, a.artist, a.tour, a.setlistfm_url, a.role, s.show_date,
                                  s.venue, s.city, s.state, s.rating, s.notes,
                                  (SELECT COUNT(*) FROM show_acts x WHERE x.show_id = s.id) AS act_count
                           FROM show_acts a JOIN shows s ON s.id = a.show_id
                           WHERE s.status = 'confirmed' ORDER BY s.show_date, a.position""").fetchall()
    acts = [dict(r) for r in rows]
    for a in acts:  # rows confirmed before roles existed: first headlines, the rest open
        a["role"] = a["role"] or ("headliner" if a["position"] == 0 else "opener")
    nights: dict[int, list[str]] = {}
    for a in acts:
        if a["role"] == "headliner":
            nights.setdefault(a["show_id"], []).append(a["artist"])
    for a in acts:
        a["headliners"] = nights.get(a["show_id"], [])
    return acts


def clips_for(conn, show_id: int, position: int, act_count: int) -> tuple[list[dict], bool]:
    """Videos to pull for this act: favorites first, then the longest. (clips, split): split=False means the show's
    clips aren't assigned to acts yet, so these are the whole night's and you pick the right ones."""
    cols = "uuid, filename, taken_local, duration, favorite, cloud_only"
    base = "FROM media WHERE show_id=? AND removed=0 AND kind='video' AND duplicate_of IS NULL"
    rows = conn.execute(f"SELECT {cols} {base} AND act_position=? ORDER BY favorite DESC, duration DESC LIMIT ?",
                        (show_id, position, config.ARCHIVE_CLIPS_PER_IDEA)).fetchall()
    split = True
    if not rows and act_count > 1:
        rows = conn.execute(f"SELECT {cols} {base} ORDER BY favorite DESC, duration DESC LIMIT ?",
                            (show_id, config.ARCHIVE_CLIPS_PER_IDEA)).fetchall()
        split = False
    return [dict(r) for r in rows], split


def _clip_line(c: dict) -> str:
    when = datetime.fromisoformat(c["taken_local"])
    mins, secs = divmod(int(c["duration"] or 0), 60)
    flags = (" ★" if c["favorite"] else "") + (" (in iCloud)" if c["cloud_only"] else "")
    clock = f"{when.hour % 12 or 12}:{when:%M} {'AM' if when.hour < 12 else 'PM'}"  # no %-d/%-I: Windows lacks them
    return f"{c['filename']} · {when:%b} {when.day}, {when.year} {clock} · {mins}:{secs:02d}{flags}"


def _posted_recently(conn, today: date) -> set[str]:
    """Artist keys in your posts (hashtags and titles) and archive ideas from the last ARCHIVE_REPEAT_DAYS."""
    cutoff = datetime.combine(today - timedelta(days=config.ARCHIVE_REPEAT_DAYS), time(), TZ).astimezone(timezone.utc).isoformat()
    text = " ".join(r["title"] for r in conn.execute("SELECT title FROM posts WHERE posted_at >= ?", (cutoff,)))
    keys = {listening.artist_key(t) for t in re.findall(r"#(\w+)", text)}
    keys |= {listening.artist_key(w) for w in re.split(r"[^\w$]+", text) if w}
    for r in conn.execute("SELECT facts FROM alerts WHERE kind=? AND created_at >= ?", (KIND, cutoff)):
        keys.add(listening.artist_key(json.loads(r["facts"]).get("artist")))
    return keys


# --- facts ---------------------------------------------------------------------------------------------------------

def _facts(conn, act: dict, fmt: str, acts: list[dict], today: date, **extra) -> dict:
    key = listening.artist_key(act["artist"])
    times = [a for a in acts if listening.artist_key(a["artist"]) == key]
    clips, split = clips_for(conn, act["show_id"], act["position"], act["act_count"])
    year = int(act["show_date"][:4])
    f = {
        "format": fmt, "artist": act["artist"], "show_id": act["show_id"], "show_date": act["show_date"],
        "date": fmt_date(act["show_date"]), "year": year, "venue": act["venue"], "city": act["city"],
        "role": act["role"] if act["act_count"] > 1 else None,
        # whose night it was: for an opener or guest the headliner(s); for a joint show the other headliner(s)
        "headliners": [h for h in act["headliners"] if h != act["artist"]] or None,
        "tour": act["tour"], "setlistfm_url": act["setlistfm_url"],
        "rating": act["rating"], "your_notes": act["notes"],
        "times_seen": len(times), "time_number": 1 + sum(1 for a in times if a["show_date"] < act["show_date"]),
        "best_rated_of_times": bool(act["rating"]) and act["rating"] == max((a["rating"] or 0) for a in times),
        "artists_seen": len({listening.artist_key(a["artist"]) for a in acts}),
        "clips": clips, "clips_split_by_act": split,
        **extra,
    }
    return {k: v for k, v in f.items() if v is not None}


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def captions(f: dict) -> list[dict]:
    """Caption-on-clip options, lowercase like your posts. Each only uses facts it has. The first ones are yours."""
    a, y = f["artist"], f["year"]
    out = []

    def add(key, text, why):
        out.append({"key": key, "text": text, "why": why})

    if f["format"] == "archive_anniversary":
        n = f["years_ago"]
        add("years_ago", f"{n} year{'s' if n != 1 else ''} ago today i was at {_billing(f)}", "anniversary")
    if f["format"] == "archive_returning":
        up = f["upcoming"]
        add("debating", f"if you're debating tickets for {a}, this is what it looked like in {y}",
            "upcoming Philly date")
        add("coming_back", f"{a} is coming back to philly. here's {y}", "upcoming Philly date")
    add("throwback", f"throwback to {a}'s concert in {y}", "your caption")
    add("reminiscing", f"who else is reminiscing about {a}'s tour in {y}", "your caption")
    if f.get("tour"):
        add("tour", f"who else misses the {f['tour']}", "tour name from setlist.fm")
    if f.get("song") and f.get("song_confidence") == "confirmed":  # phase 2 (song ID)
        add("seen_song", f"can't believe i've seen {a} perform {f['song']}", "your caption")
    # Your rating is for the night, so it speaks for the headliner (or the only act), never an opener
    if f.get("rating") == 5 and f.get("best_rated_of_times") and f.get("role") not in ("opener", "guest"):
        add("best", f"probably {a}'s best performance", "your caption; you rated this show 5/5")
    if f.get("times_seen", 1) > 1:
        add("nth_time", f"{_ordinal(f['time_number'])} time seeing {a} live", f"you've seen them {f['times_seen']} times")
    if f.get("role") == "opener":
        add("opener", f"i saw {a} as an opener in {y}", "they opened that night")
    if f.get("role") == "guest" and f.get("headliners"):
        add("guest", f"{a} came out as a special guest at {' & '.join(f['headliners'])}'s show in {y}",
            "a special guest that night")
    if f.get("artists_seen", 0) >= config.ARCHIVE_ARTISTS_SEEN_HOOK_MIN:
        add("seen_n", f"i've seen {f['artists_seen']} artists live. here's {a} in {y}", "count of your confirmed acts")
    add("forget", "sometimes i forget i actually experienced this", "relatable")
    add("two_am", "i need to stop watching my old concert videos at 2am", "relatable")
    add("pcd", "the post concert depression from this one was ridiculous", "relatable")
    add("recording", "this is exactly why i refuse to stop recording at concerts", "relatable")
    add("pov", f"pov: it's {y} and you're at {a}", "relatable")
    if f.get("your_notes"):
        add("your_words", f["your_notes"], "your note on the show")
    return out


def _billing(f: dict) -> str:
    """The act, or both names for a joint show."""
    if f.get("role") == "headliner" and f.get("headliners"):
        return " & ".join([f["artist"], *f["headliners"]])
    return f["artist"]


def angles_for(f: dict) -> list[dict]:
    """captions() as dashboard angles: pick one and the draft is written from it instantly."""
    return [{"key": c["key"], "label": c["why"], "hook": c["text"],
             "pitch": "Caption on the clip, added in TikTok's editor. Pull one of the clips listed.",
             "style": "footage", "cta": ""} for c in captions(f)]


def hashtags(f: dict) -> list[str]:
    names = [f["artist"], *(f.get("headliners") or [])] if f.get("role") == "headliner" else [f["artist"]]
    tags = ["#" + re.sub(r"[^0-9a-z]", "", n.lower()) for n in names] + ["#concerts"]
    if (f.get("city") or "").lower() == "philadelphia":
        tags.append("#philly")
    if f["format"] in ("archive_anniversary", "archive_throwback"):
        tags.append("#throwback")
    return list(dict.fromkeys(tags + ["#fyp"]))


def tiktok_caption(f: dict) -> str:
    """The post's description. Your own words if the show has notes; otherwise just the facts."""
    if f.get("your_notes"):
        return f["your_notes"]
    where = f" at {f['venue']}" if f.get("venue") else ""
    return f"{_billing(f)}{where}, {datetime.fromisoformat(f['show_date']):%B %Y}".lower()


# --- ideas -----------------------------------------------------------------------------------------------------

def _when(act: dict) -> str:
    return f"{fmt_date(act['show_date'])}, {act['show_date'][:4]}"


def _end_of_day(d: date) -> str:
    return datetime.combine(d, time(23, 59), TZ).astimezone(timezone.utc).isoformat()


def _idea(key: str, f: dict, title: str, score: float, expires: date, post_by: date | None = None,
          why: list[str] | None = None) -> dict:
    return {"key": f"archive:{key}", "kind": KIND, "title": title, "score": round(score, 1),
            "facts": {**f, "why": why or []}, "expires_at": _end_of_day(expires),
            "post_by": datetime.combine(post_by, time(12), TZ).astimezone(timezone.utc).isoformat() if post_by else None}


def _with_clips(f: dict) -> bool:
    """There's footage to pull. A guest's needs to be split out: the whole night's clips are mostly someone else."""
    return bool(f.get("clips")) and (f.get("role") != "guest" or f.get("clips_split_by_act"))


def anniversary_ideas(conn, acts: list[dict], today: date) -> list[dict]:
    out = []
    for act in acts:
        if act["position"] != 0:  # one idea per night, about the headliner
            continue
        d = date.fromisoformat(act["show_date"])
        for ahead in range(config.ARCHIVE_ANNIVERSARY_LOOKAHEAD_DAYS + 1):
            day = today + timedelta(days=ahead)
            if (day.month, day.day) == (d.month, d.day) and day.year > d.year:
                years = day.year - d.year
                f = _facts(conn, act, "archive_anniversary", acts, today, years_ago=years,
                           anniversary=day.isoformat())
                if not _with_clips(f):
                    continue
                score = 68 + min(10, 2 * years) + (2 * (act["rating"] or 3) - 6)
                out.append(_idea(f"anniversary:{act['show_id']}:{day.year}", f,
                                 f"{years} year{'s' if years != 1 else ''} since {_billing(f)} ({_when(act)})",
                                 score, day + timedelta(days=2), day,
                                 [f"You were there {fmt_date(act['show_date'])}: post on {fmt_date(day.isoformat())}"]))
    return out


def returning_ideas(conn, acts: list[dict], today: date) -> list[dict]:
    """Upcoming Philly shows by artists you've filmed: their latest time you saw them, with the new date."""
    latest = {}
    for act in acts:  # oldest first, so the last one wins
        latest[listening.artist_key(act["artist"])] = act
    out, done = [], set()
    for e in upcoming_events(conn, today.isoformat()):
        names = [e["headliner"], *[n for n in (e.get("support") or "").split(", ") if n]]
        for name in names:
            k = listening.artist_key(name)
            if k not in latest or k in done:
                continue
            done.add(k)
            act = latest[k]
            f = _facts(conn, act, "archive_returning", acts, today, upcoming=event_facts(e))
            if not _with_clips(f):
                continue
            show_day = date.fromisoformat(e["local_date"])
            out.append(_idea(f"returning:{k}:{e['local_date']}", f,
                             f"{act['artist']} is back in Philly {fmt_date(e['local_date'])}: you filmed them in {f['year']}",
                             78 + (2 * (act["rating"] or 3) - 6), show_day, None,
                             [f"Upcoming: {fmt_date(e['local_date'])} at {e['venue_name']} (listing)",
                              f"You saw them {fmt_date(act['show_date'])}"]))
            break  # one idea per upcoming show: its headliner, or the first act on the bill you've filmed
    return out


def throwback_idea(conn, acts: list[dict], today: date) -> dict | None:
    """Today's pick for when you're out of ideas: an act you haven't posted in ARCHIVE_REPEAT_DAYS, favoring
    your ratings and favorites, rotating day to day."""
    recent = _posted_recently(conn, today)
    best, best_score = None, -1.0
    for act in acts:
        if listening.artist_key(act["artist"]) in recent:
            continue
        favs = conn.execute("SELECT COUNT(*) FROM media WHERE show_id=? AND favorite=1 AND act_position IS ?",
                            (act["show_id"], act["position"])).fetchone()[0]
        salt = int(hashlib.sha1(f"{today}:{act['show_id']}:{act['position']}".encode()).hexdigest()[:6], 16) % 100
        score = 10 * (act["rating"] or 3) + 3 * favs + (10 if act["role"] == "headliner" else 0) + salt / 10
        if score <= best_score:
            continue
        f = _facts(conn, act, "archive_throwback", acts, today)
        if not _with_clips(f):
            continue
        if not f["clips_split_by_act"]:  # you'd have to work out which clips are theirs
            score -= 15
        if score > best_score:
            best, best_score = (act, f), score
    if not best:
        return None
    act, f = best
    why = [f"Not posted in the last {config.ARCHIVE_REPEAT_DAYS} days"]
    if act["rating"]:
        why.append(f"You rated the show {act['rating']}/5")
    return _idea(f"throwback:{today}", f, f"Throwback: {act['artist']} ({_when(act)})", 55,
                 today + timedelta(days=2), None, why)


def ideas(conn, today: date | None = None) -> list[dict]:
    today = today or datetime.now(TZ).date()
    acts = seen_acts(conn)
    if not acts:
        return []
    out = anniversary_ideas(conn, acts, today) + returning_ideas(conn, acts, today)
    pick = throwback_idea(conn, acts, today)
    return out + ([pick] if pick else [])


def refresh(conn, today: date | None = None) -> dict:
    """The pipeline step. Never raises."""
    try:
        return {"new_ideas": len(save_alerts(conn, ideas(conn, today)))}
    except Exception as exc:
        log.exception("Archive ideas failed: %s", exc)
        return {"error": str(exc)}


# --- drafts ------------------------------------------------------------------------------------------------------

def draft(conn, alert, facts: dict, angle: str | None = None) -> int:
    """A templated draft: the chosen caption on the clip (the first one if none chosen), the clips to pull,
    the post's description and hashtags. No model."""
    options = captions(facts)
    chosen = next((c for c in options if c["key"] == angle), None) if angle else options[0]
    if chosen is None:
        raise ValueError(f"no caption {angle!r} for this idea")
    clips = facts.get("clips") or []
    lines = ["Caption on the clip (add it in TikTok's editor):", f"  {chosen['text']}", "",
             "Clips to pull from Photos (allconcerts):"]
    lines += [f"  {_clip_line(c)}" for c in clips]
    if not facts.get("clips_split_by_act", True):
        lines.append(f"  (this show's clips aren't split by act yet: check which are {facts['artist']})")
    up = facts.get("upcoming")
    if up:
        lines += ["", f"Upcoming: {up['date']} at {up['venue']}" + (f" · {up['price']}" if up.get("price") else "")]
    if facts.get("setlistfm_url"):
        lines += ["", f"Setlist (setlist.fm): {facts['setlistfm_url']}"]
    warnings = []
    if not facts.get("clips_split_by_act", True):
        warnings.append("Clips aren't split by act: make sure the clip is the right artist")
    cur = conn.execute(
        """INSERT INTO drafts (alert_id, format, model, hook, script, caption, hashtags, onscreen, warnings,
                               created_at, facts, angle)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
        (alert["id"], facts["format"], "template", chosen["text"], "\n".join(lines), tiktok_caption(facts),
         " ".join(hashtags(facts)), json.dumps([chosen["text"]]), json.dumps(warnings), now_iso(), alert["facts"],
         chosen["key"]))
    conn.execute("UPDATE alerts SET status='drafted' WHERE id=? AND status='new'", (alert["id"],))
    conn.commit()
    return cur.lastrowid
