"""Moment analysis (tracker/analysis.py), one-tap artist on a card, and the caption bank (tracker/clip_copy.py).
Synthetic data and invented names only."""
import json
import shutil
from datetime import date

import pytest

from tracker import analysis, archive, clip_copy, clips, db
from tests.test_clips import DAY, item, make_video

needs_ffmpeg = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg")


@pytest.fixture
def conn(tmp_path, monkeypatch):
    from tracker import config
    monkeypatch.setattr(config, "ARCHIVE_MEDIA_DIR", tmp_path / "media")
    c = db.connect(":memory:")
    yield c
    c.close()


def moment(s, e, **kw):
    return {"start_ms": s, "end_ms": e, "evidence": "x", "reason": "y", "uses": ["standalone"],
            "quality": {"moment": 7}, **kw}


def test_the_contract_rejects_bad_ranges_and_values_and_merges_overlaps():
    ok = analysis.validate({"schema_version": 1, "moments": [moment(1000, 9000), moment(2000, 8000, quality={"moment": 3}),
                                                            moment(20000, 30000)]}, 60000)
    assert [(m["start_ms"], m["end_ms"]) for m in ok["moments"]] == [(1000, 9000), (20000, 30000)]  # one payoff once
    for bad in ({"schema_version": 2, "moments": []},
                {"schema_version": 1, "moments": [moment(0, 62000)]},           # well past the end
                {"schema_version": 1, "moments": [moment(5000, 5000)]},         # empty
                {"schema_version": 1, "moments": [moment(0.5, 3000)]},          # not whole ms
                {"schema_version": 1, "moments": [moment(0, 3000, quality={"moment": 11})]},
                {"schema_version": 1, "moments": [moment(0, 3000, uses=["montage"])]},
                {"schema_version": 1, "moments": []}):                          # nothing and no reason
        with pytest.raises(analysis.AnalysisError):
            analysis.validate(bad, 60000)
    # a payoff rounded just past the end is trimmed; an impossible range is dropped, the rest kept
    fixed = analysis.validate({"schema_version": 1, "moments": [moment(50000, 60600), moment(70000, 80000)]}, 60000)
    assert [(m["start_ms"], m["end_ms"]) for m in fixed["moments"]] == [(50000, 60000)]
    rejected = analysis.validate({"schema_version": 1, "moments": [], "rejection_reason": "all crowd noise"}, 60000)
    assert rejected["moments"] == [] and rejected["rejection_reason"] == "all crowd noise"


def test_local_analysis_finds_the_build_in_the_middle_not_the_start():
    flat = [-20.0] * 240                       # 2 minutes, nothing happening...
    bass, high = list(flat), list(flat)
    for i in range(140, 176):                  # ...until 70-88 s: bass and crowd come up
        bass[i] = -12.0
        high[i] = -14.0
    out = analysis.validate(analysis.local_moments({"full": flat, "bass": bass, "high": high}, 120000), 120000)
    first = out["moments"][0]
    assert 66000 <= first["start_ms"] <= 71000 and 86000 <= first["end_ms"] <= 92000
    assert "Audio only" in first["evidence"] and first["quality"]["moment"] >= 7


@needs_ffmpeg
def test_run_is_cached_and_a_long_recording_gets_analysed_moments(conn, tmp_path):
    src = make_video(tmp_path / "long.mov", 70, 300)
    archive.ingest(conn, [item("long", "2024-05-01T21:30:00-04:00", 70)])
    rid = clips.add(conn, "long", src)["rendition_id"]
    first = analysis.run(conn, rid)
    assert first["status"] == "ready" and not first["cached"]
    assert analysis.run(conn, rid)["cached"]   # same file, same analyser: no second run
    kinds = {m["origin"] for m in conn.execute("SELECT origin FROM moments")}
    assert kinds == {"whole", "local-audio"}
    [card] = clips.picks(conn, DAY)["cards"]
    assert card["analyzed"] and card["duration_ms"] == 70000  # the analysed moment, not the whole-video one


@needs_ffmpeg
def test_one_tap_artist_survives_my_shows_reordering_the_bill(conn, tmp_path):
    src = make_video(tmp_path / "v.mov", 9)
    archive.ingest(conn, [item("v", "2024-05-01T21:30:00-04:00", 9)])
    sid = conn.execute("SELECT id FROM shows").fetchone()["id"]
    archive.confirm(conn, sid, artists=["Velvet Static", "Moth Parade"], venue="Union Transfer")
    clips.add(conn, "v", src)
    [card] = clips.picks(conn, DAY)["cards"]
    assert "artist" not in card["facts"] and card["facts"]["bill"] == ["Velvet Static", "Moth Parade"]
    assert not any("Moth" in o["text"] or "Velvet" in o["text"] for o in card["overlays"])
    card = clips.assign_act(conn, card["moment_id"], "moth parade")
    assert card["facts"]["artist"] == "Moth Parade" and card["facts"]["artist_source"] == "you"
    assert card["facts"]["role"] == "opener" and any("Moth Parade" in o["text"] for o in card["overlays"])
    # My shows reorders the bill (a new headliner first): the clip is still Moth Parade's
    archive.confirm(conn, sid, artists=["Paper Lanterns", "Moth Parade", "Velvet Static"], venue="Union Transfer")
    assert clips._clip_facts(conn, "v")["artist"] == "Moth Parade"
    # ...and if Moth Parade leaves the bill, the clip goes back to unknown rather than someone else's
    archive.confirm(conn, sid, artists=["Paper Lanterns", "Velvet Static"], venue="Union Transfer")
    assert "artist" not in clips._clip_facts(conn, "v")
    with pytest.raises(ValueError, match="isn't on this night's bill"):
        clips.assign_act(conn, card["moment_id"], "Nobody Here")
    assert "artist" not in clips.assign_act(conn, card["moment_id"], None)["facts"]


def test_the_caption_bank_is_varied_and_only_uses_facts_it_has():
    f = {"artist": "Velvet Static", "year": 2024, "venue": "Union Transfer", "city": "Philadelphia",
         "show_date": "2024-05-01", "times_seen": 1, "time_number": 1, "artists_seen": 3}
    lines = clip_copy.overlays(f)
    assert len(lines) >= 20 and len({o["why"] for o in lines}) >= 5
    text = " ".join(o["text"] for o in lines).lower()
    for banned in ("best", "sold out", "first time", "tour", "song"):
        assert banned not in text, banned  # no tour on record, no song named
    generic = clip_copy.overlays({"year": 2024, "city": "Philadelphia"})
    assert not any("Velvet" in o["text"] for o in generic) and len(generic) >= 8
    assert len(clip_copy.descriptions(f)) >= 4
    # two cards in one batch never lead with the same angle
    cards = [{"overlays": clip_copy.arrange(clip_copy.overlays(f), seed, set())} for seed in range(4)]
    clip_copy.lead_with_new_angle(cards)
    assert len({c["overlays"][0]["why"] for c in cards}) == 4
    # a line you posted lately sinks to the bottom
    recent = {clip_copy._norm(lines[0]["text"])}
    assert clip_copy.arrange(lines, 1, recent)[-1]["text"] == lines[0]["text"]


@needs_ffmpeg
def test_gemini_is_budgeted_cached_preferred_and_never_sees_the_original(conn, tmp_path, monkeypatch):
    from tracker import config, gemini
    monkeypatch.setattr(config, "ARCHIVE_ANALYSIS_BUDGET_USD", 0.055)  # each call reserves ~$0.04: room for two
    sent, calls = [], {"n": 0}

    def fake(preview):
        calls["n"] += 1
        sent.append(preview)
        if calls["n"] == 1:
            raise gemini.GeminiError("HTTP 503", transient=True, cost=0.001)
        if calls["n"] == 3:  # the second video
            return {"schema_version": 1, "summary": "obstructed", "moments": [],
                    "rejection_reason": "a head blocks the stage"}, 0.01, {}
        return {"schema_version": 1, "summary": "chorus", "rejection_reason": None, "moments": [
            {"start_ms": 20000, "end_ms": 34000, "evidence": "crowd sings the hook", "reason": "singalong",
             "uses": ["standalone"], "tags": ["crowd_singalong"],
             "quality": {"moment": 9, "audio": 8, "visual": 7, "opening": 8, "caption_potential": 8}}]}, 0.01, {}
    monkeypatch.setattr(gemini, "analyse", fake)
    monkeypatch.setattr(analysis.time, "sleep", lambda s: None)
    archive.ingest(conn, [item("one", "2024-05-01T21:30:00-04:00", 70), item("two", "2024-05-01T22:30:00-04:00", 70),
                          item("three", "2024-05-01T23:00:00-04:00", 70)])
    ids = [clips.add(conn, u, make_video(tmp_path / f"{u}.mov", 70, 300 + i * 50))["rendition_id"]
           for i, u in enumerate(("one", "two", "three"))]
    for rid in ids:
        analysis.run(conn, rid)  # local audio first, like an import
    out = analysis.run_many(conn, ids, "gemini")
    assert out["analysed"] == 2 and calls["n"] == 3  # one retry after the 503
    assert out["spent_total"] == pytest.approx(0.021)  # the failed try counts too
    assert all("previews" in str(p) for p in sent)     # only the stripped phone copies go out
    assert analysis.run_many(conn, ids[:2], "gemini")["cached"] == 2 and calls["n"] == 3  # no second charge
    assert analysis.run_many(conn, ids[2:], "gemini")["stopped"].startswith("budget")    # cap reached: not sent
    assert calls["n"] == 3
    cards = clips.picks(conn, DAY)["cards"]
    by_rend = {c["rendition_id"]: c for c in cards}
    assert ids[1] not in by_rend                                  # rejected by the video model: sits out
    assert by_rend[ids[0]]["reason"] == "singalong" and by_rend[ids[0]]["other_moments"] == []  # replaces audio-only
    assert ids[2] in by_rend and by_rend[ids[2]]["analyzed"]      # not reached: keeps its audio moments


def test_song_id_only_suggests_what_agrees_with_the_night():
    from tracker import songid
    bill = [{"artist": "Velvet Static", "songs": ["Glass Hour", "Night Swim"]}, {"artist": "Moth Parade", "songs": []}]
    # a fan re-upload of the song under someone else's name, twice, loses to the real one once
    v = songid.judge([("Someone Else", "Glass Hour Remix Leak"), ("Someone Else", "Glass Hour Remix Leak"),
                      ("Velvet Static", "glass hour (live)")], bill)
    assert v == {"title": "Glass Hour", "artist": "Velvet Static", "act": "Velvet Static", "on_setlist": True, "hits": 1}
    # no setlist for the act, but the artist is on the bill (credited with someone): a suggestion, not on the list
    v = songid.judge([("Moth Parade & Friend", "Low Tide")], bill)
    assert v["act"] == "Moth Parade" and not v["on_setlist"]
    assert songid.judge([("House DJ", "Interval Song")], bill) == {}  # the speakers between sets


@needs_ffmpeg
def test_a_song_is_named_only_after_you_confirm_it_and_confirming_names_the_artist(conn, tmp_path):
    from tracker import songid
    src = make_video(tmp_path / "v.mov", 9)
    archive.ingest(conn, [item("v", "2024-05-01T21:30:00-04:00", 9)])
    sid = conn.execute("SELECT id FROM shows").fetchone()["id"]
    archive.confirm(conn, sid, artists=["Velvet Static", "Moth Parade"], venue="Union Transfer")
    rid = clips.add(conn, "v", src)["rendition_id"]
    conn.execute("""INSERT INTO clip_songs (rendition_id, fingerprint, title, artist, act, on_setlist, hits, tries, status,
                    provider, checked_at) SELECT id, fingerprint, 'Glass Hour', 'Velvet Static', 'Velvet Static', 1, 2, 3,
                    'suggested', 'shazamio', 'now' FROM renditions WHERE id=?""", (rid,))
    [card] = clips.picks(conn, DAY)["cards"]
    assert card["song"]["status"] == "suggested" and "song" not in card["facts"]
    assert not any("Glass Hour" in o["text"] for o in card["overlays"]) and "artist" not in card["facts"]
    card = clips.decide_song(conn, card["moment_id"], True)
    assert card["facts"]["artist"] == "Velvet Static" and card["facts"]["song"] == "Glass Hour"
    assert any("Glass Hour" in o["text"] for o in card["overlays"]) and "Glass Hour" in card["descriptions"][0]
    assert "Glass Hour" not in json.dumps(clips.decide_song(conn, card["moment_id"], False)["overlays"])


@needs_ffmpeg
def test_clip_lines_are_extra_checked_and_cached_per_facts(conn, tmp_path, monkeypatch):
    from tracker import clip_writer, gemini
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    asked = []

    class Fake:
        def __init__(self, prompt):
            self.prompt = prompt

        def json(self):
            return {"usageMetadata": {"promptTokenCount": 800, "candidatesTokenCount": 200},
                    "candidates": [{"content": {"parts": [{"text": json.dumps({"overlays": [
                        {"text": "the countdown before this drop", "angle": "observational"},
                        {"text": "best show of my life", "angle": "fan"},                 # banned claim
                        {"text": "when glass hour came on", "angle": "fan"},             # song not confirmed
                        {"text": "3 rows from the stage at 9pm", "angle": "fan"},         # numbers not in facts
                        {"text": "the lights did all the talking", "angle": "funny"}],
                        "descriptions": ["the countdown into the drop 😭"]})}]}}]}

    def fake_call(method, url, json=None, **kw):
        asked.append(json["contents"][0]["parts"][0]["text"])
        return Fake(asked[-1])
    monkeypatch.setattr(gemini, "_call", fake_call)
    src = make_video(tmp_path / "v.mov", 9)
    archive.ingest(conn, [item("v", "2024-05-01T21:30:00-04:00", 9)])
    sid = conn.execute("SELECT id FROM shows").fetchone()["id"]
    archive.confirm(conn, sid, artists=["Velvet Static", "Moth Parade"], venue="Union Transfer")
    conn.execute("UPDATE show_acts SET songs=? WHERE artist='Velvet Static'", (json.dumps(["Glass Hour"]),))
    rid = clips.add(conn, "v", src)["rendition_id"]
    conn.execute("""INSERT INTO moments (rendition_id, fingerprint, origin, start_ms, end_ms, reason, evidence, tags, uses,
                    quality, issues, created_at) SELECT id, fingerprint, 'gemini', 1000, 8000, 'drop',
                    'The artist shouts ''Philly, you sold out tonight!'' and counts down into the drop', '["drop"]',
                    '["standalone"]', '{"moment": 9}', '[]', 'now' FROM renditions WHERE id=?""", (rid,))
    mid = conn.execute("SELECT id FROM moments WHERE origin='gemini'").fetchone()["id"]
    out = clip_writer.write(conn, mid)
    assert [o["text"] for o in out["overlays"]] == ["the countdown before this drop", "the lights did all the talking"]
    assert out["dropped"] == 3 and out["cost_usd"] > 0
    moment = asked[0].split("MOMENT")[1].split("CREATOR")[0]
    assert "sold out" not in moment.lower() and "Philly, you" not in moment and "counts down" in moment  # no quoted speech
    assert clip_writer.write(conn, mid)["cached"] and len(asked) == 1
    card = clips._card(conn, mid)
    assert card["overlays"][0]["text"] == "the countdown before this drop" and card["overlays"][0]["why"].startswith("this clip")
    assert len(card["overlays"]) > 5  # the template lines are still all there
    clips.assign_act(conn, mid, "Velvet Static")  # new facts: written again
    assert len(asked) == 2 and "Velvet Static" in asked[1]


@needs_ffmpeg
def test_acrcloud_tries_only_the_misses_signs_its_requests_and_is_judged_by_the_night(conn, tmp_path, monkeypatch):
    import responses
    from tracker import songid
    for k, v in (("ACRCLOUD_HOST", "identify-test.acrcloud.com"), ("ACRCLOUD_ACCESS_KEY", "ak"),
                 ("ACRCLOUD_ACCESS_SECRET", "sk")):
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(songid.time, "sleep", lambda s: None)
    src = make_video(tmp_path / "v.mov", 9)
    archive.ingest(conn, [item("v", "2024-05-01T21:30:00-04:00", 9)])
    sid = conn.execute("SELECT id FROM shows").fetchone()["id"]
    archive.confirm(conn, sid, artists=["Velvet Static", "Moth Parade"], venue="Union Transfer")
    conn.execute("UPDATE show_acts SET songs=? WHERE artist='Velvet Static'", (json.dumps(["Glass Hour"]),))
    rid = clips.add(conn, "v", src)["rendition_id"]
    conn.execute("""INSERT INTO clip_songs (rendition_id, fingerprint, status, provider, tries, checked_at)
                    SELECT id, fingerprint, 'none', 'shazamio', 1, 'now' FROM renditions WHERE id=?""", (rid,))
    body = {"status": {"code": 0, "msg": "Success"}, "metadata": {
        "music": [{"title": "Wrong Song", "artists": [{"name": "Somebody Else"}]}],
        "humming": [{"title": "Glass Hour", "artists": [{"name": "Velvet Static"}]}]}}
    with responses.RequestsMock() as rm:
        rm.add(responses.POST, "https://identify-test.acrcloud.com/v1/identify", json=body)
        out = songid.run(conn, rid, provider="acrcloud")
        sent = rm.calls[0].request
    assert out["status"] == "suggested" and out["title"] == "Glass Hour" and out["act"] == "Velvet Static"
    assert b'name="signature"' in sent.body and b'name="access_key"' in sent.body and b"RIFF" in sent.body
    row = conn.execute("SELECT provider, status FROM clip_songs").fetchone()
    assert tuple(row) == ("acrcloud", "suggested")
    assert songid.run(conn, rid, provider="acrcloud")["cached"]  # done: not asked again


@needs_ffmpeg
def test_acrcloud_moves_to_the_next_account_when_one_is_used_up_and_stops_cleanly_when_all_are(conn, tmp_path, monkeypatch):
    import responses
    from tracker import songid
    for k, v in (("ACRCLOUD_HOST", "a.acrcloud.test"), ("ACRCLOUD_ACCESS_KEY", "k0"), ("ACRCLOUD_ACCESS_SECRET", "s0"),
                 ("ACR_HOST1", "https://b.acrcloud.test/"), ("ACR_ACCESS1", "k1"), ("ACR_SECRET1", "s1"),
                 ("ACR_HOST2", "c.acrcloud.test"), ("ACR_ACCESS2", "k2")):  # account 3 has no secret: not used
        monkeypatch.setenv(k, v)
    monkeypatch.setattr(songid.time, "sleep", lambda s: None)
    assert [a[0] for a in songid._acr_accounts()] == ["a.acrcloud.test", "b.acrcloud.test"]
    src = make_video(tmp_path / "v.mov", 9)
    archive.ingest(conn, [item("v", "2024-05-01T21:30:00-04:00", 9)])
    sid = conn.execute("SELECT id FROM shows").fetchone()["id"]
    archive.confirm(conn, sid, artists=["Velvet Static"], venue="Union Transfer")
    rid = clips.add(conn, "v", src)["rendition_id"]
    conn.execute("""INSERT INTO clip_songs (rendition_id, fingerprint, status, provider, tries, checked_at)
                    SELECT id, fingerprint, 'none', 'shazamio', 1, 'now' FROM renditions WHERE id=?""", (rid,))
    used_up = {"status": {"code": 3003, "msg": "limit exceeded"}}
    hit = {"status": {"code": 0, "msg": "Success"},
           "metadata": {"music": [{"title": "Glass Hour", "artists": [{"name": "Velvet Static"}]}]}}
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rm:
        rm.add(responses.POST, "https://a.acrcloud.test/v1/identify", json=used_up)
        rm.add(responses.POST, "https://b.acrcloud.test/v1/identify", json=hit)
        assert songid.run(conn, rid, provider="acrcloud", force=True)["title"] == "Glass Hour"
        assert [c.request.url.split("/")[2] for c in rm.calls].count("a.acrcloud.test") == 1  # skipped after that
    # every account used up: stop, and the video keeps its old answer (it can be tried again later)
    conn.execute("UPDATE clip_songs SET status='none', provider='shazamio', title=NULL")
    with responses.RequestsMock() as rm:
        rm.add(responses.POST, "https://b.acrcloud.test/v1/identify", json=used_up)
        with pytest.raises(songid.AcrExhausted):
            songid.run(conn, rid, provider="acrcloud")
    assert tuple(conn.execute("SELECT status, provider FROM clip_songs").fetchone()) == ("none", "shazamio")
    assert not songid.acr_ready()


@needs_ffmpeg
def test_you_can_name_a_song_yourself(conn, tmp_path):
    src = make_video(tmp_path / "v.mov", 9)
    archive.ingest(conn, [item("v", "2024-05-01T21:30:00-04:00", 9)])
    sid = conn.execute("SELECT id FROM shows").fetchone()["id"]
    archive.confirm(conn, sid, artists=["Velvet Static", "Moth Parade"], venue="Union Transfer")
    conn.execute("UPDATE show_acts SET songs=? WHERE artist='Velvet Static'", (json.dumps(["Glass Hour", "Night Swim"]),))
    clips.add(conn, "v", src)
    [card] = clips.picks(conn, DAY)["cards"]
    assert card["song"] is None and card["setlist"] == ["Glass Hour", "Night Swim"]  # whole night: no act yet
    with pytest.raises(ValueError, match="say who's in the clip first"):
        clips.name_song(conn, card["moment_id"], "Some Unlisted Song")
    card = clips.name_song(conn, card["moment_id"], "  glass   hour ")   # on Velvet Static's setlist
    assert card["song"]["title"] == "Glass Hour" and card["song"]["status"] == "confirmed"
    assert card["facts"]["artist"] == "Velvet Static" and card["facts"]["song"] == "Glass Hour"
    card = clips.name_song(conn, card["moment_id"], "Brand New One")     # not on the setlist: kept as you typed it
    assert card["song"]["title"] == "Brand New One" and card["song"]["provider"] == "you"
    with pytest.raises(ValueError):
        clips.name_song(conn, card["moment_id"], "   ")


@needs_ffmpeg
def test_song_box_suggests_the_setlist_then_the_artists_songs_and_a_pick_names_the_act(conn, tmp_path, monkeypatch):
    import requests
    from tracker import songid
    src = make_video(tmp_path / "v.mov", 9)
    archive.ingest(conn, [item("v", "2024-05-01T21:30:00-04:00", 9)])
    sid = conn.execute("SELECT id FROM shows").fetchone()["id"]
    archive.confirm(conn, sid, artists=["Velvet Static", "Moth Parade"], venue="Union Transfer")
    conn.execute("UPDATE show_acts SET songs=? WHERE artist='Velvet Static'", (json.dumps(["Glass Hour", "Night Swim"]),))
    clips.add(conn, "v", src)
    [card] = clips.picks(conn, DAY)["cards"]
    asked = []
    catalog = {"Moth Parade": [("Paper Lanterns", "Moth Parade"), ("Paper Moon", "Someone Else")],
               "Velvet Static": [("Glass Hour", "Velvet Static"), ("Glasswork", "Velvet Static")]}

    def fake(kind, arg):
        asked.append((kind, arg))
        if arg == "boom":
            raise requests.RequestException("down")
        typed = arg.split()[-1].lower()
        hits = [t for k, v in catalog.items() for t in v
                if kind == "top" and k == arg or kind == "search" and arg.startswith(k) and t[0].lower().startswith(typed)]
        if kind == "search" and not any(arg.startswith(k) for k in catalog):
            hits = [("Paper Moon", "Someone Else"), ("Paper Lanterns", "Moth Parade")]
        return [{"title": t, "artist": a} for t, a in hits]
    monkeypatch.setattr(songid, "_remote", fake)

    # artist unknown: the night's setlists, then each act's songs, then anything; deduped
    found = clips.song_search(conn, card["moment_id"], "")
    assert [f["title"] for f in found] == ["Glass Hour", "Night Swim"] and asked == []  # nothing typed: no search
    found = clips.song_search(conn, card["moment_id"], "pa")
    assert found[0] == {"title": "Paper Lanterns", "artist": "Moth Parade", "source": "search"}
    assert ("Paper Moon", "Someone Else") in [(f["title"], f["artist"]) for f in found] and len(found) == 2
    assert clips.song_search(conn, card["moment_id"], "boom") == []  # Deezer down: just the setlist (none match)
    # picking a suggestion by an act on the bill says who's in the clip
    card = clips.name_song(conn, card["moment_id"], "Paper Lanterns", artist="Moth Parade")
    assert card["facts"]["artist"] == "Moth Parade" and card["song"]["title"] == "Paper Lanterns"
    # artist known: their setlist (none for Moth Parade), their top songs before you type; once you type, their
    # songs first, then anyone's (a cover, a feature, a guest's song), flagged so the card asks how it's in the clip
    asked.clear()
    assert [f["title"] for f in clips.song_search(conn, card["moment_id"], "")] == ["Paper Lanterns"]
    assert asked == [("top", "Moth Parade")]
    found = clips.song_search(conn, card["moment_id"], "pap")
    assert [(f["artist"], f["other"]) for f in found] == [("Moth Parade", False), ("Someone Else", True)]


def test_someone_elses_song_says_how_it_is_in_the_clip_and_a_guest_joins_the_clip(conn, tmp_path):
    src = make_video(tmp_path / "v.mov", 9)
    archive.ingest(conn, [item("v", "2024-05-01T21:30:00-04:00", 9)])
    sid = conn.execute("SELECT id FROM shows").fetchone()["id"]
    archive.confirm(conn, sid, artists=["Velvet Static", "Moth Parade"], venue="Union Transfer")
    clips.add(conn, "v", src)
    [card] = clips.picks(conn, DAY)["cards"]
    mid = card["moment_id"]
    clips.assign_act(conn, mid, "Velvet Static", rewrite=False)

    card = clips.name_song(conn, mid, "Paper Moon", artist="Someone Else", rewrite=False)  # no relation: a cover
    assert card["song"]["relation"] == "cover" and card["facts"]["song_artist"] == "Someone Else"
    assert "Velvet Static covering Paper Moon by Someone Else" in [o["text"] for o in card["overlays"]]
    assert any(d.startswith("Velvet Static - Paper Moon (Someone Else cover)") for d in card["descriptions"])

    card = clips.name_song(conn, mid, "Paper Moon", artist="Someone Else", relation="guest", rewrite=False)
    assert card["facts"]["with"] == ["Someone Else"] and card["facts"]["guests"] == ["Someone Else"]
    assert "Someone Else came out during Velvet Static's set for Paper Moon" in [o["text"] for o in card["overlays"]]
    assert any(d.startswith("Velvet Static & Someone Else - Paper Moon") for d in card["descriptions"])

    card = clips.name_song(conn, mid, "Glass Hour", artist="Velvet Static", rewrite=False)  # their own: no relation
    assert card["song"]["relation"] is None and "song_artist" not in card["facts"]
    with pytest.raises(ValueError):
        clips.name_song(conn, mid, "X", artist="Someone Else", relation="remix", rewrite=False)


def test_a_clip_can_have_more_than_one_artist(conn, tmp_path, monkeypatch):
    from tracker import songid
    src = make_video(tmp_path / "v.mov", 9)
    archive.ingest(conn, [item("v", "2024-05-01T21:30:00-04:00", 9)])
    sid = conn.execute("SELECT id FROM shows").fetchone()["id"]
    archive.confirm(conn, sid, artists=["Velvet Static", "Moth Parade"], venue="Union Transfer")
    clips.add(conn, "v", src)
    [card] = clips.picks(conn, DAY)["cards"]
    mid = card["moment_id"]
    clips.assign_act(conn, mid, "Velvet Static", rewrite=False)
    monkeypatch.setattr(songid, "_remote", lambda kind, arg: ["Moth Parade", "Lumen Kid"] if kind == "artists" else [])

    # the night's other acts first (not the clip's own act), then Deezer, deduped
    assert clips.artist_search(conn, mid, "") == [{"artist": "Moth Parade", "source": "bill"}]
    assert [a["artist"] for a in clips.artist_search(conn, mid, "lu")] == ["Moth Parade", "Lumen Kid"]

    card = clips.add_artist(conn, mid, "moth parade", rewrite=False)  # the bill's spelling
    card = clips.add_artist(conn, mid, "Lumen Kid", role="guest", rewrite=False)
    assert card["facts"]["artist"] == "Velvet Static" and card["facts"]["with"] == ["Moth Parade", "Lumen Kid"]
    texts = [o["text"] for o in card["overlays"]]
    assert "when Velvet Static brought out Lumen Kid" in texts
    assert "Velvet Static & Moth Parade & Lumen Kid on the same stage, 2024" in texts
    assert clips.artist_search(conn, mid, "") == []  # everyone on the bill is in it already

    card = clips.remove_artist(conn, mid, "Lumen Kid", rewrite=False)
    assert card["facts"]["with"] == ["Moth Parade"] and "guests" not in card["facts"]
    with pytest.raises(ValueError):
        clips.add_artist(conn, mid, "  ", rewrite=False)


def test_import_runs_shazam_then_acrcloud_only_on_its_misses(conn, monkeypatch):
    from tracker import config, songid
    monkeypatch.setattr(config, "ARCHIVE_SONGID_ON_IMPORT", True)
    monkeypatch.setattr(songid, "acr_ready", lambda: True)
    import sys, types
    monkeypatch.setitem(sys.modules, "shazamio", types.ModuleType("shazamio"))
    calls = []

    def fake_run(conn, rid, force=False, provider="shazamio"):
        calls.append((provider, rid))
        found = provider == "shazamio" and rid == 1 or provider == "acrcloud" and rid == 2
        if provider == "acrcloud" and rid == 1:
            return {"cached": True, "status": "suggested"}  # Shazam already found it: not asked again
        return {"cached": False, "status": "suggested" if found else "none"}
    monkeypatch.setattr(songid, "run", fake_run)
    out = songid.identify_new(conn, [1, 2, 3])
    assert [c for c in calls if c[0] == "shazamio"] == [("shazamio", 1), ("shazamio", 2), ("shazamio", 3)]
    assert out["shazam"] == {"suggested": 1, "none": 2} and out["acrcloud"]["suggested"] == 2


def test_gemini_times_are_minutes_and_seconds_and_anything_else_is_refused(tmp_path, monkeypatch):
    """Asked for milliseconds, the model sometimes wrote 1:17 as 117000: past the end, or silently the wrong part."""
    from tracker import gemini
    assert [gemini._ms(t) for t in ("0:48.5", "1:17", "01:17.0", "2:05.25")] == [48500, 77000, 77000, 125250]
    for bad in ("117000", "77", "1:77", "0:01:17", "", None):
        with pytest.raises(ValueError):
            gemini._ms(bad)

    moment = {"start": "1:02.0", "end": "1:25.5", "evidence": "x", "reason": "y", "uses": ["standalone"], "quality": {}}

    def answer(m):
        text = json.dumps({"schema_version": 1, "summary": "s", "moments": [m]})
        reply = {"candidates": [{"content": {"parts": [{"text": text}]}}],
                 "usageMetadata": {"promptTokenCount": 1_000_000}}
        monkeypatch.setattr(gemini, "_call", lambda *a, **k: type("R", (), {"json": lambda self: reply})())
    monkeypatch.setenv("GEMINI_API_KEY", "test")
    monkeypatch.setattr(gemini, "_upload", lambda p: {"name": "files/x", "uri": "u"})
    monkeypatch.setattr(gemini, "_delete", lambda name: None)
    answer(dict(moment))
    body, cost, _ = gemini.analyse(tmp_path / "p.mp4")
    [m] = analysis.validate(body, 85820)["moments"]
    assert (m["start_ms"], m["end_ms"]) == (62000, 85500) and cost == pytest.approx(gemini.PRICE_IN)
    answer({**moment, "end": "125500"})
    with pytest.raises(gemini.GeminiError) as e:
        gemini.analyse(tmp_path / "p.mp4")
    assert e.value.cost > 0 and not e.value.transient  # a refused answer still counts toward the budget
