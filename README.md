# Philly Events Tracker

A local content assistant for a Philadelphia events and concerts TikTok page. It does two jobs:

1. **Tracks what's coming up** in the Philly area (concerts first, plus Sixers and other teams, comedy and
   things to do), notices when something is worth a video (a new show, a presale about to open, a stacked
   month, a big weekend, music news), and drafts the hook, script, on-screen text, caption and hashtags.
2. **Posts from your own concert footage** (*Post from Archive*): it finds the best moments in the videos
   you've filmed at shows, names the song, writes captions and on-screen text with real facts about the song,
   and saves a clean clip to your phone.

**It's an assistant, not an autopilot: nothing is ever posted automatically.** You review everything in a
small dashboard, edit what you like, copy it out and post it yourself.

It runs on a modest Windows mini PC (Intel N95) next to other services. A Mac exports footage from Photos.
The original brief is in [event-tracker-pipeline.md](event-tracker-pipeline.md).

> Working on this codebase with an AI agent? Start with [docs/agent-notes/](docs/agent-notes/README.md):
> current status, decisions and why, and the mistakes already made.

---

## Current state (2026-12-26)

| Area | State |
|---|---|
| Event tracking, drafts, What to post, Recaps, Posters, Vinyl, Music news | Live on `main`, running twice a day |
| Searchable ideas and eight video formats with script previews | Live on `main` |
| Hook analytics, footage matches, research and recurring series | Live on `main`. New feeds populate at the next news check |
| Setlist predictor on concert cards | Live on `main` |
| Discover reads Last.fm and Deezer together | Live on `main` |
| Setlist hopes use Last.fm play counts | Live on `main` |
| Post from Archive (concert footage) | Live on `main` |
| Full-screen feed, and fixes from a whole-site review | Live on `main` |
| Footage imported | ~1,920 videos from confirmed nights; about 600 of them are small copies (`batch.sh --light`: full videos stay in iCloud) |
| Song facts on clips | Live: release year / age, album, Grammys, biggest vs underrated, opened / closed the show, tour stats |
| Paid spend (footage analysis) | ~$33 of a $40 cap (about $1.70 per 100 videos) |
| Next | Add storage on the PC, then bring the full videos back (`batch.sh --fetch all`) |

Older footage waits for more disk space on the PC; everything else keeps working while it does.

## The dashboard

Open http://127.0.0.1:8765 on the PC, or the same dashboard on your phone through a Cloudflare Tunnel (see
[Phone access](#phone-access)).

| Tab | What it's for |
|---|---|
| **What to post** | Search events, music news, vinyl and footage. Filter by status or format and explore angles before drafting |
| **Post from Archive** | Your concert clips, one card at a time: play, trim, name the song, pick captions, save the clip. **My edits** lists the ones you cut yourself, to post again with new words. **Scroll full screen** plays every clip one swipe at a time |
| **Recaps** | ~150 broad roundups (weeks, weekends, months, holidays, runs of nights), drafted on click |
| **Alerts & drafts** | Everything the detectors found, with full drafts to edit and approve |
| **Posted** | Log what you published and compare hooks, angles, series, formats and video styles at the same age |
| **My shows** | Concerts you've been to, grouped from your footage; confirm each night and who played |
| **Events** | Every upcoming show, searchable, with genre filter and "artists I listen to" |
| **Runs** | Pipeline runs, source health and warnings |
| **Calendar**, **Music news**, **Vinyl** | Editorial calendar; new releases and music stories; vinyl ideas from Discogs |

### From a listing to a talking video

1. In **What to post** or **Recaps**, search for an artist, supporting act, venue, title or note. Each word
   can match a different field. The four status buttons filter the results. Tap the selected button again
   to return to active ideas.
2. Choose a format and open **Explore angles**. For example, **Same day** finds two listings on the same
   date at different venues. Start with the choice, show the two posters, then explain the moment you would
   hate to miss. Use the linked listings to check the details.
3. **Save as draft** saves the preview, on-screen text, caption and hashtags for review without a model call.
   If a listing changes the preview, refresh and review the new version. Other angles say when they use AI.
4. **Add your take** selects the prompt in the script. Replace it with your own observation and save.
   The estimated read time includes the hook and assumes 150 words per minute. **Copy hook + script**
   copies the spoken text. Nothing posts automatically.

| Video format | When it appears |
|---|---|
| Beyond the headliner | A listing names supporting acts. The script makes no claim about set order |
| No presale access | A single show has separate presale and general sale times |
| Free find | The listing explicitly says free |
| Same day | Different acts at different venues on the same date |
| One venue | Different acts at the same venue on different dates |
| Replay test | A New Music Friday list includes two artists |
| Release day | Two artists have upcoming releases listed for the same date |
| Then and now | A confirmed or corroborated release story includes a previous title from the catalog |

The formats use stored facts. They add no external requests, paid lookups or extra queue entries.

### Predict the setlist

Concert cards in **What to post** have a **Setlist** button. The first lookup takes about a minute; the daily run
looks up the strongest shows of the next 45 days by itself.

- **You'll probably hear**: odds from the artist's recent sets on setlist.fm. Newer shows and the current tour count
  most. Tested on ~450 past shows by 12 artists: 97% of the top five were played using sets up to the day before, 94%
  using sets at least a month old.
- **Worth hoping for**: songs fans ask for in comments on the artist's YouTube, songs fans replay unusually often
  (Last.fm play counts), and how long since each was played. Labels: *Grail*, *Been a while*, *Fans are asking*, *Fan favorite*.
  Each one shows its evidence, what counts against it, and a chance: could happen, long shot or miracle.

Tick 3–5 likely songs and a few hopes, then save them as a draft (no AI call). You add why you want them. After the show,
the prediction is checked against the real setlist and the panel keeps score. setlist.fm is written by fans, so
"no logged performance" doesn't mean never.

### Build a recurring series

In **What to post** or **Recaps**, open **Find a recurring series**. Pick a series to filter the ideas,
then **Explore angles** to see the matching script, optional title and closing question. **Plan episode**
puts a single episode on the Calendar. Each series has a suggested weekly rhythm. You decide when to post.

| Series | Episode idea |
|---|---|
| Philly, Pick One | Put two shows side by side. Choose one and ask for the next matchup |
| Small Print Sessions | Reveal another act on the bill and recommend a starting track |
| The Philly Plan B | Highlight a free find or the public sale time for fans without presale access |
| Ride Home Radio | Compare two releases, spotlight an audible detail or pick what to play first |

The Calendar uses the newest draft's series unless you set one manually. When logging a video, the selected
draft supplies the series even when you chose an older draft. A manual series on the idea or post takes priority.

### Find a clip or a source

Open **Find my footage & related reporting** inside a music or concert idea. The dashboard checks local
recordings from confirmed shows and matches acts assigned to each clip, including manually tagged guests.
Choose **Play & trim** to use the archive editor in place. Label the original performance with its venue and year.
The matcher leaves out posted recordings, unavailable files and recent skips. Merely listing matches does
not mark them viewed. Matches and the editor stay off the public snapshot.

**Music news → Research** searches headlines and short feed excerpts from [WXPN](https://xpn.org/),
[Philadelphia Magazine](https://www.phillymag.com/things-to-do/), [Atwood Magazine](https://atwoodmagazine.com/category/interviews/)
and [Song Exploder](https://songexploder.net/). The scheduled news job reads these feeds every 2–12 hours.
Research shows up to 60 items per source from the past 30 days, or 180 days for Song Exploder, as available.
Name matches are leads to check. The research panel never adds claims to a draft.

### Scroll your clips full screen

**Post from Archive → Scroll full screen** plays one clip per swipe, best first, with nights and artists spread apart.
**Use this** opens the whole card over it (artist, song, trimming, text, captions, saving); closing it puts you back on
the same clip. Swiping past a clip sends it to the back of the line. **Reconsider** goes to the next one but keeps this
clip's place, **Not this** hides it for a week, and **Save** keeps it under Saved. The menu at the top switches between
all clips, My edits and Saved. New footage joins by itself once it's imported, ahead of clips you've already passed.

### Reuse your own edits

**Post from Archive → My edits** has every concert video you edited in Photos or trimmed into its own copy, best first.
Each card opens on your whole cut, with fresh on-screen text and captions. They stay in the list after you post them,
and new batches import the missing ones first. To get the same videos as a "Concert edits" album in Photos and
iCloud (full quality, no copies made), run this in Terminal on the Mac, and again whenever you want it updated:

```
~/osxphotos-venv/bin/python scripts/mac/edits_album.py
```

A card says **Posted**, or **Part of this was posted** with the seconds used, when one of your TikToks was found in that
video by its sound and picture, along with the date, views and old caption. That needs your TikTok backup (the .zip with
the videos and a CSV). Copy it to the PC and run this once per backup; new batches are compared automatically after that:

```powershell
.venv\Scripts\python -m tracker.post_videos import data\<backup>.zip
```

Posts that are silent, have music laid over them, or whose video isn't on the PC yet can't be found this way. For those a
cut may say **Probably posted** or **Might have been posted**: a guess from the artist, the date and the length.

### Hand your videos to another tool

`python -m tracker.catalog_export` on the PC writes `data/archive/concert_videos.json` and `.csv`: every concert video
with its show, lineup, setlist, artist, song, good moments and the TikToks made from it. Add `--edits` for only your own cuts. The
JSON explains its own fields and marks guesses as guesses. It lists your concerts, so it stays out of Git.

### Learn from posted videos

In **Posted**, log the actual hook and enter views and any available metrics near 24 hours or 7 days.
Choose a grouping, metric and checkpoint. The live dashboard suggests another test only if two groups
have at least three videos each with positive views and a recorded value for the chosen metric, and their
leading medians differ. Opening types use simple wording and punctuation rules. Check the example hooks
to see the original text. Sample sizes are specific to the metric, and a blank differs from zero.
These comparisons use your entries and do not fetch TikTok analytics.

---

## Part 1: event tracking

### What it finds

| Alert | When it fires | Draft written by |
|---|---|---|
| **Just announced** | A notable artist gets a new Philly-area date (or any new date for an artist in your rotation) | LLM |
| **Presale / on-sale** | A presale or general on-sale opens within 72 hours. One alert per artist, listing every sale window | Template + LLM hook |
| **Back after N years** | Added to the two above when setlist.fm says the artist's last Philly show was 3+ years ago | Template / LLM |
| **This weekend** | From Wednesday on: the best Fri–Sun shows, mixed across genres | LLM |
| **Stacked month** | 5+ notable shows in one genre this month (until the 15th) or next | LLM |
| **Status change** | A notable show is cancelled, postponed, rescheduled or moved | Template + LLM hook |
| **Home games this week** / **Big game** | Sixers (and other teams') home games; a marquee opponent within 7 days | Template + LLM hook |
| **Music news** | Releases and stories from outlets, artists' own channels and catalogs, scored for your lane | LLM |

"Template" means Python writes the script and caption straight from the data, so dates, times and venues are
right by construction; the model only writes the hook.

### How it works

```mermaid
flowchart LR
    subgraph sources [Sources, scheduled]
        TM[Ticketmaster]
        VC[Venue calendars]
        DZ[Deezer / setlist.fm]
        NW[News feeds, YouTube,<br/>Deezer + iTunes catalogs]
        LH[Your listening history<br/>optional, local]
    end
    TM --> ST[(SQLite<br/>events + change log)]
    VC --> ST
    DZ --> ST
    NW --> ST
    ST --> SC[Scoring<br/>notability + your taste]
    LH --> SC
    SC --> DT[Detectors<br/>rules, no AI]
    DT --> AL[Ideas with<br/>pre-formatted facts]
    AL --> DR[Drafts<br/>templates + Claude or local LLM]
    DR --> DB[Dashboard<br/>PC + phone]
```

The core rule: **the AI writes, it never fetches or decides facts.** APIs and venue pages provide the data,
plain rules decide what's worth a video, and the model only turns a small JSON of facts into words.

### Data sources

| Source | Used for | Access |
|---|---|---|
| [Ticketmaster Discovery API](https://developer.ticketmaster.com/) | Concerts within 30 mi of City Hall, team home games, comedy, presale windows, genres | Free key |
| Venue websites | Shows at rooms that sell through Tixr, DICE or Etix (8 venues) | Public pages; robots.txt checked; one request per venue per run |
| [Deezer](https://developers.deezer.com/api) | Artist popularity, genres, new releases, an artist's top tracks, related artists (Music news → Discover) | Public, no key |
| [setlist.fm](https://api.setlist.fm/docs/1.0/index.html) | Last Philly show, setlists of a night, a tour's setlists, setlist predictions | Free key, non-commercial use, credited in captions |
| News feeds, [YouTube Data API](https://developers.google.com/youtube/v3), iTunes | Music news and new releases | RSS; free key; public |
| [Discogs](https://www.discogs.com/developers) | Vinyl ideas | Personal token |
| Instagram (Business Discovery) | Show posters from venues' and artists' posts | Your own creator account, read only |
| [Perplexity](https://docs.perplexity.ai/) | Optional web context on idea cards | Paid, capped at 10/day |
| Your listening history (optional) | Boosts artists you play and your genre lane | A local SQLite file, read-only |

AXS, DICE and Tixr don't offer public APIs, so their shows come from the venues' own calendar pages (most
publish schema.org event data). Shows also on Ticketmaster are de-duplicated; Ticketmaster's copy wins.

### Scoring

Each show gets a 0–100 notability score: headliner popularity (Deezer fans, log scale) 50%, venue size 30%,
tour size 20%. Games score on the opponent and the day of the week. With your listening history connected,
artists you've played in the last two years get up to +20 and your genre lane +5, and artists you play a lot
always get new-show and presale alerts, whatever their size.

---

## Part 2: Post from Archive (your concert footage)

```mermaid
flowchart LR
    PH[Photos on the Mac<br/>concert album] -->|batch.sh| EX[Export originals<br/>from iCloud]
    EX -->|copy| PC[PC: import<br/>+ previews]
    PC --> SID[Song ID<br/>Shazam, then ACRCloud]
    PC --> GM[Gemini: best moments<br/>+ clip lines]
    SID --> CARD[Clip cards]
    GM --> CARD
    INS[Song facts<br/>MusicBrainz, Wikidata,<br/>Deezer, setlist.fm] --> CARD
    CARD -->|you| SAVE[Trim, pick copy,<br/>Save to Photos]
```

1. **My shows** groups your concert videos into nights (by date and place) and lines them up with setlist.fm.
   You confirm each night and who played; only confirmed nights are imported.
2. **A batch** (`scripts/mac/batch.sh` on the Mac) exports the next videos from Photos, copies them to the PC
   and starts the import there. The PC identifies songs, asks Gemini for the best moments and writes clip
   lines, then deletes both batch copies once every file is safely in.
3. **Each clip card** plays the moment. You can drag the start, end and playhead on a touch timeline, nudge by
   0.1 s, confirm or name the song (autofill from the night's setlist, the artist's catalog, or another
   artist's song as a cover / feature / guest), add more artists, and shuffle captions and on-screen text.
4. **Save** cuts a clean clip on the PC (progress and ETA shown), downloads it and opens the share sheet to
   save it to Photos. No text is burned in; you add it in TikTok.

**Song facts.** Once a song is confirmed, cards get lines with something to say, each labelled with its source:

| Line | Source |
|---|---|
| "i can't believe *song* is 5 years old already", "*song* (2019) live in 2024" | MusicBrainz first release |
| "can you believe *song* won a grammy?!" | Wikidata |
| "*song* is *artist*'s biggest song", "one of *artist*'s most underrated songs" | Deezer top tracks |
| "first time *artist* performed *song* on the *tour*", "only played it at 4 of 31 shows", "brought it back after 9 shows", "played it at all 31 shows" | setlist.fm tour setlists |
| "*artist* opened the show with *song*" | The night's setlist |

No line appears without data behind it. Lookups are cached; a source that's down is retried the next day.

**Privacy and cost.** Footage stays on your machines (git-ignored). Only small stripped previews go to Gemini
and short audio samples to Shazam / ACRCloud. Gemini spend has an all-time cap (`ARCHIVE_ANALYSIS_BUDGET_USD`);
batches check free space on both machines first and stop cleanly when a disk would fill.

---

## Keeping facts correct

- The model only sees the idea's facts, already formatted the way a person would say them
  ("Sat, Oct 24", "8:00 PM"). It never does date math.
- **On-screen text is built in Python** from the facts, never by the model.
- For presales, status changes and games, the **script and caption are templates** too.
- `check_facts` flags any date, time, price, number, weekday+date pair, presale-code lookalike or leftover
  `[placeholder]` in the model's text that isn't in the facts. Flagged drafts are retried once; templated
  formats fall back to a template hook. Remaining flags show as a ⚠ on the draft.
- Crowd-sourced history ("first Philly show since 2019") carries a "verify" note, and an artist with no
  recorded Philly show is never called a first-timer.
- Clip captions never claim "best ever", "first time" or "sold out" unless a data source says so, and name a
  song only once it's confirmed.

It's a tripwire, not a proof: read the script before you film.

---

## Setup

### Requirements

- **PC:** Windows 10/11 (scheduling uses Task Scheduler), Python 3.13, Node.js 20+, ffmpeg (Intel Quick Sync
  used when available). Optional: [Ollama](https://ollama.com/) with `qwen2.5:3b` for local drafts.
- **Mac (for Post from Archive):** Photos, [osxphotos](https://github.com/RhetTbull/osxphotos) in its own venv
  (`~/osxphotos-venv`), SSH access to the PC.
- A Ticketmaster Discovery API key. Everything else is optional (see below).

### Install

```powershell
git clone https://github.com/bryanygan/event-tracker.git
cd event-tracker
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
copy .env.example .env          # then fill it in (see below)
cd dashboard
npm install
npm run build
cd ..
.venv\Scripts\python -m pytest -q
```

### Configuration (`.env`)

[`.env.example`](.env.example) lists every setting with a comment. The main ones:

| Variable | What it's for |
|---|---|
| `TICKETMASTER_CONSUMER_KEY` | Required. Discovery API key |
| `ANTHROPIC_API_KEY` | Drafts by Claude (`CLAUDE_MODEL`, capped by `CLAUDE_DAILY_CAP`); without it, Ollama drafts locally |
| `SETLISTFM_API_KEY` | Philly history, setlists, tour stats for clip lines |
| `GEMINI_API_KEY`, `ARCHIVE_ANALYSIS_BUDGET_USD` | Post from Archive moments and clip lines, with an all-time spend cap |
| `ACRCLOUD_HOST` / `_ACCESS_KEY` / `_ACCESS_SECRET` | Song ID after Shazam (more accounts: `ACR_HOST1`…) |
| `ARCHIVE_MEDIA_DIR`, `ARCHIVE_EXPORT_CACHE_GB` | Where footage lives; how much cut-clip cache to keep (default 3 GB) |
| `YOUTUBE_API_KEY`, `LAST_FM_API_KEY` (needs Last.fm Pro), `DISCOGS_TOKEN`, `META_ACCESS_TOKEN`, `PERPLEXITY_API_KEY` | Music news, similar artists, Vinyl, Instagram posters, web context |
| `REMOTE_HOST`, `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD`, `REMOTE_EMAILS` | Phone access through a Cloudflare Tunnel |
| `LISTENING_DB` | Path to a play-history SQLite file for the taste boost |

Never commit `.env`; it's gitignored. Everything else (radius, thresholds, venues, junk filters, teams,
genres) lives in [`tracker/config.py`](tracker/config.py), with comments.

**Listening history format.** `LISTENING_DB` points at a SQLite file with a `plays(artist, played_at)` table
and, optionally, `artist_genres(artist_key, primary_bucket)`. It's opened read-only; nothing from it is copied
into the repo or shown to the model.

### Scheduling

```powershell
powershell -ExecutionPolicy Bypass -File scripts\install_tasks.ps1
```

Registers windowless, below-normal-priority tasks for the current user:

| Task | When |
|---|---|
| **PhillyEvents-Pipeline** | Twice a day: fetch, score, detect, draft |
| **PhillyEvents-Midday** | Late morning: a quick check without drafts or lookups |
| **PhillyEvents-News** | Every 30 minutes: music news feeds |
| **PhillyEvents-Dashboard** | At logon: the dashboard, restarted if it crashes |

They run while you're logged in. Remove them with `scripts\uninstall_tasks.ps1`. The tasks run whatever branch
is checked out.

---

## Daily use

| Do this | How |
|---|---|
| Pick what to post | **What to post** tab |
| Post a concert clip | **Post from Archive** tab → trim, pick copy, **Save video** |
| Confirm nights from your footage | **My shows** tab |
| Import the next footage | On the Mac, in Terminal: `scripts/mac/batch.sh 100` (several: `for i in {1..8}; do scripts/mac/batch.sh 100 \|\| break; done`; resume: `--resume <batch>`) |
| Refresh song facts | `.venv\Scripts\python -m tracker.song_insights backfill` (batches do this too) |
| Run the pipeline now | **Run pipeline now** button, or `.venv\Scripts\python -m tracker.run` |
| Data only, no drafts | `.venv\Scripts\python -m tracker.run --no-drafts` |
| Replay the last Ticketmaster pull (no API calls) | `.venv\Scripts\python -m tracker.run --from-cache` |
| Dashboard with hot reload | `cd dashboard; npm run dev` → http://127.0.0.1:5173 |
| Logs | `logs\pipeline.log`, `logs\api.log` |

`batch.sh` has to run in Terminal: macOS gives Photos access to the app you type in.

## Phone access

The live dashboard (with editing and Post from Archive) is reachable on your phone through a Cloudflare
Tunnel hostname (`REMOTE_HOST`). Every request needs a verified Cloudflare Access login from an allowed email
(`REMOTE_EMAILS`); the API checks the Access token itself, so the tunnel alone isn't enough. The dashboard is
built for an iPhone-sized screen: touch timeline, 44 px targets, the share sheet for saving clips.

There's also a separate **public showcase** (`tracker/showcase.py`): a read-only, cleaned copy for a portfolio,
with a leak scan before every upload. (An older private Cloudflare Pages snapshot, `tracker/publish.py`, is
retired but kept.)

## Project layout

```
tracker/
  config.py              all tunables, with comments
  db.py                  SQLite schema + additive migrations
  run.py                 the pipeline (what the scheduler runs)
  fetchers/              Ticketmaster, venue calendars, Deezer, setlist.fm, MusicBrainz, Wikidata, Discogs,
                         YouTube, iTunes, Last.fm, ListenBrainz, news feeds, experiences
  store.py, scoring.py   upserts + change log; notability and taste
  detectors.py           rules that turn data into ideas
  opportunities.py, angles.py, video_plans.py         the queue, hook angles and script previews
  recaps.py, planner.py                               roundups and calendar
  templates.py, llm.py, drafts.py, redraft.py           templates, Claude/Ollama, fact checker, drafts
  news.py, music.py, catalog.py, discovery.py           music news pillar
  posters.py, instagram.py, vinyl.py                    show posters, Instagram, Vinyl tab
  archive.py, archive_list.py, archive_ideas.py         My shows: footage grouped into nights
  clips.py, clip_batch.py                               Post from Archive: import, previews, cuts, batches
  songid.py, song_insights.py                           song ID; facts about confirmed songs
  gemini.py, analysis.py, clip_writer.py, clip_copy.py  moments, clip lines, captions and on-screen text
  api.py                 FastAPI backend (localhost; phone access through Cloudflare Access)
  remote.py, showcase.py phone access check; public showcase
dashboard/               React 19 + TypeScript (Vite)
scripts/                 Task Scheduler install/uninstall
scripts/mac/             batch.sh, Photos export, copy to the PC
tests/                   pytest, no network (all external services mocked)
docs/agent-notes/        status, decisions, gotchas, environment, worklog, roadmaps
```

## Testing

```powershell
.venv\Scripts\python -m pytest -q
```

About 530 tests. The suite never touches the network or real accounts: HTTP is mocked, and
`tests/conftest.py` blanks every key, the venue list, the Cloudflare settings and the listening-history path.
Tests use invented artist names.

## Design notes

- **Runs alongside other services.** The dashboard binds to 127.0.0.1 only. Ollama is started just for
  drafting and stopped afterwards. Tasks run at below-normal priority; clip cuts run one at a time.
- **First reads are baselines.** The first read of a source stores everything without calling it "new".
- **A broken source can't wipe data.** If a venue page fails or changes shape, its shows are kept and the
  dashboard shows a warning.
- **Paid calls are capped and cached** (Claude per day, Perplexity per day, Gemini all-time).
- **Disk space is guarded.** Cut clips are cached up to a cap; batches check room on both machines first and
  wait for the database instead of failing when the pipeline is writing.

The full reasoning, including what was tried and rejected, is in
[docs/agent-notes/decisions.md](docs/agent-notes/decisions.md).

## Not done yet

- More storage on the PC for the rest of the footage (~600 clips wait for it)
- Merge Post from Archive into `main`
- Ratings and notes for favourite shows
- Stream counts on clip lines (no affordable source yet)
- Food and festivals (no clean APIs; would need scrapers)
- Phone notifications for big presales (on hold until the pipeline has run cleanly for a while)

## Credits

Event data from Ticketmaster and the venues' own websites; popularity and top tracks from Deezer; concert
history and setlists from [setlist.fm](https://www.setlist.fm/); release data from
[MusicBrainz](https://musicbrainz.org/); awards from [Wikidata](https://www.wikidata.org/); song ID by Shazam
and [ACRCloud](https://www.acrcloud.com/); moments by Google Gemini; drafts by Claude or, locally,
[Ollama](https://ollama.com/) with [Qwen2.5](https://github.com/QwenLM/Qwen2.5).
