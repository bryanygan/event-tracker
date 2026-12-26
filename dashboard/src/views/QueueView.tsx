import { useEffect, useState } from 'react'
import { api, matchesFields, STATIC, type Alert, type Job, type Queue, type QueueItem, type Stage, type Summary } from '../api'
import { fmtWhen } from '../App'
import { AlertCard, KIND_LABEL } from './AlertsView'
import { PostForm } from './PostsView'
import { PlanControl } from './CalendarView'
import SetlistPanel from './SetlistPanel'
import TrendNotes, { TrendPills } from './TrendNotes'

const STAGE_LABEL: Record<Stage, string> = {
  new: 'New idea',
  shortlisted: 'Shortlisted',
  review: 'Draft to review',
  needs_refresh: 'Draft out of date',
  approved: 'Ready to film',
  filmed: 'Filmed',
  posted: 'Posted',
  measured: 'Posted · has numbers',
  snoozed: 'Later',
  expired: 'Expired',
  dismissed: 'Dismissed',
}

const BAND_LABEL = { strong: 'Strong', medium: 'Medium', low: 'Low' } as const

const active = (i: QueueItem) => ['new', 'shortlisted', 'review', 'needs_refresh', 'approved', 'filmed'].includes(i.stage)
const QUICK = { new: 'New ideas', soon: 'Post within 48h', review: 'Drafts to review', ready: 'Ready to film' }
type Filter = keyof typeof QUICK | 'active' | 'shortlisted' | 'snoozed' | 'posted' | 'expired' | 'dismissed' | 'all'
const FILTERS: Record<Filter, (i: QueueItem) => boolean> = {
  active,
  new: (i) => i.stage === 'new' || i.stage === 'shortlisted',
  soon: (i) => active(i) && !!i.post_by && +new Date(i.post_by) <= Date.now() + 48 * 36e5,
  review: (i) => i.stage === 'review' || i.stage === 'needs_refresh',
  ready: (i) => i.stage === 'approved',
  shortlisted: (i) => i.shortlisted && !['dismissed', 'expired'].includes(i.stage),
  snoozed: (i) => i.stage === 'snoozed',
  posted: (i) => i.stage === 'posted' || i.stage === 'measured',
  expired: (i) => i.stage === 'expired',
  dismissed: (i) => i.stage === 'dismissed',
  all: () => true,
}

function timeLeft(iso: string) {
  const h = (+new Date(iso) - Date.now()) / 36e5
  if (h < 0) return 'past'
  return h < 48 ? `${Math.round(h)}h left` : `${Math.round(h / 24)} days left`
}

type Props = {
  refreshKey: number; busy: boolean; job: Job | null; summary: Summary | null; onJob: (j: Job) => void; onChange: () => void
  section?: 'main' | 'recaps' // recaps: the Recaps tab (tracker/recaps.py), every recap with a type filter
}

const CONCERTS: QueueItem['kind'][] = ['new_tour', 'presale_soon', 'weekend', 'stacked_month', 'status_change', 'recap']

const PAGE = 40 // cards per page: the Recaps tab has hundreds

export default function QueueView({ refreshKey, busy, job, summary, onJob, onChange, section = 'main' }: Props) {
  const recapsTab = section === 'recaps'
  const [queue, setQueue] = useState<Queue | null>(null)
  const [alerts, setAlerts] = useState(new Map<number, Alert>())
  const [error, setError] = useState('')
  const [retry, setRetry] = useState(0)
  const [filter, setFilter] = useState<Filter>('active')
  const [pillar, setPillar] = useState<'all' | QueueItem['pillar']>('all')
  const [rtype, setRtype] = useState('all')
  const [format, setFormat] = useState('')
  const [series, setSeries] = useState('')
  const [query, setQuery] = useState('')
  const [limit, setLimit] = useState(PAGE)
  const [kept, setKept] = useState<{ filter: Filter; ids: number[] }>({ filter: 'active', ids: [] }) // drafted here just now
  useEffect(() => {
    let current = true
    api.queue(section).then((q) => { if (current) setQueue(q) }).catch((e) => { if (current) setError(String(e)) })
    return () => { current = false }
  }, [refreshKey, section, retry])
  const reset = () => { setFilter('active'); setPillar('all'); setRtype('all'); setQuery(''); setFormat(''); setSeries(''); setLimit(PAGE) }

  const library = queue?.video_series ?? {}
  const fits = (i: QueueItem, name: string) => i.series === name || i.video_formats?.some((f) => library[name]?.angles.includes(f))
  const matches = (queue?.items ?? []).filter((i) => (pillar === 'all' || i.pillar === pillar)
    && (rtype === 'all' || i.recap_type === rtype) && (!format || i.video_formats?.includes(format))
    && (!query.trim() || matchesFields([i.title, i.note, i.draft?.hook, i.series, KIND_LABEL[i.kind],
      ...(i.search_fields ?? i.links.map((l) => l.label)), ...(i.video_formats ?? [])], query)))
  const pool = matches.filter((i) => !series || fits(i, series))
  // drafting an idea moves it out of "New ideas": keep its card, with the new draft, until you change the filter
  const shown = pool.filter((i) => FILTERS[filter](i) || (active(i) && kept.filter === filter && kept.ids.includes(i.alert_id)))
  const page = shown.slice(0, limit)
  // The full cards (facts, angles, drafts) of just the ideas on screen, so "Facts & draft" works on every one
  const ids = page.map((i) => i.alert_id).join(',')
  const searching = !!query.trim()
  useEffect(() => {
    if (!ids) return
    let current = true
    // Coalesce keystrokes. A slow response for an earlier search mustn't replace today's cards.
    const timer = setTimeout(() => {
      api.alertsByIds(ids.split(',').map(Number)).then((rows) => {
        if (current) setAlerts(new Map(rows.map((a) => [a.id, a])))
      }).catch((e) => { if (current) setError(String(e)) })
    }, searching ? 180 : 0)
    return () => { current = false; clearTimeout(timer) }
  }, [ids, refreshKey, retry, searching])

  const problem = error && <div role="alert" className="warn">Couldn't load ideas. {error} <button onClick={() => { setError(''); setRetry(retry + 1) }}>Retry</button></div>
  if (!queue) return problem || <p className="muted">Loading…</p>
  const formats = [...new Set(queue.items.flatMap((i) => i.video_formats ?? []))].sort()
  const types = Object.entries(queue.recap_types ?? {}).filter(([k]) => queue.items.some((i) => i.recap_type === k))

  return (
    <>
      {problem}
      <div className="queue-counts" role="group" aria-label="Quick filters">
        {(Object.keys(QUICK) as (keyof typeof QUICK)[]).map((k) => {
          const count = pool.filter(FILTERS[k]).length
          return <button key={k} className={k === 'soon' && count ? 'stat hot' : 'stat'} aria-pressed={filter === k}
                         onClick={() => { setFilter(filter === k ? 'active' : k); setLimit(PAGE) }}>
            <strong>{count}</strong><span>{recapsTab && k === 'new' ? 'New recaps' : QUICK[k]}</span>
          </button>
        })}
        {!recapsTab && <div className="stat"><strong>{summary?.posts_this_week ?? '–'}</strong><span>Posted this week</span></div>}
      </div>
      <div className="toolbar queue-tools">
        <input type="search" placeholder="Artist, venue, title or note" aria-label="Search ideas" value={query}
               onChange={(e) => { setQuery(e.target.value); setLimit(PAGE) }} />
        <select aria-label="Idea status" value={filter} onChange={(e) => { setFilter(e.target.value as Filter); setLimit(PAGE) }}>
          {Object.keys(FILTERS).map((f) => <option key={f} value={f}>{QUICK[f as keyof typeof QUICK] ?? f[0].toUpperCase() + f.slice(1)}</option>)}
        </select>
        {recapsTab
          ? <select value={rtype} onChange={(e) => { setRtype(e.target.value); setLimit(PAGE) }} title="kind of recap">
              <option value="all">Every kind of recap</option>
              {types.map(([k, label]) => <option key={k} value={k}>{label} ({queue.items.filter((i) => i.recap_type === k && FILTERS[filter](i)).length})</option>)}
            </select>
          : <select value={pillar} onChange={(e) => { setPillar(e.target.value as typeof pillar); setLimit(PAGE) }} aria-label="Topic">
              <option value="all">All topics</option>
              <option value="events">Events</option>
              <option value="music">Music news</option>
              <option value="vinyl">Vinyl</option>
              <option value="archive">My footage</option>
            </select>}
        {(formats.length > 0 || format) && <select aria-label="Video format" value={format}
              onChange={(e) => { setFormat(e.target.value); setLimit(PAGE) }}>
          <option value="">All formats</option>
          {formats.map((f) => <option key={f}>{f}</option>)}
        </select>}
        {(query || filter !== 'active' || format || series || pillar !== 'all' || rtype !== 'all') &&
          <button className="link" onClick={reset}>Reset filters</button>}
      </div>
      {Object.keys(library).length > 0 && <details className="series-library">
        <summary>{series || 'Find a recurring series'} · {series ? 'Change series' : `${Object.keys(library).length} weekly formats`}</summary>
        <div className="series-choices">
          {Object.entries(library).map(([name, spec]) => {
            const count = matches.filter((i) => FILTERS[filter](i) && fits(i, name)).length
            return <button className="ghost" key={name} aria-pressed={series === name}
                           onClick={() => { setSeries(series === name ? '' : name); setLimit(PAGE) }}>
              <span className="angle-label">{count} {count === 1 ? 'idea' : 'ideas'} · Every {spec.days} days</span>
              <strong>{name}</strong><span>{spec.premise}</span>
            </button>
          })}
        </div>
        {series && <p className="small"><strong>Recurring shot</strong> · {library[series]?.signature} <button className="link" onClick={() => setSeries('')}>Show all series</button></p>}
      </details>}
      <details className="facts">
        <summary><span aria-live="polite">{shown.length} {recapsTab ? 'recaps' : 'ideas'}</span> · How ranking works</summary>
        <p className="muted small">
          {recapsTab
            ? <>Recaps group listings by date, genre, venue and theme. The highest scoring ones in your lane also appear on What to post. Draft one when you're ready.</>
            : <>Shortlisted ideas come first. The experimental score weighs audience, timing, story, local relevance, readiness and matching trend notes. Music news also considers sources. Scores don't predict views.</>}
        </p>
      </details>
      {!STATIC && !recapsTab && <TrendNotes onChange={onChange} />}
      {shown.length === 0 && <p className="muted">No matching ideas. Try a different status or a shorter search.</p>}
      {page.map((i) => (
        <QueueCard key={i.alert_id} item={i} alert={alerts.get(i.alert_id)} busy={busy} job={job}
                   series={series} knownSeries={Object.keys(library)}
                   format={format || i.video_formats?.find((f) => library[series]?.angles.includes(f)) || ''}
                   recapLabel={i.recap_type ? queue.recap_types?.[i.recap_type] : undefined}
                   onJob={(j) => { setKept((k) => ({ filter, ids: [...(k.filter === filter ? k.ids : []), i.alert_id] })); onJob(j) }} onChange={onChange} />
      ))}
      {shown.length > limit && (
        <button className="ghost" onClick={() => setLimit(limit + PAGE)}>Show {Math.min(PAGE, shown.length - limit)} more of {shown.length - limit}</button>
      )}
    </>
  )
}

function QueueCard({ item, alert, busy, job, onJob, onChange, recapLabel, format, series, knownSeries }: {
  item: QueueItem; alert?: Alert; busy: boolean; job: Job | null; onJob: (j: Job) => void; onChange: () => void
  recapLabel?: string; format: string; series: string; knownSeries: string[]
}) {
  const [open, setOpen] = useState(false)
  const [explore, setExplore] = useState(false)
  const featured = alert?.angles.find((a) => a.preview && (!format || a.label === format))
  const [editingNote, setEditingNote] = useState(false)
  const [logging, setLogging] = useState(false)
  const [planning, setPlanning] = useState(false)
  const [songs, setSongs] = useState(false)
  const [note, setNote] = useState(item.note ?? '')
  const patch = async (fields: Parameters<typeof api.updateAlert>[1]) => { await api.updateAlert(item.alert_id, fields); onChange() }
  const snoozeDay = () => patch({ snoozed_until: new Date(Date.now() + 864e5).toISOString() })
  const saveNote = async () => { await patch({ note: note.trim() || null }); setEditingNote(false) }

  return (
    <section className={`card queue-card kind-${item.kind} band-${item.band ?? 'none'}`}>
      <div className="card-head">
        {item.band && <span className={`pill band ${item.band}`}>{BAND_LABEL[item.band]}</span>}
        <span className={item.pillar === 'music' ? 'pill trend' : 'pill'}>{item.pillar === 'music' ? '🎵 ' : ''}
          {recapLabel ? `Recap · ${recapLabel}` : KIND_LABEL[item.kind]}</span>
        <span className="pill">{STAGE_LABEL[item.stage]}</span>
        {item.series && (item.series_set || knownSeries.includes(item.series)) && <span className="pill trend">{item.series}</span>}
        {item.post_by && !['expired', 'dismissed', 'posted', 'measured'].includes(item.stage) && (
          <span className={`pill ${timeLeft(item.post_by) === 'past' ? '' : 'due'}`} title={item.expires_at ? `stale after ${fmtWhen(item.expires_at)}` : ''}>
            Post by {fmtWhen(item.post_by)} · {timeLeft(item.post_by)}
          </span>
        )}
        {item.shortlisted && <span className="pill new">★ shortlisted</span>}
      </div>
      <h2 className="queue-title">
        {item.title}
        {item.your_plays > 0 && <span className="pill new" title="your plays in the last 2 years">🎧 {item.your_plays} plays</span>}
      </h2>
      {featured && (!item.draft || format)
        ? <p className="hook-used"><span className="pill new">{featured.label}</span> “{featured.hook}”</p>
        : item.draft?.hook
        ? <p className="hook-used">“{item.draft.hook}”</p>
        : alert?.angles[0] && <p className="hook-used muted" title="suggested angle; open to pick one">“{alert.angles[0].hook}”</p>}
      {alert?.context?.fresh && <p className="muted small" title="open the card to read it with sources">🌐 Web context: {alert.context.answer.split('\n')[0].replace(/^\s*[-*]\s*/, '').replace(/\*+|\[\d+\]/g, '')}</p>}
      <TrendPills matches={item.trend_notes} />
      {item.reasons.length > 0 && <ul className="reasons">{item.reasons.map((r, i) => <li key={i}>{r}</li>)}</ul>}
      {item.caveats.length > 0 && <div className="warn"><ul>{item.caveats.map((r, i) => <li key={i}>{r}</li>)}</ul></div>}
      {item.posts.map((p) => (
        <p key={p.id} className="muted small">
          Posted {fmtWhen(p.posted_at)}{p.url && <> · <a href={p.url} target="_blank" rel="noreferrer">video ↗</a></>}
        </p>
      ))}
      {editingNote
        ? <div className="actions-inline"><input className="grow" value={note} onChange={(e) => setNote(e.target.value)} />
            <button onClick={saveNote}>Save</button><button className="ghost" onClick={() => setEditingNote(false)}>Cancel</button></div>
        : item.note && <p className="note">📝 {item.note}</p>}

      <details className="facts">
        <summary>
          Opportunity {item.score ?? '–'} <span className="muted">(experimental, {Math.round(item.coverage * 100)}% of signals known)</span>
          {item.pillar === 'events' && <>{' · '}Notability {Math.round(item.notability)}</>}
        </summary>
        <table>
          <tbody>
            {item.components.map((c) => (
              <tr key={c.key} className={c.value === null ? 'thin' : ''}>
                <td>{c.label}</td>
                <td className="nowrap">{c.value ?? 'unknown'}</td>
                <td className="muted nowrap">× {c.weight}</td>
                <td>{c.why}</td>
              </tr>
            ))}
          </tbody>
        </table>
        {item.links.length > 0 && (
          <p className="small">Sources: {item.links.map((l, i) => (
            <span key={i}>{i > 0 && ' · '}<a href={l.url} target="_blank" rel="noreferrer">{l.label} ↗</a></span>
          ))}</p>
        )}
      </details>

      <div className="actions">
        {alert && !open && alert.angles.length > 0 && <button className={item.draft ? 'ghost' : ''}
          onClick={() => { setExplore(true); setOpen(true) }}>Explore {alert.angles.length} {alert.angles.length === 1 ? 'angle' : 'angles'}</button>}
        {alert && <button className={!open && !item.draft && alert.angles.length ? 'ghost' : ''}
          onClick={() => { setExplore(false); setOpen(!open) }}>{open ? 'Close' : item.draft ? 'Open draft' : 'Facts & draft'}</button>}
        {!STATIC && <>
          {CONCERTS.includes(item.kind) && <button className="ghost" aria-expanded={songs} onClick={() => setSongs(!songs)}
            title="songs they'll probably play, and ones fans hope for">{songs ? 'Close setlist' : '🎶 Setlist'}</button>}
          {!planning && <button className="ghost" onClick={() => setPlanning(true)}>
            {item.planned_for ? `Planned ${fmtWhen(item.planned_for)}` : series ? 'Plan episode' : 'Plan'}
          </button>}
          <button className="ghost" onClick={() => patch({ shortlisted: !item.shortlisted })}>
            {item.shortlisted ? '★ Unstar' : '☆ Shortlist'}
          </button>
          {item.stage === 'snoozed'
            ? <button className="ghost" onClick={() => patch({ snoozed_until: null })}>Back to queue</button>
            : <button className="ghost" onClick={snoozeDay} title="hide for 24 hours">Later</button>}
          <button className="ghost" onClick={() => setEditingNote(true)}>{item.note ? 'Edit note' : 'Note'}</button>
          {!logging && <button className="ghost" onClick={() => setLogging(true)}
                               title="log the video so the queue knows it's done (add the TikTok link for 24h/7d numbers)">
            {item.posts.length ? '✓ Posted again' : '✓ Posted'}
          </button>}
          {item.stage === 'dismissed'
            ? <button className="ghost" onClick={() => patch({ status: item.draft ? 'drafted' : 'new' })}>Restore</button>
            : <button className="ghost" onClick={() => patch({ status: 'dismissed' })}>Dismiss</button>}
        </>}
      </div>
      {songs && <SetlistPanel alertId={item.alert_id} onDraft={() => { setExplore(false); setOpen(true); onChange() }} />}
      {planning && <PlanControl alertId={item.alert_id} plannedFor={item.planned_for} series={item.series}
        seriesSet={item.series_set || series || null} knownSeries={knownSeries}
        onDone={() => { setPlanning(false); onChange() }} onCancel={() => setPlanning(false)} />}
      {logging && <PostForm alertId={item.alert_id} draftId={item.draft?.id} hook={item.draft?.hook ?? ''}
                            onDone={() => { setLogging(false); onChange() }} onCancel={() => setLogging(false)} />}
      {open && alert && (
        <div className="embedded">
          <AlertCard alert={alert} busy={busy} job={job} explore={explore} format={format}
            onRegenerate={async (angle, notes) => onJob(await api.regenerate(alert.id, angle, notes))}
            onStatus={async (s) => { await api.setAlertStatus(alert.id, s); onChange() }}
            onDraftChange={onChange} />
        </div>
      )}
    </section>
  )
}
