import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type ClipActionKind, type ClipCard, type Picks, type SongSuggestion } from '../api'

// Post from Archive: open, play, adjust, copy, save the clip. Built for one hand on a phone.
// Your edits (range, chosen lines) survive a trip to TikTok and back: they're kept on this device per moment.

const fmt = (ms: number) => {
  const s = ms / 1000
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${(s % 60).toFixed(1).padStart(4, '0')}`
}
const key = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`)
const STORE = 'post-from-archive:'

type Edits = { start: number; end: number; overlay: number; description: number }
function loadEdits(c: ClipCard): Edits {
  try {
    const saved = JSON.parse(localStorage.getItem(STORE + c.moment_id) ?? 'null')
    if (saved && saved.end <= c.duration_ms) return saved
  } catch { /* ignore */ }
  const s = c.saved
  return { start: s?.start_ms ?? c.start_ms, end: s?.end_ms ?? c.end_ms,
           overlay: Math.max(0, c.overlays.findIndex((o) => o.text === s?.overlay)),
           description: Math.max(0, c.descriptions.indexOf(s?.description ?? '')) }
}

type Toast = { text: string; undo?: () => void }

export default function PostView() {
  const [view, setView] = useState<'today' | 'saved'>('today')
  const [data, setData] = useState<Picks | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [toast, setToast] = useState<Toast | null>(null)
  const [sound, setSound] = useState(false)
  const [active, setActive] = useState<number | null>(null)

  const load = useCallback(async (v = view) => {
    setError('')
    try { setData(await api.picks(v)) } catch (e) { setError((e as Error).message) }
  }, [view])
  useEffect(() => { load() }, [load])

  // back from another app: put you on the card you were on
  useEffect(() => {
    if (!data) return
    // open on a card: the one you were on (back from TikTok or Photos), else the first
    const last = Number(sessionStorage.getItem(STORE + 'active'))
    const el = (last && document.getElementById(`clip-${last}`)) || document.querySelector('.clip-card')
    el?.scrollIntoView({ block: 'start' })
  }, [data])

  const more = async () => {
    setBusy(true)
    try { setData(await api.morePicks()); window.scrollTo({ top: 0 }) } catch (e) { setError((e as Error).message) }
    setBusy(false)
  }

  const say = (t: Toast) => { setToast(t); window.setTimeout(() => setToast((x) => (x === t ? null : x)), 6000) }

  return (
    <div className="post-archive">
      <div className="toolbar post-toolbar">
        <div className="seg" role="tablist">
          {(['today', 'saved'] as const).map((v) => (
            <button key={v} className={view === v ? 'tab active' : 'tab'} onClick={() => { setView(v); load(v) }}>
              {v === 'today' ? 'Today' : 'Saved'}
            </button>
          ))}
        </div>
        {view === 'today' && <button onClick={more} disabled={busy}>{busy ? 'Finding…' : 'More picks'}</button>}
      </div>
      {error && <p className="error">{error} <button className="link" onClick={() => load()}>Retry</button></p>}
      {data?.note && <p className="muted post-note">{data.note}</p>}
      {data?.cards.map((c) => (
        <Card key={c.moment_id} card={c} active={active === c.moment_id} sound={sound} setSound={setSound}
              onActive={() => { setActive(c.moment_id); sessionStorage.setItem(STORE + 'active', String(c.moment_id)) }}
              say={say} reload={() => load()} />
      ))}
      {toast && (
        <div className="toast" role="status">
          {toast.text}
          {toast.undo && <button className="link" onClick={() => { toast.undo?.(); setToast(null) }}>Undo</button>}
        </div>
      )}
    </div>
  )
}

// The song box: suggestions as you type (the night's setlist first, then the artist's songs, or any song if the
// clip's artist isn't known yet). Tapping one saves it with its artist; Save keeps exactly what you typed.
function SongBox({ momentId, artist, saving, busy, onPick, onCancel }: {
  momentId: number; artist: string | null; saving: boolean; busy: boolean
  onPick: (title: string, artist?: string) => void; onCancel: () => void
}) {
  const [text, setText] = useState('')
  const [items, setItems] = useState<SongSuggestion[]>([])
  const [loading, setLoading] = useState(false)
  useEffect(() => {
    const ctl = new AbortController()
    setLoading(true)
    const t = setTimeout(() => {
      api.songSearch(momentId, text.trim(), ctl.signal)
        .then((found) => { setItems(found); setLoading(false) })
        .catch(() => { if (!ctl.signal.aborted) setLoading(false) })
    }, text ? 250 : 0)
    return () => { clearTimeout(t); ctl.abort() }
  }, [momentId, text])
  return (
    <div className="add-song-box">
      <form className="add-song" onSubmit={(ev) => { ev.preventDefault(); if (text.trim()) onPick(text) }}>
        <input value={text} autoFocus enterKeyHint="search" autoComplete="off" autoCorrect="off"
               placeholder={artist ? `A ${artist} song` : 'Song or artist'} onChange={(ev) => setText(ev.target.value)} />
        <button type="submit" className={saving ? 'chip pending' : 'chip'} disabled={busy || !text.trim()}>
          {saving ? 'Saving…' : 'Save'}</button>
        <button type="button" className="link small" onClick={onCancel}>cancel</button>
      </form>
      {(items.length > 0 || loading) && (
        <ul className="song-suggestions" aria-busy={loading}>
          {items.map((it) => (
            <li key={it.title + '\t' + it.artist}>
              <button type="button" disabled={busy} onClick={() => onPick(it.title, it.artist)}>
                <span>{it.title}</span>
                <span className="muted small">{it.artist}{it.source === 'setlist' ? ' · on the setlist' : ''}</span>
              </button>
            </li>
          ))}
          {loading && items.length === 0 && <li className="muted small">Searching…</li>}
        </ul>
      )}
    </div>
  )
}

function Card({ card: initial, active, sound, setSound, onActive, say, reload }: {
  card: ClipCard; active: boolean; sound: boolean; setSound: (b: boolean) => void
  onActive: () => void; say: (t: Toast) => void; reload: () => void
}) {
  const [c, setCard] = useState(initial)  // replaced when you say who's in it (new facts, new captions)
  const [who, setWho] = useState(false)
  const [pending, setPending] = useState<string | null>(null)  // the chip you just tapped, until it's saved
  const [addingSong, setAddingSong] = useState(false)
  const [e, setE] = useState<Edits>(() => loadEdits(initial))
  const [full, setFull] = useState(false)
  const [more, setMore] = useState(false)
  const [state, setState] = useState(c.state)
  const [saving, setSaving] = useState('')
  const [manual, setManual] = useState('')  // clipboard refused: show the text to select by hand
  const [now, setNow] = useState(0)
  const box = useRef<HTMLDivElement>(null)
  const video = useRef<HTMLVideoElement>(null)
  const viewed = useRef(false)
  const activeRef = useRef(active)
  activeRef.current = active
  const onActiveRef = useRef(onActive)
  onActiveRef.current = onActive

  useEffect(() => { localStorage.setItem(STORE + c.moment_id, JSON.stringify(e)) }, [c.moment_id, e])

  // play only the card in view; pause it when it leaves
  useEffect(() => {
    const el = box.current
    if (!el) return
    // active = the card crossing the middle of the screen (a card can be taller than a phone screen)
    // only once it settles there, so flicking past a card doesn't start it
    let timer = 0
    const io = new IntersectionObserver(([entry]) => {
      window.clearTimeout(timer)
      if (entry.isIntersecting) timer = window.setTimeout(() => onActiveRef.current(), 200)
    }, { rootMargin: '-45% 0px -45% 0px', threshold: 0 })
    io.observe(el)
    return () => { window.clearTimeout(timer); io.disconnect() }
  }, [])
  // the video itself off screen (scrolled past a tall card): stop it; back on screen and still the card: resume
  useEffect(() => {
    const v = video.current
    if (!v) return
    const io = new IntersectionObserver(([entry]) => {
      if (!entry.isIntersecting) v.pause()
      else if (activeRef.current && v.paused && v.src) v.play().catch(() => {})
    }, { threshold: 0.25 })
    io.observe(v)
    return () => io.disconnect()
  }, [])
  useEffect(() => {
    const v = video.current
    if (!v) return
    if (!active) { v.pause(); v.muted = true; return }
    v.muted = !sound
    if (!full && (v.currentTime < e.start / 1000 || v.currentTime >= e.end / 1000)) v.currentTime = e.start / 1000
    v.play().catch((err: DOMException) => {
      // paused before it started (you scrolled on): leave it paused. Only a refusal to play with sound retries muted.
      if (!activeRef.current || err?.name !== 'NotAllowedError') return
      v.muted = true; setSound(false); v.play().catch(() => {})
    })
    if (!viewed.current) {
      viewed.current = true
      api.clipAction(c.moment_id, { action: 'viewed', request_key: key() }).catch(() => {})
    }
  }, [active]) // eslint-disable-line react-hooks/exhaustive-deps
  // sound is shared across cards, but only the card in view is ever unmuted
  useEffect(() => { if (video.current) video.current.muted = !(sound && active) }, [sound, active])

  const onTime = () => {
    const v = video.current
    if (!v) return
    setNow(v.currentTime * 1000)
    if (!full && (v.currentTime >= e.end / 1000 || v.currentTime < e.start / 1000 - 0.25)) v.currentTime = e.start / 1000
  }
  const set = (start: number, end: number) => {
    start = Math.max(0, Math.min(Math.round(start), c.duration_ms - 500))
    end = Math.min(c.duration_ms, Math.max(Math.round(end), start + 500))
    setE({ ...e, start, end })
    if (video.current && !full) video.current.currentTime = start / 1000
  }

  const nameSong = async (title: string, artist?: string) => {
    setPending('s:name')
    try {
      const next = await api.nameClipSong(c.moment_id, title.trim(), artist)
      setCard(next); setAddingSong(false)
      setE({ ...e, overlay: 0, description: 0 })
      say({ text: `Saved: ${next.song?.title ?? title}` })
    } catch (err) { say({ text: (err as Error).message }) }
    setPending(null)
  }
  const decideSong = async (confirm: boolean) => {
    setPending(confirm ? 's:yes' : 's:no')
    try {
      const next = await api.decideClipSong(c.moment_id, confirm)
      setCard(next)
      setE({ ...e, overlay: 0, description: 0 })
      say({ text: confirm ? `Saved: ${c.song?.title}. Captions can name it now` : 'Okay, the song stays unnamed' })
    } catch (err) { say({ text: (err as Error).message }) }
    setPending(null)
  }
  const setArtist = async (artist: string | null) => {
    setPending(`a:${artist ?? ''}`)
    try {
      const next = await api.setClipArtist(c.moment_id, artist)
      setCard(next); setWho(false)
      setE({ ...e, overlay: 0, description: 0 })  // the lines are rewritten for the new artist
      say({ text: artist ? `Saved: this is ${artist}` : 'Artist cleared for this clip' })
    } catch (err) { say({ text: (err as Error).message }) }
    setPending(null)
  }
  const overlay = c.overlays[e.overlay]?.text ?? ''
  const description = c.descriptions[e.description] ?? ''
  const copy = async (text: string, what: string) => {
    try { await navigator.clipboard.writeText(text); say({ text: `Copied ${what}` }); setManual('') }
    catch { setManual(text) }
  }
  const record = async (action: ClipActionKind, label: string) => {
    try {
      const row = await api.clipAction(c.moment_id, { action, start_ms: e.start, end_ms: e.end, overlay,
                                                        description, request_key: key() })
      setState(action === 'viewed' ? state : action)
      say({ text: label, undo: async () => { await api.undoClipAction(row.id); setState(null); reload() } })
    } catch (err) { say({ text: (err as Error).message }) }
  }
  const saveVideo = async () => {
    setSaving('Cutting the clip…')
    try {
      const out = await api.exportClip(c.moment_id, e.start, e.end)
      const name = `${c.facts.artist ?? 'concert'} ${c.facts.year ?? ''}`.trim() + '.mp4'
      // Share sheet first: on iPhone it has "Save Video", which goes straight to Photos. Else a download.
      setSaving('Getting it ready…')
      const blob = await (await fetch(out.url)).blob()
      const file = new File([blob], name, { type: 'video/mp4' })
      if (navigator.canShare?.({ files: [file] })) {
        setSaving('')
        await navigator.share({ files: [file] }).catch(() => {})
      } else {
        const a = document.createElement('a')
        a.href = URL.createObjectURL(blob); a.download = name; a.click()
        window.setTimeout(() => URL.revokeObjectURL(a.href), 10000)
      }
      say({ text: `Clip ready (${out.seconds}s). Saving it doesn't mark it posted.` })
    } catch (err) { say({ text: `Couldn't save: ${(err as Error).message}. Your range and text are kept; try again.` }) }
    setSaving('')
  }

  const f = c.facts
  const title = [f.artist, f.venue, f.year].filter(Boolean).join(' · ')
  return (
    <div className="clip-card" id={`clip-${c.moment_id}`} ref={box}>
      <div className="clip-video">
        <video ref={video} src={active ? c.preview_url : undefined} poster={c.poster_url} playsInline
               preload="none" loop={full} onTimeUpdate={onTime} onClick={(ev) => { const v = ev.currentTarget; if (v.paused) v.play().catch(() => {}); else v.pause() }} />
        {c.has_audio && <button className="sound" onClick={() => setSound(!sound)} aria-pressed={sound}>{sound ? 'Sound on' : 'Tap for sound'}</button>}
      </div>
      <div className="clip-body">
        <div className="clip-title">
          {title ? <strong>{title}</strong> : <strong>From the camera roll</strong>}
          {state && <span className="pill new">{state}</span>}
        </div>
        {f.bill && f.bill.length > 0 && (!f.artist || who) && (
          <div className="who">
            <span className="small muted">{f.artist ? 'Who is this?' : 'Who is this? Tap to name the artist on this clip'}</span>
            <div className="chips">
              {f.bill.map((a) => (
                <button key={a} className={pending === `a:${a}` ? 'chip pending' : a === f.artist ? 'chip on' : 'chip'}
                        disabled={pending !== null} onClick={() => setArtist(a)}>
                  {pending === `a:${a}` ? `Saving ${a}…` : a}{c.song?.act === a && c.song.status !== 'rejected' ? ' ♪' : ''}
                </button>
              ))}
              <button className={pending === 'a:' ? 'chip pending' : 'chip'} disabled={pending !== null}
                      onClick={() => setArtist(null)}>{pending === 'a:' ? 'Saving…' : 'Not sure'}</button>
            </div>
          </div>
        )}
        {f.artist && f.bill && f.bill.length > 1 && !who && (
          <button className="link small" onClick={() => setWho(true)}>Not {f.artist}?</button>
        )}
        <p className="small">{c.analyzed ? c.reason : <><span className="pill">unanalyzed</span> {c.reason}</>}</p>

        {c.song && c.song.status === 'suggested' && (
          <div className="who">
            <span className="small">Sounds like <strong>{c.song.title}</strong>{c.song.act ? ` (${c.song.act})` : ''}
              {c.song.on_setlist ? ', on that night\'s setlist' : ''}. Is it?</span>
            <div className="chips">
              <button className={pending === 's:yes' ? 'chip pending' : 'chip'} disabled={pending !== null}
                      onClick={() => decideSong(true)}>{pending === 's:yes' ? 'Saving…' : 'Yes'}</button>
              <button className={pending === 's:no' ? 'chip pending' : 'chip'} disabled={pending !== null}
                      onClick={() => decideSong(false)}>{pending === 's:no' ? 'Saving…' : 'No'}</button>
            </div>
          </div>
        )}
        {c.song && c.song.status === 'confirmed' && (
          <p className="small">♪ {c.song.title} <button className="link small" onClick={() => decideSong(false)}>not it?</button></p>
        )}
        {f.bill && (!c.song || c.song.status === 'rejected') && (
          addingSong ? (
            <SongBox momentId={c.moment_id} artist={f.artist ?? null} saving={pending === 's:name'} busy={pending !== null}
                     onPick={nameSong} onCancel={() => setAddingSong(false)} />
          ) : (
            <button className="link small" onClick={() => setAddingSong(true)}>+ Add the song</button>
          )
        )}
        {c.other_moments.length > 0 && (
          <div className="chips moments">
            <span className="small muted">Moments in this recording:</span>
            <button className={e.start === c.start_ms && e.end === c.end_ms ? 'chip on' : 'chip'} onClick={() => set(c.start_ms, c.end_ms)}>{fmt(c.start_ms)}</button>
            {c.other_moments.map((m) => (
              <button key={m.id} className={e.start === m.start_ms && e.end === m.end_ms ? 'chip on' : 'chip'} title={m.reason ?? ''}
                      onClick={() => set(m.start_ms, m.end_ms)}>{fmt(m.start_ms)}</button>
            ))}
          </div>
        )}
        <div className="range">
          <div className="range-times">
            <span>{fmt(e.start)}–{fmt(e.end)} of {fmt(c.duration_ms)}</span>
            <strong>{((e.end - e.start) / 1000).toFixed(1)}s</strong>
          </div>
          <div className="range-bar" aria-hidden>
            <div className="range-sel" style={{ left: `${(e.start / c.duration_ms) * 100}%`, width: `${((e.end - e.start) / c.duration_ms) * 100}%` }} />
            <div className="range-head" style={{ left: `${(now / c.duration_ms) * 100}%` }} />
          </div>
          <label>Start <input type="range" min={0} max={c.duration_ms} step={100} value={e.start} onChange={(ev) => set(+ev.target.value, e.end)} /></label>
          <label>End <input type="range" min={0} max={c.duration_ms} step={100} value={e.end} onChange={(ev) => set(e.start, +ev.target.value)} /></label>
          <div className="nudges">
            <button onClick={() => set(e.start - 500, e.end)}>Start −0.5</button>
            <button onClick={() => set(e.start + 500, e.end)}>Start +0.5</button>
            <button onClick={() => set(e.start, e.end - 500)}>End −0.5</button>
            <button onClick={() => set(e.start, e.end + 500)}>End +0.5</button>
            <button onClick={() => set(now, e.end)}>Start here</button>
            <button onClick={() => set(e.start, now)}>End here</button>
            <button className="link" onClick={() => set(c.start_ms, c.end_ms)}>Restore suggestion</button>
            <button className="link" onClick={() => setFull(!full)}>{full ? 'Loop the range' : 'Play whole recording'}</button>
          </div>
        </div>

        <div className="copy-line">
          <span className="label">On screen</span>
          <p>“{overlay}”</p>
          <button onClick={() => copy(overlay, 'the on-screen text')}>Copy</button>
        </div>
        <div className="copy-line">
          <span className="label">Description</span>
          <p>{description}</p>
          <button onClick={() => copy(description, 'the description')}>Copy</button>
          <button onClick={() => copy(`${description} ${c.hashtags.join(' ')}`, 'description + hashtags')}>+ hashtags</button>
        </div>
        {manual && <textarea className="manual-copy" readOnly value={manual} onFocus={(ev) => ev.target.select()} autoFocus />}
        {more && (
          <div className="alts">
            {c.overlays.map((o, i) => (
              <label key={o.key}><input type="radio" checked={e.overlay === i} onChange={() => setE({ ...e, overlay: i })} /> {o.text} <span className="muted small">({o.why})</span></label>
            ))}
            {c.descriptions.length > 1 && <hr />}
            {c.descriptions.length > 1 && c.descriptions.map((d, i) => (
              <label key={d}><input type="radio" checked={e.description === i} onChange={() => setE({ ...e, description: i })} /> {d}</label>
            ))}
          </div>
        )}

        <div className="clip-actions">
          <button className="primary" onClick={saveVideo} disabled={!!saving}>{saving || 'Save video'}</button>
          <button onClick={() => record('saved', 'Saved for later')}>Save for later</button>
          <button onClick={() => setMore(!more)}>{more ? 'Fewer captions' : 'More captions'}</button>
          <button onClick={() => record('skipped', 'Skipped for a week')}>Skip</button>
          <button onClick={() => record('posted', 'Marked posted')}>Posted</button>
        </div>
        <details className="facts">
          <summary>Details</summary>
          <p className="small muted">
            {c.version === 'edited' ? 'Your edit in Photos' : 'Original'} · {c.hdr ? 'HDR (saves as HEVC)' : 'SDR'}
            {c.alternatives.length > 0 && ` · also: ${c.alternatives.map((a) => `${a.version} ${fmt(a.duration_ms)}`).join(', ')}`}
            {c.evidence && <><br />{c.evidence}</>}
          </p>
        </details>
      </div>
    </div>
  )
}
