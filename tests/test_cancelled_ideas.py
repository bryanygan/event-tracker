"""A cancelled or postponed show leaves every "go see this" idea, and a failed run loses no news."""
import json
import sqlite3
import threading
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from tracker import api, config, db, detectors, store, templates
from tests.factory import tm_event
from tests.test_pipeline_data import ingest

NOW = datetime(2026, 10, 21, 16, tzinfo=timezone.utc)
TODAY = "2026-10-21"


@pytest.fixture
def conn(monkeypatch):
    monkeypatch.setattr(config, "NEW_TOUR_MIN_SCORE", 0)
    c = db.connect(":memory:")
    ingest(c, [tm_event(event_id="old", name="Old Act", date="2026-12-30")])  # the baseline
    return c


def status(conn, event_id, value):
    conn.execute("UPDATE events SET status=? WHERE id=?", (value, event_id))
    conn.commit()


def two_nights(conn):
    raws = [tm_event(event_id="old", name="Old Act", date="2026-12-30"),
            tm_event(event_id="n1", name="Nova Vale", date="2026-11-07"),
            tm_event(event_id="n2", name="Nova Vale", date="2026-11-08")]
    return ingest(conn, raws)[0]


def test_new_date_idea_drops_a_cancelled_night_then_expires(conn):
    found = detectors.detect_new_tours(conn, two_nights(conn), TODAY)
    [aid] = detectors.save_alerts(conn, found)
    status(conn, "n1", "cancelled")
    assert detectors.retire_cancelled(conn, [], NOW) == 1
    row = conn.execute("SELECT * FROM alerts WHERE id=?", (aid,)).fetchone()
    assert json.loads(row["event_ids"]) == ["n2"] and "Nov 8" in row["title"]
    assert [s["date"] for s in json.loads(row["facts"])["shows"]] == ["Sun, Nov 8"]
    assert detectors.retire_cancelled(conn, [], NOW) == 0  # nothing left to do

    status(conn, "n2", "postponed")
    assert detectors.retire_cancelled(conn, [], NOW) == 1
    assert conn.execute("SELECT expires_at FROM alerts").fetchone()[0] == NOW.isoformat()


def test_roundup_that_fell_apart_expires_but_a_detected_one_stays(conn):
    two_nights(conn)
    idea = {"key": "weekend:x", "kind": "weekend", "title": "t", "score": 1, "facts": {"format": "weekend"},
            "event_ids": ["n1", "n2"], "expires_at": "2026-11-08T23:00:00+00:00"}
    detectors.save_alerts(conn, [idea])
    status(conn, "n1", "cancelled")
    assert detectors.retire_cancelled(conn, [idea], NOW) == 0  # raised again this run: save_alerts keeps it right
    assert detectors.retire_cancelled(conn, [], NOW) == 1


@pytest.mark.parametrize("gone", ["cancelled", "postponed"])
def test_shows_that_are_off_are_not_announced_or_rounded_up(conn, gone):
    raws = [tm_event(event_id=f"r{i}", name=f"Band {i}", date="2026-10-24", genre=g)
            for i, g in enumerate(["Rock", "Pop", "R&B", "Jazz"])]
    run, _ = ingest(conn, raws)
    status(conn, "r0", gone)
    assert "r0" not in {i for a in detectors.detect_new_tours(conn, run, TODAY) for i in a["event_ids"]}
    [roundup] = detectors.detect_weekend(conn, date(2026, 10, 21))
    assert set(roundup["event_ids"]) == {"r1", "r2", "r3"}


def test_new_shows_from_a_failed_run_are_raised_by_the_next_one(conn):
    failed = two_nights(conn)
    conn.execute("UPDATE runs SET ok=0, error='boom' WHERE id=?", (failed,))
    run = store.start_run(conn, "tm")  # same feed again: nothing is new in this run
    assert [a["event_ids"] for a in detectors.detect_new_tours(conn, run, TODAY)] == [["n1", "n2"]]
    store.finish_run(conn, run, fetched=1, api_calls=0, ok=True)
    assert detectors.detect_new_tours(conn, store.start_run(conn, "tm"), TODAY) == []


def test_sale_windows_say_which_show_they_are_for(conn):
    two_nights(conn)
    conn.execute("DELETE FROM presales")
    conn.execute("UPDATE events SET onsale_start='2026-10-23T14:00:00Z' WHERE id IN ('n1', 'n2')")
    conn.execute("INSERT INTO presales VALUES ('n1', 'Artist Presale', '2026-10-22T14:00:00Z', NULL)")
    [a] = [x for x in detectors.detect_sales_soon(conn, NOW, TODAY) if x["event_ids"] == ["n1", "n2"]]
    assert [s.get("for") for s in a["facts"]["all_sales"]] == ["Sat, Nov 7", None]
    script = templates.presale_script(a["facts"])
    assert "Artist Presale for the Saturday, November 7 show opens Thursday, October 22" in script
    assert "general on-sale for every show opens Friday, October 23" in script

    conn.execute("INSERT INTO presales VALUES ('n2', 'Artist Presale', '2026-10-22T14:00:00Z', NULL)")
    [a] = [x for x in detectors.detect_sales_soon(conn, NOW, TODAY) if x["event_ids"] == ["n1", "n2"]]
    assert not any("for" in s for s in a["facts"]["all_sales"])


def test_two_programs_can_open_an_older_database_at_once(tmp_path):
    path = tmp_path / "t.db"
    db.connect(path).close()
    old = sqlite3.connect(path)
    old.execute("ALTER TABLE events DROP COLUMN venue_image_url")
    old.commit()
    old.close()
    errors = []
    start = threading.Barrier(6)

    def go():
        start.wait()
        try:
            db.connect(path).close()
        except Exception as exc:
            errors.append(exc)
    threads = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    assert "venue_image_url" in {r[1] for r in sqlite3.connect(path).execute("PRAGMA table_info(events)")}


def test_numbers_too_large_are_a_bad_request_and_long_lists_are_whole(conn):
    soon = (date.today() + timedelta(days=5)).isoformat()
    ingest(conn, [tm_event(event_id=f"m{i}", name=f"Act {i}", date=soon) for i in range(320)])
    api.app.dependency_overrides[api.get_db] = lambda: conn
    try:
        client = TestClient(api.app, raise_server_exceptions=False)
        assert client.patch(f"/api/alerts/{10 ** 20}", json={"note": "x"}).status_code == 400
        assert client.get("/api/events", params={"days": 10 ** 9}).status_code == 200
        assert len(client.get("/api/events").json()) == 320
    finally:
        api.app.dependency_overrides.clear()
