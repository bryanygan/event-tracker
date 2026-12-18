"""Awards a song won or was nominated for, from Wikidata (Post from Archive's insights). No key; one SPARQL query.

Only a song whose English label is exactly the title and whose performer's English label is exactly the artist:
a near miss returns nothing rather than another song's Grammy.
"""
from __future__ import annotations

import requests

URL = "https://query.wikidata.org/sparql"
UA = "PhillyEventsTracker/0.1 ( https://github.com/bryanygan/event-tracker )"

QUERY = """SELECT DISTINCT ?kind ?awardLabel ?year WHERE {
  VALUES ?title { %(title)s }
  VALUES ?name { %(artist)s }
  ?song rdfs:label ?title; wdt:P175 ?performer.
  ?performer rdfs:label ?name.
  { ?song p:P166 ?st. ?st ps:P166 ?award. BIND("won" AS ?kind) }
  UNION { ?song p:P1411 ?st. ?st ps:P1411 ?award. BIND("nominated" AS ?kind) }
  OPTIONAL { ?st pq:P585 ?t. BIND(YEAR(?t) AS ?year) }
  ?award rdfs:label ?awardLabel. FILTER(LANG(?awardLabel) = "en" && CONTAINS(?awardLabel, "Grammy"))
} LIMIT 50"""


def _lit(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"@en'


def song_grammys(title: str, artist: str, session: requests.Session | None = None) -> dict:
    """{"won": [{"award", "year"}], "nominated": [...]}; a win isn't listed again as a nomination."""
    q = QUERY % {"title": _lit(title), "artist": _lit(artist)}
    r = (session or requests).get(URL, params={"query": q, "format": "json"},
                                  headers={"User-Agent": UA, "Accept": "application/sparql-results+json"}, timeout=30)
    r.raise_for_status()
    out: dict[str, list[dict]] = {"won": [], "nominated": []}
    for b in r.json().get("results", {}).get("bindings", []):
        item = {"award": b["awardLabel"]["value"], "year": int(b["year"]["value"]) if "year" in b else None}
        if item not in out[b["kind"]["value"]]:
            out[b["kind"]["value"]].append(item)
    won = {x["award"] for x in out["won"]}
    out["nominated"] = [x for x in out["nominated"] if x["award"] not in won]
    return out
