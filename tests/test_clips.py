"""Post from Archive (tracker/clips.py): synthetic videos made with ffmpeg, invented names only.
Skipped where ffmpeg isn't installed. Nothing here touches Photos, iCloud or a provider."""
import json
import shutil
import subprocess
from datetime import date

import pytest
from fastapi.testclient import TestClient

from tracker import api, archive, clips, config, db

pytestmark = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg")
UT = (39.9615, -75.1556)
DAY = date(2026, 12, 16)


def make_video(path, seconds, freq=440):
    """A test pattern with a tone, stored landscape with a 90° display rotation like an iPhone portrait video,
    and a location tag that must not survive into previews or exports."""
    raw = path.with_name(path.stem + ".raw.mov")
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error",
                    "-f", "lavfi", "-i", f"testsrc2=size=320x180:rate=30:duration={seconds}",
                    "-f", "lavfi", "-i", f"sine=frequency={freq}:duration={seconds}",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest",
                    "-metadata", "location=+39.9615-075.1556/", str(raw)], check=True)
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-display_rotation", "90", "-i", str(raw),
                    "-c", "copy", "-metadata", "location=+39.9615-075.1556/", str(path)], check=True)
    return path


@pytest.fixture(scope="module")
def videos(tmp_path_factory):
    d = tmp_path_factory.mktemp("src")
    return {"long": make_video(d / "long.mov", 75), "trim": make_video(d / "trim.mov", 12, 660),
            "other": make_video(d / "other.mov", 9, 330), "edit": make_video(d / "edit.mov", 6, 550)}


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ARCHIVE_MEDIA_DIR", tmp_path / "media")
    c = db.connect(":memory:")
    yield c
    c.close()


def item(uuid, taken_at, duration, favorite=False):
    return {"uuid": uuid, "filename": f"IMG_{uuid}.MOV", "kind": "video", "taken_at": taken_at, "lat": UT[0],
            "lon": UT[1], "place": "Union Transfer", "city": "Philadelphia", "state": "PA", "country": "US",
            "duration": duration, "favorite": favorite, "cloud_only": True}


def setup_night(conn, videos, acts=("Velvet Static",), splits=None):
    """A confirmed night: a 75 s original, a 12 s trim saved from it (same start), and a separate 9 s clip."""
    archive.ingest(conn, [item("orig", "2024-05-01T21:30:00-04:00", 75),
                          item("trim", "2024-05-01T21:30:01-04:00", 12, favorite=True),
                          item("other", "2024-05-01T22:10:00-04:00", 9)])
    sid = conn.execute("SELECT id FROM shows").fetchone()["id"]
    archive.confirm(conn, sid, artists=list(acts), venue="Union Transfer", notes="private: do not show", splits=splits)
    for uuid, key in (("orig", "long"), ("trim", "trim"), ("other", "other")):
        clips.add(conn, uuid, videos[key])
    return sid


def ffprobe(path):
    out = subprocess.run(["ffprobe", "-v", "error", "-print_format", "json", "-show_format", "-show_streams",
                          str(path)], capture_output=True, check=True)
    return json.loads(out.stdout)


def test_add_measures_and_makes_a_same_timeline_preview_without_location(conn, videos):
    archive.ingest(conn, [item("orig", "2024-05-01T21:30:00-04:00", 75)])
    r = clips.add(conn, "orig", videos["long"])
    assert r["changed"] and abs(r["duration_ms"] - 75000) < 100
    assert (r["width"], r["height"]) == (180, 320)  # rotation applied: portrait
    rend = conn.execute("SELECT * FROM renditions").fetchone()
    preview = clips.resolve(rend["preview_path"])
    info = ffprobe(preview)
    assert abs(float(info["format"]["duration"]) - 75) < 0.2
    assert "location" not in json.dumps(info["format"].get("tags", {})).lower()
    assert {s["codec_type"] for s in info["streams"]} == {"video", "audio"}
    assert clips.add(conn, "orig", videos["long"]) == {"rendition_id": rend["id"], "changed": False}  # idempotent
    [m] = conn.execute("SELECT * FROM moments").fetchall()
    assert (m["origin"], m["start_ms"], m["end_ms"]) == ("whole", 0, 20000)  # long + unanalyzed: labelled range


def test_a_short_trim_beats_its_longer_original_and_the_batch_is_stable(conn, videos):
    setup_night(conn, videos)
    p = clips.picks(conn, DAY)
    versions = [(c["rendition_id"], c["duration_ms"] // 1000) for c in p["cards"]]
    by_len = [s for _, s in versions]
    assert 12 in by_len and 75 not in by_len  # one card per trim/original group: the trim
    trim = next(c for c in p["cards"] if c["duration_ms"] // 1000 == 12)
    assert (trim["start_ms"], trim["end_ms"]) == (0, trim["duration_ms"])  # short enough to post whole
    assert [a["duration_ms"] // 1000 for a in trim["alternatives"]] == [75]  # the original, one tap away
    assert p["note"].startswith("Only 2 to show: 3 videos imported")  # honest partial batch, never padded
    assert clips.picks(conn, DAY)["cards"] == p["cards"]  # a refresh is the same batch
    more = clips.more(conn, DAY)  # nothing unseen left (not even the trim's original): keep these, say so
    assert more["batch"] == 1 and more["cards"] == p["cards"] and more["note"].startswith("That's every fresh pick")


def test_idea_matches_only_assigned_playable_footage_without_touching_daily_picks(conn, videos):
    sid = setup_night(conn, videos, acts=("Velvet Static", "Moth Parade"), splits={"Velvet Static": "22:00"})
    assert not clips.for_artists(conn, ["Moth Parade", "Velvet"])
    [card] = clips.for_artists(conn, ["VELVET STATIC"])
    assert card["matched_artist"] == "Velvet Static" and card["duration_ms"] // 1000 == 9
    assert "private:" not in str(card)
    assert not conn.execute("SELECT 1 FROM clip_actions").fetchone()
    assert not conn.execute("SELECT 1 FROM clip_picks").fetchone()
    clips.act(conn, card["moment_id"], "skipped")
    assert not clips.for_artists(conn, ["Velvet Static"])
    conn.execute("UPDATE media SET act_position=1 WHERE uuid IN ('orig','trim')")
    [trim] = clips.for_artists(conn, ["Moth Parade"])
    assert trim["duration_ms"] // 1000 == 12
    posted = clips.act(conn, trim["moment_id"], "posted")
    assert not clips.for_artists(conn, ["Moth Parade"])
    clips.undo(conn, posted["id"])
    assert clips.for_artists(conn, ["Moth Parade"])
    conn.execute("UPDATE shows SET status='unconfirmed' WHERE id=?", (sid,))
    assert not clips.for_artists(conn, ["Moth Parade"])


def test_card_facts_and_copy_are_verified_only_and_notes_stay_private(conn, videos):
    setup_night(conn, videos, acts=("Velvet Static", "Moth Parade"), splits={"Velvet Static": "22:00"})
    cards = {c["duration_ms"] // 1000: c for c in clips.picks(conn, DAY)["cards"]}
    assert cards[9]["facts"]["artist"] == "Velvet Static" and cards[9]["facts"]["year"] == 2024
    # before the split: not assigned to anyone, so no artist named; the bill is offered instead
    assert "artist" not in cards[12]["facts"] and cards[12]["facts"]["bill"] == ["Velvet Static", "Moth Parade"]
    assert not any("Velvet" in o["text"] or "Moth" in o["text"] for o in cards[12]["overlays"])
    text = json.dumps(cards)
    assert "private" not in text and "best" not in text


def test_export_cuts_the_exact_range_cleanly_and_reuses_it(conn, videos):
    setup_night(conn, videos)
    card = next(c for c in clips.picks(conn, DAY)["cards"] if c["duration_ms"] // 1000 == 12)
    out = clips.export(conn, card["moment_id"], 2500, 9250)
    path, name = clips.export_file(conn, out["export_id"])
    info = ffprobe(path)
    assert abs(float(info["format"]["duration"]) - 6.75) < 0.1
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert v["codec_name"] == "h264" and "location" not in json.dumps(info["format"].get("tags", {})).lower()
    assert name == "Velvet Static 2024 2-9s.mp4"
    again = clips.export(conn, card["moment_id"], 2500, 9250)
    assert again["export_id"] == out["export_id"]
    acts = [r["action"] for r in conn.execute("SELECT action FROM clip_actions")]
    assert acts == ["exported", "exported"] and "posted" not in acts  # a download is never a post
    for bad in ((-1, 2000), (5000, 5000), (0, 13000), (0.5, 2000)):
        with pytest.raises(ValueError):
            clips.export(conn, card["moment_id"], *bad)


def test_a_cut_in_the_background_reports_progress_then_its_file(conn, videos):
    setup_night(conn, videos)
    card = next(c for c in clips.picks(conn, DAY)["cards"] if c["duration_ms"] // 1000 == 12)
    seen = []
    out = clips.export(conn, card["moment_id"], 1000, 7000, progress=seen.append)
    assert seen and seen == sorted(seen) and 0.5 < seen[-1] <= 1.0  # ffmpeg's own progress, as it went

    job = clips.start_export(card["moment_id"], 2000, 8000, connect=lambda: conn)
    assert job["state"] in ("waiting", "cutting", "done") and 0 <= job["progress"] <= 1
    clips._jobs[job["id"]]["thread"].join(60)
    done = clips.export_job(job["id"])
    assert done["state"] == "done" and done["progress"] == 1.0 and done["result"]["url"].startswith("/api/archive/exports/")
    assert done["result"]["export_id"] != out["export_id"]

    bad = clips.start_export(card["moment_id"], 5000, 5000, connect=lambda: conn)
    clips._jobs[bad["id"]]["thread"].join(60)
    assert clips.export_job(bad["id"])["state"] == "failed" and clips.export_job(bad["id"])["error"]
    assert clips.export_job("nope") is None


def test_save_skip_post_and_undo_are_separate(conn, videos):
    setup_night(conn, videos)
    cards = clips.picks(conn, DAY)["cards"]
    a, b = cards[0]["moment_id"], cards[1]["moment_id"]
    saved = clips.act(conn, a, "saved", start_ms=1000, end_ms=5000, overlay="mine", request_key="k1")
    assert clips.act(conn, a, "saved", start_ms=1000, end_ms=5000, request_key="k1")["id"] == saved["id"]  # retap
    s = clips.picks(conn, DAY, view="saved")["cards"]
    assert [c["moment_id"] for c in s] == [a] and s[0]["saved"]["overlay"] == "mine" and s[0]["state"] == "saved"
    assert s[0]["overlays"][-1] == {"key": "saved", "text": "mine", "why": "the line you saved"}  # rewritten since: kept
    skip = clips.act(conn, b, "skipped")
    assert b not in {r["id"] for r in clips._eligible(conn, DAY)}
    clips.undo(conn, skip["id"])
    assert b in {r["id"] for r in clips._eligible(conn, DAY)}
    post = clips.act(conn, a, "posted")
    assert a not in {r["id"] for r in clips._eligible(conn, DAY)}  # posted footage leaves discovery
    clips.undo(conn, post["id"])
    assert a in {r["id"] for r in clips._eligible(conn, DAY)}
    with pytest.raises(ValueError):
        clips.act(conn, a, "exported")  # only an actual export records that


def test_a_new_edit_retires_the_old_timeline(conn, videos):
    setup_night(conn, videos)
    old = conn.execute("SELECT mo.id FROM moments mo JOIN renditions r ON r.id=mo.rendition_id "
                       "WHERE r.uuid='other'").fetchone()["id"]
    clips.add(conn, "other", videos["edit"])  # same Photos item, different file: a new edit
    with pytest.raises(ValueError, match="edited since"):
        clips.export(conn, old, 0, 2000)
    assert old not in {r["id"] for r in clips._eligible(conn, DAY)}


def test_import_folder_skips_a_bad_checksum(conn, videos, tmp_path):
    archive.ingest(conn, [item("orig", "2024-05-01T21:30:00-04:00", 75), item("other", "2024-05-01T22:10:00-04:00", 9)])
    folder = tmp_path / "batch"
    folder.mkdir()
    shutil.copy(videos["other"], folder / "a.mov")
    shutil.copy(videos["trim"], folder / "b.mov")
    (folder / "manifest.json").write_text(json.dumps({"items": [
        {"uuid": "other", "version": "original", "file": "a.mov", "sha256": clips.fingerprint(videos["other"])},
        {"uuid": "orig", "version": "original", "file": "../b.mov", "sha256": "0" * 64}]}))
    r = clips.import_folder(conn, folder)
    assert len(r["added"]) == 1 and r["failed"][0]["uuid"] == "orig"


def test_api_serves_previews_with_ranges_and_refuses_strangers(conn, videos, monkeypatch):
    setup_night(conn, videos)

    def get_db():
        yield conn
    api.app.dependency_overrides[api.get_db] = get_db
    try:
        client = TestClient(api.app)
        p = client.get("/api/archive/picks").json()
        card = p["cards"][0]
        r = client.get(card["preview_url"], headers={"Range": "bytes=0-99"})
        assert r.status_code == 206 and len(r.content) == 100 and r.headers["content-type"] == "video/mp4"
        assert client.get("/api/archive/media/999/preview").status_code == 404
        assert client.get("/api/archive/media/1/source").status_code == 404
        assert client.get(card["preview_url"], headers={"Host": "evil.example"}).status_code == 403
        out = client.post(f"/api/archive/moments/{card['moment_id']}/export", json={"start_ms": 0, "end_ms": 3000})
        assert out.status_code == 200
        dl = client.get(out.json()["url"])
        assert dl.status_code == 200 and "attachment" in dl.headers["content-disposition"]
        bad = client.post(f"/api/archive/moments/{card['moment_id']}/export", json={"start_ms": 0, "end_ms": 10 ** 9})
        assert bad.status_code == 400
        cross = client.post(f"/api/archive/moments/{card['moment_id']}/feedback", json={"action": "posted"},
                            headers={"Origin": "https://evil.example"})
        assert cross.status_code == 403
    finally:
        api.app.dependency_overrides.clear()


def test_no_archive_data_in_any_public_snapshot_file(conn, videos, tmp_path, monkeypatch):
    """Sentinel values in every archive table (artist, venue, notes, saved copy, file names) never reach any file
    the public showcase writes."""
    from tracker import archive_ideas, publish, showcase
    archive.ingest(conn, [item("orig", "2024-05-01T21:30:00-04:00", 75)])
    sid = conn.execute("SELECT id FROM shows").fetchone()["id"]
    archive.confirm(conn, sid, artists=["Zqx Sentinel Act"], venue="Zqx Sentinel Hall", notes="zqx-sentinel-note")
    clips.add(conn, "orig", videos["long"])
    archive_ideas.refresh(conn)  # a throwback alert about the sentinel act
    assert conn.execute("SELECT COUNT(*) FROM alerts WHERE kind='archive'").fetchone()[0] >= 1
    card = clips.picks(conn, DAY)["cards"][0]
    clips.act(conn, card["moment_id"], "saved", overlay="zqx-sentinel-overlay", description="zqx-sentinel-desc")
    static = tmp_path / "dist-static"
    static.mkdir()
    (static / "index.html").write_text("<html></html>")
    monkeypatch.setattr(publish, "STATIC_BUILD", static)
    out = showcase.export(conn, tmp_path / "site")
    files = [f for f in out.rglob("*") if f.is_file()]
    assert len(files) > 5
    for f in files:
        text = f.read_text(encoding="utf-8", errors="replace").lower()
        assert "zqx" not in text and "img_orig" not in text and "sentinel" not in text, f.name


def test_your_photos_edit_is_the_card_and_a_pre_cut_is_not_a_download(conn, videos):
    # a trim saved from a longer video (both its files get the trim bonus) that you also edited in Photos
    archive.ingest(conn, [item("long", "2024-05-01T21:30:00-04:00", 75),
                          {**item("vid", "2024-05-01T21:30:01-04:00", 9), "edited": True}])
    sid = conn.execute("SELECT id FROM shows").fetchone()["id"]
    archive.confirm(conn, sid, artists=["Velvet Static"], venue="Union Transfer")
    clips.add(conn, "vid", videos["other"])                    # Photos' original
    clips.add(conn, "vid", videos["trim"], version="edited")   # your edit of it, its own file and timeline
    [card] = clips.picks(conn, DAY)["cards"]
    assert card["version"] == "edited" and [a["version"] for a in card["alternatives"]] == ["original"]
    assert clips.prerender(conn) == 2
    assert conn.execute("SELECT COUNT(*) FROM clip_exports").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM clip_actions WHERE action='exported'").fetchone()[0] == 0
    out = clips.export(conn, card["moment_id"])  # the suggested range: already cut
    assert conn.execute("SELECT COUNT(*) FROM clip_exports").fetchone()[0] == 2 and out["seconds"] == 12.0


def test_the_whole_recording_saves_untouched_and_a_cut_keeps_the_sources_bitrate(conn, videos):
    archive.ingest(conn, [item("vid", "2024-05-01T21:30:00-04:00", 12)])
    clips.add(conn, "vid", videos["trim"])
    [card] = clips.picks(conn, DAY)["cards"]
    whole, _ = clips.export_file(conn, clips.export(conn, card["moment_id"])["export_id"])

    def packets(path):  # the video stream's packet checksums: equal only if nothing was re-encoded
        return subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:v:0", "-c", "copy", "-f",
                               "framemd5", "-"], capture_output=True, text=True, check=True).stdout.splitlines()[-5:]
    assert [l.split(",")[-1] for l in packets(whole)] == [l.split(",")[-1] for l in packets(videos["trim"])]
    assert clips._encoders(True, 25)[0][clips._encoders(True, 25)[0].index("-b:v") + 1] == "25M"


def test_a_slow_motion_recording_gets_a_30_fps_preview_of_the_same_length(tmp_path):
    src = tmp_path / "slowmo.mp4"
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi",
                    "-i", "testsrc2=size=320x180:rate=120:duration=3", "-c:v", "libx264", str(src)], check=True)
    info = clips.probe(src)
    assert info["fps"] == 120
    dest = tmp_path / "preview.mp4"
    clips.make_preview(src, dest, info)
    [video] = [s for s in ffprobe(dest)["streams"] if s["codec_type"] == "video"]
    assert video["avg_frame_rate"] == "30/1"
    assert abs(float(ffprobe(dest)["format"]["duration"]) - 3) < 0.1


def test_my_edits_are_your_own_cuts_opened_whole_and_stay_after_posting(conn, videos, monkeypatch):
    setup_night(conn, videos)  # "trim" was saved from "orig"; "other" is an ordinary recording
    late = [item("cut", "2024-05-01T22:30:00-04:00", 12) | {"edited": True},
            item("late", "2024-05-01T22:50:00-04:00", 9) | {"edited": True}]
    archive.ingest(conn, [item("orig", "2024-05-01T21:30:00-04:00", 75), item("trim", "2024-05-01T21:30:01-04:00", 12, favorite=True),
                          item("copy", "2024-05-01T21:30:00-04:00", 75), item("other", "2024-05-01T22:10:00-04:00", 9), *late])
    clips.add(conn, "cut", videos["long"])              # Photos' original of an edited video: not the cut...
    clips.add(conn, "cut", videos["trim"], "edited")    # ...this is
    assert {r["uuid"] for r in clips.edited_media(conn)} == {"trim", "cut", "late"}  # an exact copy isn't a cut

    # a video model picked part of the trim: the card still opens on all of it, that part one tap away
    trim = conn.execute("SELECT id, fingerprint, duration_ms FROM renditions WHERE uuid='trim'").fetchone()
    mid = conn.execute("""INSERT INTO moments (rendition_id, fingerprint, origin, start_ms, end_ms, reason, evidence, tags, uses,
                          quality, issues, created_at) VALUES (?,?,'gemini',2000,8000,'r','e','[]','[]','{}','[]','x')""",
                       (trim["id"], trim["fingerprint"])).lastrowid
    out = clips.edits(conn)
    assert [c["moment_id"] for c in out["cards"]].count(mid) == 1 and len(out["cards"]) == 2 and not out["more"]
    assert "2 of your cuts. 1 more" in out["note"]      # "late" hasn't been imported
    card = next(c for c in out["cards"] if c["moment_id"] == mid)
    assert (card["start_ms"], card["end_ms"]) == (0, trim["duration_ms"])
    assert (card["other_moments"][0]["start_ms"], card["other_moments"][0]["end_ms"]) == (2000, 8000)
    assert next(c for c in out["cards"] if c is not card)["version"] == "edited"

    # posting keeps it, at the end; the next page starts after the card you have, even once that one is skipped
    clips.act(conn, mid, "posted")
    assert [c["state"] for c in clips.edits(conn)["cards"]] == [None, "posted"]
    first = clips.edits(conn, limit=1)
    assert first["more"] and len(first["cards"]) == 1
    clips.act(conn, first["cards"][0]["moment_id"], "skipped")
    rest = clips.edits(conn, after=first["cards"][0]["moment_id"], limit=1)
    assert [c["moment_id"] for c in rest["cards"]] == [mid] and not rest["more"]

    # a cut longer than a clip can be exported opens on the suggested part
    monkeypatch.setattr(config, "ARCHIVE_EXPORT_MAX_SECONDS", 5)
    [long] = clips.edits(conn)["cards"]
    assert (long["start_ms"], long["end_ms"]) == (2000, 8000)


def uuids(conn, ids):
    return [conn.execute("SELECT r.uuid FROM moments m JOIN renditions r ON r.id=m.rendition_id WHERE m.id=?",
                         (i,)).fetchone()[0] for i in ids]


def test_the_feed_sends_swiped_clips_to_the_back_and_new_imports_to_the_front(conn, videos):
    setup_night(conn, videos)
    out = clips.feed(conn)
    assert sorted(uuids(conn, out["ids"])) == ["other", "trim"] and out["seen"] == 0  # one per recording, trims included
    first, second = out["ids"]

    swipe = clips.act(conn, first, "swiped", request_key="s1")
    assert clips.feed(conn)["seen"] == 1 and uuids(conn, clips.feed(conn)["ids"])[0] == uuids(conn, [second])[0]
    clips.undo(conn, swipe["id"])  # reconsidered: its old place again
    assert clips.feed(conn) == out

    # all swiped: the one swiped longest ago comes round first
    for m in (first, second):  # within the same second
        clips.act(conn, m, "swiped")
    again = clips.feed(conn)
    assert again["seen"] == 2
    groups = [{"orig": "trim"}.get(u, u) for u in uuids(conn, again["ids"])]
    assert groups == uuids(conn, [first, second])

    # a later batch's video joins by itself, ahead of what you've already passed
    archive.ingest(conn, [item("orig", "2024-05-01T21:30:00-04:00", 75), item("trim", "2024-05-01T21:30:01-04:00", 12, favorite=True),
                          item("other", "2024-05-01T22:10:00-04:00", 9), item("new", "2024-05-01T22:40:00-04:00", 6)])
    clips.add(conn, "new", videos["edit"])
    assert uuids(conn, clips.feed(conn)["ids"])[0] == "new"


def test_the_feed_leaves_out_skipped_and_posted_recordings_and_filters(conn, videos):
    setup_night(conn, videos)
    ids = dict(zip(uuids(conn, clips.feed(conn)["ids"]), clips.feed(conn)["ids"]))
    skip = clips.act(conn, ids["trim"], "skipped")
    assert uuids(conn, clips.feed(conn)["ids"]) == ["other"]  # its longer original doesn't pop up instead
    clips.undo(conn, skip["id"])
    clips.act(conn, ids["other"], "posted")
    assert uuids(conn, clips.feed(conn)["ids"]) == ["trim"]

    assert uuids(conn, clips.feed(conn, "edits")["ids"]) == ["trim"]
    clips.act(conn, ids["trim"], "swiped")
    assert clips.feed(conn, "edits")["seen"] == 1  # swiped in one list counts in the other
    assert clips.feed(conn, "saved")["ids"] == []
    row = clips.act(conn, ids["trim"], "saved", start_ms=0, end_ms=5000)
    assert clips.feed(conn, "saved")["ids"] == [ids["trim"]]
    [card] = clips.feed_cards(conn, [ids["trim"], 9999])
    assert card["saved"]["id"] == row["id"] and card["state"] == "saved"


def test_the_feed_spreads_nights_and_artists_apart():
    rows = [{"id": i, "keys": {k}} for i, k in enumerate("aaabbc")]
    assert [r["id"] for r in clips._spread(rows, 1)] == [0, 3, 1, 4, 2, 5]
    assert [r["id"] for r in clips._spread(rows[:3], 4)] == [0, 1, 2]  # nothing else to show: best first


def test_the_feed_api(conn, videos):
    setup_night(conn, videos)
    api.app.dependency_overrides[api.get_db] = lambda: conn
    try:
        client = TestClient(api.app)
        ids = client.get("/api/archive/feed").json()["ids"]
        got = client.get("/api/archive/feed/cards", params={"ids": ",".join(map(str, ids))}).json()
        assert [c["moment_id"] for c in got] == ids
        assert client.get("/api/archive/feed?view=nope").status_code == 400
        assert client.get("/api/archive/feed/cards?ids=1&view=nope").status_code == 400
        assert client.get("/api/archive/feed/cards?ids=1,x").status_code == 400
        assert client.get("/api/archive/feed/cards", params={"ids": ",".join(["1"] * 21)}).status_code == 400
    finally:
        api.app.dependency_overrides.clear()


def test_a_newer_analysis_keeps_what_you_decided(conn, videos):
    setup_night(conn, videos)
    ids = dict(zip(uuids(conn, clips.feed(conn)["ids"]), clips.feed(conn)["ids"]))
    clips.act(conn, ids["other"], "posted")
    clips.act(conn, ids["trim"], "swiped")
    for uuid in ("other", "trim"):
        r = conn.execute("SELECT id, fingerprint FROM renditions WHERE uuid=?", (uuid,)).fetchone()
        conn.execute("""INSERT INTO moments (rendition_id, fingerprint, origin, start_ms, end_ms, reason, evidence, tags,
                        uses, quality, issues, created_at) VALUES (?,?,'gemini',1000,6000,'r','e','[]','[]','{}','[]','x')""",
                     (r["id"], r["fingerprint"]))
    out = clips.feed(conn)
    assert uuids(conn, out["ids"]) == ["trim"] and out["seen"] == 1  # still posted; still passed


def test_a_clip_shows_your_last_decision_and_undo_goes_back_one(conn, videos):
    setup_night(conn, videos)
    m = clips.feed(conn)["ids"][0]
    saved = lambda: clips.feed(conn, "saved")["ids"]  # noqa: E731
    first = clips.act(conn, m, "saved", start_ms=0, end_ms=5000)
    again = clips.act(conn, m, "saved", start_ms=0, end_ms=4000)
    assert again["state"] == "saved" and again["saved"]["id"] == again["id"]
    assert clips.undo(conn, first["id"])["state"] == "saved"  # an outdated undo says it's still saved

    skip = clips.act(conn, m, "skipped")
    twice = clips.act(conn, m, "skipped")  # a double tap
    assert twice["state"] == "skipped" and saved() == []
    assert clips.undo(conn, twice["id"])["state"] == "saved" and saved() == [m]
    assert conn.execute("SELECT undone_at FROM clip_actions WHERE id=?", (skip["id"],)).fetchone()[0]

    # a skip that ran out doesn't hide a clip from Saved
    old = clips.act(conn, m, "skipped")
    conn.execute("UPDATE clip_actions SET created_at='2020-01-01T00:00:00+00:00' WHERE id=?", (old["id"],))
    assert saved() == [m] and clips._card(conn, m)["state"] == "saved"

    clips.act(conn, m, "posted")
    assert saved() == []
    assert clips.act(conn, m, "saved", start_ms=0, end_ms=4000)["state"] == "saved" and saved() == [m]  # to post again


def test_skipping_any_moment_hides_the_cut_from_my_edits(conn, videos):
    setup_night(conn, videos)
    r = conn.execute("SELECT id, fingerprint FROM renditions WHERE uuid='trim'").fetchone()
    both = [conn.execute("""INSERT INTO moments (rendition_id, fingerprint, origin, start_ms, end_ms, reason, evidence, tags,
                            uses, quality, issues, created_at) VALUES (?,?,'gemini',?,?,'r','e','[]','[]','{}','[]','x')""",
                         (r["id"], r["fingerprint"], s, s + 4000)).lastrowid for s in (0, 5000)]
    [shown] = clips.feed(conn, "edits")["ids"]
    clips.act(conn, next(m for m in both if m != shown), "skipped")
    assert clips.feed(conn, "edits")["ids"] == []
