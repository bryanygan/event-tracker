"""Your own list of the shows you've been to, lined up with the nights in your footage.

Two private files in data/archive/ (git-ignored: they're your real history):

    artistlist.txt   every act you've seen, oldest first. A blank line ends a night; within a night the headliner
                     is last. A festival's name on its own line ("Big Fest '24:") comes before its days.
    festivals.txt    each festival's name, then its days (blank line between days), so the tracker knows how many
                     of the blocks after that name are festival days. Lines starting with # are comments.

The list has no dates, so it's lined up by order. Festivals are the anchors: a festival in year Y with d days lands
on d nights in a row in Y. Between two anchors, the list's nights and your footage's nights pair up in order. When
the counts match, every night gets exactly one block. When they don't (a night with no footage, footage of a night
missing from the list), setlist.fm settles what it can: a night whose nearby setlists name an act from one block
is pinned to that block, and the nights around it pair up in order again. A night still unsettled gets the few blocks
it could be, and you pick.

These are suggestions only, like setlist.fm's candidates. Nothing is confirmed until you confirm it.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from . import config
from .listening import artist_key
from .search import fold


@dataclass
class Block:
    """One night in your list (or one festival day)."""
    number: int                      # 1-based, what you type in `confirm --from-list N`
    acts: list[str]                  # as written in your list, headliner last, "(x2)" marks removed
    festival: str | None = None      # "Big Fest '24" for a festival day
    day: int | None = None           # 1-based festival day
    year: int | None = None          # festivals only: from "'24"
    label: str | None = None         # a non-festival heading above the block ("Some Tour:")

    def describe(self) -> str:
        where = f"{self.festival} day {self.day}: " if self.festival else (f"{self.label}: " if self.label else "")
        return f"L{self.number} {where}{', '.join(self.acts)}"


@dataclass
class Guess:
    blocks: list[Block] = field(default_factory=list)
    exact: bool = False              # the only block this night can be


def _key(name: str) -> str:
    return fold(name.replace("‘", "'").replace("’", "'"))


def _clean(line: str) -> str:
    """"Name (x2)", "Name x2 (DJ Set)" -> "Name": the act, not which time you saw them."""
    line = re.sub(r"\s*\([^)]*\)\s*$", "", line.strip())
    return re.sub(r"\s+x\d+$", "", line).strip()


def _year(name: str) -> int | None:
    m = re.search(r"['‘’](\d{2})\b", name) or re.search(r"\b(20\d{2})\b", name)
    if not m:
        return None
    y = int(m.group(1))
    return y + 2000 if y < 100 else y


def _paragraphs(path: Path) -> list[list[str]]:
    """Blank-line-separated groups of non-comment lines."""
    out, cur = [], []
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("#"):
            continue
        if not line:
            if cur:
                out.append(cur)
                cur = []
            continue
        cur.append(line)
    if cur:
        out.append(cur)
    return out


def festival_days(path: Path) -> dict[str, int]:
    """festivals.txt → {festival key: number of days}."""
    days: dict[str, int] = {}
    current = None
    for para in _paragraphs(path):
        if para[0].endswith(":"):
            current = _key(para[0][:-1])
            days[current] = 0
            para = para[1:]
        if current and para:
            days[current] += 1
    return days


def parse(list_path: Path, festivals_path: Path | None = None) -> list[Block]:
    fest = festival_days(festivals_path) if festivals_path and festivals_path.exists() else {}
    blocks: list[Block] = []
    festival = year = label = None
    days_left = day = 0
    for para in _paragraphs(list_path):
        heading = None
        if para[0].endswith(":"):
            heading, para = para[0][:-1].strip(), para[1:]
        elif _key(para[0]) in fest:
            heading, para = para[0].strip(), para[1:]  # a festival's name without the colon
        if heading is not None:
            if _key(heading) in fest:
                festival, year, days_left, day, label = heading, _year(heading), fest[_key(heading)], 0, None
            else:
                festival, label, days_left = None, heading, 0
        if not para:
            continue
        # A heading inside a night ("Afterparty:" after the main acts) is the same night going on: keep its
        # acts in this block, the heading only as a label.
        parts = [x for x in para if x.endswith(":")]
        para = [x for x in para if not x.endswith(":")]
        if parts:
            label = " + ".join(filter(None, [label, *(x[:-1].strip() for x in parts)]))
        if days_left:
            day += 1
            days_left -= 1
            blocks.append(Block(len(blocks) + 1, [_clean(x) for x in para], festival, day, year))
        else:
            blocks.append(Block(len(blocks) + 1, [_clean(x) for x in para], label=label))
            label = None
    return blocks


def load() -> list[Block]:
    path = config.ARCHIVE_DIR / "artistlist.txt"
    if not path.exists():
        return []
    return parse(path, config.ARCHIVE_DIR / "festivals.txt")


def _span_hours(night) -> float:
    start, end = night["starts_at"], night["ends_at"]
    if not start or not end:
        return 0.0
    return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() / 3600


def _day_score(night) -> float:
    """How festival-like a night's footage is: hours it spans, capped; a day filmed over less than
    ARCHIVE_FESTIVAL_MIN_HOURS counts against the run (a festival day isn't filmed in an hour)."""
    hours = min(_span_hours(night), config.ARCHIVE_FESTIVAL_DAY_HOURS)
    return hours if hours >= config.ARCHIVE_FESTIVAL_MIN_HOURS else hours - config.ARCHIVE_FESTIVAL_MIN_HOURS


def _runs(fest_blocks: list[Block], nights: list) -> list[tuple[int, float]]:
    """Where this festival could be: (index of its first night, score) for every len(fest_blocks) nights in a row
    in the festival's year. Score = hours the footage spans (a festival day is filmed over 5-11 hours, a headline
    show over 1-4), capped per day so one marathon night can't carry a run."""
    n = len(fest_blocks)
    out = []
    for i in range(len(nights) - n + 1):
        run = nights[i:i + n]
        dates = [date.fromisoformat(r["show_date"]) for r in run]
        if fest_blocks[0].year and dates[0].year != fest_blocks[0].year:
            continue
        if any(b - a != timedelta(days=1) for a, b in zip(dates, dates[1:])):
            continue
        out.append((i, sum(_day_score(r) for r in run)))
    return out


def _anchors(blocks: list[Block], festivals: list[tuple[int, list[Block]]], nights: list) -> dict[int, int]:
    """Choose every festival's nights together, in list order: {festival's first block index: first night index}.
    Best total = span score minus ARCHIVE_LIST_MISMATCH_HOURS for each night the stretches between festivals
    can't pair up (list nights vs footage nights). A festival with no fitting run stays unanchored."""
    runs = [_runs(fest, nights) for _, fest in festivals]
    memo: dict[tuple[int, int, int], tuple[float, tuple]] = {}

    def best(i: int, n_pos: int, b_pos: int) -> tuple[float, tuple]:
        if i == len(festivals):
            return -config.ARCHIVE_LIST_MISMATCH_HOURS * abs((len(blocks) - b_pos) - (len(nights) - n_pos)), ()
        key = (i, n_pos, b_pos)
        if key not in memo:
            first, fest = festivals[i]
            # Leave this festival unanchored: its days count as ordinary list nights in the stretch.
            options = [best(i + 1, n_pos, b_pos)]
            for at, score in runs[i]:
                if at < n_pos:
                    continue
                gap = abs((first - b_pos) - (at - n_pos))
                rest, chosen = best(i + 1, at + len(fest), first + len(fest))
                options.append((score - config.ARCHIVE_LIST_MISMATCH_HOURS * gap + rest, ((first, at),) + chosen))
            memo[key] = max(options, key=lambda o: o[0])
        return memo[key]

    return dict(best(0, 0, 0)[1])


def align(blocks: list[Block], nights: list) -> dict[int, Guess]:
    """nights: real shows (not tiny, not skipped), oldest first, with id, show_date, media_count, starts_at,
    ends_at. Returns {show id: Guess}."""
    out: dict[int, Guess] = {}
    # Festivals in list order: [(first block index, its day blocks)]
    festivals: list[tuple[int, list[Block]]] = []
    for i, b in enumerate(blocks):
        if b.festival and b.day == 1:
            days = [blocks[i]]
            while i + len(days) < len(blocks) and blocks[i + len(days)].festival == b.festival:
                days.append(blocks[i + len(days)])
            festivals.append((i, days))
    anchors = _anchors(blocks, festivals, nights)
    segments = []          # (blocks between anchors, nights between anchors)
    b_pos = n_pos = 0
    for first, fest in festivals:
        if first not in anchors:
            continue       # no footage fits: its days stay in the stretch as ordinary nights
        at = anchors[first]
        segments.append((blocks[b_pos:first], nights[n_pos:at]))
        for block, night in zip(fest, nights[at:at + len(fest)]):
            out[night["id"]] = Guess([block], exact=True)
        b_pos, n_pos = first + len(fest), at + len(fest)
    segments.append((blocks[b_pos:], nights[n_pos:]))

    for seg_blocks, seg_nights in segments:
        _pair(seg_blocks, seg_nights, out)
    return out


def _candidate_keys(night) -> set[str]:
    """Artist keys of every setlist.fm setlist near this night (archive.match), empty before matching."""
    raw = night["candidates"] if "candidates" in night.keys() else None
    try:
        venues = json.loads(raw) if raw else []
    except (TypeError, ValueError):
        return set()
    return {artist_key(a["artist"]) for v in venues for a in v.get("acts", []) if a.get("artist")}


def _evidence_chain(seg_blocks: list[Block], seg_nights: list) -> list[tuple[int, int]]:
    """The longest in-order chain of (night, block) pairs where setlist.fm puts one of the block's acts near that
    night. Ties go to the chain closest to the straight in-order pairing."""
    keys = [{artist_key(a) for a in b.acts} for b in seg_blocks]
    pairs = [(j, k) for j, n in enumerate(seg_nights) if (ck := _candidate_keys(n))
             for k in range(len(seg_blocks)) if ck & keys[k]]
    if not pairs:
        return []
    ratio = len(seg_blocks) / max(1, len(seg_nights))
    best: list[tuple[int, float, list]] = []   # per pair: (chain length, -drift, chain)
    for i, (j, k) in enumerate(pairs):
        drift = abs(k - j * ratio)
        top = (1, -drift, [(j, k)])
        for (pj, pk), (n, d, chain) in zip(pairs[:i], best):
            if pj < j and pk < k and (n + 1, d - drift) > top[:2]:
                top = (n + 1, d - drift, chain + [(j, k)])
        best.append(top)
    return max(best, key=lambda t: t[:2])[2]


def _pair(seg_blocks: list[Block], seg_nights: list, out: dict[int, Guess]) -> None:
    """Pair a stretch of list nights with footage nights. setlist.fm agreeing with a block pins that night, and
    splits the stretch; each piece then pairs in order."""
    chain = _evidence_chain(seg_blocks, seg_nights)
    b_pos = n_pos = 0
    for j, k in chain + [(len(seg_nights), len(seg_blocks))]:
        _pair_in_order(seg_blocks[b_pos:k], seg_nights[n_pos:j], out)
        if j < len(seg_nights):
            out[seg_nights[j]["id"]] = Guess([seg_blocks[k]], exact=True)
        b_pos, n_pos = k + 1, j + 1


def _pair_in_order(seg_blocks: list[Block], seg_nights: list, out: dict[int, Guess]) -> None:
    if not seg_blocks:
        return
    slack = len(seg_blocks) - len(seg_nights)
    for j, night in enumerate(seg_nights):
        lo, hi = (j, j + slack) if slack >= 0 else (max(0, j + slack), min(j, len(seg_blocks) - 1))
        choices = seg_blocks[lo:hi + 1]
        if choices:
            out[night["id"]] = Guess(choices, exact=slack == 0)


def nights(conn) -> list:
    return conn.execute("SELECT id, show_date, media_count, starts_at, ends_at, candidates FROM shows "
                        "WHERE status != 'not_a_show' "
                        "AND media_count > ? ORDER BY show_date, starts_at", (config.ARCHIVE_TINY_SHOW,)).fetchall()


def guesses(conn) -> dict[int, Guess]:
    blocks = load()
    return align(blocks, nights(conn)) if blocks else {}


def act_keys(guess: Guess | None) -> set[str]:
    return {artist_key(a) for b in (guess.blocks if guess else []) for a in b.acts}


def find_block(number: int) -> Block:
    for b in load():
        if b.number == number:
            return b
    raise ValueError(f"no L{number} in your list")
