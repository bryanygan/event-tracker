// Typed wrappers around the Python API (tracker/api.py).

export type ShowFacts = {
  artist?: string
  event_name?: string
  date: string
  time?: string
  venue?: string
  genre?: string
  price?: string
  status?: string
  url?: string
  support?: string
  kind?: 'game' | 'comedy' | 'experience'
  dates?: string      // multi-day experiences: "Sat, Nov 14 – Thu, Dec 31"
  end?: string
  category?: string
  listed_by?: string  // where an experience came from (provenance)
}

// A new draft with your notes: `add` are event ids, `drop` are show keys ("artist|date")
/** Likely songs and fan wishes for a card's shows (tracker/setlist_ideas.py) */
export type LikelySong = { key: string; title: string; cover_of: string | null; odds: number; played: number; of: number; why: string }
export type HopeSong = {
  key: string; title: string; label: 'grail' | 'comeback' | 'asked' | 'deep_cut'; chance: 'could happen' | 'long shot' | 'miracle'
  why: string[]; against: string[]; quote: string | null; quote_url: string | null; released: string | null
}
export type SetlistCard = {
  shows: { attraction_id: string; artist: string; date: string; venue: string | null }[]
  attraction_id: string | null
  found: { likely: LikelySong[]; hopes: HopeSong[]; notes: string[]; checked_at: string
    basis: { shows: number; newest: string | null; tour: string | null; logged: number; url: string | null; comments: number; plays_from: string } } | null
  step: string | null; error: string | null
  record: { shows: number; hit: number; of: number; recent: { artist: string; date: string; url: string | null; top5: string[]; top5_of: number; hopes: string[] }[] }
}
export type RedraftRequest = { note?: string; add?: string[]; drop?: string[]; deep?: boolean } // deep: vinyl web research

// A show you could add to a list idea, and why the idea left it out
export type DraftCandidate = { id: string; artist: string; date: string; venue: string; genre: string | null; score: number
  why_not: string }

export type Draft = {
  id: number
  alert_id: number
  format: string
  model: string
  hook: string
  script: string
  caption: string
  hashtags: string
  onscreen: string[]
  warnings: string[]
  facts_changes: string[] // what a later run changed in the alert since this draft was written
  angle: string | null // tracker/angles.py key the draft was written from
  // "New draft with notes" (tracker/redraft.py): your note and the shows you added or left out
  instructions: { note: string; add: string[]; drop: string[]; added?: string[]; left_out?: string[] } | null
  // Vinyl stories (tracker/vinyl_research.py): what the draft was written from, and each claim's check
  sources: { sources: VinylSource[]; claims: VinylClaim[]; deep: boolean } | null
  created_at: string
  status: 'pending' | 'approved' | 'filmed' | 'rejected'
  notes: string | null
}

export type Alert = {
  id: number
  key: string
  kind: 'new_tour' | 'presale_soon' | 'weekend' | 'stacked_month' | 'status_change' | 'team_week' | 'big_game' | 'experience' | 'things_to_do' | 'music_story' | 'new_music_friday' | 'upcoming_albums' | 'emerging_artists' | 'vinyl' | 'recap' | 'archive'
  title: string
  score: number
  facts: { shows?: ShowFacts[]; show?: ShowFacts; [k: string]: unknown }
  created_at: string
  updated_at: string | null // last time a run refreshed the facts
  status: 'new' | 'drafted' | 'dismissed'
  drafts: Draft[]
  posts: { id: number; draft_id: number | null; url: string | null; posted_at: string }[]
  angles: Angle[]
  context: WebContext | null // latest web lookup for this artist (tracker/context.py)
  context_supported: boolean // single-artist ideas only
  music_news?: MusicNewsItem[] // event ideas: the acts' recent music stories (M8); headlines to read, never facts
}

export type MusicNewsItem = {
  story_id: number; artist: string; title: string; type_label: string; release_status: string | null
  verification: 'unverified' | 'corroborated' | 'confirmed' | 'conflicting'; sensitive: boolean; last_seen: string
  url: string | null
}

// Web reading material from Perplexity: never facts, never used in drafts
export type WebContext = {
  id: number; answer: string; provider: string; created_at: string; fresh: boolean
  sources: { id: number; title: string | null; url: string; date: string | null }[]
}
// A show's image from its listing (tracker/posters.py) or a matching Instagram post (tracker/instagram.py)
export type Poster = {
  key: string; event_id: string; name: string; venue: string | null; date: string
  kind: 'poster' | 'event_image' | 'artist_photo' | 'instagram'; label: string; source_url: string
  saved: boolean; error: string | null; credit: string | null; warnings: string[]
  image: string | null; download: string | null // served by the API once saved
  match?: string; posted_at?: string; caption?: string // Instagram posts (tracker/instagram.py)
  copies?: { label: string; date: string; event_id: string; source_url: string }[] // the same picture elsewhere, folded in
}
export type ContextUsage ={ today: number; auto_today: number; cap: number; auto_cap: number; cost_today_usd: number; enabled: boolean }

// Ways to frame the video, built from the facts without the model (tracker/angles.py)
export type Angle = {
  key: string; label: string; hook: string; pitch: string; style: string; cta: string
  series?: string
  closer?: string
  preview?: Pick<Draft, 'script' | 'onscreen' | 'caption'> & {
    hashtags: string[]; sources: { label: string; url: string }[]
  }
}

export const VIDEO_STYLES = ['voiceover', 'slideshow', 'footage', 'face-to-camera', 'other'] as const
export type VideoStyle = (typeof VIDEO_STYLES)[number]
export const COUNT_METRICS = ['views', 'likes', 'comments', 'shares', 'saves', 'followers_gained'] as const

export type Metrics = {
  id: number
  post_id: number
  observed_at: string
  age_hours: number
  views: number | null
  likes: number | null
  comments: number | null
  shares: number | null
  saves: number | null
  followers_gained: number | null
  avg_watch_seconds: number | null
  completion_rate: number | null
  notes: string | null
}
export type MetricsInput = Partial<Omit<Metrics, 'id' | 'post_id' | 'age_hours'>>

export type Checkpoint = '24h' | '7d'

export type Post = {
  id: number
  alert_id: number | null
  draft_id: number | null
  url: string | null
  title: string
  posted_at: string
  format: string | null
  video_style: VideoStyle | null
  hook: string | null
  length_seconds: number | null
  notes: string | null
  series: string | null
  angle?: string | null
  age_hours: number
  metrics: Metrics[]
  checkpoints: Record<Checkpoint, number | null> // id of the snapshot used for each comparison age
  due: Checkpoint[]
}
export type PostInput = Partial<Pick<Post, 'alert_id' | 'draft_id' | 'url' | 'title' | 'posted_at' | 'format' |
  'video_style' | 'hook' | 'length_seconds' | 'notes' | 'series'>>

export type Analytics = {
  group_by: 'format' | 'video_style' | 'pillar' | 'music_format' | 'hook_type' | 'series' | 'angle'
  min_posts: number
  checkpoints: Record<Checkpoint, { target_hours: number; window_hours: [number, number] }>
  groups: {
    group: string
    posts: number
    checkpoints: Record<Checkpoint, {
      n: number
      enough: boolean
      median_views: number | null
      completion_rate?: number | null
      avg_watch_seconds?: number | null
      samples?: Record<string, number>
      examples?: Record<string, { hook: string; value: number }>
      per_1k_views: Record<'likes' | 'comments' | 'shares' | 'saves' | 'followers_gained', number | null>
    }>
  }[]
}

export type EventRow = {
  id: string
  name: string
  headliner: string
  support: string | null
  local_date: string
  local_time: string | null
  status: string | null
  venue_name: string | null
  genre: string | null
  subgenre: string | null
  // listing = the show's own listing; artist = Ticketmaster's genre for the headliner;
  // tm_search = venue-calendar act matched by name on Ticketmaster (inferred);
  // deezer = the artist's Deezer releases (fills a gap, or replaces a wrong Ticketmaster label). See tracker/genres.py.
  genre_source?: 'listing' | 'artist' | 'tm_search' | 'deezer' | null
  ticketmaster_genre?: string | null  // Ticketmaster's label when Deezer's replaced it
  price_min: number | null
  price_max: number | null
  onsale_start: string | null
  url: string | null
  score: number
  popularity: number | null
  fans: number | null
  my_plays: number
  niche: boolean
  first_seen: string
  segment: string | null      // Music, Sports, Arts & Theatre (comedy), Experience
  end_date: string | null     // last day of a multi-day experience
  source: string | null       // ccd, drwc, manual, a venue key; null = Ticketmaster
}

export type EventKind = '' | 'music' | 'sports' | 'comedy' | 'local'

// Event search, a copy of tracker/search.py: case, accents, punctuation and word order don't matter,
// and every word has to match one of the fields
const SEARCH_FIELDS = ['name', 'headliner', 'support', 'venue_name', 'genre', 'subgenre'] as const
const NICKNAMES: Record<string, string> = { sixers: '76ers', phils: 'phillies' }
const fold = (s: string | null | undefined) =>
  (s ?? '').replace(/&/g, ' and ').normalize('NFKD').replace(/\p{M}/gu, '').toLowerCase().replace(/[^\p{L}\p{N}]+/gu, '')
export function matchesSearch(e: EventRow, q: string): boolean {
  return matchesFields(SEARCH_FIELDS.map((f) => e[f]), q)
}
export function matchesFields(fields: (string | null | undefined)[], q: string): boolean {
  const haystack = fields.map(fold).join('|')
  return q.replace(/&/g, ' and ').split(/\s+/).map(fold).filter(Boolean)
    .every((w) => haystack.includes(w) || (!!NICKNAMES[w] && haystack.includes(NICKNAMES[w])))
}

// Events you add yourself (tracker/manual_events.py): every fact is yours, nothing is looked up
export type ManualEvent = {
  id: number
  name: string
  category: string | null
  start_date: string
  end_date: string | null
  start_time: string | null
  venue: string
  city: string | null
  price_min: number | null
  price_max: number | null
  url: string | null
  notes: string | null
  created_at: string
}
export type ManualEventInput = Partial<Omit<ManualEvent, 'id' | 'created_at'>> & { free?: boolean }

export type Stage = 'new' | 'shortlisted' | 'review' | 'needs_refresh' | 'approved' | 'filmed' | 'posted' |
  'measured' | 'snoozed' | 'expired' | 'dismissed'

export type QueueItem = {
  alert_id: number
  kind: Alert['kind']
  title: string
  notability: number
  created_at: string
  updated_at: string | null
  shortlisted: boolean
  snoozed_until: string | null
  note: string | null
  your_plays: number
  links: { label: string; url: string }[]
  search_fields?: string[]
  video_formats?: string[]
  draft: Pick<Draft, 'id' | 'status' | 'hook' | 'warnings' | 'facts_changes'> | null
  posts: { id: number; url: string | null; posted_at: string }[]
  score: number | null // experimental opportunity score, 0-100
  band: 'strong' | 'medium' | 'low' | null
  coverage: number // share of the score's weight that had data
  components: { key: string; label: string; weight: number; value: number | null; why: string }[]
  reasons: string[]
  caveats: string[]
  post_by: string | null
  expires_at: string | null
  stage: Stage
  rules_version: string
  trend_notes: TrendMatch[] // your trend notes that match this idea, expired ones included (marked)
  planned_for: string | null // when you plan to post it (UTC ISO); nothing posts by itself
  series: string | null // your series, else the format's default
  series_set: string | null // the series you typed (null = the default)
  format: string
  lane: 'lane' | 'other' | 'sports' | 'music' | 'local' | 'vinyl' | 'archive'
  pillar: 'events' | 'music' | 'vinyl' | 'archive' // music: a story you sent or a roundup (music_formats.py); vinyl: vinyl.py; archive: your footage (archive_ideas.py)
  recap_type: string | null // recaps.py (kind 'recap'): genre, underrated, multi_night...
  on_queue: boolean // listed on What to post (every recap is on the Recaps tab)
}

// Editorial calendar (tracker/planner.py)
export type CalendarItem = Pick<QueueItem, 'alert_id' | 'kind' | 'format' | 'title' | 'stage' | 'band' | 'score' |
  'post_by' | 'expires_at' | 'planned_for' | 'series' | 'series_set' | 'lane'> & {
  late: string | null // 'after it goes stale' / 'after its post-by time'
}
export type CalendarPost = { id: number; alert_id: number | null; title: string; posted_at: string; url: string | null;
  format: string | null; series: string | null; lane: QueueItem['lane'] | null }
export type CalendarDay = { date: string; label: string; past: boolean; today: boolean
  planned: CalendarItem[]; posted: CalendarPost[]; due: CalendarItem[] }
export type Calendar = {
  start: string
  days: CalendarDay[]
  mix: { week: string; label: string; formats: Record<string, number>; lane: number; music: number }[]
  series: { name: string; last_posted: string | null; next_planned: string | null; cadence_days: number | null
    behind: boolean; ideas: number }[]
  unplanned: CalendarItem[]
  default_hour: number
}

// Trends you noticed, typed in by hand (tracker/trends.py). Evidence, never facts for drafts.
export const TREND_KINDS = ['search', 'sound', 'hashtag', 'topic', 'other'] as const
export const TREND_SCOPES = ['philly', 'national', 'unknown'] as const
export const TREND_CONFIDENCE = ['low', 'medium', 'high'] as const
export type TrendNote = {
  id: number
  kind: (typeof TREND_KINDS)[number]
  text: string
  terms: string[]
  scope: (typeof TREND_SCOPES)[number]
  confidence: (typeof TREND_CONFIDENCE)[number]
  momentum: 'rising' | 'stable' | 'uncertain' | null
  source_url: string | null
  notes: string | null
  observed_at: string
  expires_at: string
  expired: boolean
}
export type TrendInput = Partial<Omit<TrendNote, 'id' | 'expired'>>
export type TrendMatch = Pick<TrendNote, 'id' | 'kind' | 'text' | 'scope' | 'confidence' | 'observed_at' | 'expires_at' | 'expired'> & {
  matched_term: string; match: 'exact' | 'title'; value: number
}

export type Queue = {
  items: QueueItem[]
  video_series?: Record<string, { angles: string[]; days: number; premise: string; signature: string }>
  counts: { new: number; time_sensitive: number; to_review: number; ready_to_film: number; needs_refresh: number }
  weights: Record<string, number>
  rules_version: string
  recap_types?: Record<string, string> // recap type -> its label (recaps.py); older snapshots have none
}

export type AlertPatch = Partial<{ status: Alert['status']; shortlisted: boolean; snoozed_until: string | null; note: string | null
  planned_for: string | null; series: string | null }>

export type Run = {
  id: number
  started_at: string
  finished_at: string | null
  events_fetched: number
  api_calls: number
  ok: number
  error: string | null
}

// Is each source still working? (tracker/health.py)
export type SourceCheck = {
  group: string
  name: string
  last_ok: string | null
  found: number | null
  what: string
  problem: string | null
}

// Writes made from your phone through the Cloudflare Tunnel (tracker/remote.py)
export type RemoteEdits = {
  enabled: boolean
  host: string | null
  edits: { id: number; at: string; email: string; method: string; path: string; status: number }[]
}

export type Summary = {
  upcoming_events: number
  open_alerts: number
  pending_drafts: number
  last_run: Run | null
  model: string
  has_tm_key: boolean
  generated_at?: string // static snapshots only
  edit_url?: string | null // static snapshots only: the editable dashboard through the tunnel, if set up
  showcase?: boolean // the public showcase (tracker/showcase.py): cleaned data, no listening history
  repo_url?: string | null // showcase only: the code on GitHub
  publish?: { at: string; ok: boolean; message: string; url?: string } | null
  source_problems?: { source: string; error: string }[]
  posts_this_week: number
  metrics_due: number
  // Claude drafting: calls today against the daily cap, and this month's spend (enabled=false: Ollama only)
  drafting?: { enabled: boolean; model: string; today: number; cap: number; month_calls: number; month_cost_usd: number }
}

export type Job = {
  name: string | null; started: string | null; finished: string | null; error: string | null; running: boolean
  // draft jobs: the alert, the current step, and about how many seconds the whole thing takes on this PC
  alert_id?: number | null; step?: string | null; estimate?: number | null; elapsed?: number | null
}

// Music news (tracker/news.py, roadmap M1): feed articles and source health. Not in the read-only snapshot yet.
export type NewsArticle = {
  id: number; url: string | null; title: string; excerpt: string | null
  published_at: string | null; fetched_at: string; seen_at: string; categories: string[]
  first_read: boolean // already in the feed the first time it was read (its time may be "when we started")
  source_key: string; source_name: string
  artists: NewsArtistTag[] // watchlist artists it mentions (tracker/watchlist.py), most played first
}
export type NewsArtistTag = {
  id: number; name: string; tier: WatchTier; plays: number
  match: 'exact' | 'alias' | 'owner'; location: 'title' | 'excerpt'; confidence: 'high' | 'medium' | 'low'
}
export type WatchTier = 'core' | 'adjacent' | 'watch' | 'breakout' | 'dropped'
export type WatchArtist = {
  id: number; name: string; tier: WatchTier; origin: 'listening' | 'manual' | 'related'; aliases: string[]; muted: boolean
  user_edited: boolean; common_word: boolean; common_word_auto: boolean; common_word_override: number | null
  ambiguous_name: boolean; mbid: string | null; deezer_id: number | null; attraction_id: string | null
  plays: number; articles_30d: number; bucket: string | null; seen_live: boolean
}
// Discover (tracker/discovery.py, roadmap M7): candidates with their evidence; momentum is experimental
export type MomentumSignal = {
  provider: string; metric: string; label: string; status: 'collecting' | 'too_small' | 'ready'; ready: boolean
  growing: boolean; counts: boolean; observations: number; latest?: number; weekly_growth?: number; why: string
}
export type Momentum = { ready: boolean; signals: MomentumSignal[]; growing: number; two_signals: boolean; value: number | null; summary: string }
export type Candidate = {
  id: number; name: string; status: 'new' | 'accepted' | 'dismissed'; score: number; why: string[]; tags: string[]
  url: string | null; similar_to: string[]; metrics: Record<string, number>; momentum: Momentum | null
  first_seen: string; breakout: boolean
}
export type DiscoverList = {
  candidates: Candidate[]; refreshed_at: string | null; enabled: boolean; down: string[]
  rules: { min_observations: number; min_days: number; growth_per_week: number; min_mentions: number }
}
export type DiscoverAction = 'watch' | 'adjacent' | 'dismiss' | 'restore'
export type StoryArtist = { id: number; name: string; tier: WatchTier; plays: number; seen_live: boolean }
export type StoryFeedback = 'interested' | 'not_my_lane' | 'already_covered'
export type Story = {
  id: number; key: string; story_type: string; rule: string | null; title: string
  primary_artist: StoryArtist | null; other_artists: StoryArtist[]
  release_title: string | null; release_status: 'rumored' | 'teased' | 'announced' | 'scheduled' | 'released' | null
  release_date: string | null; verification: 'unverified' | 'corroborated' | 'confirmed' | 'conflicting'
  sensitive: boolean; dated: boolean; origin: 'news' | 'catalog'; first_seen: string; last_seen: string
  feedback: StoryFeedback | null; alert_id: number | null
  sources: { id: number; title: string; url: string | null; source_name: string; seen_at: string }[]
  source_count: number
  evidence: { kind: string; provider: string; url: string | null; claim: string; value: string; excerpt: string | null; observed_at: string }[]
  // Music score (tracker/music.py, M5): the queue's layout, with its own components
  score: number | null; band: QueueItem['band']; coverage: number; components: QueueItem['components']
  reasons: string[]; caveats: string[]; angle: string | null; rules_version: string
  philly_shows: { date: string; venue: string | null; url: string | null; headliner: boolean }[]
  trend_notes: TrendMatch[]
}
export type WatchPatch = Partial<{ tier: WatchTier; muted: boolean; aliases: string[]; common_word_override: boolean | null; seen_live: boolean }>
export type NewsSource = {
  key: string; name: string; url: string; enabled: boolean; niches: string[]; poll_minutes: number
  kind: 'rss' | 'youtube'; origin: 'config' | 'musicbrainz'
  official: boolean // an artist's own channel (M8)
  needs_key: boolean // YouTube without YOUTUBE_API_KEY: not read
  last_fetched_at: string | null; last_ok_at: string | null; last_not_modified_at: string | null
  last_error: string | null; failures: number; terms_note: string | null; articles: number; last_24h: number
}
export type NewsHealth = {
  sources: NewsSource[]; checks: Run[]
  youtube?: { enabled: boolean; units_today: number; daily_cap: number }
  general_only?: boolean // the public showcase: headlines only, no stories or artist tags
}

// Vinyl (tracker/vinyl.py): your Discogs collection and its video ideas
export type VinylSource = { n: number; title: string; url: string; kind: string }
export type VinylClaim = { text: string; sources: number[]; verdict: 'supported' | 'partly' | 'unsupported'; note: string }
export type VinylRecord = {
  instance_id: number; release_id: number; artist: string; title: string; pressing: string; year: number | null
  album_first_released: string | null; cover_url: string | null; date_added: string | null
  have: number | null; want: number | null; rating_avg: number | null; rating_count: number | null
  suggested_price: number | null; price_condition: string | null; lowest_price: number | null
  unique_score: number | null; unique_why: string[]; styles: string[]; url: string
}
export type VinylOverview = {
  enabled: boolean; synced_at: string | null; pending_lookups: number
  value: { minimum: string; median: string; maximum: string } | null
  records: VinylRecord[]; formats: Record<string, string>; manual_formats: string[]
}

// --- My shows (tracker/archive_review.py): confirming your concert footage. Local dashboard only. ---
export type ActRole = 'headliner' | 'opener' | 'guest'
export type ShowStatus = 'unmatched' | 'suggested' | 'no_match' | 'confirmed' | 'not_a_show'
export type ListBlock = { number: number; label: string; acts: string[] } // acts headliner first
export type ArchiveShow = {
  id: number; show_date: string; status: ShowStatus; place: string | null; city: string | null; state: string | null
  video_count: number; media_count: number; tiny: boolean; venue: string | null; rating: number | null
  notes: string | null; list_guess: ListBlock[]; list_exact: boolean
  setlistfm_top: { venue: string; acts: string[] } | null
  acts: { artist: string; role: ActRole | null }[] // confirmed bill, billing order
  items?: { kind: 'photo' | 'video'; time: string; thumb: string | null }[] // "probably not a show" rows only
}
export type BillAct = { artist: string; role: ActRole; starts: string } // starts "HH:MM" or ""
export type ShowDetail = ArchiveShow & {
  clips: { time: string; kind: 'video' | 'photo'; seconds: number; favorite: boolean; act: number | null; trimmed_copy: boolean }[]
  candidates: { venue: string; city: string; why: string[]; acts: { artist: string; tour: string | null; songs: number; url: string | null }[] }[]
  bill: BillAct[]; bill_source: 'confirmed' | 'your list' | 'setlist.fm' | ''
  venue_suggestion: string | null; venues: string[]; roles: ActRole[]
}
export type ShowSave = { acts: BillAct[]; venue: string | null; rating: number | null; notes: string | null }
export type ShowSaved = { acts: string[]; venue: string | null; assigned: number; unassigned: number
  ideas: { new_ideas?: number } & Record<string, unknown> }

// Post from Archive (tracker/clips.py): a playable moment from your own footage, ranges in whole milliseconds.
export type ClipLine = { key: string; text: string; why: string }
export type SongSuggestion = { title: string; artist: string; source: 'setlist' | 'search'; other?: boolean }
export type SongRelation = 'cover' | 'feature' | 'guest'
export type ArtistSuggestion = { artist: string; source: 'bill' | 'search' }

export type ClipCard = {
  moment_id: number; rendition_id: number; version: 'original' | 'edited'
  preview_url: string; poster_url: string
  duration_ms: number; start_ms: number; end_ms: number
  analyzed: boolean; reason: string | null; evidence: string | null; stale: boolean
  facts: { artist?: string; venue?: string; year?: number; role?: string; headliners?: string[]; bill?: string[]
           artist_source?: 'you' | 'split' | 'only act'; song?: string
           song_artist?: string; song_relation?: SongRelation; with?: string[]; guests?: string[] }
  hdr: boolean; has_audio: boolean
  full_quality: 'here' | 'icloud' | 'asked'  // icloud: the PC kept only the small copy; asked: on the list to bring back
  alternatives: { id: number; uuid: string; version: string; duration_ms: number }[]
  other_moments: { id: number; start_ms: number; end_ms: number; reason: string | null }[]
  song: { title: string; artist: string | null; act: string | null; on_setlist: number
          status: 'suggested' | 'confirmed' | 'rejected'; provider: string; relation: SongRelation | null } | null
  setlist: string[]
  state: 'saved' | 'skipped' | 'posted' | null
  saved: { id: number; start_ms: number; end_ms: number; overlay: string | null; description: string | null } | null
  overlays: ClipLine[]; descriptions: string[]; hashtags: string[]
  // TikToks this was. exact: found in the video itself (start/end: the part posted, null = all). Otherwise a guess from
  // artist, date and length (My edits only): sure = probably, else might
  maybe_posted?: { url: string | null; posted_at: string; caption: string; views: number | null; sure: boolean
                   exact: boolean; start?: number | null; end?: number | null }[]
}
export type Research = {
  reading: { title: string; url: string; excerpt: string | null; seen_at: string; focus: string; outlet: string; match: string | null }[]
  clips: (ClipCard & { matched_artist: string })[]
}
export type PicksView = 'today' | 'saved' | 'edits'
export type Picks = { day: string; view: PicksView; batch: number | null; cards: ClipCard[]; note: string | null; more?: boolean }
export type FeedView = 'all' | 'edits' | 'saved'
export type Feed = { view: FeedView; ids: number[]; seen: number }
export type ClipActionKind = 'viewed' | 'swiped' | 'saved' | 'skipped' | 'posted'
export type ClipActionBody = { action: ClipActionKind; start_ms?: number; end_ms?: number; overlay?: string
  description?: string; post_url?: string; request_key?: string }
export type ClipActionRow = { id: number; moment_id: number; action: string; undone_at: string | null
  state: ClipCard['state']; saved: ClipCard['saved'] }  // where the clip stands now
export type ClipExport = { export_id: number; url: string; bytes: number; seconds: number }
export type ExportJob = { id: string; state: 'waiting' | 'cutting' | 'done' | 'failed'; progress: number; elapsed: number
  result: ClipExport | null; error: string | null; notes: string[] }

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, { headers: { 'Content-Type': 'application/json' }, ...init })
  if (!res.ok) {
    const body = await res.json().catch(() => ({}))
    // a rejected field comes as a list: [{loc: ['body', 'price_min'], msg: 'Input should be a valid number'}]
    const detail = Array.isArray(body.detail)
      ? body.detail.map((d: { loc?: unknown[]; msg?: string }) => [d.loc?.at(-1), d.msg].filter(Boolean).join(': ')).join('; ')
      : body.detail
    throw new Error(detail || `${res.status} ${res.statusText}`)
  }
  return res.json()
}

// Static mode (`npm run build:static`): the Cloudflare Pages snapshot. No server; data comes from
// JSON files the PC exports after each run (tracker/publish.py), and nothing can be changed.
export const fmtPrice = (n: number) => `$${Number.isInteger(n) ? n : n.toFixed(2)}`
export const priceRange = (min?: number | null, max?: number | null) =>
  min == null ? '' : fmtPrice(min) + (max && max !== min ? `–${fmtPrice(max).slice(1)}` : '')

export const STATIC = import.meta.env.VITE_STATIC === '1'

const snapshots: Record<string, Promise<unknown>> = {}
function snapshot<T>(name: string): Promise<T> {
  snapshots[name] ??= fetch(`data/${name}.json`, { cache: 'no-store' }).then((r) => {
    if (!r.ok) throw new Error(`Snapshot file ${name}.json missing (${r.status})`)
    return r.json()
  })
  return snapshots[name] as Promise<T>
}
// The snapshot holds two weeks of news; the tab's day filter is applied here. Feed dates are ISO strings in UTC.
const since = (days: number) => new Date(Date.now() - days * 864e5).toISOString().slice(0, 19)
const readOnly = () => Promise.reject(new Error('Read-only snapshot: make changes on the local dashboard'))

const staticApi = {
  research: (_id?: number) => Promise.resolve<Research>({ reading: [], clips: [] }),
  summary: () => snapshot<Summary>('summary'),
  job: () => Promise.resolve<Job>({ name: null, started: null, finished: null, error: null, running: false }),
  alerts: (status: 'open' | 'dismissed' | 'all', kind = '') =>
    snapshot<Alert[]>('alerts').then((all) => (status === 'dismissed' ? []
      : all.filter((a) => kind === 'any' || (a.kind === 'vinyl') === (kind === 'vinyl')))),
  vinyl: () => snapshot<VinylOverview>('vinyl').catch(() => ({ enabled: false, synced_at: null, pending_lookups: 0, value: null,
                                                                 records: [], formats: {}, manual_formats: [] })),
  vinylSync: readOnly,
  vinylIdea: readOnly,
  setAlertStatus: readOnly,
  regenerate: readOnly,
  candidates: () => Promise.resolve<DraftCandidate[]>([]),
  lookupContext: readOnly,
  setlist: readOnly,
  setlistLookup: readOnly,
  setlistDraft: readOnly,
  posters: (_id: number) => Promise.resolve<Poster[]>([]), // posters stay off snapshots (they're the venues')
  updateDraft: readOnly,
  events: ({ q = '', genre = '', kind = '', days = 60 }: { q?: string; genre?: string; kind?: EventKind; days?: number }) =>
    snapshot<EventRow[]>('events').then((all) => {
      const end = new Date(Date.now() + days * 864e5).toISOString().slice(0, 10)
      const ofKind = (e: EventRow) => !kind || (kind === 'music' ? !e.segment || e.segment === 'Music'  // as scoring.py
        : kind === 'sports' ? e.segment === 'Sports' : kind === 'local' ? e.segment === 'Experience'
        : e.segment === 'Arts & Theatre' && e.genre === 'Comedy')
      return all.filter((e) => (!genre || e.genre === genre) && ofKind(e) &&
        (q.trim() ? matchesSearch(e, q) : e.local_date <= end))
    }),
  manualEvents: () => Promise.resolve({ events: [] as ManualEvent[], categories: [] as string[] }),
  createManualEvent: readOnly,
  updateManualEvent: readOnly,
  deleteManualEvent: readOnly,
  genres: () => snapshot<string[]>('genres'),
  runs: () => snapshot<Run[]>('runs'),
  health: () => Promise.resolve<SourceCheck[]>([]),
  remoteEdits: () => Promise.resolve<RemoteEdits>({ enabled: false, host: null, edits: [] }),
  triggerRun: readOnly,
  posts: () => snapshot<Post[]>('posts'),
  queue: (section: 'main' | 'recaps' = 'main') =>  // the snapshot has the main list only
    snapshot<Queue>('queue').then((q) => section === 'main' ? q : { ...q, items: [] }),
  alertsByIds: (ids: number[]) => snapshot<Alert[]>('alerts').then((all) => all.filter((a) => ids.includes(a.id))),
  calendar: (_start?: string) => snapshot<Calendar>('calendar'),
  updateAlert: readOnly,
  analytics: (groupBy: Analytics['group_by']) =>
    snapshot<Record<string, Analytics>>('analytics').then((all) => all[groupBy]),
  createPost: readOnly,
  updatePost: readOnly,
  deletePost: readOnly,
  addMetrics: readOnly,
  deleteMetrics: readOnly,
  trends: () => snapshot<TrendNote[]>('trends').catch(() => [] as TrendNote[]), // older snapshots have no file
  createTrend: readOnly,
  updateTrend: readOnly,
  deleteTrend: readOnly,
  news: (days: number, mine = false) => snapshot<NewsArticle[]>('news').catch(() => [] as NewsArticle[])
    .then((all) => all.filter((a) => a.seen_at >= since(days) && (!mine || a.artists.length > 0))),
  newsSources: () => snapshot<NewsHealth>('news_sources').catch(() => ({ sources: [], checks: [] })),
  watchlist: () => Promise.resolve<WatchArtist[]>([]),
  stories: (days: number, origin?: Story['origin'], sort: 'score' | 'recent' = 'score') =>
    snapshot<Story[]>('stories').catch(() => [] as Story[]).then((all) => {
      const out = all.filter((s) => s.last_seen >= since(days) && (!origin || s.origin === origin))
      return sort === 'recent' ? [...out].sort((x, y) => y.last_seen.localeCompare(x.last_seen)) : out
    }),
  storyFeedback: readOnly,
  sendStory: readOnly,
  discover: (_status: Candidate['status'] = 'new') =>
    Promise.resolve<DiscoverList>({ candidates: [], refreshed_at: null, down: [], enabled: false,
      rules: { min_observations: 3, min_days: 7, growth_per_week: 0.03, min_mentions: 2 } }),
  decideCandidate: readOnly,
  candidatesIdea: readOnly,
  addWatch: readOnly,
  updateWatch: readOnly,
  archiveShows: (_which: 'waiting' | 'confirmed' | 'skipped' | 'all' = 'waiting') => Promise.resolve<ArchiveShow[]>([]),
  archiveShow: readOnly,
  confirmShow: readOnly,
  skipShow: readOnly,
  unskipShow: readOnly,
  picks: (_view: PicksView = 'today', _after?: number) => Promise.resolve<Picks>({ day: '', view: 'today', batch: null, cards: [], note: null }),
  morePicks: readOnly,
  feed: (view: FeedView) => Promise.resolve<Feed>({ view, ids: [], seen: 0 }),
  feedCards: async (_ids: number[], _view: FeedView): Promise<ClipCard[]> => [],
  exportClip: readOnly,
  clipAction: readOnly,
  undoClipAction: readOnly,
  setClipArtist: readOnly,
  decideClipSong: readOnly,
  nameClipSong: readOnly,
  songSearch: async (_momentId: number, _q: string, _signal?: AbortSignal): Promise<SongSuggestion[]> => [],
  startExport: readOnly,
  exportJob: readOnly,
  addClipArtist: readOnly,
  removeClipArtist: readOnly,
  artistSearch: async (_momentId: number, _q: string, _signal?: AbortSignal): Promise<ArtistSuggestion[]> => [],
}

const liveApi = {
  summary: () => req<Summary>('/api/summary'),
  job: () => req<Job>('/api/job'),
  // kind: '' events + music, 'vinyl', or 'any' (every idea, for What to post, which needs all of them)
  alerts: (status: 'open' | 'dismissed' | 'all', kind = '') =>
    req<Alert[]>(`/api/alerts?status=${status}${kind ? `&kind=${kind}` : ''}${kind === 'any' ? '&limit=1000' : ''}`),
  vinyl: () => req<VinylOverview>('/api/vinyl'),
  vinylSync: () => req<Job>('/api/vinyl/sync', { method: 'POST' }),
  vinylIdea: (instanceId: number, format: string) =>
    req<{ alert_id: number }>(`/api/vinyl/${instanceId}/idea`, { method: 'POST', body: JSON.stringify({ format }) }),
  setAlertStatus: (id: number, status: Alert['status']) =>
    req(`/api/alerts/${id}`, { method: 'PATCH', body: JSON.stringify({ status }) }),
  regenerate: (id: number, angle?: string, notes?: RedraftRequest) =>
    req<Job>(`/api/alerts/${id}/draft${angle ? `?angle=${encodeURIComponent(angle)}` : ''}`,
             { method: 'POST', ...(notes ? { body: JSON.stringify(notes) } : {}) }),
  candidates: (id: number, q?: string) =>
    req<DraftCandidate[]>(`/api/alerts/${id}/candidates${q ? `?q=${encodeURIComponent(q)}` : ''}`),
  posters: (id: number) => req<Poster[]>(`/api/alerts/${id}/posters`),
  lookupContext: (id: number, refresh = false) =>
    req<{ context: WebContext; usage: ContextUsage }>(`/api/alerts/${id}/context${refresh ? '?refresh=true' : ''}`, { method: 'POST' }),
  updateDraft: (id: number, fields: Partial<Pick<Draft, 'status' | 'notes' | 'hook' | 'script' | 'caption' | 'hashtags'>>) =>
    req(`/api/drafts/${id}`, { method: 'PATCH', body: JSON.stringify(fields) }),
  events: (params: { q?: string; genre?: string; kind?: EventKind; days?: number }) =>
    req<EventRow[]>('/api/events?' + new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v ?? '')]))),
  manualEvents: () => req<{ events: ManualEvent[]; categories: string[] }>('/api/manual-events'),
  createManualEvent: (fields: ManualEventInput) =>
    req<{ id: number }>('/api/manual-events', { method: 'POST', body: JSON.stringify(fields) }),
  updateManualEvent: (id: number, fields: ManualEventInput) =>
    req(`/api/manual-events/${id}`, { method: 'PATCH', body: JSON.stringify(fields) }),
  deleteManualEvent: (id: number) => req(`/api/manual-events/${id}`, { method: 'DELETE' }),
  genres: () => req<string[]>('/api/genres'),
  runs: () => req<Run[]>('/api/runs'),
  health: () => req<SourceCheck[]>('/api/health'),
  remoteEdits: () => req<RemoteEdits>('/api/remote-edits'),
  triggerRun: () => req<Job>('/api/run', { method: 'POST' }),
  publish: () => req<Job>('/api/publish', { method: 'POST' }),
  posts: () => req<Post[]>('/api/posts'),
  queue: (section: 'main' | 'recaps' = 'main') => req<Queue>(`/api/queue?section=${section}`),
  // Just these ideas (any kind): the cards What to post and Recaps list
  alertsByIds: (ids: number[]) =>
    ids.length ? req<Alert[]>(`/api/alerts?status=all&ids=${ids.join(',')}`) : Promise.resolve<Alert[]>([]),
  calendar: (start?: string) => req<Calendar>(`/api/calendar${start ? `?start=${start}` : ''}`),
  updateAlert: (id: number, fields: AlertPatch) =>
    req(`/api/alerts/${id}`, { method: 'PATCH', body: JSON.stringify(fields) }),
  analytics: (groupBy: Analytics['group_by']) => req<Analytics>(`/api/analytics?group_by=${groupBy}`),
  createPost: (fields: PostInput) => req<{ id: number }>('/api/posts', { method: 'POST', body: JSON.stringify(fields) }),
  updatePost: (id: number, fields: PostInput) =>
    req(`/api/posts/${id}`, { method: 'PATCH', body: JSON.stringify(fields) }),
  deletePost: (id: number) => req(`/api/posts/${id}`, { method: 'DELETE' }),
  addMetrics: (postId: number, fields: MetricsInput) =>
    req<{ id: number }>(`/api/posts/${postId}/metrics`, { method: 'POST', body: JSON.stringify(fields) }),
  deleteMetrics: (id: number) => req(`/api/metrics/${id}`, { method: 'DELETE' }),
  trends: () => req<TrendNote[]>('/api/trends'),
  createTrend: (fields: TrendInput) => req<{ id: number }>('/api/trends', { method: 'POST', body: JSON.stringify(fields) }),
  updateTrend: (id: number, fields: TrendInput) =>
    req(`/api/trends/${id}`, { method: 'PATCH', body: JSON.stringify(fields) }),
  deleteTrend: (id: number) => req(`/api/trends/${id}`, { method: 'DELETE' }),
  news: (days: number, mine = false) => req<NewsArticle[]>(`/api/news?days=${days}${mine ? '&mine=true' : ''}`),
  newsSources: () => req<NewsHealth>('/api/news/sources'),
  watchlist: () => req<WatchArtist[]>('/api/watchlist'),
  stories: (days: number, origin?: Story['origin'], sort: 'score' | 'recent' = 'score') =>
    req<Story[]>(`/api/news/stories?days=${days}&sort=${sort}${origin ? `&origin=${origin}` : ''}`),
  storyFeedback: (id: number, feedback: StoryFeedback | null) =>
    req<{ ok: boolean }>(`/api/news/stories/${id}/feedback`, { method: 'POST', body: JSON.stringify({ feedback }) }),
  sendStory: (id: number) => req<{ alert_id: number }>(`/api/news/stories/${id}/send`, { method: 'POST' }),
  discover: (status: Candidate['status'] = 'new') => req<DiscoverList>(`/api/discover?status=${status}`),
  decideCandidate: (id: number, action: DiscoverAction) =>
    req<{ id: number; status: string }>(`/api/discover/${id}/decide`, { method: 'POST', body: JSON.stringify({ action }) }),
  candidatesIdea: (ids: number[]) =>
    req<{ alert_id: number }>('/api/discover/idea', { method: 'POST', body: JSON.stringify({ ids }) }),
  addWatch: (name: string, tier: WatchTier, aliases: string[] = []) =>
    req<{ id: number }>('/api/watchlist', { method: 'POST', body: JSON.stringify({ name, tier, aliases }) }),
  updateWatch: (id: number, fields: WatchPatch) =>
    req<WatchArtist>(`/api/watchlist/${id}`, { method: 'PATCH', body: JSON.stringify(fields) }),
  archiveShows: (which: 'waiting' | 'confirmed' | 'skipped' | 'all' = 'waiting') =>
    req<ArchiveShow[]>(`/api/archive/shows?which=${which}`),
  archiveShow: (id: number) => req<ShowDetail>(`/api/archive/shows/${id}`),
  confirmShow: (id: number, body: ShowSave) =>
    req<ShowSaved>(`/api/archive/shows/${id}/confirm`, { method: 'POST', body: JSON.stringify(body) }),
  skipShow: (id: number) => req<{ ok: boolean }>(`/api/archive/shows/${id}/skip`, { method: 'POST' }),
  unskipShow: (id: number) => req<{ ok: boolean }>(`/api/archive/shows/${id}/unskip`, { method: 'POST' }),
  setlist: (alertId: number, attractionId?: string) =>
    req<SetlistCard>(`/api/alerts/${alertId}/setlist${attractionId ? `?attraction_id=${encodeURIComponent(attractionId)}` : ''}`),
  setlistLookup: (alertId: number, attractionId: string) =>
    req<{ step: string }>(`/api/alerts/${alertId}/setlist?attraction_id=${encodeURIComponent(attractionId)}`, { method: 'POST' }),
  setlistDraft: (alertId: number, attraction_id: string, likely: string[], hopes: string[]) =>
    req<{ draft_id: number }>(`/api/alerts/${alertId}/setlist/draft`, { method: 'POST', body: JSON.stringify({ attraction_id, likely, hopes }) }),
  research: (id?: number) => req<Research>(id ? `/api/research?alert_id=${id}` : '/api/research'),
  picks: (view: PicksView = 'today', after?: number) =>
    req<Picks>(`/api/archive/picks?view=${view}${after ? `&after=${after}` : ''}`),
  feed: (view: FeedView) => req<Feed>(`/api/archive/feed?view=${view}`),
  feedCards: (ids: number[], view: FeedView) => req<ClipCard[]>(`/api/archive/feed/cards?ids=${ids.join(',')}&view=${view}`),
  morePicks: () => req<Picks>('/api/archive/picks/next', { method: 'POST' }),
  exportClip: (momentId: number, start_ms: number, end_ms: number) =>
    req<ClipExport>(`/api/archive/moments/${momentId}/export`, { method: 'POST', body: JSON.stringify({ start_ms, end_ms }) }),
  clipAction: (momentId: number, body: ClipActionBody) =>
    req<ClipActionRow>(`/api/archive/moments/${momentId}/feedback`, { method: 'POST', body: JSON.stringify(body) }),
  undoClipAction: (actionId: number) => req<ClipActionRow>(`/api/archive/actions/${actionId}/undo`, { method: 'POST' }),
  setClipArtist: (momentId: number, artist: string | null) =>
    req<ClipCard>(`/api/archive/moments/${momentId}/act`, { method: 'POST', body: JSON.stringify({ artist }) }),
  decideClipSong: (momentId: number, confirm: boolean) =>
    req<ClipCard>(`/api/archive/moments/${momentId}/song`, { method: 'POST', body: JSON.stringify({ confirm }) }),
  nameClipSong: (momentId: number, title: string, artist?: string, relation?: SongRelation) =>
    req<ClipCard>(`/api/archive/moments/${momentId}/song`, { method: 'POST', body: JSON.stringify({ title, artist, relation }) }),
  // the cut runs on the PC in the background: start it, then poll for its progress
  startExport: (momentId: number, start_ms: number, end_ms: number) =>
    req<ExportJob>(`/api/archive/moments/${momentId}/export-job`, { method: 'POST', body: JSON.stringify({ start_ms, end_ms }) }),
  exportJob: (jobId: string) => req<ExportJob>(`/api/archive/export-jobs/${jobId}`),
  addClipArtist: (momentId: number, artist: string, role?: 'guest') =>
    req<ClipCard>(`/api/archive/moments/${momentId}/artists`, { method: 'POST', body: JSON.stringify({ artist, role }) }),
  removeClipArtist: (momentId: number, artist: string) =>
    req<ClipCard>(`/api/archive/moments/${momentId}/artists?artist=${encodeURIComponent(artist)}`, { method: 'DELETE' }),
  artistSearch: (momentId: number, q: string, signal?: AbortSignal) =>
    req<ArtistSuggestion[]>(`/api/archive/moments/${momentId}/artist-search?q=${encodeURIComponent(q)}`, { signal }),
  // as you type a song: that night's setlist first, then Deezer (the clip's artist's songs when known)
  songSearch: (momentId: number, q: string, signal?: AbortSignal) =>
    req<SongSuggestion[]>(`/api/archive/moments/${momentId}/song-search?q=${encodeURIComponent(q)}`, { signal }),
}

export const api: typeof liveApi = STATIC ? { ...staticApi, publish: readOnly } : liveApi
