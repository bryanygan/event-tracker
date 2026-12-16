"""The dashboard's "My shows" tab: the same review and confirm as the `python -m tracker.archive` CLI, as data.

overview() lists the nights, detail() is one night with everything you need to decide (clip times, your list's
guess, setlist.fm's candidates, a pre-filled bill), save() confirms it with roles, splits, rating and notes.
Nothing here guesses a rating or a note: those only ever come from you.
"""
from __future__ import annotations

import json

from . import archive, archive_list, clips, listening
from .store import now_iso

FILTERS = {"waiting": archive.WAITING, "confirmed": ("confirmed",), "skipped": ("not_a_show",),
           "all": archive.STATUSES}


def _block(b: archive_list.Block) -> dict:
    """A night from your list, headliner first like everywhere else in the tracker (your list has it last)."""
    acts, seen = [], set()
    for name in reversed(b.acts):
        if listening.artist_key(name) not in seen:
            seen.add(listening.artist_key(name))
            acts.append(name)
    return {"number": b.number, "label": b.describe(), "acts": acts}


def _summary(s, guess: archive_list.Guess | None) -> dict:
    cands = json.loads(s["candidates"] or "[]")
    top = cands[0] if cands else None
    return {
        "id": s["id"], "show_date": s["show_date"], "status": s["status"], "place": s["place"], "city": s["city"],
        "state": s["state"], "video_count": s["video_count"], "media_count": s["media_count"],
        "tiny": archive.is_tiny(s), "venue": s["venue"], "rating": s["rating"], "notes": s["notes"],
        "list_guess": [_block(b) for b in guess.blocks] if guess else [],
        "list_exact": bool(guess and guess.exact),
        "setlistfm_top": {"venue": top["venue"], "acts": [a["artist"] for a in top["acts"][:4]]} if top else None,
    }


def overview(conn, which: str = "waiting") -> list[dict]:
    statuses = FILTERS.get(which)
    if statuses is None:
        raise ValueError(f"which must be one of {', '.join(FILTERS)}")
    rows = conn.execute(f"SELECT * FROM shows WHERE status IN ({', '.join('?' * len(statuses))}) "
                        "ORDER BY show_date DESC, starts_at DESC", list(statuses)).fetchall()
    guesses = archive_list.guesses(conn)
    out = [_summary(s, guesses.get(s["id"])) for s in rows]
    acts = {}
    for a in conn.execute("SELECT show_id, artist, role, position FROM show_acts ORDER BY show_id, position"):
        role = a["role"] or ("headliner" if a["position"] == 0 else "opener")  # confirmed before roles existed
        acts.setdefault(a["show_id"], []).append({"artist": a["artist"], "role": role})
    for s in out:
        s["acts"] = acts.get(s["id"], [])
        if s["tiny"]:  # a couple of items: show them, so you can tell what the "night" is
            s["items"] = [{"kind": m["kind"], "time": m["taken_local"][11:16],
                           "thumb": f"/api/archive/thumbs/{m['uuid']}" if clips.thumb_path(m["uuid"]) else None}
                          for m in conn.execute("SELECT uuid, kind, taken_local FROM media WHERE show_id=? AND removed=0 "
                                                "ORDER BY taken_at", (s["id"],))]
    return sorted(out, key=lambda s: s["tiny"])  # stable: probably-not-shows last


def _prefill(s, acts, guess, cands) -> tuple[list[dict], str, str | None]:
    """The bill the form starts with, and where it came from: what you confirmed, your list's night when it's the
    only one it can be, else setlist.fm's first candidate."""
    if acts:
        return ([{"artist": a["artist"], "role": a["role"] or ("headliner" if a["position"] == 0 else "opener"),
                  "starts": (a["starts_local"] or "")[11:16]} for a in acts], "confirmed", s["venue"])
    if guess and guess.exact:
        names = _block(guess.blocks[0])["acts"]
        return ([{"artist": n, "role": "headliner" if i == 0 else "opener", "starts": ""} for i, n in enumerate(names)],
                "your list", _venue_for(names, cands))
    if cands:
        return ([{"artist": a["artist"], "role": "headliner" if i == 0 else "opener", "starts": ""}
                 for i, a in enumerate(cands[0]["acts"])], "setlist.fm", cands[0]["venue"])
    return [], "", None


def _venue_for(names: list[str], cands: list[dict]) -> str | None:
    keys = {listening.artist_key(n) for n in names}
    for c in cands:
        if any(listening.artist_key(a["artist"]) in keys for a in c["acts"]):
            return c["venue"]
    return None


def detail(conn, show_id: int) -> dict:
    s = conn.execute("SELECT * FROM shows WHERE id=?", (show_id,)).fetchone()
    if s is None:
        raise LookupError(f"no show {show_id}")
    guess = archive_list.guesses(conn).get(show_id)
    out = _summary(s, guess)
    cands = json.loads(s["candidates"] or "[]")
    acts = conn.execute("SELECT * FROM show_acts WHERE show_id=? ORDER BY position", (show_id,)).fetchall()
    media = conn.execute("""SELECT kind, taken_local, duration, favorite, act_position, duplicate_of IS NOT NULL AS dup
                            FROM media WHERE show_id=? AND removed=0 ORDER BY taken_at""", (show_id,)).fetchall()
    bill, source, venue = _prefill(s, acts, guess, cands)
    out.update({
        "clips": [{"time": m["taken_local"][11:16], "kind": m["kind"], "seconds": round(m["duration"] or 0),
                   "favorite": bool(m["favorite"]), "act": m["act_position"], "trimmed_copy": bool(m["dup"])}
                  for m in media],
        "candidates": [{"venue": c["venue"], "city": c["city"], "why": c.get("why", []),
                        "acts": [{"artist": a["artist"], "tour": a.get("tour"), "songs": len(a.get("songs") or []),
                                  "url": a.get("url")} for a in c["acts"]]} for c in cands],
        "bill": bill, "bill_source": source, "venue_suggestion": venue,
        "venues": list(dict.fromkeys(v for v in [s["venue"], venue, *(c["venue"] for c in cands), s["place"]] if v)),
        "roles": list(archive.ROLES),
    })
    return out


def save(conn, show_id: int, acts: list[dict], venue: str | None, rating: int | None, notes: str | None) -> dict:
    """Confirm the night as the form has it. acts: [{artist, role, starts ("HH:MM" or "")}], billing order. Rating and
    notes are set exactly as given (blank clears them). setlist.fm's setlist comes along for any act it has."""
    names = [a["artist"].strip() for a in acts if a.get("artist", "").strip()]
    if not names:
        raise ValueError("add at least one act")
    if len({listening.artist_key(n) for n in names}) != len(names):
        raise ValueError("an act is listed twice")
    if rating is not None and not 1 <= rating <= 5:
        raise ValueError("rating is 1-5")
    roles = {a["artist"].strip(): a.get("role") or "opener" for a in acts if a.get("artist", "").strip()}
    splits = {a["artist"].strip(): a["starts"] for a in acts if a.get("artist", "").strip() and a.get("starts")}
    result = archive.confirm(conn, show_id, artists=names, venue=(venue or "").strip() or None, roles=roles,
                             splits=splits)
    conn.execute("UPDATE shows SET rating=?, notes=?, updated_at=? WHERE id=?",
                 (rating, (notes or "").strip() or None, now_iso(), show_id))
    conn.commit()
    return result


def skip(conn, show_id: int) -> None:
    archive.skip(conn, show_id)


def unskip(conn, show_id: int) -> None:
    """Back to waiting: suggested if setlist.fm had something, else as it was before matching."""
    s = conn.execute("SELECT candidates, candidates_checked_at FROM shows WHERE id=?", (show_id,)).fetchone()
    if s is None:
        raise LookupError(f"no show {show_id}")
    status = ("suggested" if json.loads(s["candidates"] or "[]") else
              "no_match" if s["candidates_checked_at"] else "unmatched")
    conn.execute("UPDATE shows SET status=?, updated_at=? WHERE id=?", (status, now_iso(), show_id))
    conn.commit()

