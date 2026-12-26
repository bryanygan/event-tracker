import { useEffect, useState } from 'react'
import { api, type HopeSong, type SetlistCard } from '../api'
import { fmtWhen } from '../App'

const LABEL: Record<HopeSong['label'], string> = { grail: 'Grail', comeback: 'Been a while', asked: 'Fans are asking', deep_cut: 'Fan favorite' }
const day = (iso: string) => new Date(`${iso}T12:00`).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric' })

/** Songs for a card's shows (tracker/setlist_ideas.py): pick a few likely ones and a few wishes, save them as a draft. */
export default function SetlistPanel({ alertId, onDraft }: { alertId: number; onDraft: () => void }) {
  const [artist, setArtist] = useState<string>()
  const [data, setData] = useState<SetlistCard | null>(null)
  const [error, setError] = useState('')
  const [tick, setTick] = useState(0)
  const [likely, setLikely] = useState<string[]>([])
  const [hopes, setHopes] = useState<string[]>([])
  const [saving, setSaving] = useState(false)
  const stamp = data?.found && `${data.attraction_id} ${data.found.checked_at} ${data.found.hopes.length}`

  useEffect(() => {
    let current = true
    let timer: ReturnType<typeof setTimeout>
    api.setlist(alertId, artist).then((d) => {
      if (!current) return
      setData(d); setError('')
      if (d.step) timer = setTimeout(() => setTick((t) => t + 1), 1500)
    }).catch((e) => {
      if (!current) return
      setError(String((e as Error).message))
      if (data?.step) timer = setTimeout(() => setTick((t) => t + 1), 4000) // a lookup is running: one lost answer doesn't end the wait
    })
    return () => { current = false; clearTimeout(timer) }
  }, [alertId, artist, tick]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { // a new lookup: start from the five likeliest and one wish of each kind, up to three
    if (!data?.found) return
    const kinds = new Set<string>()
    setLikely(data.found.likely.slice(0, 5).map((s) => s.key))
    setHopes(data.found.hopes.filter((h) => !kinds.has(h.label) && kinds.add(h.label)).slice(0, 3).map((h) => h.key))
  }, [stamp]) // eslint-disable-line react-hooks/exhaustive-deps

  if (!data) return error ? <p role="alert" className="warn">{error} <button onClick={() => setTick(tick + 1)}>Retry</button></p>
    : <p role="status" className="muted">Loading…</p>
  const show = data.shows.find((s) => s.attraction_id === data.attraction_id)
  if (!show) return <p className="muted small">No upcoming concerts on this card to look up.</p>
  const { found, record } = data
  const look = async () => {
    setError('')
    try { await api.setlistLookup(alertId, show.attraction_id); setTick(tick + 1) } catch (e) { setError(String((e as Error).message)) }
  }
  const save = async () => {
    setSaving(true); setError('')
    try { await api.setlistDraft(alertId, show.attraction_id, likely, hopes); onDraft() } catch (e) { setError(String((e as Error).message)) }
    finally { setSaving(false) }
  }
  const flip = (list: string[], set: (v: string[]) => void, key: string) => set(list.includes(key) ? list.filter((k) => k !== key) : [...list, key])

  return (
    <div className="setlist-panel">
      <div className="toolbar">
        {data.shows.length > 1
          ? <select aria-label="Artist" value={show.attraction_id} onChange={(e) => setArtist(e.target.value)}>
              {data.shows.map((s) => <option key={s.attraction_id} value={s.attraction_id}>{s.artist} · {day(s.date)}</option>)}
            </select>
          : <strong>{show.artist} · {day(show.date)}</strong>}
        <button className={found ? 'ghost' : ''} disabled={!!data.step} onClick={look}>
          {data.step ? 'Looking…' : found ? 'Refresh' : 'Find songs'}</button>
        <span role="status" className="muted small">{data.step ?? (found ? `Looked up ${fmtWhen(found.checked_at)}` : 'Takes about a minute the first time')}</span>
      </div>
      {(error || data.error) && <p role="alert" className="warn">{error || data.error}</p>}
      {found && <>
        {found.notes.length > 0 && <ul className="small muted">{found.notes.map((n) => <li key={n}>{n}</li>)}</ul>}
        {found.likely.length > 0 && <fieldset>
          <legend>You'll probably hear</legend>
          {found.likely.map((s) => <label className="song-row" key={s.key}>
            <input type="checkbox" checked={likely.includes(s.key)} onChange={() => flip(likely, setLikely, s.key)} />
            <span className="song-odds">{s.odds}%</span>
            <span><strong>{s.title}</strong>{s.cover_of && <span className="muted"> ({s.cover_of} song)</span>}
              <span className="small muted song-why">{s.why}</span></span>
          </label>)}
        </fieldset>}
        <fieldset>
          <legend>Worth hoping for</legend>
          {!found.hopes.length && <p className="small muted">Nothing stood out. That's common for newer artists and ones with few logged shows.</p>}
          {found.hopes.map((h) => <div className="song-row" key={h.key}>
            <input type="checkbox" id={`hope-${alertId}-${h.key}`} checked={hopes.includes(h.key)} onChange={() => flip(hopes, setHopes, h.key)} />
            <div>
              <label htmlFor={`hope-${alertId}-${h.key}`}><strong>{h.title}</strong>{h.released && <span className="muted"> ({h.released})</span>}</label>{' '}
              <span className="pill new">{LABEL[h.label]}</span> <span className="pill">{h.chance}</span>
              <ul className="small">
                {h.why.map((w) => <li key={w}>{w}</li>)}
                {h.against.map((w) => <li key={w} className="muted">But: {w[0].toLowerCase() + w.slice(1)}</li>)}
              </ul>
              {h.quote && h.quote_url && <p className="small muted">“{h.quote}” <a href={h.quote_url} target="_blank" rel="noreferrer">comment ↗</a></p>}
            </div>
          </div>)}
        </fieldset>
        <div className="angle-save">
          <button disabled={saving || !(likely.length + hopes.length)} onClick={save}>{saving ? 'Saving…' : `Save ${likely.length + hopes.length} songs as draft`}</button>
          <span className="muted small">Instant · no AI call</span>
        </div>
        <p className="small muted">
          Setlists from {found.basis.url ? <a href={found.basis.url} target="_blank" rel="noreferrer">setlist.fm ↗</a> : 'setlist.fm'}, written by fans.
          Replays from {found.basis.plays_from}.{found.basis.comments > 0 && ` ${found.basis.comments} YouTube comments searched.`}
          {record.shows > 0 && ` So far ${record.hit} of ${record.of} top picks were played, over ${record.shows} Philly ${record.shows === 1 ? 'show' : 'shows'}.`}
        </p>
        {record.recent.some((r) => r.hopes.length) && <p className="small">A wish came true: {record.recent.filter((r) => r.hopes.length)
          .map((r) => `${r.artist} played ${r.hopes.join(', ')} (${day(r.date)})`).join(' · ')}</p>}
      </>}
    </div>
  )
}
