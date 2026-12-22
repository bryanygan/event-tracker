"""Preview, save and refresh focused alternatives to a full list. No model or network."""
import json

import pytest

from tracker import angles, api, db, detectors, drafts, llm, templates, video_plans


SHOW = {"artist": "Nova Vale", "date": "Sat, Nov 7", "venue": "Lake Hall", "time": "8:00 PM",
        "url": "https://example.org/lake", "support": "Echo Bay"}
OTHER = {"artist": "Kilo Moon", "date": SHOW["date"], "venue": "Sky Club", "url": "https://example.org/sky"}
LATER = {"artist": "Blue Tide", "date": "Sun, Nov 8", "venue": "Lake Hall"}
WEEKEND = {"format": "weekend", "weekend": "Nov 6 – Nov 8", "shows": [SHOW, OTHER, LATER]}
SALE = {"format": "presale", "artist": SHOW["artist"], "shows": [SHOW], "sale_name": "Artist Presale",
        "sale_opens": "Thu, Oct 22 at 10:00 AM ET",
        "all_sales": [{"name": "Artist Presale", "opens": "Thu, Oct 22 at 10:00 AM ET"},
                      {"name": templates.GENERAL, "opens": "Fri, Oct 23 at 12:00 PM ET"}]}
FREE = {"format": "experience", "artist": "Flea Market",
        "show": {**OTHER, "artist": "Flea Market", "kind": "experience", "price": "Free"}}
RELEASES = [{"artist": "Nova Vale", "title": "Glass Hours", "date": "Fri, Nov 6", "type": "album"},
            {"artist": "Kilo Moon", "title": "Static", "date": "Fri, Nov 6", "type": "album"},
            {"artist": "Blue Tide", "title": "Snow", "date": "Fri, Nov 13", "type": "album"}]
STORY = {"format": "music_story", "story_type": "album_release", "release_title": "Glass Hours",
         "artist": "Nova Vale", "release_status": "released", "verification": "confirmed",
         "previous_releases": [{"title": "Old Light", "date": "Fri, Oct 2"}],
         "sources": [{"outlet": "News A", "url": "https://example.org/music"}]}


@pytest.mark.parametrize("facts,labels", [
    (WEEKEND, ["Beyond the headliner", "Same day", "One venue"]),
    (SALE, ["Beyond the headliner", "No presale access"]),
    (FREE, ["Free find"]),
    ({"format": "new_music_friday", "week": "Fri, Nov 6", "releases": RELEASES}, ["Replay test"]),
    ({"format": "upcoming_albums", "month": "November 2026", "albums": RELEASES}, ["Release day"]),
    (STORY, ["Then and now"]),
])
def test_each_preview_saves_what_you_saw_without_a_model(facts, labels, monkeypatch):
    monkeypatch.setattr(llm, "generate", lambda *a, **k: pytest.fail("model called"))
    conn = db.connect(":memory:")
    [aid] = detectors.save_alerts(conn, [{"key": "k", "kind": facts["format"], "title": "Idea",
                                         "score": 50, "facts": facts}])
    options = [a for a in angles.angles_for(facts) if a.get("preview")]
    assert [a["label"] for a in options] == labels
    for a in options:
        assert not drafts.needs_llm(facts, a["key"])
        did = drafts.draft_alert(conn, aid, angle=a["key"])
        d = drafts.draft_row(conn.execute("SELECT * FROM drafts WHERE id=?", (did,)).fetchone(), facts)
        assert d["model"] == "template" and d["status"] == "pending"
        assert d["hook"] == a["hook"] and len(d["hook"].split()) <= templates.MAX_HOOK_WORDS
        assert all(d[k] == a["preview"][k] for k in ("script", "onscreen", "caption"))
        assert d["hashtags"] == " ".join(a["preview"]["hashtags"])
        assert d["warnings"] == d["facts_changes"] == []
        assert "YOUR TAKE:" not in d["caption"]
        if a["label"] == "Same day":
            assert "Blue Tide" not in str(a) and len(a["preview"]["sources"]) == 2
        if a["label"] == "No presale access":
            assert "Friday, October 23 at 12 PM Eastern" in d["script"]
        if a["label"] == "Then and now":
            assert a["preview"]["sources"][0]["label"] == "News A"
    conn.close()


def test_unreliable_or_inapplicable_comparisons_stay_out():
    for change in ({"sensitive": True}, {"release_status": "rumored"}, {"verification": "conflicting"},
                   {"verification": "unverified"}, {"story_type": "legal"}, {"previous_releases": []}):
        assert not video_plans.plans_for({**STORY, **change})
    for change in ({"status": "postponed"}, {"artist": OTHER["artist"]}, {"end": "Sun, Nov 8"}, {"venue": None}):
        assert not video_plans.plans_for({**WEEKEND, "shows": [OTHER, {**SHOW, "support": None, **change}]})
    assert not video_plans.plans_for({**FREE, "show": {**FREE["show"], "price": None}})
    assert not video_plans.plans_for({"format": "status_change", "show": SHOW})
    for change in ({"all_sales": SALE["all_sales"][:1]}, {"shows": [SHOW, LATER]}):
        assert "No presale access" not in [a["label"] for a in video_plans.plans_for({**SALE, **change})]
    assert not video_plans.plans_for({"format": "upcoming_albums", "albums": RELEASES[1:]})


def test_archive_captions_skip_the_model_even_without_an_angle():
    for key in (None, "throwback"):
        assert not drafts.needs_llm({"format": "archive_throwback"}, key)


def test_queue_search_includes_the_whole_roundup_and_refresh_invalidates_preview():
    conn = db.connect(":memory:")
    facts = {**WEEKEND, "shows": [SHOW, OTHER, *[dict(LATER, url=SHOW["url"]) for _ in range(5)],
                                   {**LATER, "artist": "Hidden Act", "support": "Hidden Support"}],
             "your_notes": "private text", "your_plays": 123}
    [aid] = detectors.save_alerts(conn, [{"key": "k", "kind": "weekend", "title": "Weekend",
                                         "score": 50, "facts": facts}])
    [item] = api.queue(c=conn)["items"]
    assert "Same day" in item["video_formats"]
    assert "Hidden Act" not in str(item["links"])
    assert {"Hidden Act", "Hidden Support", "Lake Hall"} <= set(item["search_fields"])
    assert "private text" not in item["search_fields"] and "123" not in item["search_fields"]
    option = next(a for a in angles.angles_for(facts) if a["label"] == "Same day")
    new = {**facts, "shows": [SHOW, {**OTHER, "venue": "Moved Hall"}]}
    conn.execute("UPDATE alerts SET facts=? WHERE id=?", (json.dumps(new), aid))
    with pytest.raises(ValueError, match="no angle"):
        drafts.draft_alert(conn, aid, angle=option["key"])
    assert conn.execute("SELECT COUNT(*) FROM drafts").fetchone()[0] == 0
    conn.close()
