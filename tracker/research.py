"""Reading material and footage are separate from alert facts and AI prompts."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from . import config


def subjects(conn, facts: dict, event_ids: list[str]) -> list[str]:
    """Only acts attached to this idea. Never infer an artist from freeform copy or notes."""
    if facts.get("format") in ("big_game", "team_week", "experience", "things_to_do"):
        return []
    rows = [facts, facts.get("record"), facts.get("show")]
    for key in ("shows", "records", "releases", "albums", "artists_to_watch"):
        rows.extend(facts.get(key) or [])
    names = list(facts.get("other_artists") or [])
    for row in rows:
        if not row or row.get("kind") in ("game", "experience"):
            continue
        names.append(row.get("artist"))
        if row.get("support") and ", " not in row["support"]:
            names.append(row["support"])
    # Artist names can contain commas. For multi-act bills use the individual credits.
    if event_ids:
        names.extend(r["name"] for r in conn.execute(
            f"""SELECT a.name FROM event_attractions e JOIN attractions a ON e.attraction_id=a.id
                WHERE e.position>0 AND e.event_id IN ({','.join('?' * len(event_ids))})""", event_ids))
    return list(dict.fromkeys(name.strip() for name in names if name and name.strip()))


def reading(conn, artists: list[str] | None = None, now: datetime | None = None) -> list[dict]:
    """Keep slow feeds visible even when other outlets publish hundreds of headlines.
    An alert match is a lead to check. Require a whole name, and never match a short name in an excerpt.
    """
    if artists == []:
        return []
    now = now or datetime.now(timezone.utc)
    patterns = [(name, re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)", re.I)) for name in artists or []]
    rows, seen = [], set()
    for key, feed in config.RESEARCH_FEEDS.items():
        since = (now - timedelta(days=180 if key == "song-exploder" else 30)).isoformat()
        articles = conn.execute(
            """SELECT a.title, a.url, a.excerpt, COALESCE(a.published_at,a.fetched_at) AS seen_at
               FROM articles a JOIN news_sources s ON s.id=a.source_id
               WHERE s.key=? AND s.enabled=1 AND COALESCE(a.published_at,a.fetched_at)>=?
               ORDER BY seen_at DESC, a.id DESC LIMIT 300""", (key, since))
        count = 0
        for a in articles:
            if not (a["url"] or "").startswith(("https://", "http://")) or a["url"] in seen:
                continue
            name = next((n for n, p in patterns if p.search(a["title"]) or
                         (len(n) >= 5 and p.search(a["excerpt"] or ""))), None)
            if artists and not name:
                continue
            seen.add(a["url"])
            rows.append({**dict(a), "outlet": feed["name"], "focus": feed["focus"], "match": name})
            count += 1
            if count >= (3 if artists else 60):
                break
    return sorted(rows, key=lambda a: a["seen_at"], reverse=True)
