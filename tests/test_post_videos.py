"""Finding which recording a TikTok was made from: made-up videos and sound, no network. Needs ffmpeg."""
import csv
import io
import shutil
import subprocess
import wave
import zipfile

import numpy as np
import pytest

from tracker import archive, catalog_export, clips, config, db, post_match, post_videos
from tests.test_clips import item

pytestmark = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg")


def make(path, seconds, tune, picture, start=0.0, extra=()):
    """A video whose sound is a made-up tune (a seed) and whose picture is a made-up scene (a seed), from `start`."""
    rate, rng = 16000, np.random.default_rng(tune)
    notes = rng.uniform(200, 3500, (400, 4))
    t = np.arange(int(start * rate), int((start + seconds) * rate))
    x = sum(np.sin(2 * np.pi * notes[t // 2000, i] * t / rate) for i in range(4)) * 6000
    with wave.open(str(path.with_suffix(".wav")), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(rate), w.writeframes(x.astype("<i2").tobytes())
    first = int(start * 2)
    scenes = np.stack([np.random.default_rng([picture, i]).integers(0, 255, (8, 5), np.uint8)
                       for i in range(first, first + int(seconds * 2) + 1)])
    subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "5x8", "-r", "2",
                    "-i", "-", "-i", str(path.with_suffix(".wav")), "-vf", "scale=180:320:flags=neighbor,fps=10",
                    "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", *extra,
                    str(path)], input=scenes.tobytes(), check=True)
    return path


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ARCHIVE_MEDIA_DIR", tmp_path / "media")
    c = db.connect(":memory:")
    archive.ingest(c, [item("orig", "2026-05-01T21:30:00-04:00", 40), item("cut", "2026-05-01T21:30:01-04:00", 10),
                       item("friend", "2026-05-01T22:30:00-04:00", 30)])
    sid = c.execute("SELECT id FROM shows").fetchone()["id"]
    archive.confirm(c, sid, artists=["Velvet Static"], venue="Union Transfer")
    yield c
    c.close()


def backup(path, posts):
    """posts: (file name, video, id, caption, unix time)"""
    text = io.StringIO()
    w = csv.DictWriter(text, ["video_id", "description", "video_url", "published_at", "duration", "views"])
    w.writeheader()
    with zipfile.ZipFile(path, "w") as z:
        for name, video, vid, caption, at in posts:
            z.write(video, name)
            w.writerow({"video_id": vid, "description": caption, "video_url": f"https://example.com/{vid}",
                        "published_at": at, "duration": "10s", "views": "900"})
        z.writestr("someone_20260601_120000.csv", "\ufeff" + text.getvalue())
    return path


MAY_3 = 1777809600


def test_a_post_is_found_in_its_recording_and_its_cut_and_nowhere_else(conn, tmp_path):
    clips.add(conn, "orig", make(tmp_path / "orig.mp4", 40, tune=1, picture=1))
    clips.add(conn, "friend", make(tmp_path / "friend.mp4", 30, tune=1, picture=2))  # same sound, another camera
    small = ("-crf", "32", "-b:a", "48k")
    post = make(tmp_path / "post.mp4", 10, tune=1, picture=1, start=12, extra=small)
    other = make(tmp_path / "other.mp4", 10, tune=5, picture=5, extra=small)
    zipped = backup(tmp_path / "b.zip", [("2026-05-03_some_one_what a night #vel.mp4", post, "11", "what a night! #velvetstatic", MAY_3),
                                         ("2026-05-03_some_one_22.mp4", other, "22", "", MAY_3 + 60),
                                         ("../2026-05-03_some_one_who knows.mp4", other, "33", "something else", MAY_3 + 90)])
    out = post_videos.import_backup(conn, zipped)
    assert out["videos"] == 2 and len(out["unplaced"]) == 1 and out["stats"]["posts_added"] == 3
    assert post_videos.match(conn) == {"posts": 2, "compared": 2, "found": 1}
    m = post_match.matches(conn)
    assert set(m) == {"orig", "cut"} and not m["cut"][0]["exact"]           # the cut isn't here yet: a guess
    p = m["orig"][0]
    assert p["exact"] and p["views"] == 900 and abs(p["start"] - 12) < .3 and abs(p["end"] - 22) < .3

    # the cut arrives in a later batch: only it is compared, and it was posted whole
    clips.add(conn, "cut", make(tmp_path / "cut.mp4", 10, tune=1, picture=1, start=12))
    assert post_videos.match(conn) == {"posts": 2, "compared": 1, "found": 1}
    m = post_match.matches(conn)
    assert set(m) == {"orig", "cut"} and m["cut"][0]["start"] is None and m["cut"][0]["exact"]
    assert post_videos.match(conn)["compared"] == 0
    assert post_videos.import_backup(conn, zipped)["already"] == 2
    row = next(v for v in catalog_export.build(conn)["videos"] if v["photos_id"] == "orig")
    assert row["posted"][0]["how_sure"] == "yes" and abs(row["posted"][0]["from"] - 12) < .3

    conn.execute("UPDATE renditions SET fingerprint='edited again' WHERE uuid='cut'")
    assert "cut" not in {r["uuid"] for rs in post_videos.found(conn).values() for r in rs}


def link(conn, uuid, post, offset, start, end, seconds, here=True):
    rid = conn.execute("""INSERT INTO renditions (uuid, version, fingerprint, source_path, duration_ms, created_at)
                          VALUES (?, 'original', ?, 'x', ?, 'x')""", (uuid, uuid, seconds * 1000)).lastrowid
    if post:
        conn.execute("INSERT INTO post_videos VALUES (?,?,?,?,?,?,500,0.9,'x')",
                     (post, rid, uuid, offset * 1000, start * 1000, end * 1000))


def test_what_was_found_beats_a_guess(conn):
    post = conn.execute("""INSERT INTO posts (title, url, posted_at, length_seconds, created_at)
                           VALUES ('#velvetstatic', 'u', '2026-05-03T12:00:00+00:00', 10, 'x')""").lastrowid
    assert not post_match.matches(conn)["cut"][0]["exact"]                  # only a guess so far
    link(conn, "friend", post, 5, 0, 10, 30)                                # it was made from another recording
    assert set(post_match.matches(conn)) == {"friend"}
    conn.execute("DELETE FROM renditions")
    link(conn, "orig", post, 1, 0, 10, 40)                                  # from the cut's original: the cut isn't here
    assert not post_match.matches(conn)["cut"][0]["exact"]                  # to compare, so it stays a guess
    link(conn, "cut", None, 0, 0, 0, 10)                                    # now it is, and it wasn't found in it
    assert set(post_match.matches(conn)) == {"orig"}


def test_no_backup_is_fine(conn):
    assert post_videos.match(conn) == {"posts": 0, "compared": 0, "found": 0}
