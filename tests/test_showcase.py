import json
from datetime import date, timedelta

from tracker import config, db, detectors, listening, music, showcase, store
from tracker.fetchers import ticketmaster as tm
from tests.factory import tm_event


def test_clean_drops_private_keys_and_scrubs_play_counts():
    data = {"title": "🎧 New Philly show: Nova Vale", "my_plays": 412, "notes": "film at the merch table",
            "why": ["Philly show, in your rotation (412 plays)", "Core watchlist artist, 88 plays"],
            "artists": [{"name": "Kilo Moon", "plays": 30, "tier": "core", "seen_live": True}],
            "venue_tier": 20, "facts": {"your_plays": 412, "headliner": "Nova Vale"}}
    out = showcase.clean(data)
    assert out == {"title": "New Philly show: Nova Vale",
                   "why": ["Philly show, in your rotation", "Core watchlist artist"],
                   "artists": [{"name": "Kilo Moon"}], "venue_tier": 20, "facts": {"headliner": "Nova Vale"}}
    assert data["my_plays"] == 412  # the input is left alone


def test_leaks_finds_env_values_hosts_and_play_counts(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("ANTHROPIC_API_KEY=sk-test-abcdef123\nOLLAMA_MODEL=llama3.1\n# X=ignored-value\n",
                                   encoding="utf-8")
    monkeypatch.setattr(config, "ROOT", tmp_path)
    monkeypatch.setattr(config, "REMOTE_HOST", "edit.example.org")
    data = tmp_path / "site" / "data"
    data.mkdir(parents=True)
    (data / "ok.json").write_text(json.dumps({"model": "llama3.1", "title": "Echo Bay plays Union Transfer"}),
                                  encoding="utf-8")
    assert showcase.leaks(tmp_path / "site") == []

    (data / "bad.json").write_text(json.dumps({"a": "sk-test-abcdef123", "b": "https://edit.example.org/",
                                               "c": "in your rotation (12 plays)"}), encoding="utf-8")
    problems = showcase.leaks(tmp_path / "site")
    assert len(problems) == 3 and all(p.startswith("bad.json") for p in problems)
    assert not any("sk-test" in p for p in problems if "contains" in p)  # never echoes the secret


def test_publish_is_off_without_a_project(monkeypatch):
    monkeypatch.setattr(config, "SHOWCASE_PROJECT", "")
    assert showcase.publish_showcase(None).startswith("skipped")


def test_showcase_removes_queue_notes_and_repeated_trend_text():
    snapshot = {"trend_notes": [{"text": "private trend"}],
                "components": [{"key": "search", "why": "matched private trend"},
                               {"key": "timing", "why": "Today"}],
                "reasons": ["Today", "matched private trend"]}
    source = {"note": "private idea", "drafts": [{"instructions": {"note": "private request"}}],
              "opportunity_snapshot": snapshot, **snapshot}
    public = showcase.clean(source)
    assert "private" not in json.dumps(public)
    assert public["reasons"] == ["Today"]
    assert public["opportunity_snapshot"]["components"] == [{"key": "timing", "why": "Today"}]
    assert len(source["components"]) == 2


def test_showcase_never_says_what_you_listen_to_or_watch(tmp_path):
    """The play count was scrubbed but "in your rotation" stayed, so the public copy named your artists."""
    item = {"title": "Nova Vale at Union Transfer", "niche": True,
            "components": [{"key": "local", "why": "Philly show, in your rotation (412 plays)"},
                           {"key": "relevance", "why": "Core watchlist artist, 88 plays; their stories you marked: 2 Interested"},
                           {"key": "content", "why": "Tour by an artist you've seen live"},
                           {"key": "timing", "why": "Today"}],
            "reasons": ["Philly show, in your rotation (412 plays)", "Today"],
            "angle": "You've seen them live: what the show is like, the setlist, the crowd."}
    out = showcase.clean([item, {"opportunity_snapshot": item}])
    assert out[1]["opportunity_snapshot"] == out[0] == {
        "title": "Nova Vale at Union Transfer", "reasons": ["Today"],
        "components": [{"key": "content", "why": "Tour news"}, {"key": "timing", "why": "Today"}],
        "angle": music.ANGLE["tour"]}

    data = tmp_path / "data"
    data.mkdir()
    (data / "x.json").write_text(json.dumps(out), encoding="utf-8")
    assert showcase.leaks(tmp_path) == []
    (data / "x.json").write_text(json.dumps({"why": "Philly show, in your rotation"}), encoding="utf-8")
    assert len(showcase.leaks(tmp_path)) == 1  # a new wording that slips through stops the upload


def _scored(local, content=75, why="Tour news", lane="other"):
    return {"title": "Nova Vale at Union Transfer", "score": 90.0, "band": "strong", "coverage": 0.9, "lane": lane,
            "feedback": "interested" if local == 100 else None, "reasons": [],
            "components": [{"key": "local", "weight": 20, "value": local, "why": "x"},
                           {"key": "content", "weight": 30, "value": content, "why": why},
                           {"key": "search", "weight": 10, "value": None, "why": "unknown"},
                           {"key": "timing", "weight": 10, "value": 55, "why": "Today"}]}


def test_showcase_scores_do_not_depend_on_your_listening():
    """The removed parts could be worked back out from the full score, `coverage`, `lane` or the seen-live points."""
    yours = {**_scored(100, 95, "Tour by an artist you've seen live", "lane"), "score": 97.0, "coverage": 1.0}
    other = _scored(70)
    assert showcase.clean(yours) == showcase.clean(other)
    assert showcase.clean(yours)["score"] == 70.0 and showcase.clean(yours)["band"] == "medium"
    philly = ", and a Philly date (2027-01-09, Union Transfer)"
    assert (showcase.clean(_scored(100, 100, "Tour by an artist you've seen live" + philly))
            == showcase.clean({**_scored(100, 85, "Tour news" + philly)}))


def test_showcase_drops_ideas_picked_by_your_taste_but_keeps_posted_videos():
    ideas = [{"id": 1, "kind": "music_story"}, {"id": 2, "kind": "new_music_friday"}, {"id": 3, "lane": "music"},
             {"id": 4, "kind": "vinyl", "facts": {"format": "vinyl_look_into"}}, {"id": 5, "kind": "vinyl", "facts": {}},
             {"id": 6, "kind": "weekend"}, {"id": 7, "kind": "music_story", "posted_at": "2026-12-01T00:00:00Z"}]
    assert [i["id"] for i in showcase.drop_taste({"items": ideas})["items"]] == [5, 6, 7]


def test_exported_news_never_names_the_watchlist(tmp_path, monkeypatch):
    conn = db.connect(tmp_path / "s.db")
    build = tmp_path / "build"
    build.mkdir()
    (build / "index.html").write_text("<html></html>", encoding="utf-8")
    monkeypatch.setattr(showcase.publish, "STATIC_BUILD", build)
    feed = {"key": "blog", "name": "Example Blog", "official": False}
    channel = {"key": "yt-artist:1", "name": "Nova Vale (YouTube)", "official": True}
    monkeypatch.setattr(showcase.api, "news_sources", lambda c: {"sources": [feed, channel], "checks": []})
    monkeypatch.setattr(showcase.api, "news_articles", lambda **k: [
        {"id": 1, "source_key": "blog", "title": "A headline", "artists": [{"name": "Nova Vale"}]},
        {"id": 2, "source_key": "yt-artist:1", "title": "Official video", "artists": [{"name": "Nova Vale"}]}])
    site = showcase.export(conn, tmp_path / "site")
    text = "".join(f.read_text(encoding="utf-8") for f in (site / "data").glob("*.json"))
    assert "Nova Vale" not in text and "A headline" in text
    assert json.loads((site / "data" / "stories.json").read_text(encoding="utf-8")) == []


def test_export_is_the_same_whoever_is_listening(tmp_path, monkeypatch):
    """Two copies of the same data, one owned by a fan of a small act: scores, order and ideas must match."""
    build = tmp_path / "build"
    build.mkdir()
    (build / "index.html").write_text("<html></html>", encoding="utf-8")
    monkeypatch.setattr(showcase.publish, "STATIC_BUILD", build)
    soon = (date.today() + timedelta(days=10)).isoformat()

    def site(name, plays):
        monkeypatch.setattr(config, "LISTENING_DB", str(tmp_path / "p"))
        monkeypatch.setattr(listening, "_cache", {str(tmp_path / "p"): listening.Taste(plays=plays)})
        (tmp_path / "p").touch()
        conn = db.connect(tmp_path / f"{name}.db")
        run = store.start_run(conn, "ticketmaster")
        store.upsert_events(conn, run, [tm.normalize(tm_event(event_id="e1", name="Nova Vale", date=soon))], baseline=True)
        store.finish_run(conn, run, fetched=1, api_calls=0, ok=True)
        lift = listening.plays_bonus(plays.get("novavale", 0))
        ideas = [{"key": "weekend:1", "kind": "weekend", "title": "Weekend", "score": 40 + lift,
                  "facts": {"format": "weekend", "shows": []}, "event_ids": ["e1"]}]
        if plays:  # only raised because you play them, and a cut to your lane
            ideas += [{"key": "new:1", "kind": "new_tour", "title": "Small act", "score": 50,
                       "facts": {"format": "new_tour", "your_plays": 400}, "event_ids": ["e1"]},
                      {"key": "weekend_lane:1", "kind": "weekend", "title": "Your lane this weekend", "score": 50,
                       "facts": {"format": "weekend", "lane": "rap", "shows": []}, "event_ids": ["e1"]}]
        detectors.save_alerts(conn, ideas)
        out = showcase.export(conn, tmp_path / name)
        assert conn.execute("SELECT COUNT(*) FROM alerts").fetchone()[0] == len(ideas)  # the real data is untouched
        return {f: json.loads((out / "data" / f"{f}.json").read_text(encoding="utf-8"))
                for f in ("events", "alerts", "queue", "calendar")}

    monkeypatch.setattr(config, "NEW_TOUR_MIN_SCORE", 99)
    fan, stranger = site("fan", {"novavale": 400}), site("stranger", {})
    assert fan["events"] == stranger["events"] and len(fan["events"]) == 1
    for f in ("alerts", "queue", "calendar"):
        a, b = (json.dumps(x[f]) for x in (fan, stranger))
        assert "Small act" not in a and "Your lane" not in a
        assert _scores(fan[f]) == _scores(stranger[f]) != []


def _scores(value):
    if isinstance(value, dict):
        return ([value["score"]] if "score" in value else []) + [s for v in value.values() for s in _scores(v)]
    return [s for v in value for s in _scores(v)] if isinstance(value, list) else []
