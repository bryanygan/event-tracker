# Decisions and why

Each entry: the decision, the reason, and what was rejected. Dated so you can tell what's stale.

## Architecture

**The LLM writes, it never fetches or decides facts.** (brief requirement)
Fetchers → SQLite → rule-based detectors → LLM only turns an alert's `facts` JSON into hook/script/caption/
hashtags. Detectors pre-format every fact ("Sat, Oct 24", "8:00 PM", "Thu, Oct 22 at 10:00 AM ET") so the model
never does date math.

**On-screen text is built in Python, not by the model** (`llm.onscreen_lines`). Dates/venues on screen are
what viewers screenshot, so they must be exact.

**`check_facts` is a tripwire, not a guarantee.** Flags dates/times/prices/numbers not in facts, "code XXXX"
patterns, and `[Placeholder]` leaks. Shown as ⚠ in the dashboard. Bare numbers are compared against the
facts plus a derived `show_count` (the model naturally says "3 shows").

**Python + SQLite + FastAPI + React/TS (Vite).** Matches the user's stack. FastAPI also serves the built React
app: one process, one port. SQLite in WAL mode so the dashboard reads while a run writes.

**Ports:** dashboard 127.0.0.1:8765 (localhost only). Homebridge UI is 8581. The user's slideshow project
serves 0.0.0.0:8000. Vite dev server 5173 proxies `/api` to 8765.

## Data

**Ticketmaster radius search, not a venue list.** City Hall (39.9526,-75.1652), 30 mi, `classificationName=music`,
240 days ahead. Real volume (2026-10-21): ~500 events = 3 API calls. Window-splitting exists for the
1000-result deep-paging cap but hasn't been needed yet for music alone.

**Only the TM consumer key is used** (sent as `apikey`). User stores consumer key + secret
(`TICKETMASTER_CONSUMER_KEY/SECRET`); config also accepts legacy `TICKETMASTER_API_KEY`.

**First successful run is a baseline.** Stores everything, logs no "new" changes. Otherwise day one would flag
~500 "just announced" shows. Consequence: `new_tour` alerts only appear from the second real fetch onward.

**Popularity from Deezer, not Spotify** (2026-10-21). Spotify Web API for this (development-mode) app returns
artist objects with only `external_urls, href, id, images, name, type, uri`: no popularity, followers, or genres;
`/artists/{id}/top-tracks` returns 403. Deezer `GET https://api.deezer.com/search/artist?q=` returns `nb_fan`
with no key. Mapped `popularity = clamp(20*(log10(fans)-2), 0, 100)` (100 fans→0, 10k→40, 1M→80, 10M→100).
Deezer undercounts some US acts (Zach Bryan 125K vs Olivia Rodrigo 1.8M), so it's 50% of the score, not 100%.
Exact case-insensitive name match, highest `nb_fan` wins. Rejected: Last.fm (needs another key; still a good
future second signal). `spotify.py` was deleted; it's in git history (`09e41b9`) if ever needed.

**Genres come from Ticketmaster classifications.** "Other"/"Undefined" are stored as NULL.

**Venue tiers are hand-maintained** in `config.VENUE_TIERS`, substring match, first match wins (specific names
before generic, e.g. "td pavilion" before "mann"). Real TM names differ from common names:
"The Met Presented by Highmark", "Skyline Stage at Highmark Mann", "Xfinity Mobile Arena" (formerly Wells Fargo
Center; both keys kept). Unknown venues get `DEFAULT_VENUE_TIER = 20`.

**Event names are cleaned** (`ticketmaster.clean_event_name`): strips "(21+ Event)", "(21 and Over)", "(18+)",
"- All Ages (under 16 with adult)", NBSPs. Deliberately keeps things like "(30th Anniversary)".

**Sixers from the Ticketmaster basketball feed, filtered to `SPORTS_TEAMS`** (2026-10-21). The feed also has
Villanova, Delaware Blue Coats, NCAA women's championship, Big 5 Classic; the user asked for the Sixers, so only
home games of listed teams are kept (TM lists the home team first). Music and sports raw events go into ONE
`upsert_events` call, because the store marks anything missing from the batch as "removed". No prices or
presales exist on regular-season games. Games score `SPORTS_BASE_SCORE` + marquee opponent + weekend (Deezer
fans are meaningless for a team; Deezer and setlist.fm skip `segment='Sports'`).

**Philly history from setlist.fm** (2026-10-21). Per artist: `search/setlists?artistMbid=…&cityName=Philadelphia`
(whole Philly history in one call; the fuzzy city match includes Camden/Chester) plus page 1 of the artist's
setlists (recent suburban venues), all filtered by venue coords within `RADIUS_MILES`; newest past hit wins.
The first version paged the last 100 setlists, which reached only ~18 months back for heavy tourers (found 20/40;
the new way found 90/100). Only a *found* show is used: crowd-sourced data, so "none found" never becomes
"first time ever". `COMEBACK_MIN_YEARS = 3` (2-year gaps made weak hooks: "since 2024"). Comebacks get
`COMEBACK_BONUS`, a "Back after N years:" title, a script line, an on-screen line, a caption line crediting
setlist.fm (their API terms ask for credit), and a "Verify" warning on the draft. Up to 100 artists/run,
cached 30 days, ~3 calls/artist (limit 1,440/day).

**Multi-act last shows are labeled** (2026-10-21, after the user confirmed Calvin Harris's "last Philly show" was
Q102 Jingle Ball 2018, a 15-act radio show). setlist.fm has no festival flag, so we count setlists at that
venue+date (`search/setlists?venueId&date`, 1 call): Jingle Ball 9, Made in America 16, a normal concert ~3.
`MULTI_ACT_MIN = 5`. Such comebacks still count (they haven't played Philly since), but scripts add "Last time
was a 9-act lineup at <venue>" and captions say "(a 9-act lineup, per setlist.fm)", so viewers don't assume it
was their own concert.

**Venue calendars, not ticket-seller integrations** (2026-10-21). AXS/DICE/Tixr have no public APIs and
scraping their sites likely breaks their terms; venues' own pages carry schema.org Event JSON-LD (generated by
Tixr/DICE), robots.txt allows us, and it's one request per venue per run. Rules: Ticketmaster's copy wins on
duplicates (same date + venue + overlapping name words); a venue's first read is a baseline (no "new");
a failed venue's shows are protected from "removed" and it shows up in the dashboard's source warning
(`source_runs` table → `/api/summary.source_problems`); `--from-cache` never fetches venue sites. Shows get no
genre and no presales, so they mainly feed weekend roundups, new-show alerts (only if notable) and history.
The user said small-venue shows rarely get TikTok traction but are worth having for niche/notable artists,
so they score through the normal formula (small venue tier + Deezer) and rarely alert.

**Niche boost from the user's own listening** (2026-10-21). The user covers rap, hyperpop, pop, R&B, EDM,
bedroom/indie pop (open to anything notable) and asked to use their ttspotslideshow history. `tracker/listening.py`
reads its `plays.db` read-only (`LISTENING_DB` in .env): plays in the last 2 years → +20/+12/+6 at 200/50/10
plays, +5 for the genre lane (TM genre or the slideshow's `artist_genres.primary_bucket`, which also gives
venue-calendar shows a genre). 25+ plays = "in your rotation": new-show and presale alerts bypass the score bars
and get a 🎧 title prefix. **Privacy (public repo):** no listening data in code, notes or tests (fake DB in tests);
`your_plays` lives in alert facts for the dashboard but `_prompt_facts` strips it, so drafts never mention it.

## Detectors

**Presale alerts: one per artist** (2026-10-21). Real shows have 4–5 windows (Citi, Live Nation, venue,
"Ticketmaster Presale", VIP, general). First version made one alert per window → 47 alerts. Now: triggered if any
window opens within 72h; facts list all future windows (`all_sales`). VIP/package/hospitality/suite/parking
windows are ignored. `PRESALE_MIN_SCORE = 45`. Dedupe key `sale:<artist_id>:<first show date>`.

**Weekend roundup is created from Wednesday on**, max 2 picks per genre, needs ≥3 shows. Key `weekend:<friday>`.

**Stacked month ignores the current month after the 15th** ("October is stacked" on Oct 21 is useless).
Counts one entry per artist; notable = score ≥ 50.

**Alerts are deduped by `key` (UNIQUE)**: re-runs never re-raise the same alert.

## LLM

**qwen2.5:3b** (2026-10-21). On the Intel N95 (CPU only): ~6.5 tok/s, ~40–70 s per draft. Compared head to head
with llama3.2:3b on identical facts: llama copied the prompt examples nearly verbatim (including the subjective
"or X if you want something smaller") and invented a `[link]`; qwen adapted the examples. llama3.2:1b
(pre-installed) wasn't seriously considered: too weak for hooks.

**Prompt = rules + one example per format with [placeholders].** Examples improved hooks a lot over rules
alone. Placeholders are deliberate: if the model copies one, it's visible. `fill_placeholders` replaces
`[key]` when `key` is a real top-level fact (e.g. `[sale_opens]`); others (`[Artist]`) are left and flagged.

**Post-processing over prompting for formatting.** The model ignored "no hashtags/emoji in spoken text", so
`spoken()` strips them from hook/script. Hashtags are normalized and `#philly` is forced in.

**Ollama structured output** (`format` = JSON schema) for reliable parsing. `keep_alive: 2m`.

**Presale and status-change drafts are templated** (2026-10-21, user chose this over a 7B model or hand-editing).
`tracker/templates.py` writes the voiceover script *and* the caption from facts; the LLM writes only the hook and
hashtags. Reason: in real drafts the 3B model paired the wrong time with the wrong sale ("show opens Friday" for a
Thursday presale; "Eagles Presale" read as an Eagles show), which `check_facts` can't catch because every token is
in the facts. Captions were templated too (a step beyond the original "LLM does hook + caption" plan) because the
model's captions either pasted the whole script or had the same pairing errors. A flagged hook falls back to
`templates.fallback_hook`. Scripts use spoken dates ("Thursday, October 22 at 10 AM Eastern") via `speakable()`;
`check_facts` still matches them. Wording varies per artist (hash-picked opener/closer/CTA). Weekend,
stacked-month and new-tour drafts are still fully LLM-written.

**Max 8 drafts per run**, highest-score alerts first (~10 min of CPU).

**Ollama is started on demand and stopped after** (`llm.ollama_session`). The user had disabled Ollama's
auto-start (`Startup\Ollama.lnk.disabled`), so we don't keep ~2.5 GB in RAM next to Homebridge. If Ollama is
already running, it's left alone.

## Operations

**Cloudflare Pages = read-only snapshot behind Cloudflare Access** (2026-10-21, user's choice over an
interactive tunnel or a public site). The same React app is built with `VITE_STATIC=1`
(`npm run build:static` → `dashboard/dist-static`) and reads `data/*.json` instead of the API; edit controls are
compiled out. `tracker/publish.py` exports the JSON (by calling the API's own endpoint functions, so it's the
same data) into `data/site/`, then runs `wrangler pages deploy` (pinned wrangler 4.148.0, a devDependency of
`dashboard/`). Runs at the end of every pipeline run and from a "Publish snapshot" button. **Guardrail:** before
uploading it GETs `https://<project>.pages.dev/` and refuses unless the answer is a redirect to
`*.cloudflareaccess.com` (`PAGES_ALLOW_PUBLIC=1` overrides). `_headers` adds noindex/no-referrer/DENY framing;
`robots.txt` disallows all. `tests/conftest.py` blanks all Cloudflare config so tests can never deploy.

**Twice-daily schedule (6:30 AM, 4:30 PM).** Presales/on-sales mostly open 10 AM local Tue–Fri; with a 72h
window that gives ≥1 day notice. Tasks run windowless (`pythonw`), Priority 7 (below normal), only while the user
is logged on (Interactive), `MultipleInstances IgnoreNew`, `StartWhenAvailable`.

**One background job at a time in the API** (`_job_lock`) so two LLM generations never run at once on the N95.

**Per-request DB connections, always closed** (`api.get_db` dependency). Open SQLite handles lock the file on
Windows, which blocked rebuilding the DB.

## Creator features (2026-10-21, from creator-roadmap.md)

**Alerts are the "content opportunities".** The roadmap proposed a separate `content_opportunities` table. An
alert already is one video idea (stable key, format, grouped events, facts), so a parallel table would only add
syncing. Added instead: `alerts.event_ids/post_by/expires_at` (set by detectors from data), user state
(`shortlisted`, `snoozed_until`, `note`), and `tracker/opportunities.py`, which computes the score, reasons,
caveats and workflow stage on every request (nothing derived is stored, so it can't go stale). Stage is derived
from alert/draft/post state; existing alert and draft statuses are unchanged.

**Opportunity score is separate from notability and labelled experimental.** Weights 25/25/20/15/10/5 from the
roadmap (`config.OPPORTUNITY_WEIGHTS`, versioned by `OPPORTUNITY_RULES_VERSION`). Unknown components are left out
and their weight redistributed; `coverage` shows how much was known. Search demand has no source, so it's always
unknown (shown once in the queue header, not on each card). Bands 80/65 were set from the first real queue: at
70/50, 14 of 21 ideas were "strong" because presale alerts are always <72h out and max the timing component.
Each logged post saves the evaluation at posting time (`posts.opportunity_snapshot`) for later calibration.

**Alert facts refresh; drafts don't.** `save_alerts` used INSERT OR IGNORE, so a Wednesday weekend roundup never
saw later changes. Now re-detected alerts update facts/title/score (old version → `alert_history`), except
dismissed alerts and alerts with a logged post. Each draft stores the facts it was written from; the dashboard
shows `facts_diff` against the current facts. Re-drafting is the user's call (LLM time). `hours_until_open` and
`your_plays` are volatile and ignored; None and missing keys count as equal.

**Posts and metrics are typed in by hand.** No TikTok API or scraping. Comparisons use the snapshot nearest
24h (18–36h) / 7d (5–10d), medians, per-1k-view rates, and mark groups under `ANALYTICS_MIN_POSTS` (3) as too
few. Unrecorded metrics are NULL, never 0.

**Angles are deterministic (P0-06).** `tracker/angles.py` builds 2–4 framings per idea (news / fan / utility, plus
comeback when setlist.fm supports it) with hook, brief, video style and CTA, from facts only. All hooks pass
`check_facts` (tested against every real alert). Picking an angle on a templated format makes a complete draft
with no model call; on LLM formats the hook is fixed and the angle goes into the prompt. Hooks avoid claims the
facts can't time-check: "How to get X tickets", not "X tickets go on sale Friday" (facts have no year, so a past
on-sale can't be detected). Opinion angles ("I'd pick this over…") are left to the creator.

## Web context (2026-10-22, user approved; `tracker/context.py`)

- **Perplexity, not Gemini.** Same dated prompt for 5 queue artists, checked against TM data and the web:
  Perplexity had no material errors and gives full URLs with publish dates; Gemini 3.8 Flash invented a presale
  date and called an on-sale show sold out, and its links are opaque redirects. Google's grounding terms also
  require showing results verbatim with their Search Suggestions, to the asker only. Gemini key kept, unused.
- **Reading material, never facts.** Answers are shown on the card with sources and a "check before you say it"
  label. They don't feed scores, angles, drafts or the fact checker. Only public facts go out (artist, show date,
  venue); never listening data.
- **Cost caps:** one lookup per artist reused for 7 days; 10 lookups per ET day including failures; the pipeline
  uses at most 5 of those, on "strong" single-artist ideas only; replays (`--from-cache`) and tests never call it.
  Measured ~$0.0016 per lookup → worst case ~$0.50/month.
- Single-artist formats only (presale, new_tour, status_change). Roundups and games have no single subject.

## Genres and roundup cuts (2026-10-22, roadmap P1-08 / P1-10)

- **Genre is filled at read time, never written over the listing** (`genres.fill` in `scoring.upcoming_events`):
  listing genre → else the headliner attraction's Ticketmaster genre. Every event carries `genre_source`
  (`listing` / `artist` / `tm_search`); the Events tab marks name-matched guesses with ≈.
- **Venue-calendar acts:** Ticketmaster attraction search (`/attractions.json`, music) by exact case-insensitive
  name; accepted only when exactly one attraction has that name (two = a namesake → stays unknown). Names that
  look like event titles (open mic, "... night", festival...) or are under 3 letters are never looked up.
  40 lookups per run on the run's own TM client (a run uses ~4 calls of the 1,000 budget), "none"/"ambiguous"
  cached 30 days. Real data: 18 of 40 found (45%), 4 ambiguous; most small local acts just aren't on TM.
- **Placeholder labels** (`NON_GENRES`: Undefined, Other, Miscellaneous, Music) are never a genre.
- **Picks:** weekend and stacked-month facts carry `picks` (best by notability, one per artist, ties by date then
  name) and `pick_count`. They're `DERIVED_FACTS`: a re-rank alone isn't a change, so adding them to existing alerts
  didn't mark every draft out of date. Drafting from the "picks" angle scopes the facts to the picks
  (`angles.scoped_facts`), so the script, on-screen lines and fact check only cover them.
- **Lane weekend cut** (`weekend_lane:<fri>`, kind `weekend`, facts `lane`): shows whose *genre* is in your lane
  (not your listening buckets: a guess from history isn't a fact the video can state). Needs 3+ shows; skipped
  when 80%+ of them are already in the general roundup or a stacked month. Label names every lane genre present
  (sub-genres fold into Hip-Hop / R&B / EDM / Pop). Story value 45 vs 35 for the general roundup
  (`OPPORTUNITY_RULES_VERSION` 2026-10-22.A).

## Trend notes (P1-09, 2026-10-22; `tracker/trends.py`)

- **Typed in by hand, never scraped.** Kind (search/sound/hashtag/topic/other), text, match terms, scope
  (philly/national/unknown), confidence, optional momentum/source link/notes, observed_at, expires_at
  (default `TREND_NOTE_DAYS` = 7). Validated server-side; source links must be http(s).
- **Matching is exact, not fuzzy.** A term matches when it equals (casefolded, spaces collapsed) an artist, genre,
  venue, team or opponent on the idea, or appears as a whole word in the idea's title (counts ×0.8, and the card
  says which term matched). No similarity matching, so namesakes don't pick up each other's notes by accident.
- **Search component** = best live match: confidence high/medium/low → 100/75/50, × scope philly 1.0 /
  national 0.7 / unknown 0.6. The reason text always says "National (not Philly-specific)" or "Scope unknown"
  for those. Expired notes never count; cards show them only as "+N expired". No match → "search" stays unknown
  and is left out of the score exactly as before. Rules version bumped to `2026-10-22.B`.
- Genre-level notes (e.g. "Pop") match every idea in that genre, by design; use artist terms for precise ones.
- UI: a collapsed "Trend notes (N active)" panel on "What to post" (no new tab, to keep phones uncluttered),
  pills on matching queue cards. The snapshot exports `trends.json` read-only (it's behind Cloudflare Access).

## 9:16 slides (P1-11, 2026-10-22; REMOVED 2026-11-02: the user makes talking videos and uses the show poster as the visual. History only.)

- **Python decides the words, the browser draws.** The manifest (title, one slide per show up to 8, ticket
  times for presales/new shows, CTA) is built from facts only, deterministically, and checked by
  `llm.check_facts` in tests. Drawing is client-side canvas (1080x1920), so the read-only phone snapshot can
  render and download slides too, and no image library (Pillow) or headless browser is needed on the PC.
  ttspotslideshow was read for look and feel only (dark gradients, bold white type); no code or runtime link.
- **Edits are stored, not flattened.** `slide_decks` keeps the base manifest, the facts it came from and your
  overrides (text per field, skip flag, image). A saved deck keeps showing what you saved and warns when the
  facts change (only changes that would alter a slide count). "Rebuild" keeps an edit only where the default
  it replaced is unchanged; an edit on a date that moved is dropped and listed. Show slides are keyed by
  ticket URL, so a date correction doesn't orphan edits to the artist line.
- **Rights:** no artist photos, album art or music are fetched or suggested. Images are opt-in uploads only
  (data: URLs; web links are rejected, which also avoids fetching and keeps the canvas exportable), at most 4
  per deck, each with a required credit and a rights basis (own / licensed / permission / open licence). The
  credit is drawn on the slide. setlist.fm is credited on comeback title slides.
- **Layout:** text stays out of TikTok's caption zone (bottom ~440px) and right-hand buttons; text shrinks
  before a word is ever split, and a long name with a photo shrinks the photo first. Genre picks the palette.
- **No zip download:** "Download all" saves the PNGs one by one (no new dependency). Fonts are the system
  stack, so slides look slightly different on a phone than on the PC.
- Not enforced: a request-size limit on `PUT /api/alerts/{id}/slides` (images are validated after parsing).
  The API only listens on 127.0.0.1.

## Integration review fixes (2026-10-22, after the security + QA review agents)

- **Local-only API** (`api.local_only`): non-local Host → 403 (DNS rebinding); writes with a foreign Origin or
  `Sec-Fetch-Site: cross-site` → 403 (a web page could otherwise POST /api/run, /api/publish or spend lookups);
  bodies > 12 MB or chunked → 413. `testserver` is only allowed under tests (conftest).
- Ticketmaster errors are re-raised with the API key redacted (requests puts the URL in its messages, which
  reach the log, `runs.error`, the Runs tab and the snapshot). Timestamps outside 2000–2100 are refused;
  trend notes capped at 500; slide images must have real PNG/JPEG/WebP bytes; the snapshot keeps one copy
  of each slide image.
- **Picks** never include games and are only offered when they're a real cut (fewer picks than artists);
  otherwise they'd be the same video as "The list". The lane cut lists each artist once.
- **Slides:** lane cuts name their genres in the headline; picks are flagged and always get a slide, with
  "Picks only" / "All shows" in the editor; "court" theme only when most shows are games; a genre fill alone
  (theme change) isn't a "facts changed" warning.
- **Trend notes** match spoken genre names (EDM, Hip-Hop, ...) via `detectors.LANE_NAMES`.
- Phones: the angles list starts collapsed under 640px.

## Phone editing (P2-15, 2026-10-22; `tracker/remote.py`)

User: "I have Cloudflare access set up to where only I can access the website, so it doesn't have to be read only
anymore." Chosen design: serve the **live** dashboard through the user's existing Cloudflare Tunnel on its own
hostname, behind its own Access app, instead of syncing edits from the Pages snapshot (one database, no
conflicts, no lag; every feature works the same on the phone).
- The API still binds 127.0.0.1. Tunnel requests come from cloudflared on this PC, so they're told apart by
  **Host**: `REMOTE_HOST` is only served with a `Cf-Access-Jwt-Assertion` that verifies (RS256 only, team keys
  from `<team>/cdn-cgi/access/certs`, `aud` = this app's tag, `iss` = the team domain, has an email). A hostname
  added without an Access app, another Access app's login, or a local page faking the Host all get 403.
- Writes through the tunnel need `Origin: https://REMOTE_HOST`; local writes can't use that origin. Each tunnel
  write lands in `remote_edits` (email, method, path, status), shown on the Runs tab.
- Keys are cached for an hour; unknown key ids refetch at most 6 times an hour. Cloudflare down = 403, not 500.
- Off unless REMOTE_HOST, CF_ACCESS_TEAM_DOMAIN and CF_ACCESS_AUD are all set. The Pages snapshot stays as the
  read-only fallback and links to the live dashboard when it's on.
- The user's tunnel is shared with their other services: the user adds the public hostname themselves in the
  Zero Trust dashboard (our token has no tunnel permission, and we don't edit their other routes).

## Midday check + Pages snapshot retired (2026-10-22, P1-12)

- User: "maybe 11:30 instead of 12:30, we can see how that does." `python -m tracker.run --midday`, task
  `PhillyEvents-Midday` daily 11:30 AM: same fetch + detectors (so new tours/presales show up same day), but no
  drafting (Ollama never starts), no Perplexity lookups, no publish, and only `MIDDAY_SETLIST_ARTISTS` (15)
  setlist.fm history checks, newest artists first. Turn off: `Disable-ScheduledTask -TaskName PhillyEvents-Midday`.
- Every run now holds an OS file lock (`data/pipeline.lock`, `run.single_run`); a run that finds it held logs
  "Skipped" and exits. Covers scheduled tasks vs the dashboard's "Run pipeline now". The OS releases the lock if
  the process dies, so it can't go stale.
- Why: the 2hollis Philly date (Fillmore, 2027-02-16) wasn't in Ticketmaster's area search at 6:30 AM on
  2026-10-22; it was there by ~4 PM. The user found it by hand. The 4:30 run picks such shows up; 11:30 halves the gap.
- User: "we can ditch the philly-events.pages.dev website since [the tunnel hostname] is up and running." Deleted the
  Pages project and its Access app ("Philly Events dashboard"; the "(editing)" app is the live one) and blanked
  PAGES_PROJECT. `tracker/publish.py` and the static build stay as an optional, off-by-default feature.

## Drafts by Claude Haiku, Ollama as fallback (2026-10-22)
- User asked whether their Claude Pro / ChatGPT Plus subscriptions could write drafts. Subscriptions don't include
  the API; scripting the chat apps is against their terms. The API is ~$0.0005/draft on Haiku 5.5, ~$0.15/month.
- `llm._chat`: Claude (`CLAUDE_MODEL`, effort low, JSON-schema output) when ANTHROPIC_API_KEY is set and under
  CLAUDE_DAILY_CAP; on any API error or over the cap, Ollama (started on demand). Same prompt, same check_facts,
  same retry: facts still only come from data. Each Claude call is logged in `llm_calls` (tokens, cost, error);
  the Runs tab shows today's calls and the month's spend.
- Why: better hooks than qwen2.5:3b, seconds instead of ~1 min, and no ~3 GB Ollama in RAM (the mini PC ran low
  on memory during the 4:30 run on 2026-10-22).
- anthropic==1.12.0 pinned (2.x and 1.13+ were under two weeks old).
- Trial on a DB copy (13 drafts, 6 alerts, $0.026 total): Haiku 5.5 1-7 s, $0.0001-0.0005 per draft, 0 fact
  warnings, 0 retries; it used support acts, presale times and every listed show, where qwen wrote empty captions
  and wrong dates (Meek Mill hook said Thu for a Fri sale). Sonnet 5.5 read a little more natural but cost ~20x and
  ran past 45 s on long roundups. Haiku low vs medium effort: same cost and speed, so medium (the model's default).
  Haiku wrote #philllyevents once: HOUSE_TAGS snaps such typos at 0.92 (0.82 turned #phillypop into #phillyhiphop).
- Once a Claude call fails inside a batch (model_session), the rest of the batch goes straight to Ollama, started
  once; otherwise every draft would wait out the API timeout and start/stop Ollama itself.

## Deezer genres, bigger Claude batches, redraft command (2026-10-22, `feature/cleanup`)

- Spotify returns no genres to development-mode apps, so the genre check uses Deezer: the most common genre of
  the headliner's releases (`/artist/{id}/albums`, one extra call per matched artist, cached with the 14-day fan
  refresh). It needs 3+ releases with a known genre and a 60% share, mapped to Ticketmaster's words
  (config.DEEZER_GENRES).
- It replaces Ticketmaster's label only across families (config.GENRE_FAMILIES: Pop/Hip-Hop/R&B/Dance is one,
  Rock/Alternative/Metal another...), never for non-Music segments, and never with "Alternative". It fills shows
  with no genre at all. The replaced label shows on the Events tab's genre tooltip (`ticketmaster_genre`).
- Trial on a DB copy (250 headliners): 26 shows change, e.g. 2hollis Rock -> Pop, Alter Bridge Dance/Electronic
  -> Rock, Zach Bryan Rock -> Country, MercyMe Rock -> Religious. With "Alternative" allowed to replace, Lizzy
  McAlpine, Wasia Project and almost monday left Pop (and the lane), hence DEEZER_FILL_ONLY.
- Drafts per run: 20 with Claude (8 with Ollama). `python -m tracker.run --redraft-local` writes Claude drafts
  for live alerts whose newest draft came from Ollama; it stops near the daily cap or after a Claude failure
  rather than redrafting locally.

## Editorial calendar (P1-13, 2026-10-22; `tracker/planner.py`)

- User direction: a nice-to-have, kept separate from the other tabs (Calendar is the last tab; the queue cards,
  Posted form and opportunity scores don't show or use plans). Posting 2-3 times a day is fine when the content
  is worth it, and a plan is a shortlist for that day, not a commitment, so the calendar doesn't warn about busy
  days, format mix, lane share or repeated artists.
- A plan is two fields on the alert: `planned_for` (UTC) and `series` (NULL = config.SERIES_FOR_FORMAT for its
  format). Logged posts get `series` too, defaulted from the alert (no form field). No new stage.
- Computed per request from opportunities.queue + posts: this week and next from Monday, by local (ET) day. Each
  day: posted, planned, and "due" (the post-by of ideas not planned). The only note on a plan is factual: "after it
  goes stale" / "after its post-by time". "Mix" (formats, lane share per week) and the Series table ("behind" once
  a series with a cadence has gone longer than usual since its last post) are for reference.

## Music news pillar: roadmap and source checks (2026-10-23; `music-roadmap.md`)

- Roadmap for expanding into national music news, from outside advice the user received (the advice document is
  not kept in the repo; the roadmap captures it). User decisions: free sources only (no Apple Developer Program),
  Last.fm key in `.env` as `LAST_FM_API_KEY`, feeds every 30 minutes, YouTube later, a separate tab until it
  reliably finds postable stories, then merged into What to post.
- Feed checks: 13 working feeds (Pitchfork, Stereogum, The FADER, Rated R&B, Mixmag, Line of Best Fit, Billboard,
  XXL, HotNewHipHop, AllHipHop, The Source, Vibe, Uproxx Music). HipHopDX's feed is stale (`/feed` 410), Complex /
  Pigeons & Planes and Resident Advisor have none. No robots.txt blocks; crawl delays 5-10 s at most; 9 of 13 answer
  conditional requests with 304, so 30-minute polling is ~620 mostly-empty requests a day.
- Reddit: `.json` listings return 403 to unauthenticated requests; Reddit announced 2026-09-30 that RSS support ends
  2026-11-13, new public API requests close after 2026-10-31 and public API access closes by March 2027 (reported by
  Decrypt, TechWyse, aiweekly; Reddit's own posts not read directly). The rap publication feeds replace it (no manual Reddit check).

## Release catalogs: provider bake-off (M4, 2026-10-23; `tracker/catalog.py`)

**Method.** 22 watchlist artists were sampled:
- 10 with a Deezer release dated that Friday;
- 2 with an album announced in the news but not yet out;
- 10 more spread across play tiers, from 1.4M Deezer fans down to a few hundred.

Each provider was asked for the artist, then its releases. The per-artist script and table are in gitignored
`data/m0/` (they name the user's artists).

| | Deezer | MusicBrainz | iTunes Search |
| --- | --- | --- | --- |
| Artist found (exact name) | 22/22 | 18/22 (2 failed on a 503 rate limit at 1.1 s spacing) | 22/22 |
| That Friday's releases (12, from Deezer's list) | 12/12 (sample drawn from Deezer) | 2/12 | 10/12, same day |
| Announced album listed before release (2) | 0/2 | 2/2 | 2/2, with dates |
| Release dates vs Deezer | – | – | 3 of 4 differences were 1-2 days (storefront time zones); one was 8 days |

**Kept: Deezer and iTunes Search.**
- Deezer is fast and lists releases on their day. It never lists them ahead.
- iTunes covers same-day releases about as well and lists pre-orders with their date. One of them filled a release
  date that no article gave.
- Calls are spaced 3.1 s apart (Apple asks for about 20 a minute). The US storefront is used.

**MusicBrainz: artist ids only.** It rarely has new releases the week they're out, and it rate-limits.

**Apple Music API: still no.** The free iTunes API covered what the bake-off needed.

**How it runs.**
- Each 30-minute news check polls 16 artists' catalogs (`CATALOG_ARTISTS_PER_CHECK`), least recently checked
  first. Artists with a release story in the last 2 weeks jump the queue, so each artist is checked about every
  10 hours. That costs about 1 minute per check.
- Releases older than 90 days aren't kept.
- A real poll of 30 artists took 184 s and stored 155 releases.

**Rules.**
- A release story whose title matches a catalog entry (feature tags, "- Single" and "(Deluxe)" are ignored)
  becomes `scheduled` or `released` and `confirmed`.
- It's `conflicting` if an article date and a catalog date are more than 2 days apart, or the catalogs disagree by
  that much. Both values are kept as evidence.
- With no catalog entry, nothing changes.
- **Catalog-only stories:** releases from the last 7 days, or listed for the next 120 days, that no news story
  covers. They're shown in a separate **New releases** view.
  - A guest spot on someone else's track says "featured on".
  - A release that a news headline already names becomes evidence on that story instead.
  - Compilations are skipped.
- On the real-data trial this confirmed both announced albums' dates and surfaced an album pre-order (with its
  date) by a core artist that no feed had covered.

## Deezer vs Last.fm for event popularity (2026-10-24)

The user asked whether Last.fm would rank headliners better than Deezer. Test: all 667 upcoming headliners at a
venue with a known tier, one Last.fm `artist.getInfo` each (667 calls, cached in the session scratchpad). The
yardstick is the tier of the Philly room they're booked into (a promoter's bet on their draw), as a Spearman rank
correlation on the 545 acts both sources know.

| Signal | vs venue tier | vs Ticketmaster upcoming dates |
|---|---|---|
| Deezer fans | 0.52 | 0.30 |
| Last.fm listeners | 0.49 | 0.26 |
| Average or higher of the two | 0.525 | – |

- The two agree closely (0.83 with each other). Last.fm counts run ~30x Deezer's.
- Last.fm was a little better for rap and R&B (0.68/0.67 vs 0.63/0.64, small samples), worse for pop, rock/indie,
  country, classical and Latin. Neither tracks electronic acts (DJs play clubs whatever their following).
- Deezer's real failure: a wrong-artist match with a handful of fans (a few legacy acts with tens or hundreds of
  fans on Deezer but 0.5-1.5M Last.fm listeners). Lifting only the 6 acts 25+ points below Last.fm moved the
  correlation 0.52 → 0.53. Last.fm's own failures: accented names (an act at a 2,000-cap room with 735 listeners).
- Filling Deezer's gaps: Last.fm knew 41 of the 122 acts Deezer didn't, only 1 of them with 10k+ listeners.

**Kept: Deezer alone.** Last.fm isn't better, and a second signal adds ~0.005. Possible small follow-up (not built):
check Last.fm only when Deezer's popularity is very low, to catch wrong-artist matches.

## Setlist predictor: how likely songs and wishes are judged (2026-12-23; `tracker/setlist_ideas.py`)

**Likely songs** = weighted share of recent full sets. Backtested on 12 touring artists, ~450 shows. Best settings: a set
counts half after 4 shows, sets from another tour count 0.2, a prior of 0.5 so nothing reaches 100%. Top five played: 97%
with sets up to the day before, 94% with sets at least 30 or 90 days old. Songs given 80-89% were played 88-90% of the time.
No model: the odds are arithmetic, and the panel shows the count behind them.

**Wishes** are opinion, so there is no single "fans want this" number shown. Signals, each weak alone:
- Asking (45%): comments on the artist's own YouTube channel that ask for a song live. The video names the song.
- Replays (35%): plays per listener against the artist's other songs. Total plays only finds the hits. Last.fm's counts since
  2026-12-24: 43 and 113 times ListenBrainz's listeners per song for the two artists compared, and the same ranking overall (rank
  correlation 0.75 and 0.70). ListenBrainz steps in without a key, on an error, or when most of Last.fm's top songs aren't
  this artist's (Last.fm merges artists who share a name). Never both in one list: the counts can't be compared.
- Known (20%): listeners, so a wish isn't only for obscure tracks.
Time since last played sets the label (grail, comeback), never the score: a long gap alone may mean nobody misses it.
Reasons it may never happen are shown, not hidden: its era is gone from the set, it needs a guest, few people know it.
"Never played" is only ever "no logged performance", with the date the counts go back to.

Not used: Reddit and fan forums (no free API that allows it), Last.fm (not paid for when this was built), an LLM's opinion (it would invent).

## Similar artists: Last.fm and Deezer together (2026-12-24; `tracker/discovery.py`)

Last.fm's API needs a Pro subscription since 2026-12-01; the user has one. Compared on their 100 most-played artists, 20 suggestions each:

| | Last.fm | Deezer |
|---|---|---|
| Seeds with an answer | 100 | 96 |
| Already followed (fits their taste) | 56% | 57% |
| New artists | 555 | 494 |
| Joint credits to filter out ("X & Y") | 67 | 0 |

Equally good, but only 199 of the new artists are in both, so each alone misses about half. **Both are used**: being named by both
counts twice, and places in the list are the weight (Deezer gives no score). Only Last.fm has niche tag lists and listener counts.
Deezer carries on alone if Last.fm lapses, and Discover says which source didn't answer.

Free alternatives that weren't good enough: ListenBrainz similar artists (nothing for 7 of the top 25, the rest mostly superstars)
and MusicBrainz tags (two of four niche tags unknown).

## Full-screen feed (2026-12-26; `clips.feed`, `ScrollFeed.tsx`)

- **Swiped past = back of the line, never gone** (the user's choice). Stored as a `swiped` row in `clip_actions`; the feed is unswiped
  clips best first, then swiped ones, longest ago first. **Reconsider** (the user's idea) moves on without a row, and undoes one if you
  had already passed the clip. Going back up isn't passing. Saved keeps its own order.
- One entry per recording, trims included; when it comes round again it shows the moment swiped past least. Skipping or posting one
  moment takes the whole recording out of the feed (Today still skips by moment).
- The order is sent once as ids and the cards come a few at a time, so swiping can't shuffle what's ahead. No daily batch, nothing
  precomputed: new imports appear the next time the feed opens.
- A clip's state is your last decision about it (saved, skipped, posted), worked out in one place (`clips._state`) and sent back with
  every action and undo, so the screen never guesses. A skip counts for a week. Decisions are looked up by video, not moment: a
  newer analysis replaces the moments.
- Passing counts only when the clip had loaded and the scroll came to rest; every clip between counts on a quick flick. Swipes are sent
  one after another, because their order is the order they come round again.
- Three `<video>` elements are reused, not one per clip: iPhone allows sound only on an element you tapped, so the sound tap unlocks
  all three.
