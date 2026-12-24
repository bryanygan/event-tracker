"""Music news M7: artist discovery, daily snapshots and the momentum rules (tracker/discovery.py)."""
import json
from datetime import date, datetime, timedelta, timezone

import pytest
import requests
from fastapi.testclient import TestClient

from tracker import api, catalog, config, db, discovery, drafts, llm, music, watchlist
from tracker.fetchers.lastfm import LastfmClient, LastfmError
from tests.test_stories import T0, art, build

NOW = datetime(2026, 10, 23, 16, 0, tzinfo=timezone.utc)


class FakeLastfm:
    def __init__(self, fail=None, quiet=False):
        self.calls, self.fail, self.quiet = [], fail, quiet

    def _go(self, *call):
        self.calls.append(call)
        if self.fail:
            raise self.fail

    def similar(self, artist, limit=20):
        self._go("similar", artist)
        return [] if self.quiet or artist != "Nova Vale" else [
            {"name": "Echo Bay", "match": 1.0, "mbid": "mb-echo", "url": "https://last.fm/echo"},
            {"name": "Velvet Static", "match": 0.4, "mbid": None, "url": "https://last.fm/velvet"}]

    def tag_top(self, tag, limit=50):
        self._go("tag", tag)
        return [{"name": "Static Bloom", "mbid": None, "url": None, "rank": 3}] if tag == "hyperpop" else []

    def info(self, artist):
        self._go("info", artist)
        return {"name": artist, "mbid": None, "url": None, "listeners": 9000, "playcount": 20000, "tags": ["hyperpop"]}


class FakeDeezer:
    """Ids: Nova Vale 1, Kilo Moon 2."""
    related_to = {1: ["Echo Bay", "Kilo Moon", "Glass Hours"], 2: ["Echo Bay"]}  # Kilo Moon is already followed
    ids = {"Echo Bay": 77, "Glass Hours": 78}

    def __init__(self):
        self.calls = []

    def related(self, artist_id, limit=20):
        self.calls.append(("related", artist_id))
        return [{"name": n, "id": self.ids.get(n, 2), "fans": 5000} for n in self.related_to.get(artist_id, [])]

    def find_artist(self, name):
        self.calls.append(("find", name))
        return {"id": self.ids[name], "nb_fan": 5000} if name in self.ids else None

    def artist_genre(self, artist_id):
        self.calls.append(("genre", artist_id))
        return "Hip-Hop/Rap" if artist_id == 77 else None

    def fans(self, artist_id):
        self.calls.append(("fans", artist_id))
        return 5000


class FakeLB:
    def listens(self, mbid):
        return None


@pytest.fixture
def conn():
    c = db.connect(":memory:")
    for name in ("Nova Vale", "Kilo Moon"):
        watchlist.add(c, name, "core")
    c.execute("UPDATE artist_identities SET deezer_id = CASE name WHEN 'Nova Vale' THEN 1 ELSE 2 END")
    yield c
    c.close()


def put(conn, key, provider, metric, values):
    """values: {days before NOW: value}"""
    for back, v in values.items():
        conn.execute("INSERT INTO artist_metrics VALUES (?,?,?,?,?)",
                     (key, provider, metric, v, (NOW.date() - timedelta(days=back)).isoformat()))
    conn.commit()


def test_guests_on_a_release():
    assert discovery.guests("Static (feat. Echo Bay & Glass Hours)") == ["Echo Bay", "Glass Hours"]
    assert discovery.guests("Night Drive ft. Soft Arcade") == ["Soft Arcade"]
    assert discovery.guests("Night Drive") == []


def test_candidates_come_with_evidence_and_skip_artists_you_follow(conn):
    catalog.store(conn, conn.execute("SELECT id FROM artist_identities WHERE name='Kilo Moon'").fetchone()[0], "deezer",
                  [{"provider_id": "1", "title": "Static (feat. Iron Lark)", "record_type": "single",
                    "release_date": "2026-10-16", "url": None}], date(2026, 10, 23))
    dz = FakeDeezer()
    assert discovery.refresh(conn, None, dz, NOW) == {"refreshed": True, "candidates": 3, "new": 3, "down": []}
    listing = discovery.listing(conn)["candidates"]
    names = [c["name"] for c in listing]
    assert names[0] == "Echo Bay" and "Kilo Moon" not in names  # similar to two of yours: the best evidence
    assert set(names) == {"Echo Bay", "Iron Lark", "Glass Hours"}
    echo = listing[0]
    assert echo["why"] == ["Similar to Kilo Moon, Nova Vale on Deezer"] and echo["similar_to"] == ["Kilo Moon", "Nova Vale"]
    iron = next(c for c in listing if c["name"] == "Iron Lark")
    assert iron["why"] == ["Featured on Kilo Moon's “Static”"]
    # Weekly: a second refresh is skipped; a forced one is served from the week-long cache
    assert discovery.refresh(conn, None, dz, NOW + timedelta(days=1)) == {"refreshed": False}
    before = len(dz.calls)
    discovery.refresh(conn, None, dz, NOW + timedelta(days=1), force=True)
    assert len(dz.calls) == before

    # Your calls stick, and accepting adds them to the watchlist (their news starts matching)
    assert discovery.decide(conn, echo["id"], "watch", NOW)["status"] == "accepted"
    row = conn.execute("SELECT tier, origin, deezer_id FROM artist_identities WHERE name='Echo Bay'").fetchone()
    assert tuple(row) == ("watch", "related", 77)
    discovery.decide(conn, iron["id"], "dismiss", NOW)
    assert {c["name"] for c in discovery.listing(conn)["candidates"]} == {"Glass Hours"}
    assert [c["name"] for c in discovery.listing(conn, "dismissed")["candidates"]] == ["Iron Lark"]
    with pytest.raises(discovery.DiscoveryError):
        discovery.decide(conn, iron["id"], "love")


def test_momentum_needs_samples_a_base_and_two_signals(conn, monkeypatch):
    monkeypatch.setattr(discovery, "_now", lambda: NOW)  # keep put()'s samples inside the rolling window
    put(conn, "a", "deezer", "fans", {2: 5000, 0: 6000})  # two observations: still collecting
    put(conn, "b", "deezer", "fans", {9: 300, 5: 400, 0: 900})  # tiny base: no percentages
    put(conn, "c", "deezer", "fans", {8: 10000, 4: 10500, 0: 11000})  # ~+8.75%/week
    put(conn, "c", "listenbrainz", "listens", {8: 1000, 4: 2000, 0: 3000})  # growing, but supplementary
    put(conn, "d", "deezer", "fans", {8: 10000, 4: 10500, 0: 11000})
    put(conn, "d", "news", "mentions", {7: 1, 0: 3})  # 3 outlets this week vs 1
    m = discovery.momentum(conn)
    assert not m["a"]["ready"] and m["a"]["value"] is None and m["a"]["signals"][0]["status"] == "collecting"
    assert m["b"]["signals"][0]["status"] == "too_small" and m["b"]["value"] is None
    assert m["c"]["ready"] and m["c"]["growing"] == 1 and not m["c"]["two_signals"] and m["c"]["value"] == 60
    assert m["d"]["two_signals"] and m["d"]["value"] >= 85
    assert "Deezer fans +8.8% a week" in m["d"]["summary"] and "3 outlets in the last 7 days (vs 1" in m["d"]["summary"]


def test_snapshots_once_a_day_in_slices(conn):
    discovery.refresh(conn, None, FakeDeezer(), NOW)
    dz = FakeDeezer()
    assert discovery.snapshot_due(conn, NOW, limit=3, clients=(None, dz, FakeLB())) == 3
    assert discovery.snapshot_due(conn, NOW, limit=10, clients=(None, dz, FakeLB())) == 1  # 2 followed + 2 candidates
    assert discovery.snapshot_due(conn, NOW, limit=10, clients=(None, dz, FakeLB())) == 0  # done for today
    got = {(r["artist_key"], r["provider"]): r["value"] for r in conn.execute("SELECT * FROM artist_metrics")}
    assert got[("novavale", "deezer")] == 5000 and got[("echobay", "deezer")] == 5000
    echo = conn.execute("SELECT deezer_id, tags FROM artist_candidates WHERE name='Echo Bay'").fetchone()
    assert echo["deezer_id"] == 77 and json.loads(echo["tags"]) == ["Hip-Hop/Rap"]
    assert discovery.snapshot_due(conn, NOW + timedelta(days=1), limit=10, clients=(None, dz, FakeLB())) == 4
    assert sum(c[0] == "genre" for c in dz.calls) == 2  # looked up once per candidate, not daily


def test_a_source_that_goes_quiet_doesnt_replace_the_list(conn):
    """Last.fm's shutdown looked like "no similar artists" and emptied the list for weeks."""
    discovery.refresh(conn, None, FakeDeezer(), NOW)
    for i in range(5):
        watchlist.add(conn, f"Quiet Act {i}", "core")
        conn.execute("UPDATE artist_identities SET deezer_id=? WHERE name=?", (100 + i, f"Quiet Act {i}"))
    closed = FakeDeezer()
    closed.related_to = {}
    later = NOW + timedelta(days=8)
    with pytest.raises(ValueError):
        discovery.refresh(conn, None, closed, later)
    assert {c["name"] for c in discovery.listing(conn)["candidates"]} == {"Echo Bay", "Glass Hours"}
    assert discovery._marker(conn, "discovery:refreshed") == NOW  # so it tries again


def add_acts(conn, n=5):
    for i in range(n):
        watchlist.add(conn, f"Quiet Act {i}", "core")


def test_last_fm_and_deezer_together(conn):
    got = discovery.refresh(conn, FakeLastfm(), FakeDeezer(), NOW)
    assert got["down"] == []
    found = {c["name"]: c for c in discovery.listing(conn)["candidates"]}
    assert set(found) == {"Echo Bay", "Glass Hours", "Velvet Static", "Static Bloom"}
    assert found["Echo Bay"]["why"] == ["Similar to Kilo Moon, Nova Vale on Deezer and Last.fm"]
    assert found["Echo Bay"]["score"] == 3.0  # both sources for one seed, one for the other
    assert found["Velvet Static"]["why"] == ["Similar to Nova Vale on Last.fm"] and found["Velvet Static"]["url"] == "https://last.fm/velvet"
    assert found["Static Bloom"]["why"] == ["One of Last.fm's top hyperpop artists"]


@pytest.mark.parametrize("lastfm", [FakeLastfm(fail=LastfmError("Last.fm error 33: Pro Required")), FakeLastfm(quiet=True)])
def test_a_lapsed_last_fm_leaves_deezers_list_and_says_so(conn, lastfm):
    add_acts(conn)
    assert discovery.refresh(conn, lastfm, FakeDeezer(), NOW)["down"] == ["Last.fm"]
    got = discovery.listing(conn)
    assert {c["name"] for c in got["candidates"]} == {"Echo Bay", "Glass Hours"} and got["down"] == ["Last.fm"]
    assert discovery.snapshot_due(conn, NOW, limit=1, clients=(FakeLastfm(fail=LastfmError("no")), FakeDeezer(), FakeLB())) == 1


def test_the_paywall_is_an_error_not_an_empty_answer():
    class Session:
        def get(self, *a, **k):
            r = requests.Response()
            r.status_code, r._content = 403, b'{"error": 33, "message": "Pro Required"}'
            return r
    with pytest.raises(LastfmError):
        LastfmClient(Session(), "key", 0).similar("Nova Vale")


def test_older_evidence_keeps_its_source():
    old = [{"kind": "similar", "of": "Nova Vale", "weight": 0.5}, {"kind": "tag", "of": "hyperpop", "detail": 3, "weight": 0.3}]
    assert discovery.why_lines(old) == ["Similar to Nova Vale on Last.fm", "One of Last.fm's top hyperpop artists"]


def test_mentions_count_distinct_outlets_for_watchlist_and_candidates(conn, monkeypatch):
    monkeypatch.setattr(discovery, "_now", lambda: T0 + timedelta(days=1))
    discovery.refresh(conn, None, FakeDeezer(), T0)
    art(conn, "Echo Bay Shares New Single Night Drive", source="feed-a")
    art(conn, "Echo Bay Announces Debut Album", source="feed-b", hours=1)
    art(conn, "Nova Vale Announces New Album Glass Hours", source="feed-a", hours=2)
    build(conn)
    discovery.mentions(conn, T0 + timedelta(days=1))
    got = {r["artist_key"]: r["value"] for r in conn.execute("SELECT * FROM artist_metrics WHERE metric='mentions'")}
    assert got["echobay"] == 2 and got["novavale"] == 1 and got["kilomoon"] == 0


def test_a_story_gets_its_artists_momentum(conn, monkeypatch):
    art(conn, "Nova Vale Announces New Album Glass Hours")
    build(conn)
    put(conn, "novavale", "deezer", "fans", {8: 10000, 4: 10500, 0: 11000})
    put(conn, "novavale", "news", "mentions", {7: 0, 0: 2})
    monkeypatch.setattr(discovery, "_now", lambda: NOW)
    story = music._story(conn, conn.execute("SELECT id FROM stories").fetchone()["id"])
    got = music.evaluate(story, music.context(conn, NOW))
    mom = next(c for c in got["components"] if c["key"] == "momentum")
    assert mom["value"] >= 85 and mom["why"].startswith("Growing on two signals (experimental)")
    assert got["coverage"] > 0.85


def test_an_artists_to_watch_idea_drafts_from_the_evidence(conn, monkeypatch):
    discovery.refresh(conn, None, FakeDeezer(), NOW)
    ids = [c["id"] for c in discovery.listing(conn)["candidates"]][:3]
    with pytest.raises(discovery.DiscoveryError):
        discovery.make_idea(conn, ids[:1])
    alert_id = discovery.make_idea(conn, ids, NOW)
    assert discovery.make_idea(conn, list(reversed(ids)), NOW) == alert_id  # same artists, same idea
    facts = json.loads(conn.execute("SELECT facts FROM alerts WHERE id=?", (alert_id,)).fetchone()["facts"])
    assert facts["format"] == "emerging_artists" and facts["artists_to_watch"][0] == {
        "artist": "Echo Bay", "why": "Similar to Kilo Moon, Nova Vale on Deezer"}
    assert set(facts["because"]) == {"Nova Vale", "Kilo Moon"} and facts["momentum"]["two_signals"] is False
    d = conn.execute("SELECT * FROM drafts WHERE id=?", (drafts.draft_alert(conn, alert_id, angle="news"),)).fetchone()
    assert d["model"] == "template" and json.loads(d["warnings"]) == []
    assert "Echo Bay. Similar to Kilo Moon, Nova Vale on Deezer." in d["script"]
    # Nothing is "blowing up" without two signals
    assert any("blowing up" in w for w in llm.check_facts({"hook": "These artists are blowing up", "script": "", "caption": ""}, facts))


def test_discover_api(tmp_path, monkeypatch):
    path = tmp_path / "api.db"
    monkeypatch.setattr(api, "conn", lambda: db.connect(path))
    c = db.connect(path)
    watchlist.add(c, "Nova Vale", "core")
    c.execute("UPDATE artist_identities SET deezer_id=1")
    discovery.refresh(c, None, FakeDeezer(), NOW)
    c.close()
    client = TestClient(api.app)
    got = client.get("/api/discover").json()
    assert [x["name"] for x in got["candidates"]][0] == "Echo Bay" and got["rules"]["min_days"] == 7
    assert client.get("/api/discover?status=maybe").status_code == 400
    first, second = (x["id"] for x in got["candidates"][:2])
    assert client.post(f"/api/discover/{first}/decide", json={"action": "nope"}).status_code == 400
    assert client.post("/api/discover/999/decide", json={"action": "dismiss"}).status_code == 404
    assert client.post("/api/discover/idea", json={"ids": [first]}).status_code == 400
    r = client.post("/api/discover/idea", json={"ids": [first, second]})
    assert r.status_code == 201
    assert client.post(f"/api/discover/{first}/decide", json={"action": "adjacent"}).json()["status"] == "accepted"
    assert any(w["name"] == "Echo Bay" and w["tier"] == "adjacent" for w in client.get("/api/watchlist").json())
