"""On-screen text and descriptions for Post from Archive cards (tracker/clips.py). Templates, no model.

Lowercase, like the creator's own posts. Every line only uses facts it's given (artist, venue, year, role, times
seen, how many videos you kept from that night), all from confirmed shows. Never: a song name, a tour that
setlist.fm didn't name, "sold out", "first time", "best ever", a ticket price, or a memory nobody supplied. The
"relatable" lines are general fan feelings for you to pick or skip; none states a fact.

Variety: each card's list is shuffled by the moment (stable, so a refresh doesn't reorder it), lines you saved
or posted lately sink to the bottom, and clips.picks() makes each card in a batch lead with a different angle.
"""
from __future__ import annotations

import hashlib
import re
from datetime import datetime

ANGLES = ("nostalgic", "relatable", "funny", "fan", "understated", "facts")


def _o(key: str, angle: str, text: str) -> dict:
    return {"key": key, "text": text, "why": angle}


def overlays(f: dict) -> list[dict]:
    """Every on-screen line these facts support. f: artist?, year?, venue?, city?, role?, headliners?, tour?,
    times_seen, time_number, artists_seen, night_videos (your videos of this act that night), long (a long
    recording), upcoming? (a date string for a coming Philly show)."""
    a, y, v = f.get("artist"), f.get("year"), f.get("venue")
    philly = (f.get("city") or "").lower() == "philadelphia"
    out: list[dict] = []
    add = lambda key, angle, text: out.append(_o(key, angle, text))  # noqa: E731

    if a:
        # nostalgic
        add("still_not_over", "nostalgic", f"still not over {a} in {y}")
        add("once_a_week", "nostalgic", f"i think about this {a} show at least once a week")
        add("take_me_back", "nostalgic", f"take me back to {a} in {y}")
        add("rent_free", "nostalgic", f"this {a} show lives rent free in my head")
        add("reminiscing", "nostalgic", f"who else is reminiscing about {a}'s {'tour' if f.get('tour') else 'show'} in {y}")
        add("year_me", "nostalgic", f"{y} me had no idea how good this {a} show would be")
        add("rewatching", "nostalgic", f"rewatching my {a} videos instead of sleeping")
        if f.get("tour"):
            add("tour", "nostalgic", f"who else misses the {f['tour']}")
        # relatable / funny
        add("pov", "relatable", f"pov: it's {y} and you're at {a}")
        add("arm", "funny", f"my arm was dead after filming {a} but it was worth it")
        add("live_in_moment", "funny", f"recording {a} instead of living in the moment and i'd do it again")
        add("sound_on", "understated", f"{a}, sound on")
        add("listen", "understated", f"just listen to {a} live")
        add("from_where", "understated", f"what {a} sounded like from where i was standing")
        add("missed_it", "fan", f"if you missed {a} in {y}, this is what it looked like")
        add("talk_about", "fan", f"not enough people talk about this {a} show")
        if v:
            add("at_venue", "facts", f"{a} at {v}, {y}")
        if philly:
            add("philly", "facts", f"{a} in philly, {y}")
            add("pov_philly", "relatable", f"pov: you're at {a} in philly")
        if f.get("times_seen", 1) > 1:
            n = f["time_number"]
            add("nth_time", "fan", f"{_ordinal(n)} time seeing {a} live")
            add("seen_n", "fan", f"i've seen {a} {f['times_seen']} times and this was {_ordinal(n)}")
        if f.get("role") == "opener":
            hl = " & ".join(f.get("headliners") or [])
            add("opener", "fan", f"i saw {a} as an opener in {y}")
            if hl:
                add("opening_for", "fan", f"{a} opening for {hl} in {y}")
                add("came_for", "funny", f"came for {hl}, stayed for {a}")
        if f.get("role") == "guest" and f.get("headliners"):
            add("guest", "fan", f"{a} came out as a special guest at {' & '.join(f['headliners'])}'s show in {y}")
        if f.get("artists_seen", 0) >= 25:
            add("artists_seen", "fan", f"i've seen {f['artists_seen']} artists live. here's {a} in {y}")
        if (f.get("night_videos") or 0) >= 10:
            add("night_videos", "funny", f"i took {f['night_videos']} videos at this {a} show. here's one")
        if f.get("long"):
            add("couldnt_stop", "relatable", f"i couldn't stop filming during this one")
        if f.get("song"):  # only ever a song you confirmed on the card
            s, sa, rel = f["song"], f.get("song_artist"), f.get("song_relation")
            if sa and rel == "cover":  # someone else's song: you said how it's in this clip
                add("cover", "facts", f"{a} covering {s} by {sa}")
                add("cover_did", "fan", f"{a} doing {sa}'s {s} live")
                add("cover_year", "nostalgic", f"{a} covering {s} in {y}")
            elif sa and rel == "guest":
                add("guest_song", "facts", f"{sa} came out during {a}'s set for {s}")
                add("guest_song_year", "fan", f"{a} brought out {sa} for {s} in {y}")
                add("guest_song_sound", "understated", f"{a} & {sa}, {s}. sound on")
            elif sa and rel == "feature":
                add("feature", "facts", f"{a} doing their verse on {s} live")
                add("feature_of", "fan", f"{a}'s part on {sa}'s {s}, live in {y}")
            else:
                add("song_live", "facts", f"{a} performing {s} live")
                add("song_heard", "fan", f"if you've only heard {s} on headphones, this is it live")
            add("song_year", "nostalgic", f"{s} live, {y}")
            add("song_sound_on", "understated", f"{s}. sound on")
            if v:
                add("song_venue", "facts", f"{s} at {v}")
        if f.get("with"):  # more than one artist in the clip (you added them)
            w = " & ".join(f["with"])
            guests = [g for g in f.get("guests") or [] if g != f.get("song_artist")]
            if guests:
                g = " & ".join(guests)
                add("brought_out", "fan", f"when {a} brought out {g}")
                add("brought_out_year", "nostalgic", f"{a} bringing out {g} in {y}")
            add("same_stage", "facts", f"{a} & {w} on the same stage, {y}")
            add("with_sound_on", "understated", f"{a} x {w}. sound on")
        if f.get("upcoming"):
            add("debating", "fan", f"if you're debating tickets for {a}, this is what it looked like in {y}")
            add("coming_back", "fan", f"{a} is coming back to philly. here's {y}")

    # with or without an artist: general, nothing named
    add("forget", "relatable", "sometimes i forget i actually experienced this")
    add("two_am", "relatable", "i need to stop watching my old concert videos at 2am")
    add("pcd", "relatable", "the post concert depression from this one was ridiculous")
    add("recording", "relatable", "this is exactly why i refuse to stop recording at concerts")
    add("camera_roll", "understated", "found this in my camera roll and had to post it")
    add("relive", "nostalgic", "wish i could relive this night")
    add("sign", "relatable", "this is your sign to go to more concerts")
    add("turn_up", "understated", "turn your sound up for this one")
    if y:
        add("good_year", "nostalgic", f"{y} was a good year for concerts")
    if not a and y:
        add("pov_year", "relatable", f"pov: it's {y} and you're at a concert" + (" in philly" if philly else ""))
    return out


def insight_overlays(f: dict) -> list[dict]:
    """Lines with something to say about the song, from song_insights (each fact from a named source). Only for a
    song you confirmed on the act's own clip. `why` names the source."""
    a, s, i = f.get("artist"), f.get("song"), f.get("insights") or {}
    if not (a and s and i):
        return []
    out: list[dict] = []
    add = lambda key, src, text: out.append(_o(f"insight_{key}", f"insight · {src}", text))  # noqa: E731
    if i.get("age_years"):
        n = i["age_years"]
        add("age", "MusicBrainz", f"i can't believe {s} is {n} years old already")
        add("age_hits", "MusicBrainz", f"{s} came out {n} years ago and still hits like this")
    if i.get("weeks_old_at_show") is not None:
        w = i["weeks_old_at_show"]
        add("fresh", "MusicBrainz", f"{s} had only been out {w} week{'s' if w != 1 else ''} when i saw this"
            if w else f"{s} came out that week and {a} played it live")
    if i.get("grammy_won"):
        g = i["grammy_won"]
        n = i.get("grammy_wins") or 1
        add("grammy", "Wikidata", f"can you believe {s} won {'a grammy' if n == 1 else f'{n} grammys'}?!")
        add("grammy_live", "Wikidata", f"the grammy-winning {s}, live" + (f" ({g['year']} win)" if g.get("year") else ""))
    elif i.get("grammy_nominated"):
        add("grammy_nom", "Wikidata", f"{s} got a grammy nomination and this is why")
    if i.get("top_rank") == 1:
        add("biggest", "Deezer", f"{s} is {a}'s biggest song and you could feel it")
    elif i.get("top_rank"):
        add("big", "Deezer", f"{s} is one of {a}'s biggest songs and it showed")
    if i.get("underrated"):
        add("underrated", "Deezer", f"{s} is definitely one of {a}'s most underrated songs")
        add("underrated_talk", "Deezer", f"nobody talks about {s} enough")
    t = i.get("tour")
    if i.get("first_on_tour") and t:
        add("first_on_tour", "setlist.fm", f"first time {a} performed {s} on the {t}")
        add("finally", "setlist.fm", f"{a} changed up the setlist and finally played {s}")
    if i.get("back_after"):
        add("back_after", "setlist.fm", f"{a} brought {s} back after {i['back_after']} shows without it")
    if i.get("tour_plays") and t:
        add("rare", "setlist.fm", f"{a} only played {s} at {i['tour_plays']} of {i['tour_shows']} shows on the {t}")
    if i.get("every_show") and t:
        add("every_show", "setlist.fm", f"{a} played {s} at all {i['every_show']} shows on the {t}")
        add("staple", "setlist.fm", f"{s} didn't miss a single night of the {t}")
    if i.get("opened"):
        add("opened", "setlist", f"{a} opened the show with {s}")
    if i.get("closed"):
        add("closed", "setlist", f"{a} closed the show with {s}")
    if i.get("album") and _norm(i["album"]) != _norm(s):
        add("album", "MusicBrainz", f"{s} from {i['album']}, live")
    return out


def insight_descriptions(f: dict) -> list[str]:
    a, s, i, y = f.get("artist"), f.get("song"), f.get("insights") or {}, f.get("year")
    if not (a and s and i):
        return []
    out = []
    if i.get("album") and i.get("release_year") and _norm(i["album"]) != _norm(s):
        out.append(f"{a} - {s} (from {i['album']}, {i['release_year']}) live in {y}")
    if i.get("tour_plays") and i.get("tour"):
        out.append(f"{s} live: one of only {i['tour_plays']} times {a} played it on the {i['tour']}")
    if i.get("first_on_tour") and i.get("tour"):
        out.append(f"the first {s} of the {i['tour']}")
    if i.get("release_year") and not (i.get("album") and _norm(i["album"]) != _norm(s)):
        out.append(f"{a} - {s} ({i['release_year']}) live in {y}")
    return out


def descriptions(f: dict) -> list[str]:
    a, y, v = f.get("artist"), f.get("year"), f.get("venue")
    when = ""
    if f.get("show_date"):
        d = datetime.fromisoformat(f["show_date"])
        when = f"{d:%B} {d.year}".lower()
    philly = (f.get("city") or "").lower() == "philadelphia"
    out = []
    if a:
        billing = " & ".join([a, *(f.get("headliners") or [])]) if f.get("role") == "headliner" else a
        if v and when:
            out.append(f"{billing} at {v}, {when}".lower())
        out.append(f"throwback to {a}'s show in {y}")
        if philly:
            out.append(f"{a} live in philly, {y}")
        if when:
            out.append(f"from my camera roll: {a}, {when}")
        if v:
            out.append(f"{a} at {v} 🎶")
        if f.get("song"):
            s, sa, rel, at = f["song"], f.get("song_artist"), f.get("song_relation"), f" at {v}" if v else ""
            if sa and rel == "cover":
                out.insert(0, f"{a} - {s} ({sa} cover) (live{at}, {y})")
            elif sa and rel == "guest":
                out.insert(0, f"{a} & {sa} - {s} (live{at}, {y})")
            elif sa and rel == "feature":
                out.insert(0, f"{a} - their verse on {sa}'s {s} (live{at}, {y})")
            else:
                out.insert(0, f"{a} - {s} (live{at}, {y})")
            if philly:
                out.append(f"{a} performing {s} in philly")
        if f.get("with"):
            w = " & ".join(f["with"])
            out.append(f"{a} & {w}{' at ' + v if v else ''}, {when or y}")
        if f.get("long"):
            out.append(f"couldn't put my phone down during this {a} song")
        if f.get("role") == "opener" and f.get("headliners"):
            out.append(f"{a} opening for {' & '.join(f['headliners'])}, {y}")
        if f.get("times_seen", 1) > 1:
            out.append(f"{a} live, time {f['time_number']} of {f['times_seen']}")
    else:
        out.append(f"from the camera roll, {y}" if y else "from the camera roll")
        if v and when:
            out.append(f"{v}, {when}".lower())
        out.append("late night camera roll finds")
        if philly:
            out.append(f"philly concert camera roll, {y}" if y else "philly concert camera roll")
    return list(dict.fromkeys(out))


def _ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]", "", (text or "").lower()).strip()


def arrange(lines: list, seed: int, recent: set[str], text=lambda x: x["text"]) -> list:
    """Stable shuffle per moment, then lines you've saved or posted lately (normalized) moved to the end."""
    def k(item):
        h = hashlib.sha1(f"{seed}:{text(item)}".encode()).hexdigest()
        return (_norm(text(item)) in recent, h)
    return sorted(lines, key=k)


def lead_with_new_angle(cards: list[dict]) -> None:
    """In one batch, each card's first on-screen line takes an angle (and text) the cards above didn't."""
    used_angles: set[str] = set()
    used_text: set[str] = set()
    for c in cards:
        ov = c.get("overlays") or []
        if ov and ov[0]["key"].startswith(("clip_", "insight_")):  # written from this clip / an insight: it leads
            continue
        for i, o in enumerate(ov):
            if o["why"] not in used_angles and _norm(o["text"]) not in used_text:
                ov.insert(0, ov.pop(i))
                break
        if ov:
            used_angles.add(ov[0]["why"])
            used_text.add(_norm(ov[0]["text"]))
            if len(used_angles) >= len(ANGLES):
                used_angles.clear()
