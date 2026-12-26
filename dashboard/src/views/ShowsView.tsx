// My shows: confirm the nights in your concert footage (tracker/archive_review.py). The same as
// `python -m tracker.archive confirm`, with the bill, roles, split times, venue, your rating and notes in one form.
import { useEffect, useMemo, useState } from 'react'
import { api, type ActRole, type ArchiveShow, type BillAct, type ShowDetail } from '../api'
import { useLatest } from '../hooks'

type Which = 'waiting' | 'confirmed' | 'skipped' | 'all'
const WHICH: Record<Which, string> = { waiting: 'Waiting on you', confirmed: 'Confirmed', skipped: 'Not shows', all: 'All' }
const ROLE_LABEL: Record<ActRole, string> = { headliner: 'Headliner', opener: 'Opener', guest: 'Special guest' }

export default function ShowsView({ refreshKey, onChange }: { refreshKey: number; onChange: () => void }) {
  const [which, setWhich] = useState<Which>('waiting')
  const [shows, setShows] = useState<ArchiveShow[] | null>(null)
  const [q, setQ] = useState('')
  const [open, setOpen] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [reload, setReload] = useState(0)
  const latest = useLatest()
  const [message, setMessage] = useState<string | null>(null)

  useEffect(() => {
    latest(api.archiveShows(which), (s) => { setShows(s); setError(null) }, (e) => setError(String(e)))
  }, [which, refreshKey, reload, latest])

  const shown = useMemo(() => {
    const needle = q.trim().toLowerCase()
    if (!shows || !needle) return shows ?? []
    return shows.filter((s) => [s.show_date, s.place, s.venue, s.city, ...s.acts.map((a) => a.artist),
      ...s.list_guess.flatMap((b) => b.acts), ...(s.setlistfm_top?.acts ?? [])]
      .some((v) => v?.toLowerCase().includes(needle)))
  }, [shows, q])

  const done = (next: number | null, msg: string | null) => { setOpen(next); setMessage(msg); setReload((r) => r + 1); onChange() }

  return (
    <div>
      <div className="toolbar">
        <select aria-label="Which nights" value={which} onChange={(e) => { setWhich(e.target.value as Which); setOpen(null) }}>
          {(Object.keys(WHICH) as Which[]).map((w) => <option key={w} value={w}>{WHICH[w]}</option>)}
        </select>
        <input type="search" aria-label="Search your shows" placeholder="Search artist, venue or date" value={q} onChange={(e) => setQ(e.target.value)} />
        <span className="muted small">
          {shows ? `${shown.length} night${shown.length === 1 ? '' : 's'}` : 'Loading…'} · from your Photos album.
          Ratings and notes are only ever yours.
        </span>
      </div>
      {error && <div className="banner error">{error}</div>}
      {message && <div className="draft-done">{message}</div>}
      {shows && shows.length === 0 && (
        <p className="muted">{which === 'waiting' ? 'Nothing waiting: every night is confirmed or set aside.' : 'None.'}</p>
      )}
      {shown.map((s, i) => (
        <div key={s.id}>
          {s.tiny && (i === 0 || !shown[i - 1].tiny) && (
            <h3 className="section-title">Probably not shows <span className="muted small">(a couple of items, no video)</span></h3>
          )}
          {open === s.id
            ? <ShowEditor id={s.id} onClose={() => setOpen(null)} onDone={done}
                          next={shown.slice(i + 1).find((x) => x.status !== 'confirmed' && !x.tiny)?.id ?? null} />
            : <ShowRow show={s} onOpen={() => setOpen(s.id)} />}
        </div>
      ))}
    </div>
  )
}

function niceDate(d: string) {
  return new Date(`${d}T12:00:00`).toLocaleDateString(undefined, { weekday: 'short', month: 'short', day: 'numeric', year: 'numeric' })
}

function Stars({ value }: { value: number | null }) {
  if (!value) return null
  return <span className="stars" title={`your rating: ${value}/5`}>{'★'.repeat(value)}<span className="off">{'★'.repeat(5 - value)}</span></span>
}

function ShowRow({ show: s, onOpen }: { show: ArchiveShow; onOpen: () => void }) {
  const where = s.venue ?? s.place ?? s.city ?? 'no location'
  return (
    <div className={`card show-row status-${s.status}`}>
      <div className="card-head">
        <h2>
          {s.acts.length
            ? s.acts.map((a, i) => <span key={a.artist}>{i > 0 && ', '}{a.artist}{a.role && a.role !== 'opener' && i > 0 && <span className="muted small"> ({a.role})</span>}</span>)
            : niceDate(s.show_date)}
        </h2>
        <Stars value={s.rating} />
        <span className="pill">{s.status === 'not_a_show' ? 'not a show' : s.status === 'confirmed' ? 'confirmed' : 'waiting'}</span>
        <button className={s.status === 'confirmed' ? 'ghost' : ''} onClick={onOpen}>
          {s.status === 'confirmed' ? 'Edit' : s.status === 'not_a_show' ? 'Look again' : 'Review'}
        </button>
      </div>
      <div className="muted small">
        {s.acts.length > 0 && <>{niceDate(s.show_date)} · </>}{where} · {s.video_count} videos / {s.media_count} items
      </div>
      {s.status !== 'confirmed' && (
        <div className="small show-guess">
          {s.list_guess.length > 0 && (
            <div>Your list: {s.list_exact ? s.list_guess[0].acts.join(', ')
              : `one of ${s.list_guess.map((b) => `L${b.number}`).join(', ')}`}</div>
          )}
          {s.setlistfm_top && <div className="muted">setlist.fm: {s.setlistfm_top.venue} · {s.setlistfm_top.acts.join(', ')}</div>}
        </div>
      )}
      {s.items && s.items.length > 0 && (
        <div className="show-items">
          {s.items.map((m, i) => m.thumb ? (
            <a key={i} href={m.thumb} target="_blank" rel="noreferrer" className="show-item" title={`${m.kind} at ${m.time}`}>
              <img src={m.thumb} alt={`${m.kind} at ${m.time}`} loading="lazy" />
              <span>{m.kind === 'video' ? '▶ ' : ''}{m.time}</span>
            </a>
          ) : (
            <span key={i} className="show-item missing">{m.kind} at {m.time}<br />no preview yet</span>
          ))}
        </div>
      )}
      {s.notes && <p className="small note">“{s.notes}”</p>}
    </div>
  )
}

function ShowEditor({ id, next, onClose, onDone }: {
  id: number; next: number | null; onClose: () => void; onDone: (next: number | null, message: string | null) => void
}) {
  const [d, setD] = useState<ShowDetail | null>(null)
  const [bill, setBill] = useState<BillAct[]>([])
  const [venue, setVenue] = useState('')
  const [rating, setRating] = useState<number | null>(null)
  const [notes, setNotes] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api.archiveShow(id).then((x) => {
      setD(x)
      setBill(x.bill.length ? x.bill : [{ artist: '', role: 'headliner', starts: '' }])
      setVenue(x.venue ?? x.venue_suggestion ?? '')
      setRating(x.rating)
      setNotes(x.notes ?? '')
    }).catch((e) => setError(String(e)))
  }, [id])

  if (!d) return <div className="card">{error ? <span className="error-text">{error}</span> : 'Loading…'}</div>

  const set = (i: number, patch: Partial<BillAct>) => setBill((b) => b.map((a, j) => (j === i ? { ...a, ...patch } : a)))
  const move = (i: number, by: number) => setBill((b) => {
    const out = [...b]; const [a] = out.splice(i, 1); out.splice(i + by, 0, a); return out
  })
  const fill = (names: string[], v?: string | null) => {
    setBill(names.map((n, i) => ({ artist: n, role: i === 0 ? 'headliner' : 'opener', starts: '' })))
    if (v) setVenue(v)
  }
  const headliners = bill.filter((a) => a.artist.trim() && a.role === 'headliner').length
  const problem = !bill.some((a) => a.artist.trim()) ? 'Add at least one act.'
    : headliners === 0 ? 'Pick a headliner (two for a joint show).' : null

  const save = async (andNext: boolean) => {
    setBusy(true); setError(null)
    try {
      const r = await api.confirmShow(id, { acts: bill.filter((a) => a.artist.trim()), venue: venue.trim() || null,
                                            rating, notes: notes.trim() || null })
      const n = r.ideas?.new_ideas ?? 0
      onDone(andNext ? next : null, `${niceDate(d.show_date)} confirmed: ${r.acts.join(', ')}${r.venue ? ` at ${r.venue}` : ''}.`
        + (n ? ` ${n} new idea${n === 1 ? '' : 's'} on What to post.` : ''))
    } catch (e) {
      setError(String(e instanceof Error ? e.message : e))
    } finally {
      setBusy(false)
    }
  }
  const skip = async () => {
    setBusy(true)
    try {
      await (d.status === 'not_a_show' ? api.unskipShow(id) : api.skipShow(id))
      onDone(null, `${niceDate(d.show_date)} ${d.status === 'not_a_show' ? 'is back on the list' : 'set aside as not a show'}.`)
    }
    catch (e) { setError(String(e)) } finally { setBusy(false) }
  }

  return (
    <div className="card show-editor">
      <div className="card-head">
        <h2>{niceDate(d.show_date)}</h2>
        <span className="muted small">{d.place ?? d.city ?? 'no location'} · {d.video_count} videos / {d.media_count} items</span>
        <button className="ghost" onClick={onClose}>Close</button>
      </div>

      <ClipTimeline d={d} bill={bill} />

      {(d.list_guess.length > 0 || d.candidates.length > 0) && (
        <div className="show-sources">
          <span className="muted small">Fill from:</span>
          {d.list_guess.map((b) => (
            <button key={b.number} className="ghost small" title={b.label}
                    onClick={() => fill(b.acts, venueFor(b.acts, d))}>
              Your list L{b.number}: {b.acts.slice(0, 3).join(', ')}{b.acts.length > 3 ? '…' : ''}
            </button>
          ))}
          {d.candidates.slice(0, 4).map((c) => (
            <button key={c.venue} className="ghost small" title={c.why.join('; ')}
                    onClick={() => fill(c.acts.map((a) => a.artist), c.venue)}>
              setlist.fm: {c.venue} · {c.acts.slice(0, 2).map((a) => a.artist).join(', ')}{c.acts.length > 2 ? '…' : ''}
            </button>
          ))}
        </div>
      )}
      {d.bill_source && d.status !== 'confirmed' && <p className="muted small">Started from {d.bill_source}. Change anything below.</p>}

      <table className="bill">
        <thead><tr><th>Act, in billing order</th><th>Role</th><th title="clips from this time on are this act's">Clips from</th><th /></tr></thead>
        <tbody>
          {bill.map((a, i) => (
            <tr key={i}>
              <td><input value={a.artist} aria-label="Artist" placeholder="Artist" onChange={(e) => set(i, { artist: e.target.value })} /></td>
              <td>
                <select aria-label="Role" value={a.role} onChange={(e) => set(i, { role: e.target.value as ActRole })}>
                  {d.roles.map((r) => <option key={r} value={r}>{ROLE_LABEL[r]}</option>)}
                </select>
              </td>
              <td><input type="time" aria-label="Clips from" value={a.starts} onChange={(e) => set(i, { starts: e.target.value })} /></td>
              <td className="nowrap">
                <button className="copy" disabled={i === 0} onClick={() => move(i, -1)} title="up" aria-label={`Move ${a.artist || 'act'} up`}>↑</button>
                <button className="copy" disabled={i === bill.length - 1} onClick={() => move(i, 1)} title="down" aria-label={`Move ${a.artist || 'act'} down`}>↓</button>
                <button className="copy" onClick={() => setBill((b) => b.filter((_, j) => j !== i))} title="remove" aria-label={`Remove ${a.artist || 'act'}`}>✕</button>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <button className="link" onClick={() => setBill((b) => [...b, { artist: '', role: b.length ? 'opener' : 'headliner', starts: '' }])}>
        + Add an act
      </button>
      <p className="muted small">
        Two headliners make a joint show. A special guest gets its own caption, and ideas only once its clips are
        split out. Split times are optional: without them the night's clips stay shared.
      </p>

      <div className="form-grid show-fields">
        <label>Venue
          <input list={`venues-${id}`} value={venue} onChange={(e) => setVenue(e.target.value)} placeholder="Venue" />
          <datalist id={`venues-${id}`}>{d.venues.map((v) => <option key={v} value={v} />)}</datalist>
        </label>
        <div>
          <span className="label">Your rating</span>
          <div className="rating" role="radiogroup" aria-label="your rating">
            {[1, 2, 3, 4, 5].map((n) => (
              <button key={n} role="radio" aria-checked={rating === n} className={rating && n <= rating ? 'star on' : 'star'}
                      onClick={() => setRating(rating === n ? null : n)} title={`${n}/5`}>★</button>
            ))}
            {rating && <button className="link small" onClick={() => setRating(null)}>clear</button>}
          </div>
        </div>
      </div>
      <label className="show-notes">Your notes <span className="muted small">(can become a caption and the TikTok description, word for word)</span>
        <textarea rows={2} value={notes} onChange={(e) => setNotes(e.target.value)} placeholder="what you remember about the night" />
      </label>

      {d.candidates.length > 0 && (
        <details className="facts">
          <summary>setlist.fm that night ({d.candidates.length} venue{d.candidates.length === 1 ? '' : 's'} nearby)</summary>
          <ul className="reasons">
            {d.candidates.map((c) => (
              <li key={c.venue}><strong>{c.venue}</strong>{c.why.length > 0 && <span className="muted small"> · {c.why.join('; ')}</span>}
                <ul>{c.acts.map((a) => (
                  <li key={a.artist} className="small">
                    {a.url ? <a href={a.url} target="_blank" rel="noreferrer">{a.artist}</a> : a.artist}
                    <span className="muted"> · {a.songs} songs{a.tour ? ` · ${a.tour}` : ''}</span>
                  </li>
                ))}</ul>
              </li>
            ))}
          </ul>
          <p className="muted small">Setlists from setlist.fm.</p>
        </details>
      )}

      {error && <div className="banner error">{error}</div>}
      <div className="actions">
        <button disabled={busy || !!problem} onClick={() => save(false)} title={problem ?? ''}>
          {d.status === 'confirmed' ? 'Save' : 'Confirm'}
        </button>
        {d.status !== 'confirmed' && next !== null && (
          <button disabled={busy || !!problem} onClick={() => save(true)}>Confirm & next</button>
        )}
        <button className="ghost" disabled={busy} onClick={skip}>
          {d.status === 'not_a_show' ? 'Bring back' : 'Not a show'}
        </button>
        {problem && <span className="muted small">{problem}</span>}
      </div>
    </div>
  )
}

function venueFor(acts: string[], d: ShowDetail): string | null {
  const keys = new Set(acts.map((a) => a.toLowerCase()))
  return d.candidates.find((c) => c.acts.some((a) => keys.has(a.artist.toLowerCase())))?.venue ?? null
}

// When the clips were taken, in 15-minute bars, colored by which act they'd go to with the split times above.
function ClipTimeline({ d, bill }: { d: ShowDetail; bill: BillAct[] }) {
  const buckets = useMemo(() => {
    const out = new Map<string, { videos: number; photos: number }>()
    for (const c of d.clips) {
      const [h, m] = c.time.split(':').map(Number)
      const key = `${String(h).padStart(2, '0')}:${String(m - (m % 15)).padStart(2, '0')}`
      const b = out.get(key) ?? { videos: 0, photos: 0 }
      if (c.kind === 'video') b.videos += 1; else b.photos += 1
      out.set(key, b)
    }
    // after-midnight clips belong to the same night: sort 00:00-05:59 after the evening
    const order = (t: string) => (Number(t.slice(0, 2)) < 6 ? 24 : 0) * 60 + Number(t.slice(0, 2)) * 60 + Number(t.slice(3))
    return [...out.entries()].sort((a, b) => order(a[0]) - order(b[0]))
  }, [d.clips])
  if (!buckets.length) return null
  const splits = bill.map((a, i) => ({ i, at: a.starts })).filter((s) => s.at)
  const actAt = (t: string) => {
    const mins = (x: string) => (Number(x.slice(0, 2)) < 6 ? 24 * 60 : 0) + Number(x.slice(0, 2)) * 60 + Number(x.slice(3, 5))
    let who: number | null = null
    for (const s of [...splits].sort((a, b) => mins(a.at) - mins(b.at))) if (mins(t) + 14 >= mins(s.at)) who = s.i
    return who
  }
  const max = Math.max(...buckets.map(([, b]) => b.videos + b.photos))
  return (
    <div className="timeline" aria-label="when your clips were taken">
      {buckets.map(([t, b]) => {
        const who = actAt(t)
        return (
          <div key={t} className="tl-col" title={`${t}: ${b.videos} videos, ${b.photos} photos${who !== null && bill[who]?.artist ? ` · ${bill[who].artist}` : ''}`}>
            <div className={`tl-bar act-${who ?? 'none'}`} style={{ height: `${Math.max(8, (100 * (b.videos + b.photos)) / max)}%` }} />
            <span className="tl-t">{t.endsWith(':00') ? t.slice(0, 2) : ''}</span>
          </div>
        )
      })}
    </div>
  )
}
