# Work log

Newest session at the bottom. Keep entries short: what was done, what was found, what's left.

## 2026-10-21: Session 1 (Claude Code, Opus 5.5)

### Kickoff
- Read the brief. Checked the machine: N95/12 GB/no GPU, Python 3.13, Node 24, Ollama installed but off with
  only `llama3.2:1b`.
- Asked the user 4 questions. Answers: has Ticketmaster + Spotify keys; use qwen2.5:3b (or llama3.2:3b);
  **dashboard from the start**; scope = phases 1–4.

### Built the skeleton (all against fake TM-shaped data while keys were pending)
- Config, schema, TM fetcher (window splitting, budget, 429 retry), store with change log, scoring, detectors,
  LLM module, drafts, runner, FastAPI, React dashboard, Task Scheduler scripts, README.
- Benchmarked qwen2.5:3b: ~6.5 tok/s. First drafts were flat and ignored "no emoji in script" → added one
  example per format, `spoken()` post-processing, placeholder handling. Compared with llama3.2:3b → kept qwen.
- Bugs found and fixed along the way: control-byte corruption from heredoc escapes (twice), price rounding
  ($59.50→$60), month-name normalization in `check_facts`, favicon served as index.html by the SPA route,
  " !" spacing after emoji removal.
- Verified: cold-start Ollama → draft → Ollama stopped with no leftovers; dashboard draft job end to end.

### User: install tasks, commit + push (main for skeleton, branches for features)
- Committed `09e41b9` to `main` and pushed.
- Installed tasks. The dashboard task exited 1: `pythonw` has no stdout, uvicorn calls `isatty()`. Reproduced
  with `Start-Process`, fixed in `setup_logging`, committed `4f32a3d` to `main`.
- Stopped the Ollama + tray app processes that an early `ollama list` had launched.

### Live data (branch `feature/live-ticketmaster`)
- User renamed keys to `TICKETMASTER_CONSUMER_KEY/SECRET` (their first save didn't land; it was unsaved in
  the editor).
- One probe call: 502 events, 15% with prices, 37% with presales, branded venue names, age-limit name noise.
- First real run (3 TM calls): 492 events, but **53 alerts** (47 presale) and **Spotify returned no
  popularity/genres** for any artist.
- Fixes: Deezer replaces Spotify; one presale alert per artist with all windows, ignore VIP/package;
  `PRESALE_MIN_SCORE`; name cleaning; venue tiers from real venue list; Deezer empty-name/error handling;
  API closes DB connections; deterministic sale ordering; stacked-month skips current month after the 15th.
- Rebuilt `data/tracker.db` from cache (nothing had been reviewed yet). Result: 15 alerts (11 presale,
  2 stacked month, 1 weekend…), sensible ranking (Calvin Harris, Olivia Rodrigo, Doja Cat at top).
- Created these agent notes at the user's request.
- Reviewed the first 8 real drafts: caption copied an internal `note` from facts, wrong weekday for a date,
  `[Artist]` leak, hashtag typos, "tickets are live now" before the sale, codes mentioned for a general on-sale.
  Fixed: note removed from facts; weekday+date check; case-insensitive placeholder fill; `clean_hashtags`;
  presale guide rules; pronoun rule.
- Second regeneration: dates right, but the model mixed up show date vs sale date for Zach Bryan ("Eagles
  Presale" read as an Eagles show). Fixed: prompt shows `show_date`/`show_time`; drafts with warnings are
  retried once. Spot-check after: both problem drafts correct, but scripts are thin and captions are mostly
  hashtags. That's likely the 3B model's ceiling; options put to the user.
- Committed and pushed `feature/live-ticketmaster`; restarted the dashboard task.

### User: merge, templates (option a), keep Spotify keys, Cloudflare Pages site
- Merged `feature/live-ticketmaster` → `main` (`7460200`).
- `feature/presale-templates`: presale/status scripts and captions templated, LLM writes hooks + hashtags.
  Regenerated all 11 presale drafts: all accurate, 0 warnings, ~45 s each. Follow-up: hook must contain the exact
  artist name (one said "THROW" for THROWN), venue hashtags snapped too. Not merged yet.
- Spotify keys kept in `.env.example` at the user's request (unused).
- Asked what "Cloudflare Pages website" meant → **private, read-only dashboard snapshot**; user has a Cloudflare
  account but no domain, tunnel or Zero Trust yet.
- `feature/cloudflare-pages` (built on the templates branch): static build mode, `tracker/publish.py`, Access
  guardrail, publish after each run + button, `tests/conftest.py`. Verified export (14 alerts, 492 events,
  ~600 KB) and served it locally. **Not deployed yet**: waiting on the user's API token, account ID, project
  name and Zero Trust setup.
- Cloudflare: user added token/account ID and `PAGES_PROJECT=philly-events`. Created the project via API
  (wrangler's create silently did nothing), fixed `site_url()` to read the real subdomain, created an Access app
  reusing the user's "Admin Only" policy, deployed a data-free placeholder to activate DNS, verified main +
  wildcard URLs redirect to Access, extended the guard to check a made-up subdomain, then published the real
  snapshot. Verified `/data/*.json` and the deployment URL also require login.
- Repo is public (user confirmed they want that). Squash-merged templates + Cloudflare branches into `main` as
  `9bc0c27` and `d4bc0e1`, scanned `main` history for the leaked strings (none), deleted both branches locally
  and on GitHub. No ref reaches the leaked commit `6927b43` any more.

### Sixers + setlist.fm (same day, evening)
- `feature/sixers`: TM basketball feed (103 events: Sixers, Villanova, Blue Coats, NCAA) filtered to Sixers home
  games (40); game scoring; `team_week` + `big_game` templated formats. Verified on real data.
- A live full run was **killed by Claude Code for low system memory** during drafting. Cause: 8 orphaned Ollama
  `llama-server.exe` runners (one per drafting session today), the newest holding 2.2 GB. Killed them
  (free RAM 2.2 → 5.4 GB), fixed `ollama_session` (tree kill + orphan sweep) on `fix/ollama-runner-leak`, verified
  live that nothing remains, merged to `main`, merged `main` into `feature/sixers`. Did not restart the run.
- setlist.fm key received (`SETLISTFM_API_KEY`). Probed: cityName search is fuzzy (Camden matches), so the plan
  uses venue coords within the radius. `tracker/fetchers/setlistfm.py` written, not wired in or committed yet.
- User approved drafting the Sixers alerts and merging `feature/sixers`. Drafted (cleanup verified: 0 runners
  left, RAM unchanged). Fixes from review: big-game hooks may name the opponent, templated hooks ≤ 12 words,
  game hashtags templated (model gave #seahawksvsjets, #ClevelandVikings). Merged to `main` (`cb0ae9f`).
- `feature/setlist-history`: schema columns + migration, `enrich_history` in the run, history facts on presale and
  new-tour alerts, comeback script/caption/on-screen lines, verify warning, setlist.fm credit in captions.
  Switched lookup from "page last 100 setlists" (20/40 found) to artist+city search + recent page (90/100).
  Live: Papa Roach (Met, Aug 2019) and Calvin Harris (Wells Fargo, Dec 2018) presales got the comeback angle;
  refreshed those two alerts' facts and redrafted them (other presale alerts kept their original facts).
- User confirmed Calvin Harris's Dec 2018 Philly date was Q102 Jingle Ball (15 acts). Added lineup-size detection
  (setlists at venue+date; ≥5 = multi-act) and "Last time was a 9-act lineup" wording. Backfilled 90 artists
  (279 calls; ~760 setlist.fm calls used today). 9 artists' last Philly show was multi-act.
- Merged setlist-history to `main`. User put phone alerts on hold until things are polished and stable.
- Other sellers: researched (no public APIs), surveyed 28 venue sites, wrote `venue-coverage.md`.
- `feature/venue-calendars`: JSON-LD reader for 5 venues, TM dedupe, per-source baseline, failed-source
  protection, `source_runs` + dashboard warning, junk filter, status markers (sold out/cancelled), UTC→ET.
  Live run: +177 shows (704 total in the snapshot), no fake "new" flood. First real new-show alert: Lizzy McAlpine
  at Xfinity Mobile Arena. Found and fixed the "tonight's shows marked removed" bug (undid 6 bogus removals).
- Merged venue calendars. `feature/niche`: listening-history boost (see decisions.md). Live: rotation artists moved
  up (e.g. a 48 → 73), in-lane stacked-month alerts appeared for Pop and Dance/Electronic.
- `feature/etix-venues` (stacked on `feature/niche`): rhp + PhilaMOCA HTML parsers, +71 shows, film/wrestling
  filter. Live run: 8/8 venues read, 781 events, no fake "new", no bogus removals.

### Creator roadmap, first pass (2026-10-21, late evening)
- User added `creator-roadmap.md` (committed on `main`). Worked in a git worktree (`../events-tracker-dev`) so
  `main` stayed checked out for the scheduled tasks; tested against a *copy* of the real DB on port 8766.
- `feature/post-tracking` (P0-04/05): posts + metric snapshots, same-age comparisons, "Posted" tab, "Log as posted".
- `feature/alert-refresh` (P0-07, stacked): alerts refresh facts, history kept, drafts show what changed. On real
  data 5 alerts would refresh (weekend gained Arcángel + 2 Sixers games; Nov Hip-Hop 6 → 9; 3 presales got
  setlist.fm history).
- `feature/content-queue` (P0-01/02/03, stacked): opportunity score, "What to post" default tab. Checked with
  headless-Edge screenshots, which exposed the thread/close 500 (fixed on `fix/db-thread` from `main`, cherry-
  picked into the stack). None merged yet: waiting for the user.

### Angles merged, web context (2026-10-22, early morning)
- Merged `feature/angles` (user approved), rebuilt, restarted the dashboard; 21/21 cards show angles.
- Gemini vs Perplexity: probed Gemini (free tier had no grounding; user enabled billing), then 10-call comparison.
  Perplexity won on accuracy and sources (details in decisions.md).
- `feature/web-context`: `tracker/context.py`, `web_context` table, `POST /api/alerts/{id}/context`,
  `/api/context/usage`, pipeline auto step, card section + queue hint, tabs in the URL hash (`#alerts`).
  Real-data check on the DB copy: 1 manual + 3 auto lookups ($0.0063 total), cache reuse confirmed.

### P1-08 + P1-10 (2026-10-22, agent A, `feature/roundups-genres`)
- `tracker/genres.py`: read-time genre fill + capped TM attraction name lookup. Real-DB copy: +59 TM events get
  the artist's genre; 40 real TM calls matched 18 venue-calendar acts (spot-checked: High On Fire = Metal,
  Mark Guiliana = Jazz, June McDoom = Folk, YHWH Nailgun = Alternative, MAX STYLER = Dance/Electronic).
- Picks + lane weekend cut + "picks" angle. On the copy: a Metal stacked month appears (5 shows, thanks to filled
  genres), Hip-Hop goes to 11, and "Your lane this weekend: Pop, EDM & Hip-Hop (8 shows)" is raised.
  Heads-up: on the first real run the filled genres change 5 existing roundups' shows, so their drafts show
  "facts changed" (a real change, not a bug).

### P1-09 trend notes (2026-10-22, agent B on `feature/trend-notes`)
- `tracker/trends.py`, `trend_notes` table, `/api/trends` CRUD, queue "search" component, snapshot `trends.json`,
  `TrendNotes.tsx` panel + card pills. 20 new tests (165 total). Real-data check on a DB copy (port 8768):
  a national artist note, a Philly genre note and an expired note matched the right 7 ideas; the other 14 kept
  "search" unknown. Screenshots at desktop and ~420px width.

### P1-11 slides (2026-10-22, build agent C, `feature/slides`)
- `tracker/slides.py` + `slide_decks` table + `/api/alerts/{id}/slides` (GET/PUT/DELETE, POST rebuild);
  `slides.json` in the static snapshot; canvas renderer + full-screen overlay opened from a "Slides" button.
- Checked on a copy of the real DB: all 7 formats build; rendered presale, weekend (8 shows) and team-week
  decks; stress test (95-char name, unbreakable word, 7 sale lines, photo); date-correction rebuild kept the
  artist edit and photo; static snapshot renders read-only at 500px.

### P1-08..11 integrated (2026-10-22, early morning)
- Three build agents in parallel worktrees (`../et-roundups`, `../et-trends`, `../et-slides`), combined on
  `integration/p1`, then a security review agent and a functional/mobile QA agent. Fixed everything they found
  (see decisions.md "Integration review fixes"). 226 tests. Real-data re-detect on a DB copy: picks only where
  they're a real cut, lane slides headline "Pop, EDM & Hip-Hop this weekend", weekend deck keeps a music theme,
  EDM/Hip-Hop notes match. Phone screenshots at 500px: cards ~1/5 screen with angles collapsed.

### 2026-10-22 midday: run 8 review, phone editing
- Run 8 (6:30 AM) ok in 569 s: 4 TM calls, 3 new venue-calendar shows, genre step 18 found / 18 none / 4
  ambiguous, 11 alerts refreshed, 2 new (Metal month, lane cut), 4 auto web lookups ($0.0063), 6 drafts,
  snapshot published (slides.json 76 KB).
- Logged the user's Calvin Harris video (post 1, alert 9; no link yet).
- P2-15 phone editing on `feature/remote-editing` (see decisions.md "Phone editing"). 15 new tests (241).
- Merged (`d9b0fac`), Access app created, `.env` filled, dashboard restarted. User added the hostname to their
  existing tunnel (new dashboard has one URL field: `http://127.0.0.1:8765`). Unauthenticated page/API/POST
  and a forged token all 302 to the Access login; the user's 3 phone edits (dismiss, note, shortlist) logged.
  Pi-hole cached the hostname's NXDOMAIN from before the route existed; it clears on its own.

### 2026-10-22 afternoon: 2hollis miss, midday check, Pages retired
- 2hollis (Fillmore, Feb 16 2027, public on-sale Oct 28 10 AM ET, presales Oct 27) was published on TM after the
  6:30 run; the area query returns it by 4 PM. Built `--midday` (P1-12) on `feature/midday`, 3 new tests (244).
- Deleted the Pages project and its Access app; PAGES_PROJECT blanked in `.env`.
- 4:30 run (run 9, 453 s): 2hollis ingested, alert 24 (new_tour, score 88) drafted. Publish skipped as intended.
- Merged `feature/midday` (`4796005`), registered `PhillyEvents-Midday` (first run Oct 23 11:30 AM), rebuilt and
  restarted the dashboard.
- Draft progress bar on `feature/draft-progress` (user asked for visual confirmation on "New draft"). Also fixed
  the latest DraftView not being keyed by draft id, so its text could stay on the old draft after a new one loaded.
  `llm._ollama_up` is now public `ollama_up`. 3 new tests (247).
- Merged `feature/draft-progress` (`6cb1523`), dashboard restarted.
- `feature/claude-drafts`: Claude Haiku drafting with Ollama fallback, daily cap and cost log (decisions.md); a
  "✓ Posted" button on queue cards (the only "Log as posted" was inside the opened draft). 5 new tests (252).
- Claude trial on a DB copy (see decisions.md); CLAUDE_EFFORT=medium, HOUSE_TAGS typo fix, batch fallback. 254 tests.
- `feature/cleanup`: Deezer release genres check Ticketmaster's (decisions.md), 20 drafts per run with Claude,
  `--redraft-local` for the old Ollama drafts. 8 new tests (262).
- Merged `feature/cleanup` (`d292940`); `--from-cache` run backfilled Deezer genres for 600 artists (the rest on
  the next run); `new_tour` alerts never refresh, so `feature/genre-refresh` (`d58a4c1`) updates show genres in
  live alerts each run (posted alerts excluded, e.g. 2hollis). `--redraft-local`: 23 Claude drafts, 0 fact
  warnings, $0.007 this month.
- `feature/calendar` (P1-13): planner.py, `/api/calendar`, Calendar tab, series on posts. User asked to keep it
  separate from the other tabs and drop the busy-day/mix/repeat warnings (posting 2-3 a day is fine; plans are a
  shortlist). Not merged yet (user's call). 6 new tests (269).

### 2026-10-23 early morning: music pillar M0 and M1
- Roadmap merged (`041020b`). M0 coverage prototype collecting into gitignored `data/m0/` (14 feeds, every 30 min
  until Oct 30, `PhillyEvents-M0Feeds`). First report: 46 watchlist articles → 34 stories, 25 of 335 core artists
  in a headline, 0 of 17 Friday releases in feeds yet. User marked 24 stories Y/N; lessons in roadmap M5.
- `feature/news-rss` (M1): `news_sources` + `articles` tables, `tracker/news.py` (conditional GETs, per-source
  back-off 30/60/120 min, pipeline lock), `/api/news`, `/api/news/sources`, Music news tab (last). News runs kept
  out of the Runs tab and the header's last run. Live read into a scratch DB: 343 articles, 0 failures, 15 s.
  14 new tests (283).
- Merged `feature/news-rss` (`202b66c`), registered `PhillyEvents-News` (no end date), dashboard rebuilt and
  restarted. First scheduled check: 14 feeds, 343 articles, 15 s.
- `feature/watchlist` (M2): `artist_identities` + `article_artists`, seeding from listening (names/tiers only),
  matching with the tightened common-word rule, Deezer + MusicBrainz ids (40/run), `/api/watchlist`, For you
  filter, artist pills and a Watchlist editor in the Music news tab. 14 new tests (297).
- `feature/stories` (M3, stacked on M2): `stories`, `story_articles`, `story_evidence`; rule-based types (incl. the
  user's M0 kinds: legal, politics, brand/media, lifestyle, roundup), release status and dates, conflicting dates,
  clustering with a shared-word check, `/api/news/stories`, Stories view (default) in Music news. Checked with
  headless Edge screenshots on a DB copy. 30 new tests (327).
- Merged M2 + M3 (`b11d41c`), dashboard restarted; first news check built 335 artists and 29 stories live.
- M4 bake-off (22 artists; decisions.md): kept Deezer + iTunes Search, MusicBrainz for ids only. `feature/catalog`:
  `releases`, catalog polling in the news job (16 artists/check), catalog evidence (scheduled/released, confirmed or
  conflicting), catalog-only stories in a New releases view, guest spots as "featured on". 15 new tests (341).
- Merged `feature/catalog` (`e9730f7`), dashboard restarted, live DB migrated (catalogs fill from the next checks).
- `feature/music-scoring` (M5): `tracker/music.py` (story score, feedback, Send to queue, auto-send off),
  `story_actions`, `seen_live`; For you / New releases / All headlines with score pills, angle, reasons, caveats
  and the buttons; queue pillar filter and music path in `opportunities.py`. On a live-DB copy the top 6 stories
  were all ones the user had marked Y in M0. 13 new tests (354).
- Merged `feature/music-scoring` (`d7a03d2`), dashboard restarted; live DB got `story_actions` and `seen_live`.
- `feature/music-drafts` (M6): `tracker/music_formats.py` (formats, status phrases, YOUR TAKE line, music fact
  checks, New Music Friday + upcoming-albums roundups), music paths in llm/drafts/slides/context/posts, dashboard
  drafting + slides for music ideas. 8 real Haiku drafts on a DB copy, all clean. 9 new tests (363).
- `feature/music-discovery` (M7, stacked): `tracker/discovery.py`, Last.fm + ListenBrainz clients, Deezer fans,
  candidates/metrics/cache tables, momentum rules, Discover view with accept/dismiss and "Artists to watch" ideas.
  Real refresh on a DB copy: 150 candidates in 11 s. 8 new tests (371).
- Merged M6 + M7 (`a11ab00`); 371 pass on main.

## 2026-10-24

- `fix/draft-refresh`: a draft that finished between two 3 s job polls showed "New draft ready" but the old
  draft until a page reload (App only refreshed after a poll had seen the job running). App now refreshes when
  the finished job changes (started|finished). Reproduced and verified by clicking "Draft this" in headless Edge
  over CDP on a DB copy (old build: draft #82 stayed; new: #84 appeared at the "ready" note).
- Merged `fix/draft-refresh` (`8423d40`).
- `feature/music-sources` (M8): MusicBrainz 503 retries + url-rels links; `fetchers/youtube.py` (Data API, off
  without YOUTUBE_API_KEY) for outlet channels and artists' own channels (synced from links); owner tagging,
  YouTube classification and `confirmed` official evidence in stories; event cards show the acts' recent music
  stories. conftest now blanks LAST_FM_API_KEY / YOUTUBE_*: the suite had been calling Last.fm, Deezer and
  ListenBrainz live since M7 (389 tests now run in 13 s instead of ~4 min). 18 new tests (389).
- Merged M8 (`b9221ec`); YOUTUBE_API_KEY added by the user, first live read took the 3 outlets (6 units).
- P2-14 survey (`experience-sources.md`, 36 sites), then `feature/experience-sources`: Flyers/Eagles/Phillies/Union
  (per-team classification, rivals, league tags, emoji), stand-up from TM's comedy feed, Center City District
  (Events Calendar API) and Delaware River Waterfront (iCal) as "Experience" events, events you add by hand
  (`manual_events`, Events tab form), `experience` and `things_to_do` ideas, "free"/"cheap" fact checks. A feed's
  first read is a baseline (`new_feed_ids`): the first real run otherwise raised 31 "just announced" ideas for
  comedians already on sale. Real run on a DB copy: 164 comedy shows, 84 new games, 18 experiences, 5 new ideas;
  two Haiku drafts clean. Built in a git worktree (`../events-tracker-p214`) so the main folder stayed on `main`.
  27 new tests (415).
- Merged P2-14 (`b8a4529`). The 4:30 PM run started 15 min before the merge, so it ran the old code; a preview
  run from `main` on a DB copy matched the branch run (10 TM calls, 164 comedy, 18 local, 5 ideas). One fix: an
  experience title repeated the name as its venue ("Open Streets: West Walnut … at Open Streets: West Walnut").
- `feature/health-guards`: Ollama low-memory guard (`llm.check_memory`, `OLLAMA_MIN_FREE_MB` 3500 via
  GlobalMemoryStatusEx, no new dependency; skipped when the model is already loaded). A short batch doesn't
  crash or retry the start per draft: templated formats draft from their template, the rest stay "new". Source
  health (`tracker/health.py`, `/api/health`, a Sources table on the Runs tab; the banner now covers every
  source plus stopped scheduled runs), read only from runs/source_runs/news_sources. 11 new tests (426).
- 2026-10-26 `feature/draft-notes`: "New draft with notes…" on every idea card (`tracker/redraft.py`,
  `RedraftForm.tsx`). A note steers the model (prompt: instructions, never facts); list ideas (weekend, stacked
  month, things to do, team week) let you untick shows and add any upcoming show, suggested from the idea's dates
  with the reason each was left out (genre by source incl. Deezer's, score vs threshold, top-N cut). Saved on the
  draft (`drafts.instructions`); the facts-changed list skips your own edits; slides follow the newest draft's
  shows. "Removed: X" lines now say why. Trigger: a stacked Dance/Electronic month lost an act whose calendar
  listing had been filled with Deezer's genre until a Ticketmaster name lookup filed it as Pop (same genre
  family, so Deezer doesn't override). Also fixed `test_roundups_genres` hard-coded dates that expired 2026-10-25.
  6 new tests (432).
- 2026-10-28 `feature/event-search`: smarter Events tab search (`tracker/search.py`, copied in `api.ts` for the
  phone snapshot). Every word must match one of name/headliner/support/venue/genre; case, accents, punctuation
  and spacing are ignored ("drstatic", "renee", "nova union"); "sixers"/"phils" map to Ticketmaster's team names.
  A search covers all upcoming dates (the date filter shows "All upcoming dates" while searching); "/" focuses
  the box, Esc clears it. "Add a show" in New draft with notes uses the same matcher. 2 new tests (434).
- 2026-10-28 `feature/vinyl`: a Vinyl tab and a third content pillar from the user's Discogs collection
  (`DISCOGS_TOKEN` in .env; the token names the user, so no username in the repo). `fetchers/discogs.py`
  (60/min, 429 backoff), `vinyl.py` (sync within a per-run budget: collection list daily, details 30 days,
  suggested prices 7 days, MusicBrainz first release dates once), 11 formats: most unique pressings, most
  valuable, most wanted, same album different pressings, new pickups, by the numbers, worth looking into
  (artists you play with no vinyl yet, via Discogs search; plays never enter facts), underrated of the day,
  underappreciated album, the story behind it, album anniversaries (post_by on the day). `vinyl_research.py`:
  sources (Discogs data, MusicBrainz, Wikipedia album + artist pages, cached), Sonnet writes from FACTS +
  numbered SOURCES and lists its claims with source numbers, Haiku checks each claim against the cited text,
  unbacked claims and unsourced numbers become warnings; Dig deeper adds a web-search pass. Drafts store
  `drafts.sources`. Queue: pillar/lane `vinyl`. 10 new tests (444). Real check on a DB copy: first sync 332
  Discogs calls for 164 records (~6 min), MusicBrainz dated 93 albums before it started shedding load (the rest
  fill in over runs). Drafts: a story $0.038 (21 claims, all backed), a top-5 list $0.040, Dig deeper $0.18
  (14 web sources). Fixed on the way: Discogs vs Wikipedia album titles (a longer title on Discogs), comma names,
  countdown ranks, rounding in the number check, the model writing the creator's opinions.
- Public showcase (`feature/showcase`): the user wants a read-only copy on a subdomain of their own site for
  their resume. Reuses the static build (vinyl, news, stories and calendar now read from snapshot files) with a
  cleaned export (`tracker/showcase.py`) to its own Pages project, re-uploaded after each pipeline run, plus a
  "built by me" banner linking the repo. User's choices: auto-update, show drafts, include analytics, add the
  subdomain themselves. 3 new tests (447). Export from a live-DB copy: no leaks; queue, vinyl and news render.

## 2026-11-02

- Show posters (`feature/posters`): researched sources (venue Instagram via the official API, Mato, Bandsintown,
  Songkick, poster archives); the posters already in our data are the cheap win. Venue parsers for Johnny
  Brenda's, Kung Fu Necktie and PhilaMOCA now read each show's image; Ticketmaster duplicates keep the venue's.
  New `tracker/posters.py` (label, save once, warnings), `/api/alerts/{id}/posters`, `/api/posters/{event_id}`,
  Posters panel on event idea cards, "Use a show poster" in the slide editor (rights "promo", drawn whole).
  Real check on a DB copy: 21 posters saved, none failed; 40 TM shows got a venue poster. 9 new tests (455).
- Slides removed at the user's request (talking videos, the poster is the visual): slides.py, the overlay and
  renderer, its endpoints, snapshot file and tests. Posters panel gained Download (named after the show) and the
  credit line. Request body cap 12 MB -> 1 MB (slide photos were the only big writes). 429 tests.

## 2026-11-03

- Meta setup with the user (their app, Page and creator account); token in .env, never expires.
  I printed the token once while finding a `META_ACCESS_TOKEN-` typo; told the user, who made a new one.
- `tracker/instagram.py`: Business Discovery for 22 confirmed venue accounts (newest posts each run, history back
  200 days) and artists (handle from MusicBrainz "social network" links); text matching to shows; images of
  matches saved; hourly caps; `/api/instagram/{media_id}`; entries in the Posters panel with the post's date, why
  it matched, carousel and undated warnings. On a DB copy: 54 of 85 open ideas have an Instagram poster. 441 tests.
- Live: the panel showed only artist press photos until the first venue refresh, run by hand (1,800 posts; 52 of
  85 ideas). Added NOTO and Underground Arts (handles from the user). Press photos show as pictures, only for shows
  with no poster.

## 2026-11-05

- M0 finished: re-ran `data/m0/report.py --releases` over the full week (rates now end at the last fetch; releases
  limited to the collection week; "stories only this source caught" added). Read the sites' terms. Dropped Uproxx
  (terms), Rated R&B and Line of Best Fit (nothing about the watchlist). Findings in music-roadmap.md M0.
- YouTube source problems: the 9 failing artist channels were auto-generated "Topic" channels whose uploads the API
  now 404s. Unreadable channels are switched off quietly and the artist's next MusicBrainz link is read instead
  (DJ Khaled, Katy Perry, Ye got their real channels). 442 tests.
- Olivia Rodrigo (Xfinity Mobile Arena) had no poster: Ticketmaster has only her press photo, the arena's one
  Instagram post about her was undated and her two nights counted as "repeats", and Meta has blocked the app since
  2026-11-05 15:29. Added the arena's site as a posters-only calendar (85 of 87 arena shows get its poster) and
  the run-of-nights rule. 445 tests.
- User restored Meta access the same evening; one test call and a refresh worked (usage 0%).
- Posters panel "Save all to Photos" / "Download all": the saved posters are fetched as files when the panel
  opens (iOS only opens the share sheet straight from a tap). Phones (`pointer: coarse`) get `navigator.share`,
  whose "Save N Images" goes to Photos (an `<a download>` on iOS lands in Files); computers get one download each.
  Needs HTTPS, which the tunnel gives; posters aren't on the static snapshot.
- Duplicate posters: of 276 saved entries across ideas, 6 were byte-identical (mostly both nights of a run) and more
  were the same artwork re-sized (venue site vs Instagram). Added Pillow and `_merge_copies` (see gotchas); on the
  live ideas 12 entries fold into others (all 7 distinct pairs checked by eye) and 2 black video covers stop
  counting as saved. Download all skips the copies. 446 tests.

## 2026-11-06

- "What to post" cards had no "Facts & draft" button for 38 of 138 ideas: the view loaded `/api/alerts` (vinyl left
  out, newest 100 only) and the button needs the idea. It now asks for `kind=any&limit=1000`. Vinyl story drafts
  ("Research & write draft") were only reachable from the Vinyl tab before.

## 2026-11-24

- User asked for many more recap videos (genre by week/month, multi-date runs, first half of a month, holiday
  weeks, after-show plans, underrated shows...) in their own section, with the important/in-niche ones still on
  What to post. Built on `feature/recaps`: `tracker/recaps.py` (21 types × date windows), a Recaps tab (the queue
  view with `section=recaps`, a type filter, 40 cards a page), cards load only the ideas on screen
  (`/api/alerts?ids=`). First live pass: 150 recaps; 3 drafted with Haiku as a check (afterparty, underrated
  month, Hip-Hop Dec 1–15), no fact warnings. Guide now asks for full dates in long lists (a month draft said
  only "Friday... Saturday...").
- Four tests had gone stale with the calendar (see gotchas "Tests and the clock"); fixed by passing `now` down.
  451 tests.

## 2026-12-15

- Concert archive step 1 on `feature/concert-archive` (see archive.md): `scripts/mac/export_manifest.py`
  (osxphotos, metadata only), `tracker/archive.py` (ingest, group into shows, setlist.fm candidates, confirm with
  opener/headliner splits, skip), tables `shows`, `show_acts`, `media`, `SetlistFmClient.setlists_on`.
  14 tests in `tests/test_archive.py`. Not wired into `run.py` or the dashboard yet (CLI only).
- First run against the real Photos library (metadata only, Mac). Fixes from it: album names matched loosely
  (trailing space), same-night merge of drifted clusters (median positions), tiny shows listed last. New
  `tracker/archive_list.py`: the user's own show list lined up with the footage's nights (festival anchors,
  `confirm --from-list`). Real artist names in the step-1 tests/docstring swapped for invented ones. 22 archive
  tests pass; the full suite on the Mac has the same 7 failures as `main` (time/OS-specific, not archive).
- Caption-on-clip (P1.5): `tracker/archive_ideas.py` (anniversary / returning artist / daily throwback, captions as
  angles, templated drafts), `tracker/tiktok_import.py`, archive pillar in the queue and dashboard ("My footage"),
  archive kept out of the showcase. Checked on real data in a scratch DB and in the dashboard; 9 new tests.
- Matching on the real footage: 60 shows, 92 setlist.fm calls. New in `archive_list.py`: a night whose setlist.fm
  candidates name an act from one list block is pinned to it (longest in-order chain), which leaves every listed
  night with exactly one block. Recaps (`feature/recaps`, which the PC was running) merged to `main` by
  fast-forward with the user's OK; `main` merged into the archive branch (9 conflicts, both kinds kept). The PC's
  live checkout switched to `feature/concert-archive` (DB backed up to `data/tracker.pre-archive.db`, dashboard
  rebuilt, API task restarted), the archive ingested and matched there, TikTok export imported (161 posts).
  Mac → PC over Tailscale + Windows OpenSSH (key auth, firewall limited to the tailnet). Nothing confirmed yet.

## 2026-12-16

- New direction from the user's handoff brief: clip-first "Post from Archive". Selection fixes in
  `archive_ideas.py` (trims kept, scored before the cut, no wrong-artist fallback, pitches aren't posts, notes
  private, "today" only on the day, no "best performance", "tour" only when known). New `tracker/clips.py`
  (renditions, moments, daily picks, actions with undo, ffmpeg previews/exports), 7 API routes, Post from Archive
  tab. Demo on a synthetic 65 s portrait video in a scratch DB at phone width: it plays on open, loops
  24.5-40.2 s, the saved clip is 15.70 s, H.264/AAC 720x1280, no location tag, first frame = source at 24.5 s;
  Posted + Undo recorded. 13 new tests; full suite 501 passed, the same 3 failures as `main`. Not yet: the Mac
  export script, ffmpeg on the PC, iCloud/edited retrieval, iPhone timing, analysis.
- Step 2 on real footage: ffmpeg on the PC (the user OK'd it), `scripts/mac/export_clips.py` (first run handed
  osxphotos a filename without ".mov", so every file was dropped; fixed). 3 files from 2 iCloud videos (one edited)
  copied to the PC (117 MB in 4 min over a Tailscale relay) and imported: portrait 1080x1920 HLG HDR, verified
  facts on the cards, preview range requests 206. A first software cut took 61 s; Quick Sync and pre-cutting
  bring it to instant for the suggested range and about 9 s for a new one. An edit now beats its original even
  when the video is also a trim. Still to do: an iCloud download from this session (VS Code needs Photos access).
- Pilot (20 videos from iCloud via the user's Terminal: VS Code can't get macOS Photos access, it doesn't declare it)
  imported on the PC. Exports now copy the original stream for a whole clip and match the source bitrate for a cut
  (first exports were half the bitrate and soft); HDR previews tonemapped after downscaling (long ones overran).
  The user's phone test: share sheet "Save Video" straight to Photos, colours right.
- One-tap artist on cards (`media.act_artist`, kept by name), `tracker/analysis.py` (contract + local-audio:
  band energies, since phone limiters flatten loudness), `tracker/clip_copy.py` (~30 on-screen lines, 6 angles),
  long recordings rank up (user: they're songs they love). Gemini provider (`tracker/gemini.py`, opt-in, stripped
  previews only, $2 cap): all 23 pilot renditions for $0.30 on gemini-3.8-flash; it finds countdowns, drops,
  singalongs and pyro that audio-only analysis can't. Models overshoot the end by up to 0.6 s: trimmed now.
- "Probably not shows" in My shows show their items (`scripts/mac/export_thumbs.py`: Photos' local thumbnails).
- Song ID test (ShazamIO, unofficial, audio-only 12 s snippets, not in the repo): 9/20 recognised, 8 consistent
  with the night's setlist or bill; one fan re-upload caught by the bill check. Not built yet: the user to choose
  ShazamIO vs ACRCloud.
- Built song ID (`tracker/songid.py`, ShazamIO on the PC, optional, not in requirements.txt) and clip-written
  captions (`tracker/clip_writer.py`, text-only Gemini). Song ID needed coverage, not aim: one snippet on each
  analysed moment found 4/23, three spread 5/23, about one per 10 s (max 6) 8/23, all agreeing with the night's
  setlist or bill; a fan re-upload was rejected. Misses: clips of 12 s or less (one snippet) and crowd-heavy audio.
  Clip captions: 179 lines for 26 moments, 3 dropped by the checks, $0.14. Paid total so far $0.44 of the $2 cap.
- Mac → PC transfers: Tailscale had been relaying (DERP, about 0.5 MB/s). Both ends have easy NAT and UDP (PC
  router: UPnP), and the PC firewall already allows Tailscale. A few pings were enough for it to go direct:
  100 MB took 57 s (about 14 Mbps), with 4 parallel copies no faster. The tunnel between the two networks is the
  limit, not SSH or the disks (Mac uplink 43 Mbps, PC downlink 84 Mbps). NordVPN is installed on the PC but isn't
  the default route. `scripts/mac/send_to_pc.sh` pings until the path is direct, then copies and imports.

- Song box autofill: that night's setlist first, then Deezer (keyless; its `artist:"..."` filter returns nothing,
  so the artist's name goes in the query and results are filtered by artist). Picking a song by an act on the bill
  says who's in the clip. "(feat. ...)" stripped from titles.

## 2026-12-17

- Batch 2: 100 videos (114 files with edits) from the 11 confirmed nights, 13 GB. Copy dropped once when the Mac
  slept: `send_to_pc.sh` is now resumable (sends only files the PC lacks at the same size), keeps the Mac awake and
  retries. Direct Tailscale reached 42 Mbps (the Mac's uplink), the relay about 11 Mbps; after sleep it can stay
  relayed for a while. Song ID: 102 suggested (Shazam 72, ACRCloud 60, about 300 trial requests). Gemini: 112 of
  114 analysed for $1.60 (2 kept returning ranges past the end of the video: they keep local moments), clip lines
  $0.68. Paid total $2.87; cap raised to $5 in the PC's .env.
- One-command batches: `scripts/mac/batch.sh [N]` (Terminal) → `tracker.clip_batch pick` on the PC → export →
  `send_to_pc.sh` → `clip_batch start` (detached on the PC: an SSH drop mid-import otherwise loses the output, and
  this morning SSH dropped repeatedly) → the Mac's copy deleted when every file is in. Batch copies on the PC are
  deleted only when the media folder has the same file (checksum on record, size on disk).
- Disk: pre-cutting every moment (including ones a later Gemini analysis replaced) took 16.9 GB, more than the
  sources (14.9 GB). Pre-cuts are now only for the moments cards show, and `clip_batch tidy` (also run after each
  batch) deletes replaced cuts older than 2 days: freed 12 GB. PC 24 GB free, Mac 43 GB.
- Batch 3: 100 videos, all imported and analysed (Gemini $1.06, lines $0.60; paid total $4.53, cap raised to $10).
  Song ID suggested 96/100 (Shazam 40, ACRCloud 56 of Shazam's 60 misses).
- ACRCloud: the first trial is nearly used up. Song ID now takes several accounts (ACRCLOUD_*, then ACR_HOST1/
  ACR_ACCESS1/ACR_SECRET1, ACR_HOST2...: trials of people helping with the project) and moves to the next when
  ACRCloud answers 3001/3003/3014. When none are left it stops without recording "no song", so those videos can
  be tried again later (before, a used-up key silently marked every remaining video as a miss).

## 2026-12-18 — Post from Archive: trim timeline, save progress, other artists; PC disk full

- Batch 4 failed overnight: the PC's C: was full (0.24 GB free). Cached cuts had grown back to 14.7 GB: every batch
  pre-cut ~110 moments at the source's bitrate (7-11 GB). Batches no longer pre-cut; cuts are made on demand (a
  background job the card polls for a progress bar + ETA) and the cache is capped at 3 GB, oldest first
  (ARCHIVE_EXPORT_CACHE_GB). A batch checks free space before copying (size + 3 GB) and clears old cuts first.
  The batch log now ends with its FAILED line (the traceback used to follow it, so the Mac's watcher never saw it).
- Card: one touch timeline (playhead + start/end handles; top of the bar = playhead, lower = nearest handle;
  zoomed around the range for long recordings), ±0.1 s steps, play button, 🎲 for on-screen text / description,
  songs by other artists (cover / feature / guest: captions say so; a guest joins the clip's artists), "+ Artist".
  Checked in WebKit at 402x874 with touch: no sideways scroll, no tap target under 40 px.
- Under load (the batch's previews at 100% CPU) one cut fell back to software HEVC and took minutes; Quick Sync
  itself works from the API. The fallback reason is now in the job's notes, the save toast and logs/api.log.

## 2026-12-18 — Song insights for captions

- `tracker/song_insights.py`: facts about a clip's confirmed song, cached in `song_insights`, read by cards without
  network: first release + album (MusicBrainz recordings), Grammys won / nominated (Wikidata), biggest vs
  underrated (Deezer top 50), first time / rare / back after N shows on the tour (setlist.fm tour setlists),
  opened / closed the set (the stored setlist). Lines lead the card's list, `why` names the source; descriptions
  too; the clip writer gets them as verified facts. Looked up after you confirm or name a song (background),
  in each batch, or `python -m tracker.song_insights backfill`. A failed source is retried after a day.
- 15 confirmed songs so far; 14 have insights. Tour insights wait on a setlist.fm key on the PC (only the Mac has
  one). Stream counts: no free source (Spotify's API only has 0-100 popularity).

## 2026-12-18 — Batches 4 and 5

- Batch 4: 68 new (after the disk-full fix). Batch 5: 54 new; its first import hit 'database is locked' (the 3:30 PM
  pipeline held the db > 30 s), so batches now connect with LOCK_WAIT_SECONDS = 600. Gemini total $7.01 of $10.
- Only 12 short clips (5-9 s, 2 nights) are left on confirmed nights: more need confirming in My shows.
- Song insights: setlist.fm key now on the PC; tour lines live, plus 'played it at all N shows' for staples.
- 2026-12-18 night: batch 6 stopped on WinError 1392 (NTFS index corruption on C:, first logged 9:01 PM; SSD healthy).
  Repair-Volume -SpotFix said 'Failed'; 'echo Y| chkdsk C: /spotfix' scheduled it, a restart fixed it (C: Healthy).
  All services came back; Tailscale took ~1 h to reconnect after boot. Archive files all readable, db quick_check ok.

## 2026-12-19 to 21 — Batches 6-10

- Batches 6-10 added 121 + 88 + 76 + 57 + 99 = 441 videos (~880 total); Gemini $16.23 of $40. 1,097 left (99 GB).
- Batch 7 stalled for hours: with --download every export went through PhotoKit, which returned nothing for many
  files already on the Mac. export_clips now copies local files directly and uses PhotoKit only for iCloud-only ones.
- Batch 10 kept one file: a 4K 120 fps slow-motion video timed out making its preview (the 'HDR tonemap
  unavailable' warning was really the first attempt timing out). Previews now drop to 30 fps first and the
  timeout scales with frame rate. Re-ran the batch on the PC (clip_batch start) for that file; it reports the
  already-pruned files as 'file missing', which is harmless.
- Gemini still skips 1-5 videos a batch for timestamps past the end of the video ('bad range').

## 2026-12-22 — Video angles and queue search

- Started `feature/video-angles` at the updated archive branch. Eight formats use stored listings, sale windows,
  release catalogs and verified release stories. The angle key fingerprints the preview so stale selections fail.
  Existing drafts retain the full alert snapshot for change detection. Archive captions skip model startup.
- What to post and Recaps search the full listings and filter by topic, status and video format. A single picker
  shows the opening line, script, filming cue, overlays and available links. Added inline take editing, spoken
  length and copy, and source links on music stories. A canceled draft edit restores the saved text.
- The public showcase cleaner now removes queue notes, instructions, trend matches and their score explanations.
  This applies to future exports. The live site was neither inspected nor updated.
- Verified using synthetic data, Python tests, live and static dashboard builds and a local jsdom interaction
  check. Installed ffmpeg and ffprobe in the ignored test environment. Fixed two tests that depended on a
  running local model or the wall clock.

## 2026-12-22 — Follow-up creator tools

- Added four weekly series, episode planning in the queue, optional recurring closers, series attribution on
  draft selection and post logging, and performance comparisons with separate sample counts per metric.
- Added idea-specific reading and matching recordings in the live editor. Clip matches reuse existing analysis
  and never create a daily batch. Private analytics groups and the research endpoint stay off static exports.
- Verified the four RSS feeds against their robots files and ingested them into an in-memory database.
  Added tests with invented stories, synthetic clips and sample posts. Verified dashboard interactions in jsdom.

## 2026-12-22 — Archive and video angles on main

- Squash-merged `feature/concert-archive`, then cherry-picked the `feature/video-angles` commits, so the old commit
  with real names stays out of `main`. Resulting tree matched the tested branch; 552 tests and both builds passed.
- The user switched the PC to `main`; both branches were then deleted locally and on GitHub.

## 2026-12-22 — Gemini times as minutes:seconds

- The 'bad range' failures weren't overshoots: asked for milliseconds, Gemini sometimes wrote 1:17 as 117000. All 11
  fit that reading, so trimming to the end would have kept the wrong part. It now answers M:SS.s and `gemini._ms`
  converts. All 11 reran fine ($0.31) and have clip lines. Spend ~$18 of $40.
- The same slip can land inside a long video unnoticed: 26 stored videos fit the pattern and were redone ($1.09):
  5 had clearly been misread. 2 got no moments this time and kept their old ones (546, 551). The old rows are in
  data/archive/moments-backup-*.json on the PC. PROMPT_VERSION stays 1: raising it would pay for every video again.
- Open: research feed articles (WXPN, Song Exploder) also reach `stories.py`, so they can count as a second source.
- Open: `gemini.PRICE_IN/OUT` double on 2027-01-01; set GEMINI_PRICE_IN_PER_M / _OUT_ then or the cap undercounts.

## 2026-12-23 — My edits

- The user's own cuts (often already posted) are worth reusing. `clips.edited_media`: edited in Photos, or a shorter copy
  saved from a longer original; exact copies don't count. 259 in the concert album, 110 on the PC.
- Post from Archive has a My edits tab (`clips.edits`): whole cut by default, includes ones Gemini rejected, stays after
  posting. `clip_batch.pick` takes the user's cuts first: the 149 missing are the next two batches (the first is 5.3 GB).
- `scripts/mac/edits_album.py` adds them to a Photos album (Terminal only: this app has no Photos access). Untested on
  the real library until the user runs it.
- Not covered: edits outside the concert album, and which ones were already posted (no link from a post to its video).
- Merged and live the same night. Then `post_match.py` (which TikTok a cut probably was) and `catalog_export.py` (a file
  for another AI agent). First matching rule (same artist, similar length) looked good, 51 matches, but wrong lengths
  still gave 32: coincidence. Only cuts posted within 7 days of filming beat chance: 13 'probably' (1.7 by chance), 17
  'might' (5.8). Matching post thumbnails to frames would be better, but it means contacting TikTok: ask first.
- 1,843 of 2,066 videos have no confirmed artist (nights with several acts and no split).

## 2026-12-23 — Posts found in the videos themselves

- The user's TikTok backup (.zip: 164 videos and a CSV) made matching by content possible. `post_videos.py` lines up sound
  landmarks (numpy, new in requirements), then checks the picture at that point. 44 posts found among 978 recordings, 28
  of them in a cut the user made. Many are throwbacks posted up to 3 years later, which the 7-day guess can't see.
- Sound alone isn't enough: another angle of the same song, or the same backing track on another night, scored up to 156.
  The picture tells them apart (0.24 at most, true ones 0.50 or more).
- Picture-only search (2 frames a second, 78 unfound posts, recordings from the week before each) found just 2 more, so it
  isn't in the code. Those 2 were checked by eye and go into `post_videos` with sound = 0; `match --again` keeps them.
- It grades the guesses too: of 10 'probably' that could be checked, 8 held up; 8 of 8 'might' did. A guess is now dropped
  when the post is found in another video.
- `clip_batch` runs the matching after each batch, comparing only new files. Cards say Posted / Part of this was posted.

## 2026-12-23 — Post matching and library search on main

- `feature/post-videos` and `feature/find-footage` fast-forwarded to `main`, deployed to the PC, branches deleted.
- `scripts/mac/find_footage.py` searches the whole Photos library around each show, not just the concert album. The results
  and the enriched export are private (`data/archive/find/`, `data/archive/concert_edits_v2.json`, both git-ignored).
- Festival set times found on the web can be outdated: check them against a song recognised on that stage.
- Shazam limits the PC's address after a few hundred quick samples. Use ACRCloud for one-off checks and leave Shazam for batches.
- First run on the PC: 164 post videos against 1,078 recordings, 68 posts found (44 as before, 24 more in batch 12), plus the 2 found by eye.

## 2026-12-23 — Setlist predictor on What to post

- `tracker/setlist_ideas.py`: likely songs and songs worth hoping for, on concert cards. How each is judged and the
  backtest are in decisions.md. API: GET/POST `/api/alerts/{id}/setlist`, POST `.../setlist/draft`.
- Looked at with three real artists of different sizes and in the browser at desktop and phone width: lookups took 4-77 s.
- Found on the way: Last.fm answers "Pro Required" to every method now, so discovery.py's related artists and tags get
  nothing. Fixed 2026-12-24, below.

## 2026-12-24 — Batch chain finished; setlist predictor merged

- Batches 11 to 15: 498 videos, 0 import failures, $25.07 spent of $40. 22 new post matches. Batch 15 is incomplete (status.md).
- `feature/setlist-predictor` fast-forwarded to `main`. Not deployed: the Mac was asleep on battery and SSH kept dropping.
- `clip_batch` counts a 429 as an ordinary failure and carries on through every video. It should stop and say so, like the budget does.

## 2026-12-24 — Deployed the predictor; Discover reads Last.fm and Deezer

- PC on `main` with the setlist predictor. Gemini's 429 was Google's own monthly project spend cap (AI Studio), not ours; the user
  raised it and batch 15's missing videos were redone.
- The user bought Last.fm Pro after a Deezer-only version was built. `feature/deezer-discovery` now uses both (decisions.md). Real run
  on a copy of the database: 150 candidates in 55 s, most named by both sources.
- After deploying, run `discovery.refresh(conn, force=True)` once: the last refresh (2026-12-19) got nothing from Last.fm.

## 2026-12-24 — Setlist hopes from Last.fm play counts

- `feature/lastfm-hopes`: one more call per artist (`artist.getTopTracks`, 1000 songs). Songs fans ask for now rank first more
  often, since both signals agree. Merged and deployed the same day; the PC's `live_catalog` rows were
  cleared so no artist keeps ListenBrainz counts from the cache.

## 2026-12-26 — Full-screen feed for Post from Archive

- `feature/archive-scroll`: `clips.feed` / `feed_cards`, `/api/archive/feed`, `ScrollFeed.tsx`. The regular `Card` is the edit panel.
- Checked with made-up clips in Chromium (phone and desktop width) and in WebKit with an 1,100-clip feed. Not yet tried on a real iPhone.
- The user asked to be reminded to add storage to the mini PC (598 videos wait on it).
- Reviewed by three models separately (Astra, Opus, Helium). Fixed: an import circle between `PostView` and `ScrollFeed`, stale Saved state
  after re-saving or undoing, sound on the third video, quick and failed swipes, slow "Not this", posted clips returning after a
  newer analysis, captions changing after a reload, a finished video lost by closing the panel, focus. Not done: `viewport-fit=cover`
  (without it Safari already keeps the page inside the safe area).

## 2026-12-26 — Fixes from the whole-site review

- `fix/site-review` (on top of `feature/archive-scroll`), from the same three models reviewing the rest of the site. Each finding was
  checked against the code first.
- Pipeline: cancelled and postponed shows leave every "go see this" idea (`detectors.retire_cancelled`); a failed run is rolled back and
  its new shows are raised by the next run; sale windows say which show they're for; two programs can migrate the database at once.
- Dashboard: Events and Alerts no longer stop at 300 / 100 rows; editing a draft saves only the fields you changed; a failure no view
  handles shows in a bar at the bottom; double taps save once; slow older answers are ignored (`dashboard/src/hooks.ts`); phone layout.
- Left alone: a same-day double show shares one setlist prediction (rare); the tab buttons still take four rows on a phone (the user's call).

## 2026-12-26 — Merged; showcase privacy finished

- Merged the feed, the site review fixes and the showcase fix, and deployed them. A security check on the merge found the showcase still
  gave listening away through `lane`, `feedback`, `coverage`, the seen-live points and wording. Checking the real export also found
  artist tags on news, a source per watchlist artist's channel, and stories and roundups made only of watchlist artists. All closed.

## 2026-12-26 — Small-copy batches

- The PC is short of space and Gemini's price doubles on 2027-01-01. Playbook's free plan was considered (100 GB or 300 files, 10 GB per
  download session) and skipped: iCloud already has every video. All 598 waiting ones are marked as in iCloud.
- Trial: 5 videos, 11 cents, 2.3 GB, about 30 minutes; one fetched back with the same checksum and cut in 11 s. Merged to `main`.

## 2026-12-28 — Small-copy batches finished

- All 598 waiting videos are imported: 594 set aside, one fetched back in full, three kept whole because Gemini gave no usable answer
  (four or five tries each; times past the end of a 15.6 s video each time). Total Gemini spend $33.30.
