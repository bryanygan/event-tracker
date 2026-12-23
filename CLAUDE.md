# events-tracker

A local content assistant for a Philly events TikTok page: concerts, Sixers, vinyl/music discovery, show
posters — tracked, scored and drafted for review. **Nothing posts automatically.**

Start every session with `docs/agent-notes/status.md` ("what exists, what's next"), then `gotchas.md`
(mistakes already made). Check `decisions.md` before "fixing" something that looks intentional. Full index:
[docs/agent-notes/README.md](docs/agent-notes/README.md). Update `status.md` and append to `worklog.md` at
the end of a session, and keep the README's "Current state" table (and any section a change affects) current as
things land.

## Layout

- `tracker/` — the pipeline: fetchers (Ticketmaster, venue calendars, Deezer, setlist.fm, Discogs, Instagram,
  music sources), scoring/detectors, LLM drafting, FastAPI backend (`api.py`).
- `dashboard/` — React + TS + Vite review UI.
- `tests/` — pytest, no network (everything external is mocked).
- `docs/agent-notes/` — the knowledge base; see above.

## Commands

```powershell
.venv\Scripts\python -m pytest -q                      # full suite, no network
.venv\Scripts\python -m tracker.run --no-drafts         # fetch + alerts, skip the LLM
.venv\Scripts\python -m tracker.run --from-cache         # replay last pull, 0 API calls
cd dashboard; npm run dev                               # dashboard with hot reload, :5173
```

## Firm rules

- Don't disrupt Homebridge (port 8581) or anything else already running on this PC.
- Keys live in `.env`; never print, log, or commit their values.
- Facts (dates, venues, prices) come from data, never invented by the LLM. Nothing posts automatically.
- **This repo is public.** Never commit account IDs, tokens, infra hostnames, or real listening-history/
  artist names (tests and docs use invented names) — see gotchas.md for past leaks.
- Git: features go on branches; `main` holds the reviewed baseline. Commit and push once verified; ask
  before merging.
- Use the Edit/Write tools, not shell heredocs, for code with regex backslashes or Windows paths (see
  gotchas.md).

## As the project grows

New gotchas, decisions, and status go in `docs/agent-notes/`, not here — keep this file a short pointer,
not a changelog. Only add something here if it's a rule every session needs regardless of what it's
touching.
