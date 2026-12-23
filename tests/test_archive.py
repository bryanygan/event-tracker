"""Concert archive step 1: manifest ingest, grouping clips into shows, setlist.fm candidates, confirming."""
import json
from datetime import date

import pytest
import responses

from tracker import archive, db
from tracker.fetchers import setlistfm as sf

UNION_TRANSFER = (39.9615, -75.1556)
FILLMORE = (39.9667, -75.1339)        # ~1.3 mi from Union Transfer... close, but another venue
MSG = (40.7505, -73.9934)             # New York
PHILLY_CITY = {"lat": 39.9524, "long": -75.1636}
NYC_CITY = {"lat": 40.7143, "long": -74.006}


def clip(uuid, taken_at, where=UNION_TRANSFER, kind="video", duration=30.0, place="Union Transfer",
         city="Philadelphia", **extra):
    lat, lon = where if where else (None, None)
    return {"uuid": uuid, "filename": f"IMG_{uuid}.MOV", "kind": kind, "taken_at": taken_at, "lat": lat, "lon": lon,
            "place": place if where else None, "city": city if where else None, "state": "PA", "country": "US",
            "duration": duration if kind == "video" else None, "width": 1080, "height": 1920, "edited": False,
            "cloud_only": True, "bytes": 1000, "favorite": False, "labels": ["Concert"], **extra}


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    yield c
    c.close()


def shows(conn):
    return conn.execute("SELECT * FROM shows ORDER BY show_date, id").fetchall()


def members(conn, show_id):
    return [r["uuid"] for r in conn.execute("SELECT uuid FROM media WHERE show_id=? AND removed=0 ORDER BY taken_at", (show_id,))]


# --- ingest + group ----------------------------------------------------------------------------------------------

def test_a_night_with_an_opener_gap_and_an_encore_after_midnight_is_one_show(conn):
    items = [
        clip("a", "2025-10-15T20:05:00-04:00"),   # opener
        clip("b", "2025-10-15T22:40:00-04:00"),   # headliner, 2h35 later: under the 3h gap
        clip("c", "2025-10-16T00:20:00-04:00"),   # encore after midnight: still the 15th's show
        clip("d", "2025-10-16T19:30:00-04:00"),   # next night, same venue: another show
    ]
    result = archive.ingest(conn, items)
    assert result["added"] == 4 and result["shows"] == 2
    first, second = shows(conn)
    assert first["show_date"] == "2025-10-15" and members(conn, first["id"]) == ["a", "b", "c"]
    assert second["show_date"] == "2025-10-16" and members(conn, second["id"]) == ["d"]
    assert first["place"] == "Union Transfer" and first["video_count"] == 3


def test_a_long_gap_or_another_venue_starts_a_new_show(conn):
    archive.ingest(conn, [
        clip("a", "2025-06-07T14:00:00-04:00"),
        clip("b", "2025-06-07T18:30:00-04:00"),                                   # 4.5 h later
        clip("c", "2025-06-07T21:00:00-04:00", where=FILLMORE, place="The Fillmore"),  # ~1.2 mi: see below
        clip("d", "2025-06-07T21:30:00-04:00", where=MSG, place="Madison Square Garden", city="New York"),
    ])
    groups = [members(conn, s["id"]) for s in shows(conn)]
    assert ["a"] in groups and ["d"] in groups
    assert ["b", "c"] in groups  # 1.3 mi is inside ARCHIVE_MAX_MILES (festival grounds are that wide)


def test_clips_without_location_join_by_time(conn):
    archive.ingest(conn, [clip("a", "2025-10-15T21:00:00-04:00"),
                          clip("b", "2025-10-15T21:30:00-04:00", where=None)])
    (show,) = shows(conn)
    assert members(conn, show["id"]) == ["a", "b"]


def test_trimmed_copies_point_at_the_longer_video(conn):
    archive.ingest(conn, [clip("full", "2025-10-15T21:00:00-04:00", duration=240),
                          clip("trim", "2025-10-15T21:00:01-04:00", duration=15),
                          clip("other", "2025-10-15T21:00:30-04:00", duration=15)])
    dup = {r["uuid"]: r["duplicate_of"] for r in conn.execute("SELECT uuid, duplicate_of FROM media")}
    assert dup == {"full": None, "trim": "full", "other": None}


def test_reingest_keeps_a_confirmed_show_and_marks_missing_clips_removed(conn):
    archive.ingest(conn, [clip("a", "2025-10-15T21:00:00-04:00"), clip("b", "2025-10-15T21:30:00-04:00")])
    (show,) = shows(conn)
    archive.confirm(conn, show["id"], artists=["Velvet Static"], venue="Union Transfer", rating=5)
    # Next export: an earlier clip was added (new first member) and "b" was removed from the album.
    result = archive.ingest(conn, [clip("z", "2025-10-15T20:30:00-04:00"), clip("a", "2025-10-15T21:00:00-04:00")])
    assert result["removed"] == 1 and result["new_shows"] == 0
    (again,) = shows(conn)
    assert again["id"] == show["id"] and again["status"] == "confirmed" and again["rating"] == 5
    assert members(conn, again["id"]) == ["z", "a"] and again["media_count"] == 2
    gone = conn.execute("SELECT removed, show_id FROM media WHERE uuid='b'").fetchone()
    assert gone["removed"] == 1 and gone["show_id"] == show["id"]  # kept, in case it comes back


def test_naive_times_are_philly_time_and_bad_rows_are_skipped(conn):
    result = archive.ingest(conn, [clip("a", "2025-01-10T21:00:00"), {"uuid": "x"}, clip("y", "not a date")])
    assert result["added"] == 1 and result["skipped"] == 2
    row = conn.execute("SELECT taken_at, taken_local FROM media").fetchone()
    assert row["taken_at"] == "2025-01-11T02:00:00+00:00" and row["taken_local"] == "2025-01-10T21:00:00"


# --- match -------------------------------------------------------------------------------------------------------

def setlist(sid, artist, venue, coords, songs=(), tour=None, tape=()):
    return {"id": sid, "url": f"https://www.setlist.fm/setlist/{sid}.html", "eventDate": "15-10-2025",
            "artist": {"name": artist, "mbid": f"mb-{artist}"},
            "venue": {"id": f"v-{venue}", "name": venue, "city": {"name": "Philadelphia", "coords": coords}},
            "tour": {"name": tour} if tour else None,
            "sets": {"set": [{"song": [{"name": s} for s in songs] + [{"name": t, "tape": True} for t in tape]}]}}


@responses.activate
def test_candidates_group_by_venue_rank_apple_place_first_and_drop_far_cities(conn):
    archive.ingest(conn, [clip("a", "2025-10-15T21:00:00-04:00")])
    (show,) = shows(conn)
    conn.execute("INSERT INTO artist_identities (key, name, tier, origin, seen_live, created_at) "
                 "VALUES ('velvetstatic', 'Velvet Static', 'core', 'manual', 0, 'x')")
    responses.get(f"{sf.BASE}/search/setlists", json={"total": 4, "setlist": [
        setlist("1", "Other Band", "The Fillmore Philadelphia", PHILLY_CITY, songs=["x"] * 18),
        setlist("2", "Opener Kid", "Union Transfer", PHILLY_CITY, songs=["o1", "o2"]),
        setlist("3", "Velvet Static", "Union Transfer", PHILLY_CITY, songs=["s1", "s2", "s3"],
                tour="Sister Tour", tape=["Intro Tape"]),
        setlist("4", "Far Away", "Somewhere", NYC_CITY, songs=["y"]),
    ]})
    client = sf.SetlistFmClient(api_key="k", min_interval=0)
    assert archive.match(conn, client) == 1
    assert responses.calls[0].request.params == {"date": "15-10-2025", "cityName": "Philadelphia", "p": "1"}
    show = conn.execute("SELECT * FROM shows").fetchone()
    cands = json.loads(show["candidates"])
    assert show["status"] == "suggested"
    assert [c["venue"] for c in cands] == ["Union Transfer", "The Fillmore Philadelphia"]  # NYC dropped
    top = cands[0]
    assert [a["artist"] for a in top["acts"]] == ["Velvet Static", "Opener Kid"]  # most songs first
    assert top["acts"][0]["songs"] == ["s1", "s2", "s3"] and top["acts"][0]["tour"] == "Sister Tour"
    assert any("Apple places" in w for w in top["why"]) and any("watchlist" in w for w in top["why"])


@responses.activate
def test_no_setlists_is_no_match_and_unconfigured_does_nothing(conn):
    archive.ingest(conn, [clip("a", "2025-10-15T21:00:00-04:00")])
    assert archive.match(conn, sf.SetlistFmClient(api_key="")) == 0
    responses.get(f"{sf.BASE}/search/setlists", status=404)  # setlist.fm's "no results"
    assert archive.match(conn, sf.SetlistFmClient(api_key="k", min_interval=0)) == 1
    assert shows(conn)[0]["status"] == "no_match"


def test_same_place_ignores_generic_venue_words():
    assert archive.same_place("Union Transfer", "Union Transfer")
    assert archive.same_place("The Fillmore", "The Fillmore Philadelphia")
    assert archive.same_place("Johnny Brenda's", "Johnny Brendas")
    assert not archive.same_place("The Met Philadelphia", "Franklin Music Hall")
    assert not archive.same_place(None, "Union Transfer")


# --- confirm -----------------------------------------------------------------------------------------------------

def _suggested_show(conn):
    archive.ingest(conn, [clip("open1", "2025-10-15T20:10:00-04:00"), clip("open2", "2025-10-15T20:40:00-04:00"),
                          clip("head1", "2025-10-15T21:30:00-04:00"), clip("enc", "2025-10-16T00:05:00-04:00")])
    (show,) = shows(conn)
    cands = [{"venue": "Union Transfer", "venue_id": "v1", "city": "Philadelphia", "score": 3, "why": [], "acts": [
        {"artist": "Opener Kid", "mbid": "m2", "setlist_id": "2", "url": "u2", "tour": None, "songs": ["o"] * 9},
        {"artist": "Velvet Static", "mbid": "m1", "setlist_id": "1", "url": "u1", "tour": "T", "songs": ["s"] * 8},
    ]}]
    conn.execute("UPDATE shows SET candidates=?, status='suggested' WHERE id=?", (json.dumps(cands), show["id"]))
    return show["id"]


def test_confirm_with_headliner_override_and_time_splits(conn):
    sid = _suggested_show(conn)
    conn.execute("INSERT INTO artist_identities (key, name, tier, origin, seen_live, created_at) "
                 "VALUES ('velvetstatic', 'Velvet Static', 'core', 'manual', 0, 'x')")
    result = archive.confirm(conn, sid, headliner="velvet static",
                             splits={"Opener Kid": "20:00", "Velvet Static": "21:15"}, rating=4, notes="insane")
    assert result["acts"] == ["Velvet Static", "Opener Kid"] and result["venue"] == "Union Transfer"
    assert result["assigned"] == 4 and result["seen_live_marked"] == 1
    pos = {r["uuid"]: r["act_position"] for r in conn.execute("SELECT uuid, act_position FROM media")}
    assert pos == {"open1": 1, "open2": 1, "head1": 0, "enc": 0}  # the 12:05 AM encore is after 21:15
    acts = conn.execute("SELECT * FROM show_acts WHERE show_id=? ORDER BY position", (sid,)).fetchall()
    assert acts[0]["starts_local"] == "2025-10-15T21:15" and json.loads(acts[0]["songs"]) == ["s"] * 8
    show = conn.execute("SELECT * FROM shows WHERE id=?", (sid,)).fetchone()
    assert (show["status"], show["rating"], show["notes"]) == ("confirmed", 4, "insane")


def test_multi_act_show_without_splits_leaves_clips_unassigned(conn):
    sid = _suggested_show(conn)
    result = archive.confirm(conn, sid)
    assert result["acts"] == ["Opener Kid", "Velvet Static"] and result["unassigned"] == 4


def test_confirm_by_hand_and_bad_input(conn):
    sid = _suggested_show(conn)
    result = archive.confirm(conn, sid, artists=["Moth Parade"], venue="PhilaMOCA")
    assert result == {"acts": ["Moth Parade"], "venue": "PhilaMOCA", "assigned": 4, "unassigned": 0,
                      "seen_live_marked": 0}
    with pytest.raises(ValueError):
        archive.confirm(conn, sid, pick=5)
    with pytest.raises(ValueError):
        archive.confirm(conn, sid, headliner="Nobody")
    with pytest.raises(ValueError):
        archive.confirm(conn, sid, rating=9)
    with pytest.raises(ValueError):
        archive.confirm(conn, 999)


def test_split_time_after_midnight_belongs_to_the_next_calendar_day():
    assert archive.split_time("2025-10-15", "21:10") == "2025-10-15T21:10"
    assert archive.split_time("2025-10-15", "0:30") == "2025-10-16T00:30"
    with pytest.raises(ValueError):
        archive.split_time("2025-10-15", "9pm")


def test_skip_marks_not_a_show(conn):
    archive.ingest(conn, [clip("a", "2025-10-15T21:00:00-04:00")])
    (show,) = shows(conn)
    archive.skip(conn, show["id"])
    assert shows(conn)[0]["status"] == "not_a_show"
    # Regrouping keeps the skip: the show isn't confirmed, but it still has its clips.
    archive.group(conn)
    assert shows(conn)[0]["status"] == "not_a_show"


# --- same-night merging (real data: a festival day split into 8 by GPS drift) -----------------------------------

FEST_GROUNDS = (40.7466, -73.8442)
DRIFT = (40.6950, -73.9900)           # ~8 mi off: the phone's location wandered (or the walk to the train)


def test_a_few_drifted_clips_dont_split_a_festival_day(conn):
    items = [clip("a", "2026-06-07T13:00:00-04:00", where=DRIFT, city="New York"),
             clip("b", "2026-06-07T13:20:00-04:00", where=FEST_GROUNDS, city="New York"),
             clip("c", "2026-06-07T13:45:00-04:00", where=DRIFT, city="New York")]
    items += [clip(f"m{i}", f"2026-06-07T{14 + i // 4}:{(i % 4) * 15:02d}:00-04:00", where=FEST_GROUNDS,
                   city="New York") for i in range(12)]
    items.append(clip("z", "2026-06-07T17:30:00-04:00", where=DRIFT, city="New York"))  # the walk out
    result = archive.ingest(conn, items)
    assert result["shows"] == 1
    (show,) = shows(conn)
    assert abs(show["lat"] - FEST_GROUNDS[0]) < 0.01  # median: the drift doesn't move the show


def test_two_big_shows_the_same_night_a_few_miles_apart_stay_apart(conn):
    items = [clip(f"a{i}", f"2025-10-15T19:{i * 5:02d}:00-04:00") for i in range(8)]                 # Union Transfer
    items += [clip(f"b{i}", f"2025-10-15T21:{i * 5:02d}:00-04:00", where=(39.9200, -75.1700)) for i in range(8)]  # ~3 mi
    archive.ingest(conn, items)
    assert len(shows(conn)) == 2


def test_tiny_shows_are_listed_last(conn, capsys):
    archive.ingest(conn, [clip(f"a{i}", f"2025-10-15T21:0{i}:00-04:00") for i in range(5)]
                   + [clip("lone", "2025-11-02T13:00:00-04:00", where=None)])
    archive.print_review(conn)
    out = capsys.readouterr().out
    assert out.index("Probably not shows") < out.index("2025-11-02") and out.index("2025-10-15") < out.index("Probably")
