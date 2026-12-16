"""The dashboard's "My shows" tab (tracker/archive_review.py and its /api/archive routes). Invented names only."""
import json

import pytest
from fastapi.testclient import TestClient

from tracker import api, archive, config, db

UT = (39.9615, -75.1556)


def clip(uuid, taken_at, kind="video"):
    return {"uuid": uuid, "filename": uuid, "kind": kind, "taken_at": taken_at, "lat": UT[0], "lon": UT[1],
            "place": "Union Transfer", "city": "Philadelphia", "state": "PA", "country": "US", "duration": 20}


CANDIDATES = [{"venue": "Union Transfer", "venue_id": "v", "city": "Philadelphia", "score": 3, "why": ["near"],
               "acts": [{"artist": "Velvet Static", "mbid": "m", "setlist_id": "s1", "url": "https://setlist.fm/x",
                         "tour": "Static Tour", "songs": ["One", "Two"]},
                        {"artist": "Moth Parade", "mbid": None, "setlist_id": None, "url": None, "tour": None,
                         "songs": []}]}]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "ARCHIVE_DIR", tmp_path)  # no list file: guesses come from setlist.fm only
    path = tmp_path / "api.db"
    monkeypatch.setattr(api, "conn", lambda: db.connect(path))
    c = db.connect(path)
    # one night: openers from 20:00, a guest's song at 22:00, the headliner from 21:00
    archive.ingest(c, [clip(f"a{i}", f"2024-09-01T20:{i * 10:02d}:00-04:00") for i in range(3)]
                   + [clip(f"b{i}", f"2024-09-01T21:{i * 10:02d}:00-04:00") for i in range(4)]
                   + [clip("tiny", "2024-10-05T13:00:00-04:00", kind="photo")])
    sid = c.execute("SELECT id FROM shows WHERE show_date='2024-09-01'").fetchone()["id"]
    c.execute("UPDATE shows SET candidates=?, status='suggested' WHERE id=?", (json.dumps(CANDIDATES), sid))
    c.commit()
    c.close()
    tc = TestClient(api.app)
    tc.sid = sid
    return tc


def test_waiting_list_and_a_prefilled_night(client):
    shows = client.get("/api/archive/shows").json()
    assert [s["show_date"] for s in shows] == ["2024-09-01", "2024-10-05"]  # the one-photo "show" goes last
    assert shows[1]["tiny"] and shows[0]["setlistfm_top"]["acts"] == ["Velvet Static", "Moth Parade"]
    d = client.get(f"/api/archive/shows/{client.sid}").json()
    assert d["bill_source"] == "setlist.fm" and d["venue_suggestion"] == "Union Transfer"
    assert [(a["artist"], a["role"]) for a in d["bill"]] == [("Velvet Static", "headliner"), ("Moth Parade", "opener")]
    assert [c["time"] for c in d["clips"]][:2] == ["20:00", "20:10"] and d["roles"] == ["headliner", "opener", "guest"]
    assert client.get("/api/archive/shows/999").status_code == 404


def test_confirm_with_roles_splits_rating_and_notes(client):
    body = {"acts": [{"artist": "Moth Parade", "role": "opener", "starts": "20:00"},
                     {"artist": "Velvet Static", "role": "headliner", "starts": "21:00"},
                     {"artist": "Paper Lanterns", "role": "guest"}],
            "venue": "Union Transfer", "rating": 5, "notes": "  front row  "}
    r = client.post(f"/api/archive/shows/{client.sid}/confirm", json=body)
    assert r.status_code == 200, r.text
    d = client.get(f"/api/archive/shows/{client.sid}").json()
    assert d["status"] == "confirmed" and d["rating"] == 5 and d["notes"] == "front row"
    assert [(a["artist"], a["role"], a["starts"]) for a in d["bill"]] == [
        ("Velvet Static", "headliner", "21:00"), ("Moth Parade", "opener", "20:00"), ("Paper Lanterns", "guest", "")]
    assert sorted({c["act"] for c in d["clips"]}) == [0, 1]  # headliner's clips from 21:00, the opener's before
    c = api.conn()
    act = c.execute("SELECT setlistfm_id, tour FROM show_acts WHERE show_id=? AND artist='Velvet Static'",
                    (client.sid,)).fetchone()
    assert tuple(act) == ("s1", "Static Tour")  # typed names still pick up setlist.fm's setlist
    # blank rating and notes clear them on a second save
    body.update(rating=None, notes="")
    client.post(f"/api/archive/shows/{client.sid}/confirm", json=body)
    d = client.get(f"/api/archive/shows/{client.sid}").json()
    assert d["rating"] is None and d["notes"] is None
    assert [s["id"] for s in client.get("/api/archive/shows?which=confirmed").json()] == [client.sid]
    c.execute("UPDATE show_acts SET role=NULL WHERE show_id=?", (client.sid,))  # confirmed before roles existed
    c.commit()
    [row] = client.get("/api/archive/shows?which=confirmed").json()
    assert [a["role"] for a in row["acts"]] == ["headliner", "opener", "opener"]


def test_bad_input_is_a_400_and_nothing_changes(client):
    for acts, rating in (([], None), ([{"artist": "A"}, {"artist": "a"}], None), ([{"artist": "A"}], 6),
                         ([{"artist": "A", "role": "dj"}], None), ([{"artist": "A", "role": "opener"}], None)):
        r = client.post(f"/api/archive/shows/{client.sid}/confirm", json={"acts": acts, "rating": rating})
        assert r.status_code == 400, (acts, r.text)
    assert client.get(f"/api/archive/shows/{client.sid}").json()["status"] == "suggested"


def test_skip_and_bring_back(client):
    tiny = client.get("/api/archive/shows").json()[1]["id"]
    client.post(f"/api/archive/shows/{tiny}/skip")
    assert tiny not in [s["id"] for s in client.get("/api/archive/shows").json()]
    assert [s["id"] for s in client.get("/api/archive/shows?which=skipped").json()] == [tiny]
    client.post(f"/api/archive/shows/{tiny}/unskip")
    assert tiny in [s["id"] for s in client.get("/api/archive/shows").json()]
    assert client.get("/api/archive/shows?which=nope").status_code == 400


def test_probably_not_shows_list_their_items_with_previews(client, tmp_path, monkeypatch):
    """A "night" of one or two items shows them, so you can tell what it is. Previews come from the Mac
    (scripts/mac/export_thumbs.py), are looked up by Photos uuid only, and never by a path from the request."""
    from tracker import clips
    monkeypatch.setattr(config, "ARCHIVE_MEDIA_DIR", tmp_path / "media")
    uuid = "6DF3C778-0000-4000-8000-000000000001"
    c = db.connect(tmp_path / "api.db")
    c.execute("UPDATE media SET uuid=? WHERE uuid='tiny'", (uuid,))
    c.commit()
    batch = tmp_path / "thumbs"
    batch.mkdir()
    (batch / f"{uuid}.jpg").write_bytes(b"\xff\xd8fake-jpeg")
    (batch / "manifest.json").write_text(json.dumps({"thumbs": [{"uuid": uuid, "file": f"{uuid}.jpg"},
                                                                {"uuid": "../../x", "file": "x.jpg"}]}))
    assert clips.import_thumbs(c, batch) == {"added": 1, "skipped": ["../../x"]}
    c.close()
    shows = client.get("/api/archive/shows?which=all").json()
    [tiny] = [s for s in shows if s["tiny"]]
    assert tiny["items"] == [{"kind": "photo", "time": "13:00", "thumb": f"/api/archive/thumbs/{uuid}"}]
    assert all("items" not in s for s in shows if not s["tiny"])
    img = client.get(tiny["items"][0]["thumb"])
    assert img.status_code == 200 and img.headers["content-type"] == "image/jpeg"
    for bad in ("not-a-uuid", "6DF3C778-0000-4000-8000-000000000002"):
        assert client.get(f"/api/archive/thumbs/{bad}").status_code == 404
    # an encoded path never reaches a file: at most the dashboard's own page answers
    r = client.get("/api/archive/thumbs/..%2F..%2Fapi.db")
    assert r.headers["content-type"] != "image/jpeg" and b"SQLite format" not in r.content
