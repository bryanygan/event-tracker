"""Caption-on-clip ideas from confirmed shows (tracker/archive_ideas.py), the TikTok import, and keeping the
archive out of the public showcase. Invented names only."""
import json
from datetime import date

import pytest

from tracker import angles, archive, archive_ideas as ai, db, drafts, llm, opportunities, showcase, tiktok_import
from tests.factory import tm_event
from tests.test_pipeline_data import ingest as ingest_events

UT = (39.9615, -75.1556)


def clip(uuid, taken_at, favorite=False, duration=30):
    return {"uuid": uuid, "filename": f"IMG_{uuid}.MOV", "kind": "video", "taken_at": taken_at, "lat": UT[0],
            "lon": UT[1], "place": "Union Transfer", "city": "Philadelphia", "state": "PA", "country": "US",
            "duration": duration, "favorite": favorite, "cloud_only": True}


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    yield c
    c.close()


def night(conn, day, acts, rating=None, notes=None, n=4, venue="Union Transfer", roles=None, splits=None):
    """A confirmed night: n clips from 21:00 local, acts headliner first."""
    archive.ingest(conn, [clip(f"{day}-{i}", f"{day}T21:{i * 5:02d}:00-04:00", favorite=i == 2, duration=20 + i)
                          for i in range(n)], full_album=False)
    sid = conn.execute("SELECT id FROM shows WHERE show_date=?", (day,)).fetchone()["id"]
    archive.confirm(conn, sid, artists=acts, venue=venue, rating=rating, notes=notes, roles=roles, splits=splits)
    return sid


def test_nothing_until_a_show_is_confirmed(conn):
    archive.ingest(conn, [clip("a", "2024-12-15T21:00:00-05:00")])
    assert ai.ideas(conn, date(2026, 12, 15)) == []


def test_anniversary_a_few_days_ahead_with_your_captions(conn):
    night(conn, "2024-12-18", ["Velvet Static"], rating=4)
    [idea] = [i for i in ai.ideas(conn, date(2026, 12, 15)) if i["facts"]["format"] == "archive_anniversary"]
    f = idea["facts"]
    assert idea["key"] == f"archive:anniversary:{f['show_id']}:2026" and f["years_ago"] == 2
    assert idea["post_by"].startswith("2026-12-18")
    texts = [c["text"] for c in ai.captions(f, date(2026, 12, 18))]
    assert texts[0] == "2 years ago today i was at Velvet Static"
    # "today" only on the day: the idea shows up days early, and a draft written then can't say "today"
    assert ai.captions(f, date(2026, 12, 15))[0]["text"] == "2 years ago this week i was at Velvet Static"
    assert "throwback to Velvet Static's concert in 2024" in texts
    assert "who else is reminiscing about Velvet Static's show in 2024" in texts  # no tour on record
    assert f["clips"][0]["favorite"] == 1  # favorites first


def test_no_best_ever_from_a_rating_and_notes_stay_private(conn):
    night(conn, "2024-05-01", ["Velvet Static", "Moth Parade"], rating=5, notes="private thought",
          splits={"Moth Parade": "21:00", "Velvet Static": "21:10"})
    acts = ai.seen_acts(conn)
    head = ai._facts(conn, acts[0], "archive_throwback", acts, date(2026, 1, 1))
    opener = ai._facts(conn, acts[1], "archive_throwback", acts, date(2026, 1, 1))
    for f in (head, opener):
        texts = [c["text"] for c in ai.captions(f)] + [ai.tiktok_caption(f)]
        assert not any("best" in t or "private thought" in t for t in texts)
        assert "private thought" not in json.dumps(f)
    assert "i saw Moth Parade as an opener in 2024" in [c["text"] for c in ai.captions(opener)]


def test_a_trim_stays_pickable_and_an_exact_copy_shows_once(conn):
    night(conn, "2024-05-01", ["Velvet Static"], n=1)
    base = "2024-05-01T22:00:00-04:00"
    archive.ingest(conn, [clip("long", base, duration=180), clip("trim", base, duration=14),
                          clip("copy", base, duration=180)], full_album=False)
    sid = conn.execute("SELECT id FROM shows").fetchone()["id"]
    archive.confirm(conn, sid, artists=["Velvet Static"], venue="Union Transfer")
    clips, _ = ai.clips_for(conn, sid, 0, 1)
    uuids = [c["uuid"] for c in clips]
    assert "trim" in uuids  # the deliberate edit beats its longer original
    assert uuids.count("long") + uuids.count("copy") == 0  # same group as the trim: one card, original one tap away
    videos = {v["uuid"]: v for v in ai._videos(conn, sid)}
    assert "trim" in videos and len({"long", "copy"} & set(videos)) == 1  # the exact copy is hidden, once
    assert videos["trim"]["group"] in ("long", "copy")


def test_an_opener_never_gets_the_headliners_footage(conn):
    sid = night(conn, "2024-05-01", ["Velvet Static", "Moth Parade"], splits={"Velvet Static": "21:00"})
    acts = ai.seen_acts(conn)
    opener = ai._facts(conn, acts[1], "archive_throwback", acts, date(2026, 1, 1))
    assert opener.get("clips", []) == [] and not ai._with_clips(opener)
    # nothing split at all: the headliner may use the unassigned night (flagged), the opener still gets nothing
    archive.confirm(conn, sid, artists=["Velvet Static", "Moth Parade"], venue="Union Transfer")
    acts = ai.seen_acts(conn)
    head = ai._facts(conn, acts[0], "archive_throwback", acts, date(2026, 1, 1))
    opener = ai._facts(conn, acts[1], "archive_throwback", acts, date(2026, 1, 1))
    assert head["clips"] and head["clips_split_by_act"] is False
    assert not opener.get("clips")


def test_returning_artist_brings_the_upcoming_date_from_the_listing(conn):
    night(conn, "2023-03-03", ["Velvet Static"])
    ingest_events(conn, [tm_event(event_id="e1", name="Velvet Static", date="2027-02-10")])
    [idea] = [i for i in ai.ideas(conn, date(2026, 12, 15)) if i["facts"]["format"] == "archive_returning"]
    assert idea["facts"]["upcoming"]["date"] == "Wed, Feb 10"
    assert ai.captions(idea["facts"])[0]["text"] == "if you're debating tickets for Velvet Static, this is what it looked like in 2023"


def test_one_returning_idea_per_upcoming_show_even_with_its_openers_filmed(conn):
    night(conn, "2023-03-03", ["Velvet Static", "Moth Parade", "Paper Lanterns"])
    ingest_events(conn, [tm_event(event_id="e1", name="Velvet Static", date="2027-02-10",
                                  support=("Moth Parade", "Paper Lanterns"))])
    ideas = [i for i in ai.ideas(conn, date(2026, 12, 15)) if i["facts"]["format"] == "archive_returning"]
    assert [i["facts"]["artist"] for i in ideas] == ["Velvet Static"]


def test_roles_reorder_the_bill_and_a_guest_is_never_an_opener(conn):
    sid = night(conn, "2023-12-10", ["Moth Parade", "Velvet Static", "Paper Lanterns"], rating=5,
                roles={"Velvet Static": "headliner", "Moth Parade": "opener", "Paper Lanterns": "guest"})
    rows = conn.execute("SELECT artist, role FROM show_acts WHERE show_id=? ORDER BY position", (sid,)).fetchall()
    assert [tuple(r) for r in rows] == [("Velvet Static", "headliner"), ("Moth Parade", "opener"),
                                        ("Paper Lanterns", "guest")]
    acts = ai.seen_acts(conn)
    guest = ai._facts(conn, acts[2], "archive_throwback", acts, date(2026, 1, 1))
    texts = [c["text"] for c in ai.captions(guest)]
    assert "Paper Lanterns came out as a special guest at Velvet Static's show in 2023" in texts
    assert not any("opener" in t or "best performance" in t for t in texts)
    # the night's clips aren't split by act, so they're mostly the headliner's: no idea about the guest
    assert not ai._with_clips(guest)
    with pytest.raises(ValueError, match="must be one of"):
        archive.confirm(conn, sid, artists=["Velvet Static"], roles={"Velvet Static": "dj"})


def test_a_joint_show_names_both_headliners(conn):
    night(conn, "2024-12-18", ["Velvet Static", "Moth Parade"],
          roles={"Velvet Static": "headliner", "Moth Parade": "co-headliner"})
    acts = ai.seen_acts(conn)
    assert [a["role"] for a in acts] == ["headliner", "headliner"]
    [idea] = [i for i in ai.ideas(conn, date(2026, 12, 15)) if i["facts"]["format"] == "archive_anniversary"]
    f = idea["facts"]
    assert ai.captions(f, date(2026, 12, 18))[0]["text"] == "2 years ago today i was at Velvet Static & Moth Parade"
    assert idea["title"].startswith("2 years since Velvet Static & Moth Parade")
    assert ai.hashtags(f)[:2] == ["#velvetstatic", "#mothparade"]
    second = ai._facts(conn, acts[1], "archive_throwback", acts, date(2026, 1, 1))
    assert not any("opener" in c["text"] for c in ai.captions(second))


def test_throwback_skips_artists_you_posted_lately(conn):
    night(conn, "2023-03-03", ["Velvet Static"], rating=5)
    night(conn, "2023-04-04", ["Moth Parade"], rating=3)
    tiktok_import.import_rows(conn, [{"video_url": "https://www.tiktok.com/@x/video/1", "published_at": "1796000000",
                                      "description": "so good #velvetstatic #concerts", "views": "10"}],
                              observed_at="2026-12-14T00:00:00+00:00")
    pick = ai.throwback_idea(conn, ai.seen_acts(conn), date(2026, 12, 15))
    assert pick["facts"]["artist"] == "Moth Parade"


def test_a_pitched_idea_is_not_a_post(conn):
    night(conn, "2023-03-03", ["Velvet Static"], rating=5)
    ai.refresh(conn, date(2026, 12, 14))  # pitched Velvet Static yesterday, never posted
    assert ai._posted_recently(conn, date(2026, 12, 15)) == set()
    pick = ai.throwback_idea(conn, ai.seen_acts(conn), date(2026, 12, 15))
    assert pick["facts"]["artist"] == "Velvet Static"  # still eligible, just rotated down


def test_a_draft_is_templated_from_the_caption_you_pick_and_passes_the_fact_check(conn):
    night(conn, "2024-12-18", ["Velvet Static"], notes="private: crowd was insane during the encore")
    ai.refresh(conn, date(2026, 12, 15))
    alert = conn.execute("SELECT * FROM alerts WHERE kind='archive' AND key LIKE 'archive:anniversary%'").fetchone()
    facts = json.loads(alert["facts"])
    assert [a["key"] for a in angles.angles_for(facts)][:2] == ["years_ago", "throwback"]
    did = drafts.draft_alert(conn, alert["id"], angle="throwback")
    d = conn.execute("SELECT * FROM drafts WHERE id=?", (did,)).fetchone()
    assert d["model"] == "template" and d["hook"] == "throwback to Velvet Static's concert in 2024"
    assert d["caption"] == "velvet static at union transfer, december 2024"  # facts only: notes stay private
    assert "IMG_2024-12-18-2.MOV" in d["script"] and "#velvetstatic" in d["hashtags"].split()
    assert llm.check_facts({"hook": d["hook"], "script": "", "caption": d["caption"]}, facts) == []


def test_archive_ideas_are_their_own_pillar_and_not_auto_drafted(conn):
    night(conn, "2024-12-18", ["Velvet Static"])
    ai.refresh(conn, date(2026, 12, 15))
    q = [i for i in opportunities.queue(conn) if i["kind"] == "archive"]
    assert q and all(i["pillar"] == "archive" for i in q)
    assert drafts.draft_pending(conn) == []  # drafted when you pick a caption, not by the run
    assert conn.execute("SELECT COUNT(*) FROM drafts").fetchone()[0] == 0


def test_nothing_from_the_archive_reaches_the_showcase():
    data = {"queue": [{"kind": "archive", "title": "Throwback"}, {"kind": "weekend", "title": "Philly this weekend"}],
            "calendar": {"items": [{"kind": "archive"}, {"kind": "presale_soon"}]},
            "posts": [{"format": "archive_throwback", "title": "x"}, {"format": "imported", "title": "y"}],
            "alerts": [{"kind": "x", "facts": {"format": "archive_returning"}}]}
    out = showcase.drop_archive(data)
    assert out == {"queue": [{"kind": "weekend", "title": "Philly this weekend"}],
                   "calendar": {"items": [{"kind": "presale_soon"}]}, "posts": [{"format": "imported", "title": "y"}],
                   "alerts": []}


def test_tiktok_import_is_idempotent_and_reads_the_export_time_from_the_name(conn):
    rows = [{"video_url": "https://www.tiktok.com/@x/video/1", "published_at": "1783001564", "duration": "27s",
             "description": "so glad i saw this tour #novavale", "views": "291400", "likes": "73700",
             "comments": "222", "shares": "1498", "favorites": "3277"}]
    at = tiktok_import.observed_from_name("acct_20261215_173742.csv")
    assert at == "2026-12-15T22:37:42+00:00"
    assert tiktok_import.import_rows(conn, rows, at) == {"posts_added": 1, "metrics_added": 1, "skipped": 0}
    assert tiktok_import.import_rows(conn, rows, at) == {"posts_added": 0, "metrics_added": 0, "skipped": 0}
    m = conn.execute("SELECT * FROM post_metrics").fetchone()
    assert (m["views"], m["saves"], m["source"]) == (291400, 3277, "tiktok_export")
    p = conn.execute("SELECT * FROM posts").fetchone()
    assert p["length_seconds"] == 27 and p["format"] == "imported"


def test_a_post_from_an_archive_idea_stays_off_the_showcase_even_with_its_format_changed():
    posts = [{"alert_id": 7, "format": "footage", "title": "a"},                                   # by its idea
             {"alert_id": None, "format": "x", "facts_snapshot": {"format": "archive_throwback"}},  # by its facts
             {"alert_id": None, "format": "x", "facts_snapshot": '{"format": "archive_returning"}'},
             {"alert_id": None, "format": "x", "opportunity_snapshot": {"lane": "archive"}},
             {"alert_id": 8, "format": "imported", "title": "kept"}]
    assert showcase.drop_archive({"posts": posts}, frozenset({7})) == {"posts": [posts[-1]]}
    assert showcase.clean({"your_notes": "mine", "clips": [1], "title": "t"}) == {"title": "t"}
