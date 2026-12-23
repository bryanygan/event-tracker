"""Extra captions written from what happens in a clip (Post from Archive). Opt-in, uses GEMINI_API_KEY.

A text-only call (no video is sent again): the moment as a video model described it, the facts verified for the
clip, and the creator's own caption style. It returns on-screen lines and descriptions that are shown on the card
next to the template ones (tracker/clip_copy.py), never instead of them.

Every line passes the same rules as the templates before it's kept: no "best ever", "sold out", "first time", ticket
prices or memories; a song only if you confirmed it; no number or date that isn't in the facts (llm.check_facts);
no quoted speech from the footage (an artist shouting a city name isn't where the show was). Lines that fail are
dropped and counted. Cached per moment and per the facts used, so naming the artist or confirming a song writes
them again, and nothing else does.

    .venv\\Scripts\\python -m tracker.clip_writer run      # every moment a video model analysed
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
from contextlib import closing

from . import analysis, clips, config, db, gemini, llm
from .store import now_iso

log = logging.getLogger(__name__)
MODEL = gemini.MODEL
PROMPT_VERSION = 1

# The creator's own captions (the archive brief and their posts), as examples of voice, not facts.
STYLE = ["throwback to [artist]'s concert in [year]", "who else is reminiscing about [artist]'s show in [year]",
         "sometimes i forget i actually experienced this", "i need to stop watching my old concert videos at 2am",
         "the post concert depression from this one was ridiculous",
         "this is exactly why i refuse to stop recording at concerts", "pov: it's [year] and you're at [artist]"]

PROMPT = """Write for a Philly concert creator who talks like a fan texting friends.
Use casual, mostly lowercase language. Light humor is welcome when it fits.
Lead with the detail that makes this recording worth watching. Short, natural
phrasing beats a polished promotional line. Do not force slang or emojis.

You receive verified facts, an observed moment and examples of the creator's voice. Use only the supplied facts.
Do not copy the examples or treat them as facts about this recording.

Return five different short on-screen lines and two post descriptions. Give each line its angle (one of:
observational, nostalgic, funny, fan, relatable). Make at least three lines depend on something specific that
happens in this moment. Keep each line readable at a glance, ideally under 12 words. A description should add
something rather than repeat a line.

Do not invent a memory, an opinion, a ticket price, a prior attendance count, a song, a tour, a city, or how the
creator felt. Never say best ever, first time, sold out, or that everyone knew every word. Do not quote lyrics or
anything said on stage. Avoid empty hype, engagement bait and forced questions. If the moment is vague, write
simple observational lines.

FACTS (verified): {facts}
MOMENT (what a video model saw and heard): {moment}
CREATOR'S VOICE (examples only): {style}"""

SCHEMA = {"type": "OBJECT", "properties": {
    "overlays": {"type": "ARRAY", "items": {"type": "OBJECT", "properties": {
        "text": {"type": "STRING"}, "angle": {"type": "STRING"}}, "required": ["text", "angle"]}},
    "descriptions": {"type": "ARRAY", "items": {"type": "STRING"}}},
    "required": ["overlays", "descriptions"]}

BANNED = re.compile(r"\b(best (ever|show|concert|performance|night)|sold[- ]out|selling out|first time|ticket|"
                    r"\$\d|every (single )?word|everyone knew|lyrics?|i remember|i cried|i felt|tour)\b", re.I)
QUOTED = re.compile(r"['‘’\"“”][^'\"‘’“”]{2,60}['‘’\"“”]")


def _moment_text(m) -> str:
    """The analysis's description without quoted speech or claims the creator didn't make."""
    text = f"{m['evidence'] or ''} Why it's good: {m['reason'] or ''}. Tags: {', '.join(json.loads(m['tags'] or '[]'))}."
    text = QUOTED.sub("(speech)", text)
    return re.sub(r"(?i)\b(for )?(selling|sold) out( the venue)?\b|\bshouts? out \w+", "", text)


def _facts(card_facts: dict) -> dict:
    keep = {k: card_facts[k] for k in ("artist", "venue", "year", "role", "headliners", "song", "song_artist")
            if card_facts.get(k)}
    if card_facts.get("role") == "opener":
        keep["note"] = "they were an opening act that night"
    rel = card_facts.get("song_relation")
    if rel and card_facts.get("song_artist"):
        keep["song_note"] = {"cover": "the artist is covering someone else's song",
                             "feature": "the artist is performing their feature verse on someone else's song",
                             "guest": "the song's artist came out as a guest to perform it"}[rel]
    ins = card_facts.get("insights") or {}
    said = {k: ins[k] for k in ("release_year", "age_years", "album", "grammy_won", "grammy_wins", "grammy_nominated", "tour",
                                "first_on_tour", "back_after", "tour_plays", "tour_shows", "every_show", "opened", "closed")
            if ins.get(k)}
    if said:
        keep["song_facts"] = said  # verified (MusicBrainz, Wikidata, setlist.fm): usable in a line
    if card_facts.get("with"):
        keep["also_on_stage"] = card_facts["with"]
        if card_facts.get("guests"):
            keep["brought_out_as_guests"] = card_facts["guests"]
    return keep


def _ok(line: str, facts: dict, setlist: set[str]) -> bool:
    if not line or len(line) > 140 or BANNED.search(line):
        return False
    low = line.lower()
    if "tour" in low and not facts.get("tour"):
        return False
    if any(s and s in low for s in setlist if s != (facts.get("song") or "").lower()):
        return False  # a song you haven't confirmed
    return not llm.check_facts({"hook": line, "script": "", "caption": ""}, facts)


def write(conn, moment_id: int) -> dict:
    """Extra lines for one analysed moment (cached)."""
    m = conn.execute("""SELECT mo.*, r.uuid FROM moments mo JOIN renditions r ON r.id = mo.rendition_id
                        WHERE mo.id=?""", (moment_id,)).fetchone()
    if m is None or m["origin"] != analysis.GEMINI:
        raise ValueError("only moments a video model described can be written from")
    card = clips._card(conn, moment_id)
    facts = _facts(card["facts"])
    fh = hashlib.sha1(json.dumps(facts, sort_keys=True).encode()).hexdigest()[:16]
    done = conn.execute("SELECT * FROM moment_copy WHERE moment_id=? AND facts_hash=? AND prompt_version=?",
                        (moment_id, fh, PROMPT_VERSION)).fetchone()
    if done:
        return {"cached": True, "overlays": json.loads(done["overlays"]), "descriptions": json.loads(done["descriptions"])}
    if analysis.spent(conn) + 0.002 > config.ARCHIVE_ANALYSIS_BUDGET_USD:
        raise analysis.BudgetExceeded(f"${analysis.spent(conn):.2f} spent")
    prompt = PROMPT.format(facts=json.dumps(facts) if facts else "none: don't name anyone",
                           moment=_moment_text(m), style=json.dumps(STYLE))
    body = {"contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "responseSchema": SCHEMA, "temperature": 0.9}}
    r = gemini._call("POST", f"{gemini.API}/v1beta/models/{MODEL}:generateContent", json=body, timeout=120).json()
    usage = r.get("usageMetadata") or {}
    cost = (usage.get("promptTokenCount", 0) * gemini.PRICE_IN
            + (usage.get("candidatesTokenCount", 0) + usage.get("thoughtsTokenCount", 0)) * gemini.PRICE_OUT) / 1e6
    try:
        out = json.loads("".join(p.get("text", "") for p in r["candidates"][0]["content"]["parts"]))
    except (KeyError, IndexError, json.JSONDecodeError):
        out = {"overlays": [], "descriptions": []}
    setlist = {s.lower() for row in conn.execute(
        """SELECT a.songs FROM media me JOIN show_acts a ON a.show_id = me.show_id WHERE me.uuid=?""", (m["uuid"],))
        for s in json.loads(row["songs"] or "[]") if len(s) > 3}
    overlays = [{"text": o["text"].strip(), "angle": (o.get("angle") or "observational").lower()[:20]}
                for o in out.get("overlays", [])[:8] if _ok(o.get("text", "").strip(), facts, setlist)]
    descriptions = [d.strip() for d in out.get("descriptions", [])[:4] if _ok(d.strip(), facts, setlist)]
    dropped = len(out.get("overlays", [])[:8]) + len(out.get("descriptions", [])[:4]) - len(overlays) - len(descriptions)
    conn.execute("""INSERT OR REPLACE INTO moment_copy (moment_id, facts_hash, model, prompt_version, overlays, descriptions,
                    dropped, cost_usd, created_at) VALUES (?,?,?,?,?,?,?,?,?)""",
                 (moment_id, fh, MODEL, PROMPT_VERSION, json.dumps(overlays), json.dumps(descriptions), dropped, cost,
                  now_iso()))
    conn.commit()
    return {"cached": False, "overlays": overlays, "descriptions": descriptions, "dropped": dropped, "cost_usd": cost}


def cached(conn, moment_id: int, card_facts: dict) -> dict | None:
    """The lines already written for this moment with these facts (no call)."""
    fh = hashlib.sha1(json.dumps(_facts(card_facts), sort_keys=True).encode()).hexdigest()[:16]
    row = conn.execute("SELECT overlays, descriptions FROM moment_copy WHERE moment_id=? AND facts_hash=? AND prompt_version=?",
                       (moment_id, fh, PROMPT_VERSION)).fetchone()
    return {"overlays": json.loads(row["overlays"]), "descriptions": json.loads(row["descriptions"])} if row else None


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cmd", choices=["run"])
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    with closing(db.connect()) as conn:
        ids = [r["id"] for r in conn.execute(
            """SELECT mo.id FROM moments mo JOIN renditions r ON r.id = mo.rendition_id AND r.fingerprint = mo.fingerprint
               WHERE mo.origin = ? ORDER BY mo.id""", (analysis.GEMINI,))]
        total, kept, dropped = 0.0, 0, 0
        for mid in ids:
            try:
                res = write(conn, mid)
            except analysis.BudgetExceeded as exc:
                print("stopped:", exc)
                break
            except gemini.GeminiError as exc:
                print(mid, "failed:", exc)
                continue
            total += res.get("cost_usd", 0)
            kept += len(res["overlays"]) + len(res["descriptions"])
            dropped += res.get("dropped", 0)
        print(json.dumps({"moments": len(ids), "lines_kept": kept, "lines_dropped": dropped, "cost_usd": round(total, 4)}))


if __name__ == "__main__":
    main()
