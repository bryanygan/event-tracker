"""Your own list of shows lined up with the nights in your footage (tracker/archive_list.py). Invented names only."""
import json

import pytest

from tracker import archive, archive_list as al, config, db

LIST = """Opener One
Headliner One

Big Fest '24:
Day1 A
Day1 B

Day2 A
Day2 B (x2)

Small Act
Mid Act
Main Act
Afterparty:
Main Act x2 (DJ Set)

Big Fest '25
Late One

Late Two
"""

FESTIVALS = """# comment
Big Fest '24:
Day1 A
Day1 B

Day2 A
Day2 B

Big Fest '25:
Fest25 Only
"""


@pytest.fixture
def files(tmp_path, monkeypatch):
    (tmp_path / "artistlist.txt").write_text(LIST, encoding="utf-8")
    (tmp_path / "festivals.txt").write_text(FESTIVALS, encoding="utf-8")
    monkeypatch.setattr(config, "ARCHIVE_DIR", tmp_path)
    return tmp_path


def test_parse_blocks_festival_days_and_afterparty(files):
    blocks = al.load()
    assert [b.acts for b in blocks] == [["Opener One", "Headliner One"], ["Day1 A", "Day1 B"], ["Day2 A", "Day2 B"],
                                        ["Small Act", "Mid Act", "Main Act", "Main Act"], ["Late One"], ["Late Two"]]
    assert (blocks[1].festival, blocks[1].day, blocks[1].year) == ("Big Fest '24", 1, 2024)
    assert blocks[2].day == 2 and blocks[3].festival is None and blocks[3].label == "Afterparty"
    # "Big Fest '25" on its own line is a heading (it's in festivals.txt) with one day: "Late One"
    assert blocks[4].festival == "Big Fest '25" and blocks[5].festival is None


def night(i, d, hours, n=20):
    """A night whose footage starts at noon UTC and spans `hours`."""
    return {"id": i, "show_date": d, "media_count": n, "starts_at": f"{d}T12:00:00+00:00",
            "ends_at": f"{d}T{12 + hours:02d}:00:00+00:00"}


def nights_fixture():
    return [night(1, "2024-03-01", 2),
            night(2, "2024-06-06", 2),           # a headline show the day before the festival
            night(3, "2024-06-07", 9), night(4, "2024-06-08", 10),
            night(5, "2024-09-01", 3)]


def test_festival_anchors_on_its_long_days_and_the_rest_pairs_in_order(files):
    blocks = [b for b in al.load() if b.number <= 4]
    g = al.align(blocks, nights_fixture())
    assert g[3].exact and g[3].blocks[0].day == 1 and g[4].blocks[0].day == 2
    # before the festival: 1 list night, 2 footage nights → each could be L1
    assert [b.number for b in g[1].blocks] == [1] and not g[1].exact
    # after: 1 list night, 1 footage night → exact
    assert g[5].exact and g[5].blocks[0].number == 4


def with_setlists(n, *artists):
    n["candidates"] = json.dumps([{"venue": "V", "acts": [{"artist": a} for a in artists]}])
    return n


def test_setlistfm_pins_a_night_and_the_rest_pair_around_it():
    blocks = [al.Block(i, acts) for i, acts in enumerate([["Alpha"], ["Bravo"], ["Charlie"], ["Delta"]], 1)]
    # 4 list nights, 4 footage nights, but one list night (Bravo) has no footage and one footage night isn't listed
    nights = [night(1, "2024-01-01", 2),
              with_setlists(night(2, "2024-02-01", 2), "CHARLIE", "Someone Elsewhere"),
              night(3, "2024-02-05", 2),                                  # not on the list: nothing left for it
              with_setlists(night(4, "2024-03-01", 2), "Delta")]
    g = al.align(blocks, nights)
    assert g[2].exact and g[2].blocks[0].number == 3
    assert g[4].exact and g[4].blocks[0].number == 4
    # before Charlie: Alpha and Bravo for one night → still a choice; after Charlie, before Delta: none left
    assert [b.number for b in g[1].blocks] == [1, 2] and not g[1].exact
    assert 3 not in g


def test_setlistfm_evidence_out_of_order_is_ignored():
    blocks = [al.Block(i, acts) for i, acts in enumerate([["Alpha"], ["Bravo"]], 1)]
    nights = [with_setlists(night(1, "2024-01-01", 2), "Bravo"), with_setlists(night(2, "2024-02-01", 2), "Alpha")]
    g = al.align(blocks, nights)
    # only one of the two pairs can hold; whichever wins, the other night isn't pinned to a block before it
    pinned = [(i, g[i].blocks[0].number) for i in g if g[i].exact]
    assert len(pinned) == 1


def test_a_festival_without_footage_stays_unanchored(files):
    g = al.align(al.load(), [night(1, "2023-01-01", 2)])
    assert 1 in g and not any(b.festival for b in g[1].blocks[:1])


UT = (39.9615, -75.1556)


def clip(uuid, taken_at):
    return {"uuid": uuid, "filename": uuid, "kind": "video", "taken_at": taken_at, "lat": UT[0], "lon": UT[1],
            "place": "Union Transfer", "city": "Philadelphia", "state": "PA", "country": "US", "duration": 20}


def test_confirm_from_list_takes_the_night_headliner_first_and_setlistfm_data_where_it_matches(files):
    conn = db.connect(":memory:")
    archive.ingest(conn, [clip(f"c{i}", f"2024-09-01T20:{i:02d}:00-04:00") for i in range(5)])
    sid = conn.execute("SELECT id FROM shows").fetchone()["id"]
    cand = [{"venue": "Union Transfer", "venue_id": "v", "city": "Philadelphia", "score": 0, "why": [],
             "acts": [{"artist": "MAIN ACT", "mbid": "m", "setlist_id": "s", "url": "u", "tour": "T", "songs": ["a"]}]}]
    conn.execute("UPDATE shows SET candidates=?, status='suggested' WHERE id=?", (json.dumps(cand), sid))
    result = archive.confirm(conn, sid, from_list=4)
    assert result["acts"] == ["Main Act", "Mid Act", "Small Act"]  # deduped, headliner first
    assert result["venue"] == "Union Transfer"
    act = conn.execute("SELECT * FROM show_acts WHERE show_id=? AND position=0", (sid,)).fetchone()
    assert act["setlistfm_id"] == "s" and json.loads(act["songs"]) == ["a"]


def test_confirm_from_list_needs_a_number_when_the_night_is_ambiguous(files):
    conn = db.connect(":memory:")
    archive.ingest(conn, [clip(f"a{i}", f"2024-03-01T20:{i:02d}:00-04:00") for i in range(5)]
                   + [clip(f"b{i}", f"2024-03-08T20:{i:02d}:00-04:00") for i in range(5)])
    sid = conn.execute("SELECT id FROM shows ORDER BY show_date").fetchone()["id"]
    with pytest.raises(ValueError, match="could be any of"):
        archive.confirm(conn, sid, from_list=0)
