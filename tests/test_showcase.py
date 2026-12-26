import json

from tracker import config, showcase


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
        "angle": "What the show is like, the setlist, the crowd."}

    data = tmp_path / "data"
    data.mkdir()
    (data / "x.json").write_text(json.dumps(out), encoding="utf-8")
    assert showcase.leaks(tmp_path) == []
    (data / "x.json").write_text(json.dumps({"why": "Philly show, in your rotation"}), encoding="utf-8")
    assert len(showcase.leaks(tmp_path)) == 1  # a new wording that slips through stops the upload
