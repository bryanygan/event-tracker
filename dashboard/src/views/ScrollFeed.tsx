import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api, type ClipCard, type Feed, type FeedView } from '../api'
import { key, loadEdits, nextToast, STORE, ToastBar, type Toast } from './clipShared'
import { Card } from './PostView'

// Post from Archive, full screen: one clip per swipe, "Use this" opens the whole card over it.
// Three <video> elements are reused for every clip (the one on screen and its neighbours): iPhone lets a video play
// with sound only after a tap on that same element, so tapping for sound once has to unlock elements that stay.
// Swiping past a clip sends it to the back of the line (clips.feed); Reconsider moves on without that.

const SLOTS = [0, 1, 2]
const AHEAD = 6          // cards fetched past the one on screen
const LAST = STORE + 'feed-last'
export const FEED_HASH = '#post/scroll'
export const EDIT_HASH = '#post/scroll/edit'
const FILTERS: Record<FeedView, string> = { all: 'All clips', edits: 'My edits', saved: 'Saved' }

function readLast(view: FeedView): number | null {
  try {
    const last = JSON.parse(sessionStorage.getItem(LAST) ?? 'null')
    return last?.view === view ? last.id : null
  } catch { return null }
}
function firstView(): FeedView {
  try { return JSON.parse(sessionStorage.getItem(LAST) ?? 'null')?.view ?? 'all' } catch { return 'all' }
}

export default function ScrollFeed({ editing, onEdit, onCloseEdit, onClose }: {
  editing: boolean; onEdit: () => void; onCloseEdit: () => void; onClose: () => void
}) {
  const [view, setView] = useState<FeedView>(firstView)
  const [feed, setFeed] = useState<Feed | null>(null)
  const [cards, setCards] = useState<Record<number, ClipCard | null>>({})  // null: it's gone from the PC
  const [at, setAt] = useState(0)
  const [error, setError] = useState('')
  const [sound, setSound] = useState(false)
  const [paused, setPaused] = useState(false)      // you paused it, or the browser wouldn't start it
  const [toast, setToast] = useState<Toast | null>(null)
  const scroller = useRef<HTMLDivElement>(null)
  const bar = useRef<HTMLDivElement>(null)         // moved directly: no re-render of every slide 4 times a second
  const videos = useRef<(HTMLVideoElement | null)[]>([])
  const asked = useRef(new Set<number>())
  const swipes = useRef(new Map<number, Promise<number | null>>())  // moment -> the id of its "swiped" row
  const lastSwipe = useRef<Promise<number | null>>(Promise.resolve(null))
  const settled = useRef(new Set<number>())        // reconsidered or skipped: passing it doesn't count
  const busy = useRef(new Set<number>())           // a tap on this clip is still being saved
  const turn = useRef(0)
  const rest = useRef(0)                           // the timer that waits for a swipe to come to rest
  const atRef = useRef(0)
  const editingRef = useRef(editing)
  editingRef.current = editing
  const closeEditRef = useRef(onCloseEdit)
  closeEditRef.current = onCloseEdit

  const ids = useMemo(() => feed?.ids ?? [], [feed])
  const id = ids[at] as number | undefined         // undefined on the last slide ("that's everything")
  const card = id === undefined ? undefined : cards[id]

  const say = useCallback((t: Toast) => {
    setToast((x) => nextToast(x, t))
    if (!t.keep) window.setTimeout(() => setToast((x) => (x === t ? null : x)), 5000)
  }, [])

  const load = useCallback(async (v: FeedView, resume = true) => {
    const mine = ++turn.current
    window.clearTimeout(rest.current); rest.current = 0
    setToast((x) => (x?.keep ? x : null))  // its Undo belongs to the old list
    setError(''); setFeed(null); setCards({}); setAt(0); atRef.current = 0
    asked.current.clear(); swipes.current.clear(); settled.current.clear()
    try {
      const f = await api.feed(v)
      if (mine !== turn.current) return
      // back from TikTok or Photos (iPhone may have reloaded the page): open on the clip you were on
      const last = resume ? readLast(v) : null
      const found = last === null ? -1 : f.ids.indexOf(last)
      if (found > 0) f.ids = [f.ids[found], ...f.ids.slice(0, found), ...f.ids.slice(found + 1)]
      if (found >= f.ids.length - f.seen && found > 0) f.seen -= 1
      if (found < 0 && editingRef.current) closeEditRef.current()  // the clip you were editing has left this list
      setFeed(f)
      scroller.current?.scrollTo({ top: 0 })
    } catch (e) { if (mine === turn.current) setError((e as Error).message) }
  }, [])
  useEffect(() => { load(view) }, [load, view])

  // the page behind doesn't scroll
  useEffect(() => {
    const root = document.documentElement
    const before = root.style.overflow
    const app = document.getElementById('root')
    root.style.overflow = 'hidden'
    if (app) app.inert = true
    return () => { root.style.overflow = before; if (app) app.inert = false }
  }, [])
  // keys work from the start, and again after the edit panel closes
  useEffect(() => { if (!editing) scroller.current?.focus({ preventScroll: true }) }, [editing])

  // the next few cards, a handful per request
  const fetchCards = useCallback(async () => {
    const want = ids.slice(Math.max(0, at - 1), at + AHEAD).filter((i) => !asked.current.has(i))
    const near = ids.slice(at, at + 3).some((i) => !asked.current.has(i))
    if (!want.length || !near) return
    const mine = turn.current
    want.forEach((i) => asked.current.add(i))
    try {
      const got = await api.feedCards(want, view)
      if (mine !== turn.current) return
      const byId = new Map(got.map((c) => [c.moment_id, c]))
      setCards((have) => ({ ...have, ...Object.fromEntries(want.map((i) => [i, byId.get(i) ?? null])) }))
      setError('')
    } catch (e) {
      if (mine !== turn.current) return
      want.forEach((i) => asked.current.delete(i))
      setError((e as Error).message)
    }
  }, [ids, at, view])
  useEffect(() => { fetchCards() }, [fetchCards])

  useEffect(() => { if (id !== undefined) sessionStorage.setItem(LAST, JSON.stringify({ view, id })) }, [id, view])

  const passed = (moment: number) => {
    if (view === 'saved' || !cards[moment] || settled.current.has(moment) || swipes.current.has(moment)) return
    const mine = turn.current
    const request_key = key()  // the same key each try: a swipe that did arrive isn't counted twice
    const send = async (tries: number): Promise<number | null> => {
      try { return (await api.clipAction(moment, { action: 'swiped', request_key })).id }
      catch (err) {
        if (tries > 1) {
          await new Promise((r) => window.setTimeout(r, 2000))
          return send(tries - 1)
        }
        if (mine === turn.current) swipes.current.delete(moment)
        say({ text: `A swipe wasn't saved: ${(err as Error).message}` })
        return null
      }
    }
    // one after another: their order is the order they come round again
    lastSwipe.current = lastSwipe.current.then(() => send(3))
    swipes.current.set(moment, lastSwipe.current)
  }
  // you're on another clip: everything between counts as passed, if it had loaded. Going back up doesn't.
  const arrive = (next: number) => {
    const from = atRef.current
    if (next === from) return
    for (let i = from; i < next; i++) if (ids[i] !== undefined) passed(ids[i])
    atRef.current = next
    setAt(next); setPaused(false)
    if (bar.current) bar.current.style.width = '0'
  }
  const place = () => {
    const el = scroller.current
    return el?.clientHeight ? el.scrollTop / el.clientHeight : atRef.current
  }
  // wait until the swipe is at rest on a clip: flicking doesn't start the ones in between, and holding one halfway to
  // peek at it isn't a swipe
  const settle = () => {
    rest.current = window.setTimeout(() => {
      const p = place()
      if (Math.abs(p - Math.round(p)) > 0.02) { settle(); return }
      rest.current = 0
      arrive(Math.min(ids.length, Math.round(p)))
    }, 90)
  }
  const onScroll = () => { window.clearTimeout(rest.current); settle() }
  const leave = () => {  // closing mid-swipe: that one counts too
    if (rest.current) { window.clearTimeout(rest.current); rest.current = 0; arrive(Math.min(ids.length, Math.round(place()))) }
    onClose()
  }
  useEffect(() => () => window.clearTimeout(rest.current), [])
  const go = (to: number) => {
    const el = scroller.current
    const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    el?.scrollTo({ top: to * el.clientHeight, behavior: calm ? 'auto' : 'smooth' })
  }
  // turning the phone changes the height of a slide: stay on the same clip
  useEffect(() => {
    const el = scroller.current
    if (!el) return
    const ro = new ResizeObserver(() => el.scrollTo({ top: atRef.current * el.clientHeight }))
    ro.observe(el)
    return () => ro.disconnect()
  }, [])

  // slot s holds whichever of the three clips around you has index % 3 === s
  const indexOf = (slot: number) => [at - 1, at, at + 1].find((i) => i >= 0 && i % 3 === slot)
  const now = at % 3
  const startOf = (c: ClipCard) => loadEdits(c).start / 1000
  const src = card?.preview_url
  useEffect(() => {
    videos.current.forEach((v, slot) => { if (v && slot !== now) { v.pause(); v.muted = true } })
    const v = videos.current[now]
    if (!v || !card) return
    if (editing || paused) { v.pause(); return }
    const { start, end } = loadEdits(card)
    if (v.readyState > 0 && (v.currentTime < start / 1000 - 0.3 || v.currentTime >= end / 1000)) v.currentTime = start / 1000
    v.muted = !sound
    v.play().catch((err: DOMException) => {
      if (err?.name !== 'NotAllowedError') return  // swiped on before it started
      v.muted = true; setSound(false)
      v.play().catch(() => setPaused(true))        // low power mode: even muted needs a tap
    })
  }, [now, src, editing, paused, sound]) // eslint-disable-line react-hooks/exhaustive-deps

  // inside a tap: lets all three play with sound from now on (iPhone counts the play() call itself, even with nothing
  // loaded yet, so the third one is ready before it has a clip)
  const unlock = () => videos.current.forEach((v, slot) => {
    if (!v || (slot === now && !v.paused)) return
    v.muted = false; v.play().catch(() => {}); v.pause(); v.muted = true
  })
  const changeSound = (on: boolean) => { if (on) unlock(); setSound(on) }
  const onTime = (slot: number) => {
    const v = videos.current[slot]
    if (!v || slot !== now || !card) return
    const { start, end } = loadEdits(card)
    if (v.currentTime >= end / 1000 || v.currentTime < start / 1000 - 0.3) v.currentTime = start / 1000
    const done = Math.max(0, Math.min(1, (v.currentTime * 1000 - start) / (end - start)))
    if (bar.current) bar.current.style.width = `${done * 100}%`
  }

  const patch = (moment: number, part: Partial<ClipCard>) =>
    setCards((have) => (have[moment] ? { ...have, [moment]: { ...have[moment]!, ...part } } : have))

  // one tap at a time per clip
  const once = async (moment: number, act: () => Promise<void>) => {
    if (busy.current.has(moment)) return
    busy.current.add(moment)
    try { await act() } catch (err) { say({ text: (err as Error).message }) }
    busy.current.delete(moment)
  }
  const toggleSave = () => card && once(card.moment_id, async () => {
    const e = loadEdits(card)
    const dropping = card.state === 'saved' && card.saved
    const row = dropping ? await api.undoClipAction(card.saved!.id)
      : await api.clipAction(card.moment_id, { action: 'saved', start_ms: e.start, end_ms: e.end,
        overlay: card.overlays[e.overlay]?.text, description: card.descriptions[e.description], request_key: key() })
    patch(card.moment_id, { state: row.state, saved: row.saved })
    say({ text: row.state === 'saved' ? 'Saved for later' : 'Removed from Saved' })
  })
  const reconsider = () => card && once(card.moment_id, async () => {
    const moment = card.moment_id
    settled.current.add(moment)
    go(at + 1)
    try {
      const row = await swipes.current.get(moment)  // you'd swiped past it, then came back up: take that back
      if (row) await api.undoClipAction(row)
      swipes.current.delete(moment)
      say({ text: 'Kept its place in line' })
    } catch (err) { settled.current.delete(moment); throw err }  // tapping again tries again
  })
  const notThis = () => card && once(card.moment_id, async () => {
    const moment = card.moment_id
    const here = at
    const mine = turn.current
    settled.current.add(moment)
    try {
      const row = await api.clipAction(moment, { action: 'skipped', request_key: key() })
      patch(moment, { state: row.state, saved: row.saved })
      if (mine === turn.current && atRef.current === here) go(here + 1)  // unless you've already moved on
      say({ text: 'Hidden for a week', undo: () => once(moment, async () => {
        const back = await api.undoClipAction(row.id)
        settled.current.delete(moment)
        patch(moment, { state: back.state, saved: back.saved })
        if (mine === turn.current) go(here)
      }) })
    } catch (err) {
      settled.current.delete(moment)
      if (mine === turn.current && atRef.current > here) passed(moment)
      throw err
    }
  })
  // what you change in the edit panel. Its cards from the server open on the picked moment; here the range stays.
  const fromPanel = (moment: number, part: Partial<ClipCard>) => {
    setCards((have) => {
      const was = have[moment]
      return was ? { ...have, [moment]: { ...was, ...part, start_ms: was.start_ms, end_ms: was.end_ms, other_moments: was.other_moments } } : have
    })
    if (part.state === 'skipped' || part.state === 'posted') settled.current.add(moment)
    else if (part.state !== undefined) settled.current.delete(moment)
  }

  const onKey = (ev: React.KeyboardEvent) => {
    if (editing) { if (ev.key === 'Escape') onCloseEdit(); return }
    if (ev.key === 'Escape') { leave(); return }
    if (ev.target instanceof HTMLSelectElement) return  // the arrows are its own
    if (ev.key === 'ArrowDown' || ev.key === 'PageDown') { ev.preventDefault(); go(Math.min(ids.length, at + 1)) }
    else if (ev.key === 'ArrowUp' || ev.key === 'PageUp') { ev.preventDefault(); go(Math.max(0, at - 1)) }
    else if (ev.key === ' ' && ev.target === scroller.current) { ev.preventDefault(); setPaused(!paused) }
  }

  const slide = (i: number) => {
    const c = cards[ids[i]]
    if (c === undefined) return <p className="feed-msg">{error
      ? <>{error} <button onClick={fetchCards}>Try again</button></> : 'Loading…'}</p>
    if (c === null) return <p className="feed-msg">This clip isn't on the PC any more. Swipe on.</p>
    const f = c.facts
    const overlay = c.overlays[loadEdits(c).overlay]?.text
    const inert = i !== at || editing
    return <>
      <div className="feed-info">
        <div className="feed-pills">
          {i >= ids.length - (feed?.seen ?? 0) && c.state !== 'posted' && <span className="pill">Seen before</span>}
          {c.state && <span className="pill">{c.state}</span>}
          {c.maybe_posted?.[0] && <span className="pill">{c.maybe_posted[0].exact ? 'On your TikTok' : 'Maybe on your TikTok'}</span>}
        </div>
        <strong>{[f.artist ?? (f.bill?.length ? 'Who is this?' : 'From the camera roll'), f.venue, f.year].filter(Boolean).join(' · ')}</strong>
        {c.song?.status === 'confirmed' && <span className="small">♪ {c.song.title}</span>}
        {overlay && <p>“{overlay}”</p>}
        <button className="feed-use" onClick={onEdit} disabled={inert}>Use this</button>
      </div>
      <div className="feed-rail">
        {c.has_audio && <Tool icon={sound ? '🔊' : '🔇'} label={sound ? 'Sound on' : 'Sound off'} on={sound} act={() => changeSound(!sound)} off={inert} />}
        <Tool icon={c.state === 'saved' ? '♥' : '♡'} label={c.state === 'saved' ? 'Saved' : 'Save'} on={c.state === 'saved'} act={toggleSave} off={inert} />
        {view !== 'saved' && <Tool icon="↻" label="Reconsider" act={reconsider} off={inert} title="Next clip, but this one keeps its place in line" />}
        <Tool icon="⊘" label="Not this" act={notThis} off={inert} title="Hide it for a week" />
      </div>
    </>
  }

  return createPortal(
    <div className="feed" role="dialog" aria-modal="true" aria-label="Scroll your clips" onKeyDown={onKey}>
      <div className="feed-scroll" ref={scroller} onScroll={onScroll} tabIndex={-1} inert={editing}>
        <div className="feed-track">
          {SLOTS.map((slot) => {
            const i = indexOf(slot)
            const c = i === undefined ? undefined : cards[ids[i]]
            return <video key={slot} ref={(el) => { videos.current[slot] = el }} playsInline muted preload="auto"
                          style={{ top: `calc(${i ?? 0} * 100cqh)`, visibility: c ? 'visible' : 'hidden' }}
                          src={c?.preview_url} poster={c?.poster_url} onClick={() => { if (i === at) setPaused(!paused) }}
                          onLoadedMetadata={(ev) => { if (c) ev.currentTarget.currentTime = startOf(c) }}
                          onTimeUpdate={() => onTime(slot)}
                          onEnded={(ev) => { if (c && slot === now) { ev.currentTarget.currentTime = startOf(c); ev.currentTarget.play().catch(() => {}) } }} />
          })}
          {ids.map((moment, i) => (
            <section key={moment} className="feed-slide" inert={i !== at}>{Math.abs(i - at) <= 1 && slide(i)}</section>
          ))}
          {feed && (
            <section className="feed-slide" inert={at !== ids.length}>
              <p className="feed-msg">{ids.length ? "That's everything." : view === 'saved' ? 'Nothing saved yet. Tap ♡ on a clip to keep it here.' : 'No clips to show here yet.'}
                {ids.length > 0 && <button onClick={() => load(view, false)}>Start again</button>}</p>
            </section>
          )}
        </div>
      </div>
      {/* not a slide: a browser stays snapped to the slide it's on, so clips added above it would open at the end */}
      {!feed && <p className="feed-msg">{error ? <>{error} <button onClick={() => load(view)}>Try again</button></> : 'Loading…'}</p>}
      <div className="feed-top" inert={editing}>
        <button className="feed-x" onClick={leave} aria-label="Close">✕</button>
        <select value={view} onChange={(ev) => setView(ev.target.value as FeedView)} aria-label="Which clips">
          {(Object.keys(FILTERS) as FeedView[]).map((v) => <option key={v} value={v}>{FILTERS[v]}</option>)}
        </select>
        <span className="feed-count">{ids.length > 0 && id !== undefined && `${at + 1} of ${ids.length}`}</span>
      </div>
      {paused && card && !editing && <span className="feed-paused" aria-hidden>▶</span>}
      {card && <div className="feed-progress"><div ref={bar} /></div>}
      {editing && card && (
        <div className="feed-sheet post-archive" role="dialog" aria-modal="true" aria-label="Edit this clip">
          <button className="feed-x" onClick={onCloseEdit} autoFocus>✕ Back to scrolling</button>
          <Card key={card.moment_id} card={card} active sound={sound} setSound={changeSound} onActive={() => {}} reload={() => {}}
                say={say} onCard={fromPanel} />
        </div>
      )}
      {toast && <ToastBar toast={toast} clear={() => setToast(null)} />}
    </div>, document.body)
}

function Tool({ icon, label, act, on, off, title }: {
  icon: string; label: string; act: () => void; on?: boolean; off: boolean; title?: string
}) {
  return <button className={on ? 'feed-tool on' : 'feed-tool'} onClick={act} disabled={off} aria-pressed={on} title={title}>
    <span aria-hidden>{icon}</span>{label}</button>
}
