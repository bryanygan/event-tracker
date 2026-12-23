"""ListenBrainz's public stats (no key) for momentum snapshots (tracker/discovery.py, roadmap M7). All-time listen and
listener counts by MusicBrainz id; the daily change is the signal. Coverage of underground artists varies, so it's shown
as supplementary and never counts toward the two-signal rule. The API sends X-RateLimit headers; we go far slower.
"""
from __future__ import annotations

import time

import requests

from .. import config

URL = "https://api.listenbrainz.org/1/stats/artist/{}/listeners"
RECORDINGS_URL = "https://api.listenbrainz.org/1/popularity/recording"  # the top-recordings endpoints want a login now
RECORDINGS_PER_CALL = 200  # 500 at once sometimes timed out
MIN_SECONDS_BETWEEN_CALLS = 0.5


class ListenBrainzClient:
    def __init__(self, session: requests.Session | None = None, min_interval: float = MIN_SECONDS_BETWEEN_CALLS):
        self.session = session or requests.Session()
        self.min_interval = min_interval
        self.calls = 0
        self._last = 0.0

    def listens(self, mbid: str) -> dict | None:
        """{listens, listeners} all time, or None (no stats yet, or an unknown id)."""
        wait = self.min_interval - (time.monotonic() - self._last)
        if wait > 0:
            time.sleep(wait)
        self._last = time.monotonic()
        self.calls += 1
        r = self.session.get(URL.format(mbid), timeout=20, headers={"User-Agent": config.NEWS_USER_AGENT})
        if r.status_code in (204, 404):
            return None
        if r.status_code == 429:
            raise requests.RequestException("ListenBrainz rate limit")
        r.raise_for_status()
        p = (r.json() or {}).get("payload") or {}
        if p.get("total_listen_count") is None:
            return None
        return {"listens": int(p["total_listen_count"]), "listeners": int(p.get("total_user_count") or 0)}

    def recordings(self, mbids: list[str]) -> dict[str, tuple[int, int]]:
        """recording id -> (plays, listeners), all time. Ids nobody has played are left out."""
        out = {}
        for i in range(0, len(mbids), RECORDINGS_PER_CALL):
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            self.calls += 1
            ask = {"json": {"recording_mbids": mbids[i:i + RECORDINGS_PER_CALL]}, "timeout": 30,
                   "headers": {"User-Agent": config.NEWS_USER_AGENT}}
            try:
                r = self.session.post(RECORDINGS_URL, **ask)
            except requests.Timeout:
                r = self.session.post(RECORDINGS_URL, **ask)
            r.raise_for_status()
            for x in r.json() or []:
                if x.get("total_user_count"):
                    out[x["recording_mbid"]] = (int(x.get("total_listen_count") or 0), int(x["total_user_count"]))
        return out
