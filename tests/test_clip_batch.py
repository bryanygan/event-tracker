"""One batch on the PC (tracker/clip_batch.py): import, then delete the batch's copies only once they're safely in
the media folder. Synthetic videos and invented names only."""
import json
import shutil

import pytest

from tracker import archive, clip_batch, clips, db
from tests.test_clips import item, make_video

pytestmark = pytest.mark.skipif(not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg")


@pytest.fixture
def conn(tmp_path, monkeypatch):
    from tracker import config
    monkeypatch.setattr(config, "ARCHIVE_MEDIA_DIR", tmp_path / "media")
    monkeypatch.setattr(config, "ARCHIVE_PRERENDER", False)
    c = db.connect(":memory:")
    yield c
    c.close()


def batch(tmp_path, names):
    folder = tmp_path / "incoming" / "b1"
    folder.mkdir(parents=True)
    items = []
    for n in names:
        p = make_video(folder / f"{n}_original.mov", 6)
        p.with_name(p.stem + ".raw.mov").unlink(missing_ok=True)  # make_video's scratch file: not part of a batch
        items.append({"uuid": n, "version": "original", "file": p.name, "sha256": clips.fingerprint(p)})
    (folder / "manifest.json").write_text(json.dumps({"items": items}), encoding="utf-8")
    return folder


def test_a_batch_imports_and_frees_only_what_is_safely_in_the_media_folder(conn, tmp_path):
    archive.ingest(conn, [item("a", "2024-05-01T21:30:00-04:00", 6), item("b", "2024-05-01T21:40:00-04:00", 6)])
    folder = batch(tmp_path, ["a", "b"])
    body = json.loads((folder / "manifest.json").read_text())
    body["items"][1]["sha256"] = "0" * 64  # b's copy was interrupted: not imported, so it must stay
    (folder / "manifest.json").write_text(json.dumps(body))
    out = clip_batch.run(conn, folder, say=lambda _: None)
    assert out["added"] == 1 and len(out["failed"]) == 1
    assert out["prune"]["removed"] == 1 and out["prune"]["kept"] == ["b_original.mov"]
    assert not (folder / "a_original.mov").exists() and (folder / "b_original.mov").exists()
    assert clips.root().joinpath(conn.execute("SELECT source_path FROM renditions").fetchone()[0]).is_file()
    assert clip_batch.rendition_ids(conn, folder) == [1]

    # a re-run is safe: nothing new, nothing lost; once b is fixed and imported the folder goes
    body["items"][1]["sha256"] = clips.fingerprint(folder / "b_original.mov")
    (folder / "manifest.json").write_text(json.dumps(body))
    out = clip_batch.run(conn, folder, say=lambda _: None)
    assert out["added"] == 1 and out["prune"] == {"removed": 1, "kept": [], "freed_gb": out["prune"]["freed_gb"]}
    assert not folder.exists()


def test_prune_keeps_a_file_whose_stored_copy_differs(conn, tmp_path):
    archive.ingest(conn, [item("a", "2024-05-01T21:30:00-04:00", 6)])
    folder = batch(tmp_path, ["a"])
    clips.import_folder(conn, folder)
    stored = clips.root() / conn.execute("SELECT source_path FROM renditions").fetchone()[0]
    stored.write_bytes(b"truncated")
    assert clip_batch.prune(conn, folder)["kept"] == ["a_original.mov"] and (folder / "a_original.mov").exists()


def test_pick_takes_turns_across_confirmed_nights_favorites_first_and_skips_what_is_in(conn, tmp_path):
    archive.ingest(conn, [item("n1-long", "2024-05-01T21:30:00-04:00", 90), item("n1-short", "2024-05-01T21:40:00-04:00", 20),
                          item("n1-fav", "2024-05-01T21:50:00-04:00", 10, favorite=True),
                          item("n2-a", "2024-06-01T21:30:00-04:00", 30), item("n2-b", "2024-06-01T21:40:00-04:00", 40),
                          item("n3", "2024-07-01T21:30:00-04:00", 30)])
    shows = [r["id"] for r in conn.execute("SELECT id FROM shows ORDER BY show_date")]
    for sid in shows[:2]:  # the third night isn't confirmed: nothing from it
        archive.confirm(conn, sid, artists=["Velvet Static"], venue="Union Transfer")
    folder = batch(tmp_path, ["n2-b"])
    clips.import_folder(conn, folder)  # already in: skipped
    picked, summary = clip_batch.pick(conn, 3)
    assert [r["uuid"] for r in picked] == ["n1-fav", "n2-a", "n1-long"]
    assert summary["available"] == 4 and summary["nights"] == 2 and summary["favorites"] == 1


def test_your_own_cuts_are_imported_before_anything_else(conn):
    archive.ingest(conn, [item("n1-long", "2024-05-01T21:30:00-04:00", 90), item("n1-trim", "2024-05-01T21:30:01-04:00", 12),
                          item("n1-fav", "2024-05-01T21:50:00-04:00", 60, favorite=True),
                          item("n2-edit", "2024-06-01T21:30:00-04:00", 8) | {"edited": True},
                          item("n2-long", "2024-06-01T21:40:00-04:00", 80)])
    for r in conn.execute("SELECT id FROM shows").fetchall():
        archive.confirm(conn, r["id"], artists=["Velvet Static"], venue="Union Transfer")
    picked, summary = clip_batch.pick(conn, 3)
    assert [r["uuid"] for r in picked] == ["n1-trim", "n2-edit", "n1-fav"] and summary["edited"] == 2


def test_only_current_moments_are_pre_cut_and_replaced_cuts_are_tidied(conn, tmp_path, monkeypatch):
    from tracker import config
    archive.ingest(conn, [item("a", "2024-05-01T21:30:00-04:00", 6)])
    folder = batch(tmp_path, ["a"])
    clips.import_folder(conn, folder)
    rid, fp = conn.execute("SELECT id, fingerprint FROM renditions").fetchone()
    assert clips.prerender(conn) == 1  # the whole clip (no analysis yet)
    old = conn.execute("SELECT path FROM clip_exports").fetchone()[0]
    # a better analysis arrives: only its moment is cut; the "whole" cut is no card's any more
    conn.execute("""INSERT INTO moments (rendition_id, fingerprint, origin, start_ms, end_ms, reason, created_at)
                    VALUES (?, ?, 'gemini', 1000, 4000, 'drop', '2026-12-17T00:00:00+00:00')""", (rid, fp))
    assert clips.prerender(conn) == 1
    assert clips.prune_exports(conn)["removed"] == 0  # made just now: kept for a while
    conn.execute("UPDATE clip_exports SET created_at='2026-01-01T00:00:00+00:00'")
    out = clips.prune_exports(conn)
    assert out["removed"] == 1 and not (clips.root() / old).exists()
    assert [tuple(r) for r in conn.execute("SELECT start_ms, end_ms FROM clip_exports")] == [(1000, 4000)]


def test_the_cut_cache_stays_under_its_cap_oldest_first(conn, tmp_path):
    archive.ingest(conn, [item("a", "2024-05-01T21:30:00-04:00", 6)])
    clips.import_folder(conn, batch(tmp_path, ["a"]))
    rid, fp = conn.execute("SELECT id, fingerprint FROM renditions").fetchone()
    for i, (s, e) in enumerate([(0, 2000), (1000, 3000), (2000, 4000)]):  # current moments: kept by the first rule
        conn.execute("""INSERT INTO moments (rendition_id, fingerprint, origin, start_ms, end_ms, reason, created_at)
                        VALUES (?, ?, 'gemini', ?, ?, 'x', '2026-12-17T00:00:00+00:00')""", (rid, fp, s, e))
    ids = [m for (m,) in conn.execute("SELECT id FROM moments WHERE origin='gemini' ORDER BY start_ms")]
    for n, m in enumerate(ids):
        clips.export(conn, m, record=False)
        conn.execute("UPDATE clip_exports SET created_at=? WHERE id=(SELECT MAX(id) FROM clip_exports)",
                     (f"2026-0{n + 1}-01T00:00:00+00:00",))
    sizes = [b for (b,) in conn.execute("SELECT bytes FROM clip_exports ORDER BY created_at")]
    out = clips.prune_exports(conn, max_gb=(sizes[1] + sizes[2]) / 1e9)
    assert out["removed"] == 1
    assert [s for (s,) in conn.execute("SELECT start_ms FROM clip_exports ORDER BY start_ms")] == [1000, 2000]
    assert clips.prune_exports(conn, max_gb=0)["removed"] == 2


def test_a_batch_stops_before_copying_when_the_pc_is_short_of_space(conn, tmp_path, monkeypatch):
    import shutil
    from collections import namedtuple
    from tracker import clip_batch
    archive.ingest(conn, [item("a", "2024-05-01T21:30:00-04:00", 6)])
    folder = batch(tmp_path, ["a"])
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda p: usage(100, 100, 10_000_000))  # 10 MB free
    said = []
    with pytest.raises(clip_batch.NoRoom, match="needs 3.0 GB free"):
        clip_batch.run(conn, folder, said.append)
    assert conn.execute("SELECT COUNT(*) FROM renditions").fetchone()[0] == 0  # nothing copied
    assert any("cleared" in s for s in said)


def test_a_batch_waits_out_another_writer(tmp_path):
    from tracker import clip_batch, db
    path = tmp_path / "t.db"
    db.connect(path).close()
    other = db.connect(path)
    other.execute("BEGIN IMMEDIATE")  # the pipeline mid-write
    import threading
    threading.Timer(1.5, other.rollback).start()
    conn = db.connect(path, timeout=clip_batch.LOCK_WAIT_SECONDS)
    conn.execute("CREATE TABLE IF NOT EXISTS waited (x)")
    conn.execute("INSERT INTO waited VALUES (1)")  # blocked until the other writer let go, not "database is locked"
    conn.commit()
    assert clip_batch.LOCK_WAIT_SECONDS >= 300
