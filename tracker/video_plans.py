"""Short, filmable alternatives to reading a whole roundup. Built only from stored listings.

The preview IS the draft. Use the same copy for both, and reject a stale selection if the
featured acts or dates change during a refresh. Never guess the creator's opinion.
"""
from __future__ import annotations

import hashlib
import json
from itertools import combinations

from . import templates


def _plan(key: str, label: str, hook: str, fallback: str, pitch: str, lines: list[str],
          cta: str, screen: list[str], items: list[dict], tags: list[str]) -> dict:
    if len(hook.split()) > templates.MAX_HOOK_WORDS:
        hook = fallback
    sources = [{"label": i.get("outlet") or i["artist"], "url": i["url"]} for i in items
               if (i.get("url") or "").startswith(("https://", "http://"))]
    artist_tags = ["".join(c for c in i["artist"] if c.isalnum()) for i in items if i.get("artist")]
    preview = {
        "script": "\n\n".join([templates.speakable("\n".join(lines)), cta]),
        "onscreen": screen,
        "caption": "\n".join([*screen, cta]),
        "hashtags": list(dict.fromkeys(tags + ["#" + tag for tag in artist_tags if tag and len(tag) <= 30])),
        "sources": sources,
    }
    stamp = hashlib.sha256(json.dumps([hook, preview], sort_keys=True).encode()).hexdigest()[:12]
    return {"key": f"{key}-{stamp}", "label": label, "hook": hook, "pitch": pitch, "style": "face-to-camera",
            "cta": cta, "preview": preview}


def _listing(s: dict) -> str:
    return " · ".join(x for x in (s["artist"], s.get("dates") or s["date"], s.get("time"), s["venue"]) if x)


def _events(facts: dict):
    fmt = facts.get("format")
    shows = [s for s in facts.get("shows") or [facts.get("show")]
             if s and s.get("artist") and s.get("venue") and s.get("date")
             and s.get("status") not in ("cancelled", "postponed")]
    tags = ["#Philly", "#PhillyEvents"]
    # A support field proves a shared bill, never the running order or set times.
    bill = next((s for s in shows if not s.get("kind") and s.get("support")
                 and s["support"] != s["artist"] and len(s["support"].split()) <= 14), None)
    if bill:
        yield _plan(
            "bill", "Beyond the headliner", f"Look below {bill['artist']} on this Philly lineup",
            "Look below the headliner on this Philly lineup",
            "Start tight on the other names on the poster. Pull back to reveal the headliner and date.",
            [f"{bill['support']}. That's who else is on the bill with {bill['artist']} at {bill['venue']} on {bill['date']}.",
             "YOUR TAKE: Pick one of those acts and name the song that sold you. What should we listen for?"],
            "Which song would you put someone on to first?",
            [f"Also playing · {bill['support']}", _listing(bill)], [bill], tags)

    if fmt == "presale" and len(shows) == len(facts.get("shows") or []) == 1:
        sales = facts.get("all_sales") or []
        public = next((s for s in sales if s.get("name") == templates.GENERAL), None)
        sale = templates.pretty_sale_name(sales[0]["name"]) if sales else ""
        if public and "presale" in sale.lower() and sales[0]["opens"] != public["opens"]:
            show, first = shows[0], sales[0]
            yield _plan(
                "public", "No presale access", f"No {show['artist']} presale access? Set this alarm instead",
                "No presale access? Set this alarm instead",
                "Show the early window first. Highlight the public sale time and hold it for a screenshot.",
                [f"The {sale} opens {first['opens']}.",
                 f"The general public sale opens {public['opens']}.",
                 f"That's for {show['artist']} at {show['venue']} on {show['date']}."],
                "Save the public sale time and check the listing before you buy.",
                [f"{sale} · {first['opens']}", f"Public sale · {public['opens']}", _listing(show)], [show], tags)

    free = next((s for s in shows if s.get("price") == "Free"), None)
    if free:
        yield _plan(
            "free", "Free find", f"What's free at {free['venue']}?", "Here's a free Philly plan",
            "Open on the listing's price. Reveal the event, then leave the date and location up.",
            [f"{free['artist']} at {free['venue']} is listed as free.",
             f"Mark your calendar for {free.get('dates') or free['date']}.",
             "YOUR TAKE: Who would you bring and why?"],
            "Check the listing for any sign-up steps before you go.",
            ["Listed as free", _listing(free)], [free], tags)

    singles = [s for s in shows if not s.get("end") and not s.get("dates")]

    def pairs():
        return ((a, b) for a, b in combinations(singles, 2) if a["artist"].casefold() != b["artist"].casefold())

    clash = next(((a, b) for a, b in pairs() if a["date"] == b["date"]
                  and a["venue"].casefold() != b["venue"].casefold()), None)
    if clash:
        a, b = clash
        yield _plan(
            "choice", "Same day", f"{a['artist']} or {b['artist']}? Same day. Pick one.",
            "Two Philly plans on the same day. Pick one.",
            "Put both names on screen. Point left and right for the options, then reveal your pick.",
            [f"On {a['date']}, there's {a['artist']} at {a['venue']}.",
             f"Or you could see {b['artist']} at {b['venue']}.",
             "YOUR TAKE: Pick one. Name the moment you'd hate to miss and why it wins."],
            "Which one are you choosing, and what tipped it?",
            [_listing(a), _listing(b)], [a, b], tags)
    room = next(((a, b) for a, b in pairs() if a["venue"] == b["venue"] and a["date"] != b["date"]
                 and a.get("city") == b.get("city")), None)
    if room:
        a, b = room
        yield _plan(
            "venue", "One venue", f"One trip to {a['venue']}. Which date are you picking?",
            "Same venue, different dates. Which one are you picking?",
            "Keep the venue name fixed. Swap the artist and date as you describe each option.",
            [f"At {a['venue']}, you've got {a['artist']} on {a['date']} and {b['artist']} on {b['date']}.",
             "YOUR TAKE: Give a different reason to go to each. Who would love each show?"],
            "Which date goes on your calendar?", [_listing(a), _listing(b)], [a, b], tags)


def _release_story(facts: dict):
    # This comparison needs two things you can actually play. Don't turn teases into reviews.
    if (facts.get("sensitive") or facts.get("story_type") not in ("album_release", "single_release")
            or facts.get("verification") not in ("confirmed", "corroborated")
            or facts.get("release_status") != "released" or facts.get("release_dates_reported")):
        return
    artist, title = facts.get("artist"), facts.get("release_title")
    earlier = next((r["title"] for r in facts.get("previous_releases") or []
                    if r.get("title") and r["title"] != title), None)
    if artist and title and earlier:
        sources = [s for s in facts.get("sources") or [] if s.get("outlet")]
        yield _plan(
            "compare", "Then and now", f"How does {artist} sound now compared to “{earlier}”?",
            "Same artist, two releases. What changed?",
            "Play both before recording. Cut between the titles as you explain the detail that caught your ear.",
            [f"“{title}” by {artist} is out now. Put it next to “{earlier}”.",
             "YOUR TAKE: Compare one detail you can hear in both, like the drums or the vocal delivery."],
            "Which one would you use to introduce a friend to this artist?",
            [artist, f"Then · {earlier}", f"Now · {title}"], [{"artist": artist}, *sources], ["#NewMusic"])


def _music(facts: dict):
    friday = facts["format"] == "new_music_friday"
    items = facts.get("releases" if friday else "albums") or []
    pair = next(((a, b) for a, b in combinations(items, 2) if a["artist"] != b["artist"]
                 and (friday or (a.get("date") and a["date"] == b.get("date")))), None)
    if not pair:
        return
    a, b = pair
    names = [f"“{i['title']}” by {i['artist']}" for i in pair]
    if friday:
        yield _plan(
            "replay", "Replay test", f"{a['artist']} or {b['artist']} for the ride home?",
            "Which new release gets the ride home?",
            "Listen to both first. Show each title as you name it. Pause before revealing your replay pick.",
            [f"On this week's New Music Friday list, I've got {names[0]} and {names[1]}.",
             "YOUR TAKE: Describe a sound you noticed in each, then say which one you'd replay and why."],
            "What part would you run back?", names, list(pair), ["#NewMusicFriday", "#NewMusic"])
    else:
        yield _plan(
            "calendar", "Release day", f"{a['artist']} and {b['artist']} have the same release date listed",
            "Two releases, one date. Which gets the first listen?",
            "Circle the shared date, then reveal both titles. Verify the dates before filming.",
            [f"Both are listed for {a['date']}. There's {names[0]} and {names[1]}.",
             "YOUR TAKE: Which one gets your first listen? Name an earlier song that explains your pick."],
            "Which are you playing first?", [f"Listed for {a['date']}", *names], list(pair), ["#NewMusic"])


def plans_for(facts: dict) -> list[dict]:
    fmt = facts.get("format")
    if fmt == "music_story":
        return list(_release_story(facts))
    if fmt in ("new_music_friday", "upcoming_albums"):
        return list(_music(facts))
    if fmt in ("new_tour", "presale", "weekend", "stacked_month", "recap", "things_to_do", "experience", "team_week"):
        return list(_events(facts))
    return []
