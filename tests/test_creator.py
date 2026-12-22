"""Creator tools use the saved data, never external services."""
import json
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from tracker import angles, api, config, db, detectors, drafts, news, opportunities, planner, posts, research, showcase
from tests.test_video_plans import WEEKEND

NOW = datetime(2026, 12, 15, tzinfo=timezone.utc)


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    yield c
    c.close()


def test_actual_hooks_compare_like_ages_and_count_each_metric_separately(conn):
    for i, (completion, watch) in enumerate([(0, 3), (45, None), (None, 6), (90, 8)]):
        pid = posts.create_post(conn, title=f"Test {i}", hook="How did they make this?",
                                posted_at=NOW.isoformat(), format="recap")
        posts.add_metrics(conn, pid, (NOW + timedelta(hours=22)).isoformat(), views=999)
        posts.add_metrics(conn, pid, (NOW + timedelta(hours=24)).isoformat(), views=1000,
                          completion_rate=completion, avg_watch_seconds=watch, saves=0 if not i else None)
        posts.add_metrics(conn, pid, (NOW + timedelta(days=7)).isoformat(), views=3000, completion_rate=12)
    posts.create_post(conn, title="No hook", posted_at=NOW.isoformat())
    [group] = posts.analytics(conn, "hook_type")["groups"]
    assert group["posts"] == 4 and group["group"] == "Question"
    day = group["checkpoints"]["24h"]
    assert day["median_views"] == 1000 and day["samples"]["views"] == 4
    assert day["completion_rate"] == 45 and day["samples"]["completion_rate"] == 3
    assert day["avg_watch_seconds"] == 6 and day["samples"]["avg_watch_seconds"] == 3
    assert day["per_1k_views"]["saves"] == 0 and day["samples"]["saves"] == 1
    assert day["examples"]["completion_rate"] == {"hook": "How did they make this?", "value": 90}
    assert "shares" not in day["examples"]
    assert group["checkpoints"]["7d"]["completion_rate"] == 12
    assert "examples" not in posts.analytics(conn)["groups"][0]["checkpoints"]["24h"]
    assert posts.hook_type("One or the other?") == "Choice"
    assert posts.hook_type("My top 3 picks") == "Numbered list"
    assert posts.hook_type("Set an alarm") == "Direct instruction"
    assert posts.hook_type("I changed my mind") == "Personal story"
    assert posts.hook_type("Tour dates announced") == "Statement"


def test_series_tracks_selected_angle_and_respects_user_override(conn):
    [aid] = detectors.save_alerts(conn, [{"key": "k", "kind": "weekend", "title": "Weekend", "score": 55, "facts": WEEKEND}])
    options = {a["label"]: a for a in angles.angles_for(WEEKEND)}
    assert options["Same day"]["series"] == "Philly, Pick One"
    same = drafts.draft_alert(conn, aid, angle=options["Same day"]["key"])
    assert opportunities.queue(conn)[0]["series"] == "Philly, Pick One"
    other = drafts.draft_alert(conn, aid, angle=options["Beyond the headliner"]["key"])
    assert opportunities.queue(conn)[0]["series"] == "Small Print Sessions"
    posts.create_post(conn, draft_id=same, posted_at=NOW.isoformat())
    assert posts.analytics(conn, "series")["groups"][0]["group"] == "Philly, Pick One"
    assert posts.analytics(conn, "angle")["groups"][0]["group"] == "Same day"
    cal = planner.calendar(conn, now=NOW + timedelta(days=8))
    assert next(s for s in cal["series"] if s["name"] == "Philly, Pick One")["behind"]
    api.update_alert(aid, api.AlertUpdate(series="My weekly pick"), c=conn)
    posts.create_post(conn, draft_id=other, posted_at=NOW.isoformat())
    assert posts.list_posts(conn)[0]["series"] == "My weekly pick"
    assert opportunities.queue(conn)[0]["series"] == "My weekly pick"


def test_research_routes_match_whole_names_and_keep_song_backstories(tmp_path, monkeypatch):
    path = tmp_path / "db"
    monkeypatch.setattr(api, "conn", lambda: db.connect(path))
    c = db.connect(path)
    monkeypatch.setattr(config, "NEWS_SOURCES", [{"key": k, **v} for k, v in config.RESEARCH_FEEDS.items()])
    news.seed_sources(c)
    now = datetime.now(timezone.utc)
    for s in c.execute("SELECT * FROM news_sources"):
        items = [{"title": n, "url": f"https://example.org/{s['key']}/{i}", "guid": str(i), "categories": [],
                  "published_at": (now - timedelta(days=days)).isoformat()}
                 for i, (n, days) in enumerate([("Nova Vale on songwriting", 75), ("Nova Valence", 1),
                                                ("Interview with Kilo Moon", 5)])]
        news.store_articles(c, s, items, now)
    [aid] = detectors.save_alerts(c, [{"key": "k", "kind": "weekend", "title": "Weekend", "score": 55, "facts": WEEKEND}])
    assert not research.reading(c, [])
    c.close()
    client = TestClient(api.app)
    full = client.get("/api/research").json()
    assert len(full["reading"]) == 9 and not full["clips"]
    matched = client.get(f"/api/research?alert_id={aid}").json()
    assert len(matched["reading"]) == 5
    assert matched["reading"][-1]["focus"] == "Song stories"
    assert {x["match"] for x in matched["reading"]} == {"Kilo Moon", "Nova Vale"}
    assert client.get("/api/research?alert_id=999").status_code == 404
    assert client.get("/api/alerts").json()[0]["facts"] == WEEKEND
    assert not set(posts.GROUP_BY) & set(posts.PRIVATE_GROUPS)
    assert showcase.drop_archive([{"group": "archive"}, {"group": "archive_returning"}]) == []
