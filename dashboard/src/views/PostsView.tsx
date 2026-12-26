import { useEffect, useState } from 'react'
import {
  api, COUNT_METRICS, STATIC, VIDEO_STYLES,
  type Analytics, type Checkpoint, type Metrics, type MetricsInput, type Post, type PostInput, type VideoStyle,
} from '../api'
import { useSaving } from '../hooks'
import { fmtWhen } from '../App'

// Alert formats (facts.format) plus "other" for videos that didn't come from an alert.
export const FORMAT_LABEL: Record<string, string> = {
  new_tour: 'Just announced',
  presale: 'Presale / on-sale',
  weekend: 'Weekend roundup',
  stacked_month: 'Stacked month',
  status_change: 'Status change',
  team_week: 'Home games this week',
  big_game: 'Big game',
  experience: 'Philly happening',
  things_to_do: 'Things to do',
  other: 'Other',
}

const METRIC_LABEL: Record<string, string> = {
  views: 'Views', likes: 'Likes', comments: 'Comments', shares: 'Shares', saves: 'Saves',
  followers_gained: 'New followers', avg_watch_seconds: 'Avg watch (s)', completion_rate: 'Watched full (%)',
}

// <input type="datetime-local"> works in local time without a zone; the API wants UTC with one.
const localNow = () => new Date(Date.now() - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16)
const toUtc = (local: string) => new Date(local).toISOString()
const num = (v: string) => (v.trim() === '' ? undefined : Number(v))

function fmtAge(hours: number) {
  return hours < 48 ? `${Math.round(hours)}h` : `${Math.round(hours / 24)}d`
}

export default function PostsView({ refreshKey, onChange }: { refreshKey: number; onChange: () => void }) {
  const [posts, setPosts] = useState<Post[] | null>(null)
  const [adding, setAdding] = useState(false)
  useEffect(() => {
    let current = true
    api.posts().then((rows) => { if (current) setPosts(rows) })
    return () => { current = false }
  }, [refreshKey])

  if (!posts) return <p className="muted">Loading…</p>
  return (
    <>
      <AnalyticsTable refreshKey={refreshKey} posts={posts.length} />
      <div className="toolbar">
        <h3 className="section-title">Posted videos</h3>
        {!STATIC && !adding && <button onClick={() => setAdding(true)}>Log a video</button>}
        <span className="muted small">
          Log videos from a draft with “Log as posted”, or here for anything else. Numbers come from TikTok’s
          analytics; add them about 24 hours and 7 days after posting.
        </span>
      </div>
      {adding && <PostForm onDone={() => { setAdding(false); onChange() }} onCancel={() => setAdding(false)} />}
      {posts.length === 0 && <p className="muted">No videos logged yet.</p>}
      {posts.map((p) => <PostCard key={p.id} post={p} onChange={onChange} />)}
    </>
  )
}

const GOALS = {
  completion_rate: 'Completion %', views: 'Views', shares: 'Shares /1k', saves: 'Saves /1k',
  followers_gained: 'Follows /1k', comments: 'Comments /1k', avg_watch_seconds: 'Watch time (s)',
}
type Goal = keyof typeof GOALS

function AnalyticsTable({ refreshKey, posts }: { refreshKey: number; posts: number }) {
  const [groupBy, setGroupBy] = useState<Analytics['group_by']>(STATIC ? 'format' : 'hook_type')
  const [goal, setGoal] = useState<Goal>('completion_rate')
  const [cp, setCp] = useState<Checkpoint>('24h')
  const [data, setData] = useState<Analytics | null>(null)
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  useEffect(() => {
    let current = true
    if (posts) api.analytics(groupBy).then((result) => {
      if (current) { setData(result); setError('') }
    }).catch((e) => { if (current) setError(String(e)) })
    return () => { current = false }
  }, [groupBy, refreshKey, posts, retry])
  if (!posts) return <p className="card">Log your opening line and format, then add views and completion at 24 hours or 7 days to compare what holds attention.</p>
  if (error) return <p className="warn">Couldn’t compare posts. {error} <button onClick={() => setRetry(retry + 1)}>Retry</button></p>
  if (!data || data.group_by !== groupBy) return <p>Comparing your posts…</p>
  const [lo, hi] = data.checkpoints[cp].window_hours
  const rate = (v: number | null) => (v === null ? '–' : v.toFixed(1))
  const ranked = data.groups.map((g) => {
    const c = g.checkpoints[cp]
    const value = goal === 'views' ? c.median_views : goal === 'completion_rate' || goal === 'avg_watch_seconds'
      ? c[goal] : c.per_1k_views[goal]
    const count = c.samples?.[goal] ?? (goal === 'views' ? c.n : 0)
    return { ...g, c, value, count, eligible: value != null && count >= data.min_posts && g.group !== 'unknown' }
  }).sort((a, b) => Number(b.eligible) - Number(a.eligible) || (b.value ?? -1) - (a.value ?? -1))
  const [best, next] = ranked.filter((r) => r.eligible)
  const example = best?.c.examples?.[goal]
  const name = (s: string) => groupBy === 'format' ? FORMAT_LABEL[s] ?? s : s

  return (
    <section className="card analytics">
      <div className="toolbar">
        <h3 className="section-title">What held attention?</h3>
        <select aria-label="Group videos" value={groupBy} onChange={(e) => setGroupBy(e.target.value as Analytics['group_by'])}>
          {!STATIC && <>
            <option value="hook_type">by opening line</option>
            <option value="angle">by draft angle</option>
            <option value="series">by series</option>
          </>}
          <option value="format">by format</option>
          <option value="video_style">by video style</option>
          <option value="pillar">by topic</option>
          <option value="music_format">by music format</option>
        </select>
        <select aria-label="Success metric" value={goal} onChange={(e) => setGoal(e.target.value as Goal)}>
          {Object.entries(GOALS).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
        <select aria-label="Age at measurement" value={cp} onChange={(e) => setCp(e.target.value as Checkpoint)}>
          <option value="24h">at ~24 hours</option>
          <option value="7d">at ~7 days</option>
        </select>
      </div>
      <div className="performance-note" aria-live="polite">
        {next && best.value !== next.value
          ? <><strong>Try {name(best.group)} again.</strong> Median {GOALS[goal].toLowerCase()} at {cp} was {best.value} across {best.count} videos,
              compared with {next.value} for {name(next.group)} ({next.count} videos). Test it on a similar topic.
              {example && <p>Highest recorded {GOALS[goal].toLowerCase()} with a hook in this group · {example.value} · “{example.hook}”</p>}</>
          : next ? <>The leading groups are tied on {GOALS[goal].toLowerCase()}. Try another metric.</>
          : <>Compare two groups with at least {data.min_posts} videos each. Log views and {goal === 'views' ? 'the observation time' : METRIC_LABEL[goal].toLowerCase()} at {cp}.</>}
        {groupBy === 'hook_type' && <div className="small muted">Grouped by wording and punctuation in the hook you logged. Blank hooks are excluded.</div>}
        {groupBy === 'angle' && <div className="small muted">Only posts linked to a draft with a chosen angle are included.</div>}
      </div>
      <div className="table-wrap">
        <table className="events">
          <thead>
            <tr><th>Group</th><th>Videos</th><th>With {GOALS[goal].toLowerCase()}</th><th>Median views</th><th>Full %</th><th>Watch (s)</th>
              <th>Shares /1k</th><th>Saves /1k</th><th>Comments /1k</th><th>Follows /1k</th></tr>
          </thead>
          <tbody>
            {ranked.map((g) => {
              const c = g.c
              return (
                <tr key={g.group} className={g.eligible ? '' : 'thin'}>
                  <td>{name(g.group)}
                    {g.c.examples?.[goal] && <details className="hook-example">
                      <summary>See hook</summary>“{g.c.examples[goal].hook}” · {g.c.examples[goal].value}
                    </details>}
                  </td>
                  <td>{g.posts}</td>
                  <td>{g.count}{!g.eligible && <span className="muted small"> · excluded</span>}</td>
                  <td>{c.median_views?.toLocaleString() ?? '–'}</td>
                  <td>{rate(c.completion_rate ?? null)}</td>
                  <td>{rate(c.avg_watch_seconds ?? null)}</td>
                  <td>{rate(c.per_1k_views.shares)}</td>
                  <td>{rate(c.per_1k_views.saves)}</td>
                  <td>{rate(c.per_1k_views.comments)}</td>
                  <td>{rate(c.per_1k_views.followers_gained)}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <p className="muted small">
        Medians of each video’s numbers recorded {lo}–{hi} hours after posting, so videos are compared at the same
        age. Each metric uses only recorded values with positive views. “–” means missing. These patterns can also reflect the topic or length.
      </p>
    </section>
  )
}

/** Log a published video. From a draft, pass alertId/draftId/hook; the title and format come from the alert. */
export function PostForm({ alertId, draftId, hook = '', onDone, onCancel }: {
  alertId?: number; draftId?: number; hook?: string; onDone: () => void; onCancel: () => void
}) {
  const fromAlert = alertId !== undefined
  const [f, setF] = useState({ posted_at: localNow(), url: '', title: '', format: 'other', video_style: '', length: '', hook, notes: '', series: '' })
  const [error, setError] = useState<string | null>(null)
  const [saving, run] = useSaving()
  const set = (k: keyof typeof f) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value })

  const save = () => run(async () => {
    setError(null)
    if (!f.posted_at) { setError('Add when you posted it.'); return }
    const body: PostInput = {
      alert_id: alertId, draft_id: draftId, posted_at: toUtc(f.posted_at),
      url: f.url.trim() || undefined, hook: f.hook.trim() || undefined, notes: f.notes.trim() || undefined,
      video_style: (f.video_style || undefined) as VideoStyle | undefined, length_seconds: num(f.length),
      series: f.series.trim() || undefined,
      ...(fromAlert ? {} : { title: f.title, format: f.format }),
    }
    try {
      await api.createPost(body)
      onDone()
    } catch (e) {
      setError(String(e))
    }
  })

  return (
    <div className="post-form">
      <div className="form-grid">
        <label>Posted at<input type="datetime-local" value={f.posted_at} onChange={set('posted_at')} /></label>
        <label>TikTok link<input placeholder="https://www.tiktok.com/@…/video/…" value={f.url} onChange={set('url')} /></label>
        {!fromAlert && <label>Title<input value={f.title} onChange={set('title')} /></label>}
        {!fromAlert && (
          <label>Format
            <select value={f.format} onChange={set('format')}>
              {Object.entries(FORMAT_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          </label>
        )}
        <label>Video style
          <select value={f.video_style} onChange={set('video_style')}>
            <option value="">—</option>
            {VIDEO_STYLES.map((s) => <option key={s} value={s}>{s}</option>)}
          </select>
        </label>
        <label>Length (s)<input type="number" min="1" value={f.length} onChange={set('length')} /></label>
        <label>Series<input value={f.series} maxLength={60} placeholder={fromAlert ? 'Use idea’s series' : 'Optional'} onChange={set('series')} /></label>
      </div>
      <label className="wide">Hook you used<input value={f.hook} onChange={set('hook')} /></label>
      <label className="wide">Notes<input placeholder="optional" value={f.notes} onChange={set('notes')} /></label>
      {error && <div className="warn">{error}</div>}
      <div className="actions-inline">
        <button onClick={save} disabled={saving}>{saving ? 'Saving…' : 'Save'}</button>
        <button className="ghost" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  )
}

function MetricsForm({ postId, onDone, onCancel }: { postId: number; onDone: () => void; onCancel: () => void }) {
  const fields = [...COUNT_METRICS, 'avg_watch_seconds', 'completion_rate'] as const
  const [observed, setObserved] = useState(localNow())
  const [vals, setVals] = useState<Record<string, string>>({})
  const [saving, run] = useSaving()
  const [error, setError] = useState<string | null>(null)

  const save = () => run(async () => {
    setError(null)
    if (!observed) { setError('Add when you read these numbers.'); return }
    const body: MetricsInput = { observed_at: toUtc(observed) }
    for (const k of fields) {
      const v = num(vals[k] ?? '')
      if (v !== undefined) body[k] = v
    }
    try {
      await api.addMetrics(postId, body)
      onDone()
    } catch (e) {
      setError(String(e))
    }
  })

  return (
    <div className="post-form">
      <div className="form-grid">
        <label>Numbers as of<input type="datetime-local" value={observed} onChange={(e) => setObserved(e.target.value)} /></label>
        {fields.map((k) => (
          <label key={k}>{METRIC_LABEL[k]}
            <input type="number" min="0" step={k === 'avg_watch_seconds' || k === 'completion_rate' ? 'any' : '1'}
                   value={vals[k] ?? ''} onChange={(e) => setVals({ ...vals, [k]: e.target.value })} />
          </label>
        ))}
      </div>
      <p className="muted small">Leave blank anything TikTok doesn’t show you. Blank means unknown, not zero.</p>
      {error && <div className="warn">{error}</div>}
      <div className="actions-inline">
        <button onClick={save} disabled={saving}>{saving ? 'Saving…' : 'Save numbers'}</button>
        <button className="ghost" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  )
}

function PostCard({ post, onChange }: { post: Post; onChange: () => void }) {
  const [addingNumbers, setAddingNumbers] = useState(false)
  const [editingNotes, setEditingNotes] = useState(false)
  const [notes, setNotes] = useState(post.notes ?? '')
  const used = new Set(Object.values(post.checkpoints).filter((x) => x !== null))
  const cpFor = (m: Metrics) => (Object.entries(post.checkpoints).find(([, id]) => id === m.id)?.[0])

  const saveNotes = async () => { await api.updatePost(post.id, { notes: notes.trim() || null }); setEditingNotes(false); onChange() }
  const remove = async () => {
    if (window.confirm(`Delete “${post.title}” and its numbers?`)) { await api.deletePost(post.id); onChange() }
  }
  const removeMetrics = async (id: number) => { await api.deleteMetrics(id); onChange() }

  return (
    <section className="card post">
      <div className="card-head">
        <span className="pill">{FORMAT_LABEL[post.format ?? ''] ?? post.format ?? 'unknown'}</span>
        {post.video_style && <span className="pill">{post.video_style}</span>}
        {post.series && <span className="pill trend">{post.series}</span>}
        <h2>{post.url ? <a href={post.url} target="_blank" rel="noreferrer">{post.title} ↗</a> : post.title}</h2>
        {post.due.map((d) => <span key={d} className="pill due">{d} numbers due</span>)}
        <span className="muted small">posted {fmtWhen(post.posted_at)} · {fmtAge(post.age_hours)} ago</span>
      </div>
      {post.hook && <p className="hook-used">“{post.hook}”{post.length_seconds ? <span className="muted small"> · {post.length_seconds}s</span> : null}</p>}
      {editingNotes
        ? <div className="actions-inline"><input className="grow" value={notes} onChange={(e) => setNotes(e.target.value)} />
            <button onClick={saveNotes}>Save</button><button className="ghost" onClick={() => setEditingNotes(false)}>Cancel</button></div>
        : post.notes && <p className="muted">{post.notes}</p>}

      {post.metrics.length > 0 && (
        <div className="table-wrap">
          <table className="events metrics">
            <thead>
              <tr><th>Age</th>{Object.values(METRIC_LABEL).map((l) => <th key={l}>{l}</th>)}{!STATIC && <th />}</tr>
            </thead>
            <tbody>
              {post.metrics.map((m) => (
                <tr key={m.id} className={used.has(m.id) ? '' : 'thin'}
                    title={used.has(m.id) ? `used for the ${cpFor(m)} comparison` : 'not at a comparison age (~24h or ~7d)'}>
                  <td className="nowrap">{fmtAge(m.age_hours)}{cpFor(m) && <span className="pill new">{cpFor(m)}</span>}</td>
                  {(Object.keys(METRIC_LABEL) as (keyof Metrics)[]).map((k) => <td key={k}>{m[k]?.toLocaleString() ?? '–'}</td>)}
                  {!STATIC && <td><button className="link" onClick={() => removeMetrics(m.id)}>remove</button></td>}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {addingNumbers && <MetricsForm postId={post.id} onDone={() => { setAddingNumbers(false); onChange() }}
                                     onCancel={() => setAddingNumbers(false)} />}
      {!STATIC && !addingNumbers && (
        <div className="actions">
          <button onClick={() => setAddingNumbers(true)}>Add numbers</button>
          <button className="ghost" onClick={() => setEditingNotes(true)}>{post.notes ? 'Edit notes' : 'Add notes'}</button>
          <button className="ghost" onClick={remove}>Delete</button>
        </div>
      )}
    </section>
  )
}
