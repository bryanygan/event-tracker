"""Likely songs and fan wishes for a show (tracker/setlist_ideas.py). Every artist, song and comment is invented."""
import json
import time
from datetime import date, timedelta

import pytest
import requests
from fastapi.testclient import TestClient

from tracker import api, db, setlist_ideas as si

TODAY = date(2026, 12, 23)
SHOW = {"attraction_id": "A1", "artist": "Paper Lanterns", "mbid": "mb-1", "date": "2027-01-15", "venue": "The Test Room"}
CORE = ["Glass Hour", "Low Tide", "Halflight", "Night Swim", "Static Bloom"]


def past(n, songs, tour="Tide Tour", start=TODAY, every=3):
    """n logged shows, newest first."""
    return [{"id": f"{tour}{start}{i}", "date": (start - timedelta(days=1 + i * every)).isoformat(), "tour": tour,
             "songs": [{"t": t} for t in songs], "url": "https://www.setlist.fm/x"} for i in range(n)]


def hist(*groups, complete=True):
    shows = sorted((s for g in groups for s in g), key=lambda s: s["date"], reverse=True)
    return {"shows": shows, "complete": complete, "total": len(shows)}


def song(title, released="2020-05-01", listens=2000, listeners=400, feat=None):
    return {"title": title, "released": released, "listens": listens, "listeners": listeners, "feat": feat}


def catalog(*songs, incomplete=False):
    return {"songs": {si.song_key(s["title"]): s for s in songs}, "incomplete": incomplete}


FILLER = [song(f"Album Track {i}") for i in range(8)]


def test_odds_follow_the_current_tour():
    old, new = past(20, [*CORE, "Old Closer"], "Last Tour", TODAY - timedelta(days=100)), past(5, [*CORE, "New Opener"])
    odds = si.predict(hist(old, new)["shows"])
    assert odds["newopener"] > 0.8 and odds["oldcloser"] < 0.2 and odds["glasshour"] > 0.9
    assert max(odds.values()) < 1  # never a promise
    assert si.predict(new[:2]) == {}  # two shows say nothing


def test_a_short_festival_set_barely_moves_the_odds():
    full = past(6, CORE + ["Paper Moon", "Kite", "Orchard", "Ember", "Quiet Car"])
    slot = [{**past(1, CORE)[0], "date": TODAY.isoformat(), "id": "fest"}]
    assert si.predict(slot + full)["orchard"] > 0.6


def test_likely_counts_this_tours_shows_only():
    out = si.ideas(hist(past(30, CORE, "Last Tour", TODAY - timedelta(days=200)), past(4, CORE)), catalog(), None, SHOW["date"])
    assert [s["of"] for s in out["likely"]] == [4] * 5 and "4 of this tour’s last 4" in out["likely"][0]["why"]


def test_no_prediction_from_old_or_missing_sets():
    old = si.ideas(hist(past(20, CORE, start=date(2023, 1, 1))), catalog(), None, SHOW["date"])
    assert old["likely"] == [] and "no fair prediction" in old["notes"][0]
    assert "nothing to predict" in si.ideas(hist(), catalog(), None, SHOW["date"])["notes"][0]


def test_kinds_of_wish():
    h = hist(past(70, CORE), past(10, [*CORE, "Kite"], "Old", TODAY - timedelta(days=500)),
             past(5, [*CORE, "Orchard"], "Older", TODAY - timedelta(days=2600)))
    c = catalog(*FILLER, *(song(t) for t in CORE), song("Kite", listens=6000), song("Orchard", listens=6000),
                song("Ember", listens=6000), song("Quiet Car", released="2026-12-01", listens=6000))
    asks = {"songs": {"albumtrack1": {"n": 3, "likes": 40, "latest": "2026-11-01", "quote": "play this live", "url": "u"}}, "read": 9}
    hopes = {x["title"]: x for x in si.ideas(h, c, asks, SHOW["date"])["hopes"]}
    assert hopes["Kite"]["label"] == "comeback" and "70 shows ago" in hopes["Kite"]["why"][-1]
    assert hopes["Orchard"]["label"] == "grail" and hopes["Ember"]["label"] == "grail"
    assert hopes["Ember"]["never"] and hopes["Ember"]["why"][-1].startswith("No logged performance in 8")
    assert "Album Track 1" in hopes and "3 comments on their YouTube ask for it live" in hopes["Album Track 1"]["why"][0]
    assert not set(CORE) & set(hopes)  # already in the set
    assert "Album Track 2" not in hopes  # never played, but no sign anyone minds


def test_a_different_spelling_is_never_called_unplayed():
    h = hist(past(80, [*CORE[:4], "Paper Lantrns"]))
    out = si.ideas(h, catalog(*FILLER, song("Paper Lanterns", listens=9000)), None, SHOW["date"])
    assert "Paper Lanterns" not in [x["title"] for x in out["hopes"]]


def test_what_counts_against_a_wish():
    h = hist(past(80, CORE))
    c = catalog(*FILLER, *(song(t, "2026-02-01") for t in CORE), song("Ember", "2015-03-01", 9000, feat="Some Guest"))
    ember = next(x for x in si.ideas(h, c, None, SHOW["date"])["hopes"] if x["title"] == "Ember")
    assert ember["chance"] == "miracle"
    assert any("2015" in a for a in ember["against"]) and any("Some Guest" in a for a in ember["against"])


@pytest.mark.parametrize("text", [
    "I hope they play this in Philly", "Now add this to the setlist 🤞", "crazy how they never performed this song live",
    "I need to hear this live!!", "PLS play it live next", "First comment. If she plays this I will lose it"])
def test_comments_that_ask(text):
    assert si.ask_in(text)


@pytest.mark.parametrize("text", [
    "They played this when I saw them, amazing", "please play this on the radio", "I play this every morning",
    "please release this live version on spotify", "I want to play this on guitar", "This is my favorite song"])
def test_comments_that_dont(text):
    assert si.ask_in(text) is None


def test_which_song_a_video_is():
    titles = {"glasshour": "Glass Hour", "tide": "Tide"}
    assert si.video_song("Paper Lanterns - Glass Hour (Official Video)", "Paper Lanterns", titles) == "glasshour"
    assert si.video_song("Paper Lanterns – Glass Hour ft. Someone", "Paper Lanterns", titles) == "glasshour"
    assert si.video_song("Paper Lanterns - Low Tide (Live)", "Paper Lanterns", titles) is None  # not "Tide"
    assert si.video_song("Tour diary, part 2", "Paper Lanterns", titles) is None


def test_song_named_in_a_comment():
    titles = {"glasshour": "Glass Hour", "change": "Change"}
    assert si._named("please play glass hour in Philly", titles) == ["glasshour"]
    assert si._named("please play Change", titles) == ["change"]
    assert si._named("please play change of pace", titles) == []
    assert si._named("they played Glass Hour last night", titles) == []


# --- lookups, with every source faked ---

class Setlists:
    configured = True

    def __init__(self, shows, per_page=20):
        self.shows, self.calls = shows, 0

    def raw(self, s, coords=None):
        d = date.fromisoformat(s["date"])
        return {"id": s["id"], "eventDate": d.strftime("%d-%m-%Y"), "tour": {"name": s["tour"]}, "url": s["url"],
                "venue": {"city": {"coords": coords}}, "sets": {"set": [{"song": [{"name": x["t"]} for x in s["songs"]]
                                                                        + [{"name": "Walk-on Music", "tape": True}]}]}}

    def _get(self, path, params):
        self.calls += 1
        if path == "/search/setlists":
            return {"setlist": [self.raw(s, {"lat": 39.95, "long": -75.16}) for s in self.shows
                                if date.fromisoformat(s["date"]).strftime("%d-%m-%Y") == params["date"]]}
        p = params["p"]
        return {"total": len(self.shows), "setlist": [self.raw(s) for s in self.shows[(p - 1) * 20:p * 20]]}


class MB:
    def __init__(self, songs, fail_after=None):
        self.songs, self.fail_after, self.asked = songs, fail_after, []

    def recordings_page(self, mbid, page):
        self.asked.append(page)
        if self.fail_after is not None and page >= self.fail_after:
            raise requests.HTTPError("busy")
        return ([{"id": f"r{page}-{i}", "title": t, "released": "2020-01-01", "disambiguation": "", "lead": True, "feat": None}
                 for i, t in enumerate(self.songs[page])], len(self.songs))

    def links(self, mbid, ended=False):
        return [{"type": "youtube", "url": "https://www.youtube.com/channel/UC" + "a" * 22}]


class LB:
    def recordings(self, ids):
        return {i: (2000, 400) for i in ids}


class YT:
    key = "k"

    def channel(self, ref):
        return {"id": "UCx", "title": "Paper Lanterns"}

    def comments(self, channel, terms):
        return [{"id": "c1", "text": "I hope they play this in Philly", "likes": 12, "at": "2026-10-01T00:00:00Z", "video": "v1"}]

    def video_titles(self, ids):
        return {"v1": "Paper Lanterns - Kite (Official Audio)"}


@pytest.fixture
def conn(tmp_path, monkeypatch):
    path = tmp_path / "t.db"
    monkeypatch.setattr(api, "conn", lambda: db.connect(path))
    c = db.connect(path)
    c.execute("INSERT INTO venues (id, name) VALUES ('V1', 'The Test Room')")
    c.execute("INSERT INTO attractions (id, name, setlistfm_mbid, first_seen) VALUES ('A1','Paper Lanterns','mb-1','2026-01-01')")
    c.execute("""INSERT INTO events (id, name, local_date, status, venue_id, segment, active, first_seen, last_seen, last_changed)
                 VALUES ('E1','Paper Lanterns','2099-01-15','onsale','V1','Music',1,'2026-01-01','2026-01-01','2026-01-01')""")
    c.execute("INSERT INTO event_attractions (event_id, attraction_id, position) VALUES ('E1','A1',0)")
    c.execute("""INSERT INTO alerts (id, kind, key, title, score, facts, event_ids, created_at, status)
                 VALUES (1,'new_tour','k','Paper Lanterns',50,?,'["E1"]','2026-12-01','new')""",
              (json.dumps({"format": "new_tour", "artist": "Paper Lanterns", "shows": []}),))
    c.commit()
    yield c
    c.close()


def look(conn, setlists=None, mb=None, **over):
    return si.gather(conn, {**SHOW, **over}, setlistfm=setlists or Setlists(past(30, CORE, start=date.today())),
                     mb=mb or MB([[*CORE, "Kite", "Orchard"]]), lb=LB(), yt=YT())


def test_gather_then_read(conn):
    out = look(conn)
    assert [s["title"] for s in out["likely"]] and "Walk-on Music" not in json.dumps(out)
    kite = next(h for h in out["hopes"] if h["title"] == "Kite")
    assert kite["quote"] == "I hope they play this in Philly" and "lc=c1" in kite["quote_url"]
    assert kite["why"][0].startswith("1 comment")  # found by several searches, counted once


def test_second_visit_reads_only_new_shows(conn):
    shows = past(100, CORE, start=date.today())
    s = Setlists(shows)
    si.fetch_history(conn, s, "mb-1", date.today())
    assert s.calls == 5
    conn.execute("UPDATE song_insights SET checked_at='2020-01-01T00:00:00+00:00' WHERE kind=?", (si.KIND_HISTORY,))
    s.shows = [{**shows[0], "id": "new", "date": date.today().isoformat()}, *shows]
    out = si.fetch_history(conn, s, "mb-1", date.today())
    assert s.calls == 6 and len(out["shows"]) == 101 and out["complete"]


def test_daily_limit(conn, monkeypatch):
    from tracker import config
    monkeypatch.setattr(config, "SETLIST_IDEAS_DAILY_CALLS", 2)
    s = Setlists(past(100, CORE, start=date.today()))
    out = si.fetch_history(conn, s, "mb-1", date.today())
    assert s.calls == 2 and not out["complete"]
    with pytest.raises(si.NotFound):
        look(conn, s, mbid="mb-2")


def test_a_song_list_cut_short_is_finished_next_time(conn):
    pages = [CORE, ["Kite"], ["Orchard"]]
    out = look(conn, mb=MB(pages, fail_after=1))
    assert any("Only part of their song list" in n for n in out["notes"])
    mb = MB(pages)
    out = look(conn, mb=mb)
    assert mb.asked == [1, 2] and not any("Only part" in n for n in out["notes"])


def test_predictions_are_scored_after_the_show(conn):
    day = date.today() + timedelta(days=5)
    look(conn, date=day.isoformat())
    real = [{"id": "r", "date": day.isoformat(), "tour": "Tide Tour", "url": "https://www.setlist.fm/r",
             "songs": [{"t": t} for t in [*CORE[:4], "Kite"]]}]
    assert si.check_past(conn, Setlists(real), day) == 0  # not over yet
    assert si.check_past(conn, Setlists([]), day + timedelta(days=1)) == 0  # nobody has logged it yet
    assert si.check_past(conn, Setlists(real), day + timedelta(days=2)) == 1
    rec = si.track_record(conn)
    assert (rec["shows"], rec["hit"], rec["of"]) == (1, 4, 5) and rec["recent"][0]["hopes"] == ["Kite"]
    assert si.check_past(conn, Setlists(real), day + timedelta(days=3)) == 0  # once


def test_api_lookup_and_draft(conn, monkeypatch):
    real = si.gather
    monkeypatch.setattr(si, "gather", lambda c, show, step: real(c, show, step, setlistfm=Setlists(past(30, CORE, start=date.today())),
                                                                 mb=MB([[*CORE, "Kite"]]), lb=LB(), yt=YT()))
    monkeypatch.setattr(api, "_setlist_jobs", {})
    client = TestClient(api.app)
    first = client.get("/api/alerts/1/setlist").json()
    assert first["found"] is None and first["shows"][0]["artist"] == "Paper Lanterns"
    assert client.post("/api/alerts/1/setlist/draft", json={"attraction_id": "A1", "likely": ["glasshour"]}).status_code == 400
    assert client.post("/api/alerts/1/setlist?attraction_id=A1").status_code == 202
    for _ in range(100):
        got = client.get("/api/alerts/1/setlist?attraction_id=A1").json()
        if not got["step"]:
            break
        time.sleep(0.05)
    # 2099 is too far from any logged set for a prediction, and the panel says so
    assert got["error"] is None and got["found"]["likely"] == [] and "no fair prediction" in got["found"]["notes"][0]
    assert client.post("/api/alerts/1/setlist/draft", json={"attraction_id": "A1", "likely": ["made up"]}).status_code == 400
    assert client.post("/api/alerts/1/setlist/draft", json={"attraction_id": "A1", "hopes": ["kite"]}).status_code == 200
    d = conn.execute("SELECT * FROM drafts").fetchone()
    assert "“Kite”" in d["script"] and "YOUR TAKE" in d["script"] and "setlist.fm" in d["caption"] and d["model"] == "template"
    assert client.get("/api/alerts/1/setlist?attraction_id=nope").status_code == 404
    assert client.get("/api/alerts/99/setlist").status_code == 404


def test_draft_only_says_what_the_data_says():
    found = si.ideas(hist(past(10, CORE), past(5, [*CORE, "Kite"], "Old", TODAY - timedelta(days=500))),
                     catalog(*FILLER, song("Kite", listens=9000)), None, SHOW["date"])
    out = si.plan(SHOW, found, ["glasshour", "lowtide"], [])
    assert "They were in every one of the last 10 logged sets" in out["script"] and "Friday, January 15" in out["script"]
    assert "hoping" not in out["script"]
    with pytest.raises(ValueError):
        si.plan(SHOW, found, ["not in the lists"], [])


def test_a_draft_only_claims_what_was_read():
    h = hist(past(70, CORE), complete=False)
    found = si.ideas(h, catalog(*FILLER, song("Ember", listens=6000)), None, SHOW["date"])
    script = si.plan(SHOW, found, [], ["ember"])["script"]
    assert "logged performance of “Ember” since " in script  # older shows weren't read
    found = si.ideas({**h, "complete": True}, catalog(*FILLER, song("Ember", listens=6000)), None, SHOW["date"])
    assert "logged performance of “Ember”." in si.plan(SHOW, found, [], ["ember"])["script"]


class LastFm:
    def __init__(self, titles, fail=False):
        self.titles, self.fail = titles, fail

    def top_tracks(self, artist):
        if self.fail:
            raise requests.HTTPError("no")
        return [{"title": t, "plays": 90000 - 1000 * i, "listeners": 9000} for i, t in enumerate(self.titles)] + \
               [{"title": f"{t} (Live)", "plays": 10, "listeners": 5} for t in self.titles]


class DownLB:
    def recordings(self, ids):
        raise requests.HTTPError("busy")


def counts(conn, lastfm, lb=None):
    return si.fetch_catalog(conn, MB([[*CORE, "Kite"]]), lb or LB(), "mb-1", lastfm=lastfm, artist="Paper Lanterns")


def test_last_fm_counts_win_and_one_source_covers_every_song(conn):
    got = counts(conn, LastFm(CORE), DownLB())  # ListenBrainz isn't needed then
    assert got["plays_from"] == "Last.fm" and not got["incomplete"]
    assert (got["songs"]["glasshour"]["listens"], got["songs"]["glasshour"]["listeners"]) == (90000, 9000)
    assert got["songs"]["kite"]["listeners"] == 0  # not topped up from ListenBrainz: its counts can't be compared
    basis = si.ideas(hist(past(10, CORE)), got, None, SHOW["date"])["basis"]
    assert basis["plays_from"] == "Last.fm"


@pytest.mark.parametrize("lastfm", [None, LastFm(CORE, fail=True), LastFm([]), LastFm(["Another", "Act's", "Songs", "Glass Hour"])])
def test_listenbrainz_steps_in_when_last_fm_cant_be_used(conn, lastfm):
    """No key, an error, nothing found, or a different artist of the same name."""
    got = counts(conn, lastfm)
    assert got["plays_from"] == "ListenBrainz" and got["songs"]["kite"]["listeners"] == 400
