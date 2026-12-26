import { useCallback, useEffect, useState } from 'react'
import { api, STATIC, type Job, type Summary } from './api'
import AlertsView from './views/AlertsView'
import CalendarView from './views/CalendarView'
import EventsView from './views/EventsView'
import NewsView from './views/NewsView'
import PostView from './views/PostView'
import PostsView from './views/PostsView'
import QueueView from './views/QueueView'
import RunsView from './views/RunsView'
import ShowsView from './views/ShowsView'
import VinylView from './views/VinylView'

type Tab = 'queue' | 'post' | 'recaps' | 'calendar' | 'alerts' | 'posts' | 'shows' | 'events' | 'runs' | 'news' | 'vinyl'
// Calendar and Music news are separate nice-to-have tabs, last (music news merges into What to post later, roadmap M9).
// Recaps sits next to What to post: the same cards, for the many broad roundups (tracker/recaps.py).
// My shows and Post from Archive (your concert footage) are local only: never in the public snapshot.
const TABS: Tab[] = ['queue', 'post', 'recaps', 'alerts', 'posts', 'shows', 'events', 'runs', 'calendar', 'news', 'vinyl']

const tabFromHash = () => TABS.find((t) => `#${t}` === window.location.hash || window.location.hash.startsWith(`#${t}/`)) ?? 'queue'

export default function App() {
  // The tab lives in the URL hash (#alerts), so a tab can be bookmarked on the phone
  const [tab, setTabState] = useState<Tab>(tabFromHash)
  const setTab = (t: Tab) => { setTabState(t); history.replaceState(null, '', t === 'queue' ? location.pathname + location.search : `#${t}`) }
  const [summary, setSummary] = useState<Summary | null>(null)
  const [job, setJob] = useState<Job | null>(null)
  const [refreshKey, setRefreshKey] = useState(0) // bump to make views reload
  const [error, setError] = useState<string | null>(null)
  const [failed, setFailed] = useState('') // a tap or a load that failed and that no view reported itself

  const refresh = useCallback(() => {
    api.summary().then((s) => { setSummary(s); setError(null) }).catch((e) => setError(String(e)))
    setRefreshKey((k) => k + 1)
  }, [])

  useEffect(() => { // a bookmark or link to another tab, opened while the page is already open
    const sync = () => setTabState(tabFromHash())
    window.addEventListener('hashchange', sync)
    return () => window.removeEventListener('hashchange', sync)
  }, [])

  // Nothing fails silently: whatever a view doesn't handle ends up in the bar at the bottom of the screen
  useEffect(() => {
    const report = (e: PromiseRejectionEvent) => {
      if (e.reason instanceof DOMException) return // a video that was paused before it started, a cancelled request
      setFailed(String((e.reason as Error)?.message ?? e.reason))
    }
    window.addEventListener('unhandledrejection', report)
    return () => window.removeEventListener('unhandledrejection', report)
  }, [])

  useEffect(() => { // back to a page left open for a while: it may be showing yesterday
    let left = 0
    const seen = () => {
      if (document.hidden) left = Date.now()
      else if (left && Date.now() - left > 5 * 60e3) refresh()
    }
    document.addEventListener('visibilitychange', seen)
    return () => document.removeEventListener('visibilitychange', seen)
  }, [refresh])

  useEffect(() => { api.summary().then(setSummary).catch((e) => setError(String(e))) }, [])

  // Poll the background job; refresh everything when one finishes. Keyed on the finish time, not on seeing it
  // running: a templated draft finishes between two polls, so the poll may never see it run.
  useEffect(() => {
    if (STATIC) return // nothing runs on a snapshot
    let lastFinished: string | undefined // the last finished job seen; undefined until the first poll
    const tick = () =>
      api.job().then((j) => {
        setJob(j)
        const key = `${j.started}|${j.finished}`
        if (j.running) lastFinished ??= '' // opened mid-job: its end counts as new
        if (lastFinished !== undefined && !j.running && key !== lastFinished) refresh()
        if (!j.running) lastFinished = key
      }).catch(() => {})
    tick()
    const id = setInterval(tick, 3000)
    return () => clearInterval(id)
  }, [refresh])

  const runNow = async () => {
    setError(null)
    try {
      setJob(await api.triggerRun())
    } catch (e) {
      setError(String(e))
    }
  }

  const publishNow = async () => {
    setError(null)
    try {
      setJob(await api.publish())
    } catch (e) {
      setError(String(e))
    }
  }

  const last = summary?.last_run
  return (
    <div className="app">
      <header>
        <div className="brand">
          <h1>Philly Events</h1>
          <span className="muted">content assistant · nothing posts automatically</span>
        </div>
        <div className="stats">
          <Stat label="upcoming events" value={summary?.upcoming_events} />
          <Stat label="open alerts" value={summary?.open_alerts} />
          <Stat label="drafts to review" value={summary?.pending_drafts} />
          <Stat label="posted this week" value={summary?.posts_this_week} />
        </div>
        {STATIC ? (
          <div className="run-box">
            <span className="pill">Read-only snapshot</span>
            <span className="muted small">
              {summary?.generated_at ? `Updated ${fmtWhen(summary.generated_at)}` : ''}
            </span>
          </div>
        ) : (
          <div className="run-box">
            <div className="actions-inline">
              <button onClick={runNow} disabled={job?.running || !summary?.has_tm_key}
                      title={summary?.has_tm_key ? '' : 'Add TICKETMASTER_CONSUMER_KEY to .env'}>
                {job?.running ? 'Working…' : 'Run pipeline now'}
              </button>
              {summary?.publish != null && (  // null = Pages snapshot turned off
                <button className="ghost" onClick={publishNow} disabled={job?.running}
                        title="Push a read-only snapshot to Cloudflare Pages">
                  Publish snapshot
                </button>
              )}
            </div>
            <span className="muted small">
              {job?.running
                ? `${job.name} since ${job.started?.slice(11)}`
                : last
                  ? `Last run ${fmtWhen(last.started_at)} · ${last.ok ? 'ok' : 'FAILED'}`
                  : 'No runs yet'}
            </span>
            {summary?.publish && (
              <span className={`small ${summary.publish.ok ? 'muted' : 'error-text'}`}>
                Web snapshot {fmtWhen(summary.publish.at)}: {summary.publish.message}
              </span>
            )}
          </div>
        )}
      </header>

      {STATIC && (
        <div className="banner">
          {summary?.showcase
            ? <>Read-only demo of a tool I built for my Philly events TikTok. It reads Ticketmaster, venue calendars,
              music news and my Discogs collection, scores what's worth posting, and drafts scripts whose facts are
              checked against the data. Nothing posts automatically. Real data, updated after each run
              {summary.repo_url ? <> · <a href={summary.repo_url}>code on GitHub</a></> : null}.</>
            : summary?.edit_url
            ? <>Read-only copy, updated after each run. To make changes, open the <a href={summary.edit_url}>live
              dashboard</a>.</>
            : <>Read-only copy of the dashboard. Copy buttons work; edits and draft status changes happen on the
              mini PC at 127.0.0.1:8765 and show up here after the next publish.</>}
        </div>
      )}
      {!STATIC && summary && !summary.has_tm_key && (
        <div className="banner">TICKETMASTER_CONSUMER_KEY is missing from <code>.env</code>, so the pipeline can't fetch.</div>
      )}
      {job?.error && !job.running && <div className="banner error">Last job failed: {job.error}</div>}
      {!!summary?.source_problems?.length && (
        <div className="banner">
          Source problem: {summary.source_problems.map((p) => `${p.source} (${p.error})`).join(' · ')}.
          What it found before is kept; details on the Runs tab.
        </div>
      )}
      {error && <div className="banner error">{error}</div>}

      <nav>
        {TABS.filter((t) => !(STATIC && (t === 'recaps' || t === 'shows' || t === 'post'))).map((t) => (  // snapshots carry the main list only
          <button key={t} className={tab === t ? 'tab active' : 'tab'} onClick={() => setTab(t)}>
            {{ queue: 'What to post', post: 'Post from Archive', recaps: 'Recaps', calendar: 'Calendar', alerts: 'Alerts & drafts', posts: 'Posted', shows: 'My shows', events: 'Events', runs: 'Runs', news: 'Music news', vinyl: 'Vinyl' }[t]}
            {t === 'posts' && !!summary?.metrics_due && <span className="badge" title="posts waiting for 24h/7d numbers">{summary.metrics_due}</span>}
          </button>
        ))}
      </nav>

      <main>
        {tab === 'queue' && <QueueView refreshKey={refreshKey} busy={!!job?.running} job={job} summary={summary} onJob={setJob} onChange={refresh} />}
        {tab === 'post' && !STATIC && <PostView />}
        {tab === 'recaps' && <QueueView key="recaps" section="recaps" refreshKey={refreshKey} busy={!!job?.running} job={job} summary={summary} onJob={setJob} onChange={refresh} />}
        {tab === 'calendar' && <CalendarView refreshKey={refreshKey} onChange={refresh} />}
        {tab === 'alerts' && <AlertsView refreshKey={refreshKey} busy={!!job?.running} job={job} onJob={setJob} onChange={refresh} />}
        {tab === 'posts' && <PostsView refreshKey={refreshKey} onChange={refresh} />}
        {tab === 'shows' && !STATIC && <ShowsView refreshKey={refreshKey} onChange={refresh} />}
        {tab === 'events' && <EventsView refreshKey={refreshKey} />}
        {tab === 'runs' && <RunsView refreshKey={refreshKey} summary={summary} />}
        {tab === 'news' && <NewsView refreshKey={refreshKey} />}
        {tab === 'vinyl' && <VinylView refreshKey={refreshKey} busy={!!job?.running} job={job} onJob={setJob} onChange={refresh} />}
      </main>
      {failed && <div className="fail-bar" role="alert">
        <span>That didn't work: {failed}</span>
        <button onClick={() => { setFailed(''); refresh() }}>Reload</button>
        <button className="ghost" onClick={() => setFailed('')} aria-label="Dismiss">✕</button>
      </div>}
    </div>
  )
}

function Stat({ label, value }: { label: string; value?: number }) {
  return (
    <div className="stat">
      <strong>{value ?? '–'}</strong>
      <span>{label}</span>
    </div>
  )
}

export function fmtWhen(iso: string) {
  return new Date(iso).toLocaleString(undefined, { weekday: 'short', month: 'short', day: 'numeric', hour: 'numeric', minute: '2-digit' })
}
