# Concert archive

The user's iCloud concert album (~4,000 photos and videos, 200+ artists, 98% vertical) turned into a searchable
database, so video ideas can come with the user's own footage. Same rules as the rest of the tracker: facts come
from data (setlist.fm or the user), only the user confirms, nothing posts by itself.

## Where things run

- **Mac** (`scripts/mac/export_manifest.py`): osxphotos reads the Photos library database and writes
  `concerts_manifest.json`. Metadata only: nothing is downloaded from iCloud. Apple's `uuid` is stable across
  exports, so re-exports keep everything confirmed on the PC.
- **PC** (`tracker/archive.py`): ingest, group, match, confirm. Data in `data/tracker.db` (tables `media`, `shows`,
  `show_acts`); the manifest goes in `data/archive/`, which is git-ignored (it has GPS). The public showcase uses
  an explicit list of files (`showcase.export`), so none of this is published.

## Step 1 (built 2026-12-15, branch `feature/concert-archive`)

First real export (2026-12-15): 4,082 items (2,066 videos, 17.4 h of video, ~190 GB of originals, 96% only in
iCloud), 96% located. 60 shows after the same-night merge (54 real nights + 6 tiny). The user's list lines up:
all 5 festivals anchor on their dates, 28 nights get exactly one list night, the rest one of two. After setlist.fm matching (91 calls), pinning by candidates gives 53 of 54 nights exactly one block; the one left isn't on the list.
The album's name in Photos has a trailing space; the export script matches album names loosely for that.

| Piece | Notes |
|---|---|
| Grouping | A new show starts when the night changes (clips before 6 AM count as the night before), the gap passes 3 h, or a located clip is 1.5 mi from the show's clips. Settings `ARCHIVE_*` in config.py. |
| Same-night merge | Real data: a festival day split into 8 because a few clips sat ~8 mi off (GPS drift, the walk out). Neighbouring clusters on one night rejoin when within 3 h and either the smaller has ≤ 5 clips and is within 10 mi, or both are within 1.5 mi. Cluster positions are medians, not means. Shows with ≤ 2 items are listed last as "probably not shows". |
| Your own list | `tracker/archive_list.py`. `data/archive/artistlist.txt` (git-ignored, real history): acts oldest first, a blank line ends a night, headliner last, a festival's name before its days; a heading *inside* a night ("Afterparty:") is the same night. `festivals.txt` gives each festival's days. Festivals are anchored together in list order (footage spanning 4–11 h a day, in the festival's year, scored against mismatched counts between festivals); the nights between pair up in order, except that a night whose setlist.fm candidates name an act from one block is pinned to it (longest in-order chain of such hits), splitting the stretch. Shown in `review`/`show`, +5 to setlist.fm candidates with a listed act, `confirm ID --from-list [N]`. |
| Act roles | `show_acts.role`: headliner / opener / guest; several headliners = a joint show. `confirm ... --role "Artist=guest"` (repeat); acts are reordered headliners, openers, guests. Without roles: first headlines, the rest open (rows from before roles read the same way). Guests get a "came out as a special guest at …'s show" caption, never opener/best, and only get ideas once their clips are split out; joint shows name both headliners in the anniversary caption, title and hashtags. |
| My shows tab | `tracker/archive_review.py`, `/api/archive/*`, `dashboard/src/views/ShowsView.tsx`. The confirm CLI as a form: nights waiting / confirmed / not shows, a clip-time bar chart colored by split times, fill from your list or a setlist.fm venue, acts with role and "clips from" time, venue, 1-5 stars, notes (rating and notes saved exactly, blank clears), Confirm & next, Not a show / Bring back. Typed names pick up setlist.fm's setlist when it has the act. Saving refreshes archive ideas. Hidden in the static snapshot. |
| Regrouping | Every ingest regroups everything. A group keeps the show id most of its clips had (a confirmed show wins), so confirmations, ratings and notes survive. Empty unconfirmed shows are deleted; an empty confirmed one is kept and logged. |
| Trimmed copies | A shorter video starting within 2 s of a longer one gets `duplicate_of` = the longer one. |
| setlist.fm | `SetlistFmClient.setlists_on(date, city)`, then filtered by distance (25 mi: setlist.fm only has *city* coordinates), grouped by venue, ranked by Apple's place name and watchlist artists. Acts ordered by songs logged (headliner usually played the most). |
| Confirm | Pick a candidate or type the acts; `--split "Artist=HH:MM"` assigns clips to acts by time. Confirming sets `artist_identities.seen_live`, which music.py already scores. |
| Opinions | `shows.rating` (1-5) and `shows.notes` are the user's. Drafts may only state the user's opinion from these. |

## Post from Archive (built 2026-12-16, same branch)

The product direction since 2026-12-16 (the user's handoff brief, kept privately): find a moment worth posting,
play it on the phone, copy text that sounds like the user, save the clean clip. Built in the brief's order;
this replaces the old next-steps list.

| Piece | What |
| --- | --- |
| Selection fixes (`archive_ideas.py`) | A trim that starts with a longer video stays pickable (grouped with its original, one card per group); only an exact copy (same start, length within `ARCHIVE_EXACT_COPY_SECONDS`) is hidden. Clips are scored (favorite, deliberate trim, postable length) before the list is cut, not "longest first". An opener/guest never gets unassigned or other acts' footage. Pitched ideas rotate an artist down; only real posts exclude it. Favorites count distinct videos only. Notes never become copy or facts. "N years ago today" only on the day ("this week" before). No "best performance" line (a rating isn't evidence). "tour" only when setlist.fm names one. |
| `tracker/clips.py` | `renditions` (one exact file: Photos original or rendered edit, sha256, ffprobe duration in ms, displayed size, HDR), `moments` (ranges in ms; `whole` = unanalyzed), `clip_picks` (stable daily batch, "more" skips shown groups), `clip_actions` (viewed / saved / skipped / exported / posted, undo, request_key idempotency), `clip_exports` (cached per range). Preview (540-wide H.264, metadata stripped) and poster are made from the source file, so preview, range and export share one timeline; a new file for the same uuid retires the old moments. Export: accurate cut, H.264/AAC (HEVC 10-bit for HDR, which H.264 can't carry), no metadata, no burned text. Never holds a DB transaction while ffmpeg runs. CLI: `add`, `import <folder>` (manifest.json with sha256; mismatches skipped), `status`. |
| API | `GET /api/archive/picks?view=today|saved`, `POST /api/archive/picks/next`, `GET /api/archive/media/{id}/preview|poster` (range requests), `POST /api/archive/moments/{id}/export`, `GET /api/archive/exports/{id}`, `POST /api/archive/moments/{id}/feedback`, `POST /api/archive/actions/{id}/undo`. Opaque ids, files resolved under `ARCHIVE_MEDIA_DIR` only; same host/origin/Access checks as everything else. |
| Post from Archive tab | `dashboard/src/views/PostView.tsx`, beside What to post. Opens on a card; only the card crossing mid-screen plays (muted until "Tap for sound"); loops the range; start/end sliders, ±0.5 s nudges, "start/end here", restore, whole recording. Copy on-screen text / description / + hashtags (manual-select fallback). Save video = share sheet (iPhone: "Save Video" to Photos) else download; Save for later, Skip (7 days), Posted, each with Undo. Edits kept per moment on the device. Hidden in the snapshot. |
| Privacy | `data/archive/media/` is under git-ignored `data/`. `tests/test_clips.py` plants sentinel values in every archive table and checks every file the showcase writes. |

Step 2 (2026-12-16): `scripts/mac/export_clips.py` exports chosen uuids (original + rendered edit, sha256
manifest; `--download` fetches iCloud-only ones through PhotoKit, which needs macOS Photos access for the app
running it). Copy the folder to the PC's `data/archive/incoming/` and run `python -m tracker.clips import`; import
also pre-cuts each suggested range. iPhone footage is HLG HDR HEVC: previews are tonemapped to normal colour (needs
ffmpeg with zscale, which the PC's Gyan build has), and exports stay HEVC 10-bit HLG. Exports use Intel Quick Sync
when it works (`ARCHIVE_ENCODER=auto`): on the N95 a 7.5 s cut takes about 9 s instead of 70 s.
Step 3 (2026-12-16): `tracker/analysis.py` validates every provider against the brief's contract and caches per
fingerprint + provider + version. `local-audio` (free, default on import for videos over a minute) uses bass and
high-band energy; `gemini` (`tracker/gemini.py`, opt-in, `python -m tracker.analysis run --all --provider gemini`)
sends only the stripped preview, records real cost, and stops before `ARCHIVE_ANALYSIS_BUDGET_USD`. Picks use each
video's best analysis (gemini > local-audio > whole). Pilot: 23 videos, $0.30.
Still to do: song ID (tested, see worklog), an evidence-based caption writing pass, Saved filters by tag, the
pilot review with the user.

## Caption-on-clip ideas (built 2026-12-15, same branch)

`tracker/archive_ideas.py`, kind `archive` ("My footage" in What to post). Only confirmed shows feed it.

| Idea | When |
|---|---|
| `archive_anniversary` | a show you went to falls on a date in the next 7 days, a year or more later (headliner only) |
| `archive_returning` | an upcoming listing names an artist you've filmed (headliner or support); the new date comes from the listing |
| `archive_throwback` | one a day: highest-rated act not posted (TikTok hashtags/titles) or pitched in 30 days; headliners and acts with their own clips first |

- Caption options are the dashboard's angles: the user's own four first, then relatable lines, each only when its
  facts exist. "best performance" only from a 5/5 rating, and never for an opener (the rating is the night's).
  Songs aren't named until song ID can confirm one. The show's notes are the post's description, verbatim.
- Drafts are templated (no model, never auto-drafted): caption, clips to pull (favorites first, then longest,
  trimmed copies left out), the upcoming date, the setlist.fm link.
- `tracker/tiktok_import.py`: the TikTok analytics CSV into posts + post_metrics (matched by URL, one reading per
  export, export time from the file name). Feeds the throwback's "posted lately" and format analytics.
- **Showcase:** `showcase.drop_archive` removes every archive idea, draft and post from every exported file.
