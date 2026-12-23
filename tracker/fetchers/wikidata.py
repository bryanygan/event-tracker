"""Grammys a song won or was nominated for, from Wikidata (Post from Archive's insights). No key.

Three quick calls to Wikidata's own API (its SPARQL service timed out on exactly the songs with awards): search items
by the title, keep the ones whose English label is the title and whose performer's English label is the artist
(ignoring case), then read the labels of their "award received" (P166) and "nominated for" (P1411) values. A near
miss returns nothing rather than another song's Grammy.
"""
from __future__ import annotations

import requests

API = "https://www.wikidata.org/w/api.php"
UA = "PhillyEventsTracker/0.1 ( https://github.com/bryanygan/event-tracker )"


def _get(session, **params) -> dict:
    r = (session or requests).get(API, params={"format": "json", **params}, headers={"User-Agent": UA}, timeout=20)
    r.raise_for_status()
    return r.json()


def _entities(session, ids: list[str], props: str) -> dict:
    out: dict = {}
    for i in range(0, len(ids), 50):
        out.update(_get(session, action="wbgetentities", ids="|".join(ids[i:i + 50]), props=props,
                        languages="en").get("entities", {}))
    return out


def _label(e: dict) -> str:
    return (((e or {}).get("labels") or {}).get("en") or {}).get("value", "")


def _values(e: dict, prop: str) -> list[tuple[str, int | None]]:
    """(item id, year) for each statement of prop (year from its point-in-time qualifier P585)."""
    out = []
    for st in (e.get("claims") or {}).get(prop, []):
        v = ((st.get("mainsnak") or {}).get("datavalue") or {}).get("value") or {}
        if not v.get("id"):
            continue
        t = (((st.get("qualifiers") or {}).get("P585") or [{}])[0].get("datavalue") or {}).get("value", {}).get("time")
        out.append((v["id"], int(t[1:5]) if t and t[1:5].isdigit() else None))
    return out


def song_grammys(title: str, artist: str, session: requests.Session | None = None) -> dict:
    """{"won": [{"award", "year"}], "nominated": [...]}; a win isn't listed again as a nomination."""
    found = _get(session, action="wbsearchentities", search=title, language="en", type="item", limit=20)
    ids = [x["id"] for x in found.get("search", [])]
    if not ids:
        return {"won": [], "nominated": []}
    items = _entities(session, ids, "labels|claims")
    songs = [e for e in items.values() if _label(e).casefold() == title.casefold() and _values(e, "P175")]
    if not songs:
        return {"won": [], "nominated": []}
    linked = {pid for e in songs for prop in ("P175", "P166", "P1411") for pid, _ in _values(e, prop)}
    labels = {k: _label(v) for k, v in _entities(session, sorted(linked), "labels").items()}
    out: dict[str, list[dict]] = {"won": [], "nominated": []}
    for e in songs:
        if artist.casefold() not in {labels.get(p, "").casefold() for p, _ in _values(e, "P175")}:
            continue
        for prop, kind in (("P166", "won"), ("P1411", "nominated")):
            for aid, year in _values(e, prop):
                name = labels.get(aid, "")
                item = {"award": name, "year": year}
                if "Grammy" in name and item not in out[kind]:
                    out[kind].append(item)
    won = {x["award"] for x in out["won"]}
    out["nominated"] = [x for x in out["nominated"] if x["award"] not in won]
    return out
