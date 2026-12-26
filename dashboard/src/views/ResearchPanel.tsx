import { useEffect, useState } from 'react'
import { api, matchesFields, type Research } from '../api'
import { fmtWhen } from '../App'
import { RelatedFootage } from './PostView'

const QUESTIONS: Record<string, string> = {
  'Song stories': 'What could a listener hear differently after learning how the song was made?',
  'Philly music': 'What happened here that a national headline would miss?',
  'Local plans': 'What should someone check before making the trip?',
  Interviews: 'What did the artist say that changes how you hear the record?',
}

export default function ResearchPanel({ alertId, refreshKey }: { alertId?: number; refreshKey?: number }) {
  const [data, setData] = useState<Research | null>(null)
  const [error, setError] = useState('')
  const [version, setVersion] = useState(0)
  const [focus, setFocus] = useState('')
  const [query, setQuery] = useState('')
  const [limit, setLimit] = useState(12)
  const reload = () => { setError(''); setVersion((v) => v + 1) }
  useEffect(() => {
    let current = true
    api.research(alertId).then((result) => { if (current) { setData(result); setError('') } })
      .catch((e) => { if (current) setError(String(e)) })
    return () => { current = false }
  }, [alertId, version, refreshKey])
  if (error) return <p role="alert" className="warn">{error} <button onClick={reload}>Retry</button></p>
  if (!data) return <p role="status">Looking through saved material…</p>
  const shown = data.reading.filter((r) => (!focus || focus === r.focus) &&
    (!query || matchesFields([r.title, r.outlet, r.excerpt], query)))
  return <div className="research-panel">
    {alertId && <><strong>Your footage</strong><RelatedFootage clips={data.clips} reload={reload} /></>}
    {!alertId && <div className="toolbar queue-tools">
      <input type="search" aria-label="Search research" placeholder="Search artists, songs and places" value={query}
             onChange={(e) => { setQuery(e.target.value); setLimit(12) }} />
      <select aria-label="Research topic" value={focus} onChange={(e) => { setFocus(e.target.value); setLimit(12) }}>
        <option value="">All research</option>
        {Object.keys(QUESTIONS).map((k) => <option key={k}>{k}</option>)}
      </select>
    </div>}
    <strong>{alertId ? 'Related reading' : 'Story starters'} · {shown.length}</strong>
    <p className="muted small">Open the original before quoting or drawing conclusions. These matches stay outside the draft facts.</p>
    {!shown.length && <p className="small muted">{alertId ? 'No matching headlines or excerpts in the research feeds.'
      : 'No matching articles. Clear the filters or check Sources after the next news run.'}</p>}
    <div className="source-grid">
      {shown.slice(0, limit).map((r) => <article key={r.url}>
        <span className="angle-label">{r.focus}</span>
        <div className="small muted">{r.outlet} · {fmtWhen(r.seen_at)}{r.match && ` · ${r.match}`}</div>
        <a href={r.url} target="_blank" rel="noreferrer">{r.title} ↗</a>
        {r.excerpt && <p className="small">{r.excerpt}</p>}
        <em className="small">{QUESTIONS[r.focus]}</em>
      </article>)}
    </div>
    {shown.length > limit && <button className="ghost" onClick={() => setLimit(limit + 12)}>More research</button>}
  </div>
}
