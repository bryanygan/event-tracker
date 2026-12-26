import { useCallback, useEffect, useRef, useState } from 'react'
import { api, type ArtistSuggestion, type ClipActionKind, type ClipCard, type Picks, type PicksView, type Research, type SongRelation,
         type SongSuggestion } from '../api'
import ClipTimeline from './ClipTimeline'
import { key, loadEdits, nextToast, STORE, storeEdits, ToastBar, type Edits, type Toast } from './clipShared'
import ScrollFeed, { EDIT_HASH, FEED_HASH } from './ScrollFeed'

// Post from Archive: open, play, adjust, copy, save the clip. Built for one hand on a phone.
// Your edits (range, chosen lines) survive a trip to TikTok and back: they're kept on this device per moment.

const fmt = (ms: number) => {
  const s = ms / 1000
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${(s % 60).toFixed(1).padStart(4, '0')}`
}
// Mount the regular editor only after a choice. A match by itself never counts as a view.
export function RelatedFootage({ clips, reload }: { clips: Research['clips']; reload: () => void }) {
  const [selected, setSelected] = useState<number | null>(null)
  const [sound, setSound] = useState(false)
  const [toast, setToast] = useState<Toast | null>(null)
  const card = clips.find((c) => c.moment_id === selected)
  if (!clips.length) return <p className="muted small">No eligible recordings for these artists. Check the act assignments in My shows.</p>
  return <>
    <p className="small">Try a cut from your last show before revealing the news. Label the venue and year so the footage has context.</p>
    <div className="match-strip">{clips.map((c) => (
      <button key={c.moment_id} className="ghost" aria-pressed={selected === c.moment_id}
              onClick={() => { setSelected(selected === c.moment_id ? null : c.moment_id); setSound(false); setToast(null) }}>
        <img src={c.poster_url} loading="lazy" alt="" />
        <span><strong>{c.matched_artist}</strong><br />{[c.facts.venue, c.facts.year, c.facts.song].filter(Boolean).join(' · ')}
          <br />{Math.round((c.end_ms - c.start_ms) / 1000)}s · {selected === c.moment_id ? 'Close editor' : 'Play & trim'}</span>
      </button>
    ))}</div>
    {card && <div className="post-archive">
      <Card key={card.moment_id} card={card} active sound={sound} setSound={setSound} onActive={() => {}}
            reload={reload} say={setToast} />
      {toast && <p role="status">{toast.text} {toast.undo && <button onClick={() => { toast.undo?.(); setToast(null) }}>{toast.label ?? 'Undo'}</button>}</p>}
    </div>}
  </>
}

export default function PostView() {
  const [view, setView] = useState<PicksView>('today')
  const [data, setData] = useState<Picks | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [toast, setToast] = useState<Toast | null>(null)
  const [sound, setSound] = useState(false)
  const [active, setActive] = useState<number | null>(null)

  // the full-screen feed lives in the address (#post/scroll), so the phone's back gesture closes it and a page iPhone
  // reloaded while you were in TikTok opens where you were
  const [hash, setHash] = useState(window.location.hash)
  useEffect(() => {
    const sync = () => setHash(window.location.hash)
    window.addEventListener('popstate', sync)
    return () => window.removeEventListener('popstate', sync)
  }, [])
  const open = (h: string) => { history.pushState({ inApp: true }, '', h); setHash(h) }
  const close = (to: string) => {
    if (history.state?.inApp) history.back()
    else { history.replaceState(null, '', to); setHash(to) }
  }
  const scrolling = hash === FEED_HASH || hash === EDIT_HASH

  const latest = useRef(0)
  const grew = useRef(false)
  const load = useCallback(async (v = view) => {
    setError('')
    // tabs can be switched faster than they load: only the latest request may fill the page
    const turn = ++latest.current
    try {
      const d = await api.picks(v)
      if (turn === latest.current) setData(d)
    } catch (e) { if (turn === latest.current) setError((e as Error).message) }
  }, [view])
  // back from the feed: load afresh, since cards keep what they were first given
  useEffect(() => { if (scrolling) setData(null); else load() }, [load, scrolling])

  // back from another app: put you on the card you were on
  useEffect(() => {
    if (!data || grew.current) { grew.current = false; return }
    // open on the card you were on (back from TikTok or Photos); the first one is already in view, below the buttons
    const last = Number(sessionStorage.getItem(STORE + 'active'))
    if (!last || last === data.cards[0]?.moment_id) return
    document.getElementById(`clip-${last}`)?.scrollIntoView({ block: 'start' })
  }, [data])

  const more = async () => {
    const turn = ++latest.current
    setBusy(true)
    try {
      const next = await api.morePicks()
      if (turn === latest.current) { sessionStorage.removeItem(STORE + 'active'); setData(next); window.scrollTo({ top: 0 }) }
    } catch (e) { if (turn === latest.current) setError((e as Error).message) }
    setBusy(false)
  }

  // the next page of My edits goes below the cards you have
  const showMore = async () => {
    if (!data?.cards.length) return
    const turn = latest.current
    setBusy(true)
    try {
      const next = await api.picks('edits', data.cards[data.cards.length - 1].moment_id)
      if (turn === latest.current) {
        const have = new Set(data.cards.map((c) => c.moment_id))
        grew.current = true
        setData({ ...next, cards: [...data.cards, ...next.cards.filter((c) => !have.has(c.moment_id))] })
      }
    } catch (e) { setError((e as Error).message) }
    setBusy(false)
  }

  const say = (t: Toast) => {
    setToast((x) => nextToast(x, t))
    if (!t.keep) window.setTimeout(() => setToast((x) => (x === t ? null : x)), 6000)
  }

  if (scrolling) return <ScrollFeed editing={hash === EDIT_HASH} onEdit={() => open(EDIT_HASH)}
                                    onCloseEdit={() => close(FEED_HASH)} onClose={() => close('#post')} />
  return (
    <div className="post-archive">
      <button className="feed-open" onClick={() => open(FEED_HASH)}>▶ Scroll full screen</button>
      <div className="toolbar post-toolbar">
        <div className="seg" role="tablist">
          {(['today', 'saved', 'edits'] as const).map((v) => (
            <button key={v} className={view === v ? 'tab active' : 'tab'} onClick={() => { if (v === view) load(v); else { setData(null); setView(v) } }}>
              {{ today: 'Today', saved: 'Saved', edits: 'My edits' }[v]}
            </button>
          ))}
        </div>
        {view === 'today' && <button onClick={more} disabled={busy}>{busy ? 'Finding…' : 'More picks'}</button>}
      </div>
      {error && <p className="error">{error} <button className="link" onClick={() => load()}>Retry</button></p>}
      {!data && !error && <p className="muted post-note">Loading…</p>}
      {data?.note && <p className="muted post-note">{data.note}</p>}
      {data?.cards.map((c) => (
        <Card key={c.moment_id} card={c} active={active === c.moment_id} sound={sound} setSound={setSound}
              onActive={() => { setActive(c.moment_id); sessionStorage.setItem(STORE + 'active', String(c.moment_id)) }}
              say={say} reload={view === 'edits' ? () => {} : () => load()} />
      ))}
      {view === 'edits' && data?.more && (
        <button onClick={showMore} disabled={busy}>{busy ? 'Loading…' : 'Show more edits'}</button>)}
      {toast && <ToastBar toast={toast} clear={() => setToast(null)} />}
    </div>
  )
}

// The song box: suggestions as you type (the night's setlist first, then the artist's songs, then anyone's: a cover,
// a feature, a guest's song). Tapping one saves it with its artist; Save keeps exactly what you typed.
function SongBox({ momentId, artist, saving, busy, onPick, onCancel }: {
  momentId: number; artist: string | null; saving: boolean; busy: boolean
  onPick: (title: string, artist?: string, other?: boolean) => void; onCancel: () => void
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
              <button type="button" disabled={busy} onClick={() => onPick(it.title, it.artist, it.other)}>
                <span>{it.title}</span>
                <span className="muted small">{it.artist}{it.source === 'setlist' ? ' · on the setlist' : ''}
                  {it.other ? ' · another artist' : ''}</span>
              </button>
            </li>
          ))}
          {loading && items.length === 0 && <li className="muted small">Searching…</li>}
        </ul>
      )}
    </div>
  )
}

// "+ Artist": someone else in this clip. The night's other acts first, then anyone (Deezer). Someone who wasn't on
// the bill is saved as a guest who came out; another act from the night is just "with".
function ArtistBox({ momentId, busy, onPick, onCancel }: {
  momentId: number; busy: boolean; onPick: (artist: string, guest: boolean) => void; onCancel: () => void
}) {
  const [text, setText] = useState('')
  const [items, setItems] = useState<ArtistSuggestion[]>([])
  useEffect(() => {
    const ctl = new AbortController()
    const t = setTimeout(() => {
      api.artistSearch(momentId, text.trim(), ctl.signal).then(setItems).catch(() => {})
    }, text ? 250 : 0)
    return () => { clearTimeout(t); ctl.abort() }
  }, [momentId, text])
  return (
    <div className="add-song-box">
      <form className="add-song" onSubmit={(ev) => { ev.preventDefault(); if (text.trim()) onPick(text.trim(), true) }}>
        <input value={text} autoFocus enterKeyHint="done" autoComplete="off" autoCorrect="off" autoCapitalize="words"
               placeholder="Who else is in it?" onChange={(ev) => setText(ev.target.value)} />
        <button type="submit" className="chip" disabled={busy || !text.trim()}>Add</button>
        <button type="button" className="link small" onClick={onCancel}>cancel</button>
      </form>
      {items.length > 0 && (
        <ul className="song-suggestions">
          {items.map((it) => (
            <li key={it.artist}>
              <button type="button" disabled={busy} onClick={() => onPick(it.artist, it.source !== 'bill')}>
                <span>{it.artist}</span>
                <span className="muted small">{it.source === 'bill' ? 'on the bill that night' : 'guest'}</span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}

const HOW: { relation: SongRelation; label: (artist: string) => string }[] = [
  { relation: 'cover', label: () => 'A cover' },
  { relation: 'guest', label: (a) => `${a} came out` },
  { relation: 'feature', label: () => 'Their feature on it' },
]
const relationNote = (rel: SongRelation | null | undefined, artist: string | null | undefined) =>
  !rel || !artist ? '' : rel === 'cover' ? ` (${artist} cover)` : rel === 'guest' ? ` with ${artist}` : ` (their verse on ${artist}'s song)`

const sleep = (ms: number) => new Promise((r) => setTimeout(r, ms))
// how long is left, from how far along it is and how long it's taken so far (null until there's enough to go on)
const etaFrom = (p: number, elapsedS: number) => (p >= 1 ? 0 : p > 0.04 && elapsedS > 0.5 ? Math.max(0, elapsedS * (1 - p) / p) : null)
const fmtEta = (s: number | null) => (s === null ? 'estimating…' : s < 1 ? 'almost done' : `~${Math.ceil(s)}s left`)
const mb = (b: number) => (b / 1e6).toFixed(b < 1e7 ? 1 : 0)
type SaveState = { stage: 'wait' | 'cut' | 'download' | 'ready'; progress: number; eta: number | null; note?: string
  file?: File }

export function Card({ card: initial, active, sound, setSound, onActive, say, reload, onCard }: {
  card: ClipCard; active: boolean; sound: boolean; setSound: (b: boolean) => void
  onActive: () => void; say: (t: Toast) => void; reload: () => void
  onCard?: (momentId: number, part: Partial<ClipCard>) => void  // the feed keeps its copy in step with this one
}) {
  const [c, setLocal] = useState(initial)  // replaced when you say who's in it (new facts, new captions)
  const [who, setWho] = useState(false)
  const [pending, setPending] = useState<string | null>(null)  // the chip you just tapped, until it's saved
  const [addingSong, setAddingSong] = useState(false)
  const [e, setE] = useState<Edits>(() => loadEdits(initial))
  const [full, setFull] = useState(false)
  const [more, setMore] = useState(false)
  const [state, setState] = useState(c.state)
  const [save, setSave] = useState<SaveState | null>(null)  // saving the video: progress, then (iPhone) a tap to share
  const [askHow, setAskHow] = useState<{ title: string; artist: string } | null>(null)  // someone else's song: how?
  const [addingArtist, setAddingArtist] = useState(false)
  const [playing, setPlaying] = useState(false)
  const [manual, setManual] = useState('')  // clipboard refused: show the text to select by hand
  const [now, setNow] = useState(0)
  const onCardRef = useRef(onCard)
  onCardRef.current = onCard
  // straight from each answer, not from an effect: the feed must hear it even if this card has been closed since
  const setCard = (next: ClipCard) => { setLocal(next); onCardRef.current?.(next.moment_id, next) }
  const setDecision = (d: Pick<ClipCard, 'state' | 'saved'>) => {
    setState(d.state)
    onCardRef.current?.(c.moment_id, { state: d.state, saved: d.saved })
  }
  const deciding = useRef(false)                   // one tap at a time
  const mounted = useRef(true)
  useEffect(() => { mounted.current = true; return () => { mounted.current = false } }, [])
  const box = useRef<HTMLDivElement>(null)
  const video = useRef<HTMLVideoElement>(null)
  const viewed = useRef(false)
  const scrubbing = useRef<{ resume: boolean } | null>(null)  // a drag on the timeline: don't loop back meanwhile
  const activeRef = useRef(active)
  activeRef.current = active
  const onActiveRef = useRef(onActive)
  onActiveRef.current = onActive

  useEffect(() => { storeEdits(c, e) }, [c, e])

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
    if (!v || scrubbing.current) return
    setNow(v.currentTime * 1000)
    // playing the range: loop it. Paused where you dragged the playhead (even outside the range): stay there.
    if (!full && !v.paused && (v.currentTime >= e.end / 1000 || v.currentTime < e.start / 1000 - 0.25)) v.currentTime = e.start / 1000
  }
  const seek = (ms: number) => {
    setNow(ms)
    const v = video.current
    if (v && v.src) v.currentTime = ms / 1000
  }
  const scrub = (dragging: boolean, grab: 'start' | 'end' | 'head') => {
    const v = video.current
    if (dragging) {
      scrubbing.current = { resume: !!v && !v.paused }
      v?.pause()
      if (v && !v.src) onActiveRef.current()  // not loaded yet: this is the card now (its video loads)
      return
    }
    const resume = scrubbing.current?.resume
    scrubbing.current = null
    if (!v) return
    if (grab !== 'head') seek(e.start)  // after trimming: back to the new start
    if (resume && (grab !== 'head' || full || (v.currentTime >= e.start / 1000 && v.currentTime < e.end / 1000))) {
      v.play().catch(() => {})
    }
  }
  const togglePlay = () => {
    const v = video.current
    if (!v) return
    if (!v.src) { onActiveRef.current(); return }
    if (v.paused) {
      if (!full && (v.currentTime < e.start / 1000 || v.currentTime >= e.end / 1000)) v.currentTime = e.start / 1000
      v.play().catch(() => {})
    } else v.pause()
  }
  const step = (ms: number) => {
    const v = video.current
    v?.pause()
    seek(Math.max(0, Math.min(c.duration_ms, Math.round(now + ms))))
  }
  // a new range from the timeline's handles: show the frame being dragged
  const setRange = (start: number, end: number, preview: number) => {
    setE({ ...e, start: Math.round(start), end: Math.round(end) })
    seek(preview)
  }
  const shuffle = (k: 'overlay' | 'description', n: number) => {
    if (n < 2) return
    let i = e[k]
    while (i === e[k]) i = Math.floor(Math.random() * n)
    setE({ ...e, [k]: i })
  }
  const set = (start: number, end: number) => {
    start = Math.max(0, Math.min(Math.round(start), c.duration_ms - 500))
    end = Math.min(c.duration_ms, Math.max(Math.round(end), start + 500))
    setE({ ...e, start, end })
    if (video.current && !full) video.current.currentTime = start / 1000
  }

  const nameSong = async (title: string, artist?: string, other?: boolean, relation?: SongRelation) => {
    if (other && artist && !relation) { setAskHow({ title, artist }); return }  // someone else's song: ask how first
    setPending(relation ? `s:${relation}` : 's:name')
    try {
      const next = await api.nameClipSong(c.moment_id, title.trim(), artist, relation)
      setCard(next); setAddingSong(false); setAskHow(null)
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
  const addArtist = async (artist: string, guest: boolean) => {
    setPending(`w:${artist}`)
    try {
      const next = await api.addClipArtist(c.moment_id, artist, guest ? 'guest' : undefined)
      setCard(next); setAddingArtist(false)
      setE({ ...e, overlay: 0, description: 0 })
      say({ text: `Saved: ${artist} is in this clip too` })
    } catch (err) { say({ text: (err as Error).message }) }
    setPending(null)
  }
  const removeArtist = async (artist: string) => {
    setPending(`w:${artist}`)
    try {
      const next = await api.removeClipArtist(c.moment_id, artist)
      setCard(next)
      setE({ ...e, overlay: 0, description: 0 })
      say({ text: `Removed ${artist} from this clip`, undo: async () => { setCard(await api.addClipArtist(c.moment_id, artist, c.facts.guests?.includes(artist) ? 'guest' : undefined)) } })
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
    if (deciding.current) return
    deciding.current = true
    try {
      const row = await api.clipAction(c.moment_id, { action, start_ms: e.start, end_ms: e.end, overlay,
                                                        description, request_key: key() })
      setDecision(row)
      say({ text: label, undo: async () => {
        try { setDecision(await api.undoClipAction(row.id)); reload() } catch (err) { say({ text: (err as Error).message }) }
      } })
    } catch (err) { say({ text: (err as Error).message }) }
    deciding.current = false
  }
  const share = async (file: File) => {
    try {
      await navigator.share({ files: [file] })
      setSave(null)
    } catch (err) {
      // iPhone only opens the share sheet straight from a tap: after a long cut, ask for one
      if ((err as DOMException).name === 'NotAllowedError') {
        if (mounted.current) setSave({ stage: 'ready', progress: 1, eta: null, file })
        else say({ text: 'Your clip is ready.', label: 'Save to Photos', undo: () => share(file), keep: true })
      }
      else setSave(null)  // you closed the sheet
    }
  }
  const saveVideo = async () => {
    setSave({ stage: 'wait', progress: 0, eta: null })
    try {
      // 1. the cut, on the PC (instant when this range was cut before)
      let job = await api.startExport(c.moment_id, e.start, e.end)
      let cutFrom = 0
      while (job.state === 'waiting' || job.state === 'cutting') {
        await sleep(400)
        job = await api.exportJob(job.id)
        if (job.state === 'cutting' && !cutFrom) cutFrom = performance.now()
        const took = cutFrom ? (performance.now() - cutFrom) / 1000 : 0
        setSave({ stage: job.state === 'waiting' ? 'wait' : 'cut', progress: job.progress, eta: etaFrom(job.progress, took) })
      }
      if (job.state === 'failed' || !job.result) throw new Error(job.error ?? 'the cut failed')
      const out = job.result
      // 2. the file, to the phone
      const res = await fetch(out.url)
      if (!res.ok || !res.body) throw new Error(`download failed (${res.status})`)
      const total = Number(res.headers.get('Content-Length')) || out.bytes
      const reader = res.body.getReader()
      const parts: BlobPart[] = []
      let got = 0
      const t0 = performance.now()
      for (;;) {
        const { done, value } = await reader.read()
        if (done) break
        parts.push(value); got += value.length
        const p = total ? Math.min(1, got / total) : 0
        setSave({ stage: 'download', progress: p, eta: etaFrom(p, (performance.now() - t0) / 1000),
                  note: `${mb(got)} of ${mb(total)} MB` })
      }
      const name = `${c.facts.artist ?? 'concert'} ${c.facts.year ?? ''}`.trim() + '.mp4'
      const file = new File(parts, name, { type: 'video/mp4' })
      say({ text: `Clip ready (${out.seconds}s). Saving it doesn't mark it posted.${job.notes?.length ? ` (${job.notes[0]})` : ''}` })
      // 3. Share sheet first: on iPhone it has "Save Video", which goes straight to Photos. Else a download.
      if (navigator.canShare?.({ files: [file] })) {
        await share(file)
      } else {
        const a = document.createElement('a')
        a.href = URL.createObjectURL(file); a.download = name; a.click()
        window.setTimeout(() => URL.revokeObjectURL(a.href), 10000)
        setSave(null)
      }
    } catch (err) {
      setSave(null)
      if (c.full_quality === 'icloud') setCard({ ...c, full_quality: 'asked' })
      say({ text: `Couldn't save: ${(err as Error).message}. Your range and text are kept; try again.` })
    }
  }

  const f = c.facts
  const title = [f.artist, f.venue, f.year].filter(Boolean).join(' · ')
  return (
    <div className="clip-card" id={`clip-${c.moment_id}`} ref={box}>
      <div className="clip-video">
        <video ref={video} src={active ? c.preview_url : undefined} poster={c.poster_url} playsInline
               preload="none" loop={full} onTimeUpdate={onTime} onClick={togglePlay}
               onPlay={() => setPlaying(true)} onPause={() => setPlaying(false)} />
        {c.has_audio && <button className="sound" onClick={() => setSound(!sound)} aria-pressed={sound}>{sound ? 'Sound on' : 'Tap for sound'}</button>}
      </div>
      <div className="clip-body">
        <div className="clip-title">
          {title ? <strong>{title}</strong> : <strong>From the camera roll</strong>}
          {state && <span className="pill new">{state}</span>}
        </div>
        {initial.maybe_posted?.slice(0, 2).map((p) => (
          <details key={p.posted_at} className="small muted">
            <summary>{p.exact ? (p.start != null ? 'Part of this was posted' : 'Posted') : p.sure ? 'Probably posted' : 'Might have been posted'}{' '}
              {new Date(p.posted_at).toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })}
              {p.views != null && ` · ${p.views.toLocaleString()} views`}</summary>
            “{p.caption}” {p.url && <a href={p.url} target="_blank" rel="noreferrer">See the TikTok ↗</a>}
            <br />{!p.exact ? 'Guessed from the artist, date and length.'
              : p.start != null && p.end != null ? `You posted ${fmt(p.start * 1000)} to ${fmt(p.end * 1000)} of this recording.` : 'Matched by its sound and picture.'}
          </details>
        ))}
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
        {f.artist && (
          <div className="with-row">
            {f.bill && f.bill.length > 1 && !who && (
              <button className="link small" onClick={() => setWho(true)}>Not {f.artist}?</button>
            )}
            {(f.with ?? []).map((a) => (
              <button key={a} className={pending === `w:${a}` ? 'chip pending' : 'chip on'} disabled={pending !== null}
                      onClick={() => removeArtist(a)} aria-label={`Remove ${a} from this clip`}>
                with {a}{f.guests?.includes(a) ? ' (guest)' : ''} <span aria-hidden>×</span>
              </button>
            ))}
            {!addingArtist && <button className="link small" onClick={() => setAddingArtist(true)}>+ Artist</button>}
          </div>
        )}
        {addingArtist && <ArtistBox momentId={c.moment_id} busy={pending !== null} onPick={addArtist}
                                    onCancel={() => setAddingArtist(false)} />}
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
          <p className="small">♪ {c.song.title}{relationNote(c.song.relation, c.song.artist)}{' '}
            <button className="link small" onClick={() => decideSong(false)}>not it?</button></p>
        )}
        {askHow && (
          <div className="who">
            <span className="small">How is <strong>{askHow.title}</strong> by {askHow.artist} in this {f.artist} clip?</span>
            <div className="chips">
              {HOW.map((h) => (
                <button key={h.relation} className={pending === `s:${h.relation}` ? 'chip pending' : 'chip'} disabled={pending !== null}
                        onClick={() => nameSong(askHow.title, askHow.artist, true, h.relation)}>
                  {pending === `s:${h.relation}` ? 'Saving…' : h.label(askHow.artist)}</button>
              ))}
              <button className="link small" onClick={() => setAskHow(null)}>cancel</button>
            </div>
          </div>
        )}
        {f.bill && !askHow && (!c.song || c.song.status === 'rejected') && (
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
            <button type="button" className="play-btn" onClick={togglePlay} aria-label={playing ? 'Pause' : 'Play'}>
              {playing ? '❚❚' : '▶'}</button>
            <span>{fmt(e.start)}–{fmt(e.end)}</span>
            <strong>{((e.end - e.start) / 1000).toFixed(1)}s</strong>
          </div>
          <ClipTimeline duration={c.duration_ms} start={e.start} end={e.end} now={now}
                        onRange={setRange} onSeek={seek} onScrub={scrub} />
          <div className="nudges head-nudges">
            <button onClick={() => step(-100)} aria-label="Back 0.1 seconds">◀ 0.1</button>
            <button onClick={() => set(now, e.end)}>Start here</button>
            <button onClick={() => set(e.start, now)}>End here</button>
            <button onClick={() => step(100)} aria-label="Forward 0.1 seconds">0.1 ▶</button>
          </div>
          <div className="nudges">
            <button onClick={() => set(e.start - 500, e.end)}>Start −0.5</button>
            <button onClick={() => set(e.start + 500, e.end)}>Start +0.5</button>
            <button onClick={() => set(e.start, e.end - 500)}>End −0.5</button>
            <button onClick={() => set(e.start, e.end + 500)}>End +0.5</button>
          </div>
          <div className="range-links">
            <button className="link small" onClick={() => set(c.start_ms, c.end_ms)}>Restore suggestion</button>
            <button className="link small" onClick={() => setFull(!full)}>{full ? 'Loop the range' : 'Play whole recording'}</button>
          </div>
        </div>

        <div className="copy-line">
          <span className="label">On screen
            {c.overlays.length > 1 && <button type="button" className="dice" onClick={() => shuffle('overlay', c.overlays.length)}
                                               aria-label="Another on-screen text">🎲</button>}</span>
          <p>“{overlay}”</p>
          <button onClick={() => copy(overlay, 'the on-screen text')}>Copy</button>
        </div>
        <div className="copy-line">
          <span className="label">Description
            {c.descriptions.length > 1 && <button type="button" className="dice" onClick={() => shuffle('description', c.descriptions.length)}
                                                  aria-label="Another description">🎲</button>}</span>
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

        {save && save.stage !== 'ready' && (
          <div className="save-progress" role="status" aria-live="polite">
            <div className="save-label small">
              <span>{save.stage === 'wait' ? 'Waiting for the PC…' : save.stage === 'cut' ? 'Cutting the clip' : 'Downloading'}
                {save.stage !== 'wait' && ` ${Math.round(save.progress * 100)}%`}{save.note ? ` · ${save.note}` : ''}</span>
              {save.stage !== 'wait' && <span className="muted">{fmtEta(save.eta)}</span>}
            </div>
            <div className="bar"><div className={save.stage === 'wait' ? 'fill waiting' : 'fill'}
                                       style={{ width: `${save.stage === 'wait' ? 100 : save.progress * 100}%` }} /></div>
            <div className="steps small muted">
              <span className={save.stage === 'cut' || save.stage === 'wait' ? 'on' : 'done'}>1 Cut</span>
              <span className={save.stage === 'download' ? 'on' : ''}>2 Download</span>
              <span>3 Save</span>
            </div>
          </div>
        )}
        {save?.stage === 'ready' && <p className="small">Ready: tap <strong>Save to Photos</strong>, then “Save Video”.</p>}
        {c.full_quality !== 'here' && !save && (
          <p className="small muted">
            {c.full_quality === 'asked'
              ? <>On the list to bring back from iCloud. Run <code>scripts/mac/batch.sh --fetch</code> in Terminal on your Mac, then save it.</>
              : 'The full-quality video is in iCloud. Tap Save video to put it on the list to bring back.'}
          </p>
        )}
        <div className="clip-actions">
          {save?.stage === 'ready' && save.file
            ? <button className="primary" onClick={() => share(save.file!)}>Save to Photos</button>
            : <button className="primary" onClick={saveVideo} disabled={!!save}>{save ? 'Saving…' : 'Save video'}</button>}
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
