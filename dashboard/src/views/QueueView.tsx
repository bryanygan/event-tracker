import { useEffect, useState } from 'react'
import { api, STATIC, type Alert, type Job, type Queue, type QueueItem, type Stage, type Summary } from '../api'
import { fmtWhen } from '../App'
import { AlertCard, KIND_LABEL } from './AlertsView'
import { PostForm } from './PostsView'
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

type Filter = 'active' | 'shortlisted' | 'snoozed' | 'posted' | 'expired' | 'dismissed' | 'all'
const FILTERS: Record<Filter, (i: QueueItem) => boolean> = {
  active: (i) => ['new', 'shortlisted', 'review', 'needs_refresh', 'approved', 'filmed'].includes(i.stage),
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

const PAGE = 40 // cards per page: the Recaps tab has hundreds

export default function QueueView({ refreshKey, busy, job, summary, onJob, onChange, section = 'main' }: Props) {
  const recapsTab = section === 'recaps'
  const [queue, setQueue] = useState<Queue | null>(null)
  const [alerts, setAlerts] = useState<Alert[]>([])
  const [filter, setFilter] = useState<Filter>('active')
  const [pillar, setPillar] = useState<'all' | QueueItem['pillar']>('all')
  const [rtype, setRtype] = useState('all')
  const [limit, setLimit] = useState(PAGE)
  const load = () => { api.queue(section).then(setQueue) }
  useEffect(() => { load() }, [refreshKey, section]) // eslint-disable-line react-hooks/exhaustive-deps
  const changed = () => { load(); onChange() }

  const shown = (queue?.items ?? []).filter((i) => FILTERS[filter](i) && (pillar === 'all' || i.pillar === pillar)
    && (rtype === 'all' || i.recap_type === rtype))
  const page = shown.slice(0, limit)
  // The full cards (facts, angles, drafts) of just the ideas on screen, so "Facts & draft" works on every one
  const ids = page.map((i) => i.alert_id).join(',')
  useEffect(() => {
    if (ids) api.alertsByIds(ids.split(',').map(Number)).then(setAlerts)
  }, [ids, refreshKey]) // eslint-disable-line react-hooks/exhaustive-deps

  if (!queue) return <p className="muted">Loading…</p>
  const c = queue.counts
  const types = Object.entries(queue.recap_types ?? {}).filter(([k]) => queue.items.some((i) => i.recap_type === k))

  return (
    <>
      <div className="queue-counts">
        <Count label={recapsTab ? 'new recaps' : 'new ideas'} value={c.new} />
        <Count label="post within 48h" value={c.time_sensitive} hot={c.time_sensitive > 0} />
        <Count label="drafts to review" value={c.to_review} />
        <Count label="ready to film" value={c.ready_to_film} />
        {!recapsTab && <Count label="posted this week" value={summary?.posts_this_week} />}
      </div>
      <div className="toolbar">
        <select value={filter} onChange={(e) => { setFilter(e.target.value as Filter); setLimit(PAGE) }}>
          {Object.keys(FILTERS).map((f) => <option key={f} value={f}>{f[0].toUpperCase() + f.slice(1)}</option>)}
        </select>
        {recapsTab
          ? <select value={rtype} onChange={(e) => { setRtype(e.target.value); setLimit(PAGE) }} title="kind of recap">
              <option value="all">Every kind of recap</option>
              {types.map(([k, label]) => <option key={k} value={k}>{label} ({queue.items.filter((i) => i.recap_type === k && FILTERS[filter](i)).length})</option>)}
            </select>
          : <select value={pillar} onChange={(e) => setPillar(e.target.value as typeof pillar)} title="Philly events, music news, or both">
              <option value="all">Events + music</option>
              <option value="events">Events</option>
              <option value="music">Music news</option>
              <option value="archive">My footage</option>
            </select>}
        <span className="muted small">
          {recapsTab
            ? <>{shown.length} recaps: broad roundups made from the listings, for as many videos as you want (genres,
              weeks, halves of the month, holidays, venues, underrated, under $25, runs of nights, what's on after a big
              show…). They're drafted when you click, not automatically. The best ones in your lane are also on What to
              post. Same experimental score (rules {queue.rules_version}).</>
            : <>{shown.length} ideas · ranked by an <strong>experimental</strong> opportunity score (rules {queue.rules_version}):
              audience, timing, story, Philly/your lane, readiness, and search demand from your trend notes (left out
              rather than guessed when none match). Music news ideas have their own: the kind of story, urgency, your
              artists and how well it’s sourced. It’s a hint for what to make next, not a view prediction. More
              roundups are on the Recaps tab.</>}
        </span>
      </div>
      {!STATIC && !recapsTab && <TrendNotes onChange={changed} />}
      {shown.length === 0 && <p className="muted">Nothing here.</p>}
      {page.map((i) => (
        <QueueCard key={i.alert_id} item={i} alert={alerts.find((a) => a.id === i.alert_id)} busy={busy} job={job}
                   recapLabel={i.recap_type ? queue.recap_types?.[i.recap_type] : undefined}
                   onJob={onJob} onChange={changed} />
      ))}
      {shown.length > limit && (
        <button className="ghost" onClick={() => setLimit(limit + PAGE)}>Show {Math.min(PAGE, shown.length - limit)} more of {shown.length - limit}</button>
      )}
    </>
  )
}

function Count({ label, value, hot = false }: { label: string; value?: number; hot?: boolean }) {
  return <div className={hot ? 'stat hot' : 'stat'}><strong>{value ?? '–'}</strong><span>{label}</span></div>
}

function QueueCard({ item, alert, busy, job, onJob, onChange, recapLabel }: {
  item: QueueItem; alert?: Alert; busy: boolean; job: Job | null; onJob: (j: Job) => void; onChange: () => void
  recapLabel?: string
}) {
  const [open, setOpen] = useState(false)
  const [editingNote, setEditingNote] = useState(false)
  const [logging, setLogging] = useState(false)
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
      {item.draft?.hook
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
        {alert && <button onClick={() => setOpen(!open)}>{open ? 'Hide draft' : item.draft ? 'Open draft' : 'Facts & draft'}</button>}
        {!STATIC && <>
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
      {logging && <PostForm alertId={item.alert_id} draftId={item.draft?.id} hook={item.draft?.hook ?? ''}
                            onDone={() => { setLogging(false); onChange() }} onCancel={() => setLogging(false)} />}
      {open && alert && (
        <div className="embedded">
          <AlertCard alert={alert} busy={busy} job={job}
            onRegenerate={async (angle, notes) => onJob(await api.regenerate(alert.id, angle, notes))}
            onStatus={async (s) => { await api.setAlertStatus(alert.id, s); onChange() }}
            onDraftChange={onChange} />
        </div>
      )}
    </section>
  )
}
