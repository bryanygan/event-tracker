"""Insightful caption lines about a clip's confirmed song (tracker/song_insights.py): every fact from a source, and
nothing said when a source doesn't back it."""
import json
from datetime import date

import pytest
import requests

from tracker import archive, clips, db, song_insights
from tests.test_clips import DAY, item, make_video

@pytest.fixture
def conn(tmp_path, monkeypatch):
    from tracker import config
    monkeypatch.setattr(config, "ARCHIVE_MEDIA_DIR", tmp_path / "media")
    c = db.connect(":memory:")
    yield c
    c.close()


SETLIST = ["Glass Hour", "Paper Moon", "Low Tide", "Halflight", "Night Swim", "Static Bloom"]


class FakeMB:
    def __init__(self, rec):
        self.rec, self.calls = rec, 0

    def find_recording(self, artist, title):
        self.calls += 1
        return self.rec


def ranks(top):
    return lambda artist: top


class FakeSetlistFm:
    configured = True

    def __init__(self, shows):
        self.shows = shows

    def tour_setlists(self, mbid, tour):
        return [{"date": date.fromisoformat(d), "songs": songs} for d, songs in self.shows]


def night(conn, tmp_path, song="Night Swim"):
    src = make_video(tmp_path / "v.mov", 9)
    archive.ingest(conn, [item("v", "2024-05-01T21:30:00-04:00", 9)])
    sid = conn.execute("SELECT id FROM shows").fetchone()["id"]
    archive.confirm(conn, sid, artists=["Velvet Static"], venue="Union Transfer")
    conn.execute("UPDATE show_acts SET mbid='mb-1', tour='Glass Tour', songs=?", (json.dumps(SETLIST),))
    clips.add(conn, "v", src)
    [card] = clips.picks(conn, DAY)["cards"]
    card = clips.name_song(conn, card["moment_id"], song, rewrite=False)
    return card


def tour(song_dates, song="Night Swim"):
    """Ten full setlists around the night (2024-05-01); the song only on the dates given."""
    days = ["2024-04-0%d" % d for d in range(1, 8)] + ["2024-05-01", "2024-05-03", "2024-05-05"]
    return [(d, ["Glass Hour", "Low Tide"] + ([song] if d in song_dates else [])) for d in days] + \
        [("2024-04-20", [])]  # logged without songs: not counted


def test_a_confirmed_song_gets_lines_with_something_to_say(conn, tmp_path):
    card = night(conn, tmp_path)
    rid = card["rendition_id"]
    mb = FakeMB({"first_release_date": "2019-03-01", "album": "Low Tide Hours"})
    top = [f"Song {i}" for i in range(30)]  # Night Swim isn't in their 30 most played: underrated
    won = {"won": [{"award": "Grammy Award for Best Rock Song", "year": 2021}], "nominated": []}
    song_insights.gather(conn, rid, mb=mb, ranks=ranks(top), grammys=lambda t, a: won,
                         setlistfm=FakeSetlistFm(tour({"2024-05-01"})))
    ins = song_insights.for_clip(conn, rid, today=date(2026, 12, 18))
    assert ins["age_years"] == 7 and ins["release_year"] == 2019 and ins["album"] == "Low Tide Hours"
    assert ins["grammy_won"]["year"] == 2021 and ins["underrated"] is True
    assert ins["first_on_tour"] is True and (ins["tour_plays"], ins["tour_shows"]) == (1, 10)
    assert "opened" not in ins and "closed" not in ins  # 5th of 6

    card = clips._card(conn, card["moment_id"])
    texts = [o["text"] for o in card["overlays"]]
    lead = [o for o in card["overlays"] if o["key"].startswith("insight_")]
    assert card["overlays"][:len(lead)] == lead  # insights lead
    assert "first time Velvet Static performed Night Swim on the Glass Tour" in texts
    assert "Velvet Static only played Night Swim at 1 of 10 shows on the Glass Tour" in texts
    assert "can you believe Night Swim won a grammy?!" in texts
    assert "Night Swim is definitely one of Velvet Static's most underrated songs" in texts
    assert any(o["why"] == "insight · setlist.fm" for o in lead)
    assert "Velvet Static - Night Swim (from Low Tide Hours, 2019) live in 2024" in card["descriptions"]

    # cached: a second gather asks nobody
    song_insights.gather(conn, rid, mb=mb, ranks=ranks(top), grammys=lambda t, a: won,
                         setlistfm=FakeSetlistFm([]))
    assert mb.calls == 1


def test_no_line_without_data_behind_it(conn, tmp_path):
    card = night(conn, tmp_path, song="Static Bloom")  # the closer
    rid = card["rendition_id"]

    def down(*a, **k):
        raise requests.RequestException("down")
    mb = FakeMB(None)
    top = ["Static Bloom", "Glass Hour"]  # their most played, but only 2 known: no "underrated" call either way
    song_insights.gather(conn, rid, mb=mb, ranks=ranks(top), grammys=down,
                         setlistfm=FakeSetlistFm(tour({"2024-04-01", "2024-04-02", "2024-04-03", "2024-04-04",
                                                       "2024-04-05", "2024-04-06", "2024-04-07", "2024-05-01"},
                                                      song="Static Bloom")))
    ins = song_insights.for_clip(conn, rid)
    assert ins == {"top_rank": 1, "closed": True, "tour": "Glass Tour"}  # played most nights: not rare, not first
    texts = [o["text"] for o in clips._card(conn, card["moment_id"])["overlays"]]
    assert "Static Bloom is Velvet Static's biggest song and you could feel it" in texts
    assert "Velvet Static closed the show with Static Bloom" in texts
    assert not any("grammy" in t or "years old" in t for t in texts)


def test_back_after_a_run_of_shows_without_it_and_fresh_songs(conn, tmp_path):
    card = night(conn, tmp_path)
    rid = card["rendition_id"]
    song_insights.gather(conn, rid, mb=FakeMB({"first_release_date": "2024-04-10", "album": None}),
                         ranks=ranks(None), grammys=lambda t, a: {"won": [], "nominated": []},
                         setlistfm=FakeSetlistFm(tour({"2024-04-01", "2024-05-01"})))
    ins = song_insights.for_clip(conn, rid, today=date(2024, 6, 1))
    assert ins["back_after"] == 6 and ins["weeks_old_at_show"] == 3 and "age_years" not in ins
    texts = [o["text"] for o in clips._card(conn, card["moment_id"])["overlays"]]
    assert "Velvet Static brought Night Swim back after 6 shows without it" in texts
    assert "Night Swim had only been out 3 weeks when i saw this" in texts


def test_an_unconfirmed_song_has_no_insights(conn, tmp_path):
    card = night(conn, tmp_path)
    clips.decide_song(conn, card["moment_id"], False, rewrite=False)
    assert song_insights.gather(conn, card["rendition_id"], mb=FakeMB(None), ranks=ranks(None),
                                grammys=lambda t, a: {}, setlistfm=FakeSetlistFm([])) == {}


def test_a_source_that_was_down_is_asked_again_the_next_day(conn, tmp_path):
    card = night(conn, tmp_path)
    rid = card["rendition_id"]

    class Down:
        calls = 0

        def find_recording(self, artist, title):
            self.calls += 1
            raise requests.RequestException("503")
    mb = Down()
    kw = dict(ranks=ranks(None), grammys=lambda t, a: {"won": [], "nominated": []}, setlistfm=FakeSetlistFm([]))
    song_insights.gather(conn, rid, mb=mb, **kw)
    song_insights.gather(conn, rid, mb=mb, **kw)
    assert mb.calls == 1  # cached for now
    conn.execute("UPDATE song_insights SET checked_at='2020-01-01T00:00:00+00:00' WHERE kind='song'")
    ok = FakeMB({"first_release_date": "2019-03-01", "album": None})
    assert song_insights.gather(conn, rid, mb=ok, **kw)["release_year"] == 2019
    stored = json.loads(conn.execute("SELECT data FROM song_insights WHERE kind='song'").fetchone()[0])
    assert "incomplete" not in stored


def test_a_song_in_every_setlist_of_the_tour_is_a_staple(conn, tmp_path):
    card = night(conn, tmp_path, song="Glass Hour")  # in all ten full setlists
    rid = card["rendition_id"]
    song_insights.gather(conn, rid, mb=FakeMB(None), ranks=ranks(None), grammys=lambda t, a: {"won": [], "nominated": []},
                         setlistfm=FakeSetlistFm(tour(set())))
    assert song_insights.for_clip(conn, rid)["every_show"] == 10
    texts = [o["text"] for o in clips._card(conn, card["moment_id"])["overlays"]]
    assert "Velvet Static played Glass Hour at all 10 shows on the Glass Tour" in texts
