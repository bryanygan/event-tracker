"""Guessing which posts were which cuts, and the catalog handed to other tools. Invented names, no video files."""
import json

import pytest

from tracker import archive, catalog_export, db, post_match
from tests.test_clips import item


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    # one night: a 75 s recording, two cuts saved from it, and another raw recording; a second show weeks later
    archive.ingest(c, [item("orig", "2026-05-01T21:30:00-04:00", 75), item("cut-a", "2026-05-01T21:30:01-04:00", 12.6),
                       item("cut-b", "2026-05-01T21:30:01-04:00", 20.4), item("raw", "2026-05-01T22:10:00-04:00", 20.8),
                       item("later", "2026-06-20T22:10:00-04:00", 40)])
    first, second = [r["id"] for r in c.execute("SELECT id FROM shows ORDER BY show_date")]
    archive.confirm(c, first, artists=["Velvet Static"], venue="Union Transfer", notes="private: do not show")
    archive.confirm(c, second, artists=["Moth Parade", "Velvet Static"], venue="Union Transfer")
    yield c
    c.close()


def post(c, title, posted_at, seconds, views=None):
    pid = c.execute("INSERT INTO posts (title, url, posted_at, length_seconds, created_at) VALUES (?,?,?,?,'x')",
                    (title, f"https://example.com/{posted_at}", posted_at, seconds)).lastrowid
    if views:
        c.execute("INSERT INTO post_metrics (post_id, observed_at, views) VALUES (?,?,?)",
                  (pid, "2026-07-01T00:00:00+00:00", views))


def test_a_post_is_matched_by_artist_week_and_length_and_says_how_sure_it_is(conn):
    post(conn, "what a night #velvetstatic", "2026-05-03T12:00:00+00:00", 12, views=900)
    post(conn, "again #velvetstatic", "2026-05-04T12:00:00+00:00", 20)       # cut-b, but a raw recording fits too
    m = post_match.matches(conn)
    assert set(m) == {"cut-a", "cut-b"}
    assert m["cut-a"][0]["sure"] and m["cut-a"][0]["views"] == 900 and not m["cut-b"][0]["sure"]
    assert post_match.matches(conn, shift=5) == {}                           # wrong lengths find nothing here


@pytest.mark.parametrize("title, posted_at, seconds", [
    ("someone else #mothparade", "2026-05-03T12:00:00+00:00", 12),           # not who's in the video
    ("#velvetstatic", "2026-05-03T12:00:00+00:00", 13),                      # longer than the video
    ("#velvetstatic", "2026-05-20T12:00:00+00:00", 12),                      # weeks later: mostly coincidence
    ("#velvetstatic", "2026-05-01T12:00:00+00:00", 12),                      # before it was filmed
    ("got the #velvetstatic #vinyl", "2026-05-03T12:00:00+00:00", 12),       # not footage
    ("#velvetstatic", "2026-05-03T12:00:00+00:00", 75),                      # a raw recording, not a cut
])
def test_a_weak_match_is_no_match(conn, title, posted_at, seconds):
    post(conn, title, posted_at, seconds)
    assert post_match.matches(conn) == {}


def test_the_catalog_ties_each_video_to_its_show_without_private_or_uncertain_facts(conn, tmp_path):
    conn.execute("UPDATE show_acts SET songs=? WHERE artist='Velvet Static'", (json.dumps(["Glass Hour"]),))
    for uuid, status in (("orig", "suggested"), ("cut-a", "rejected"), ("later", "suggested")):
        rid = conn.execute("""INSERT INTO renditions (uuid, version, fingerprint, source_path, duration_ms, created_at)
                              VALUES (?, 'original', ?, 'C:/secret/place.mov', 75000, 'x')""", (uuid, uuid)).lastrowid
        conn.execute("""INSERT INTO clip_songs (rendition_id, fingerprint, title, artist, act, status, provider, checked_at)
                        VALUES (?,?,'Glass Hour','Velvet Static','Velvet Static',?,'shazamio','x')""", (rid, uuid, status))
    data = catalog_export.build(conn)
    by = {v["photos_id"]: v for v in data["videos"]}
    assert len(by) == 5 and by["cut-a"]["my_cut"] == "trimmed_copy" and by["cut-a"]["trimmed_from"] == "orig"
    assert by["orig"]["artist"] == "Velvet Static" and by["orig"]["my_cut"] is None
    assert by["orig"]["song"]["status"] == "suggested" and by["orig"]["song_facts"] is None and by["cut-a"]["song"] is None
    assert by["orig"]["artist_guess"] is None                                # already known
    assert by["later"]["artist"] is None                                     # two acts, not said which: no guess
    assert by["later"]["artist_guess"] == "Velvet Static"                    # the song points to one of them
    show = data["shows"][str(by["orig"]["show"])]
    assert show["venue"] == "Union Transfer" and show["lineup"][0]["setlist"] == ["Glass Hour"]
    text = json.dumps(data)
    assert "do not show" not in text and "secret" not in text and "39.96" not in text
    assert {v["photos_id"] for v in catalog_export.build(conn, only_edits=True)["videos"]} == {"cut-a", "cut-b"}
    flat = {r["photos_id"]: r for r in catalog_export.rows(data)}
    assert flat["later"]["lineup"] == "Moth Parade; Velvet Static" and flat["orig"]["song_status"] == "suggested"
