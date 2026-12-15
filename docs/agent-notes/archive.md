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

| Piece | Notes |
|---|---|
| Grouping | A new show starts when the night changes (clips before 6 AM count as the night before), the gap passes 3 h, or a located clip is 1.5 mi from the show's clips. Settings `ARCHIVE_*` in config.py. |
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
