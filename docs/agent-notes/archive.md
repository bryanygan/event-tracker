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

## Next steps (agreed plan)

2. Analysis, on the gaming PC or a cloud API, not the mini PC: loud-moment windows (ffmpeg `ebur128`), song ID
   with a confidence level (confirmed / probable / unknown, setlist order + Whisper + ShazamIO), a `moments` table
   (start, end, description, best_use), vision tags. Test Gemini on 480p copies vs frames + a vision model on ~20
   clips first. Unconfirmed songs are never named in a draft.
3. Archive detectors (anniversary, artist returning to Philly, venue upgrade, vinyl overlap) feeding the queue.
4. Export: a clean 9:16 clip plus copy buttons (text goes on in TikTok's own editor); B-roll search.
5. Feedback: `posts` / `post_metrics` already exist; add the source clip to a post.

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
