import { useRef, useState } from 'react'

// The trim timeline on a clip card: drag the playhead to look around, drag the start / end handles to set the range.
// Built for a thumb on an iPhone: the whole bar is the touch target (a tap seeks), the top of the bar moves the
// playhead and lower down the nearest handle within reach is grabbed, and the bar doesn't scroll the page while you drag (touch-action: none). A long recording
// is shown zoomed in around the range so a few pixels aren't whole seconds; the zoom is fixed while you drag.

type Grab = 'start' | 'end' | 'head'
const REACH_PX = 26          // how close a touch has to be to grab a handle
const HEAD_ZONE = 0.4        // the top 40% of the bar is the playhead's, whatever's near
const MIN_LEN = 500          // shortest range, ms
const ZOOM_OVER_MS = 45_000  // longer than this: zoomed in around the range by default

const fmtShort = (ms: number) => {
  const s = Math.max(0, ms) / 1000
  return `${Math.floor(s / 60)}:${(s % 60).toFixed(1).padStart(4, '0')}`
}

function windowFor(duration: number, start: number, end: number, zoom: boolean): [number, number] {
  if (!zoom) return [0, duration]
  const pad = Math.max(4000, (end - start) * 0.6)
  return [Math.max(0, start - pad), Math.min(duration, end + pad)]
}

export default function ClipTimeline({ duration, start, end, now, onRange, onSeek, onScrub }: {
  duration: number; start: number; end: number; now: number
  onRange: (start: number, end: number, preview: number) => void  // preview: the frame to show while dragging
  onSeek: (ms: number) => void
  onScrub: (dragging: boolean, grab: Grab) => void
}) {
  const [zoom, setZoom] = useState(duration > ZOOM_OVER_MS)
  const [frozen, setFrozen] = useState<[number, number] | null>(null)  // the window while a drag is on
  const [grab, setGrab] = useState<Grab | null>(null)
  const track = useRef<HTMLDivElement>(null)
  const frame = useRef(0)
  const [lo, hi] = frozen ?? windowFor(duration, start, end, zoom)
  const span = Math.max(1, hi - lo)
  const pct = (ms: number) => `${Math.min(100, Math.max(0, ((ms - lo) / span) * 100))}%`

  const msAt = (clientX: number) => {
    const r = track.current!.getBoundingClientRect()
    return Math.round(lo + Math.min(1, Math.max(0, (clientX - r.left) / r.width)) * span)
  }
  const apply = (g: Grab, ms: number) => {
    cancelAnimationFrame(frame.current)
    frame.current = requestAnimationFrame(() => {  // one seek per screen frame, however fast the finger moves
      if (g === 'head') onSeek(ms)
      else if (g === 'start') { const s = Math.min(ms, end - MIN_LEN); onRange(Math.max(0, s), end, Math.max(0, s)) }
      else { const e = Math.max(ms, start + MIN_LEN); onRange(start, Math.min(duration, e), Math.min(duration, e)) }
    })
  }

  const down = (ev: React.PointerEvent<HTMLDivElement>) => {
    if (ev.button !== 0 && ev.pointerType === 'mouse') return
    const r = track.current!.getBoundingClientRect()
    const x = ev.clientX - r.left
    const at = (ms: number) => ((ms - lo) / span) * r.width
    // the top of the bar (where the playhead's knob is) always moves the playhead; lower down, the nearest handle
    const near = ev.clientY - r.top < r.height * HEAD_ZONE ? [] : ([['start', at(start)], ['end', at(end)]] as [Grab, number][])
      .map(([g, px]) => [g, Math.abs(px - x)] as [Grab, number])
      .filter(([, d]) => d <= REACH_PX)
      .sort((a, b) => a[1] - b[1])
    const g: Grab = near[0]?.[0] ?? 'head'
    try { ev.currentTarget.setPointerCapture(ev.pointerId) } catch { /* the drag still works while over the bar */ }
    ev.preventDefault()
    setFrozen([lo, hi]); setGrab(g); onScrub(true, g)
    if (g === 'head') apply('head', msAt(ev.clientX))
  }
  const move = (ev: React.PointerEvent<HTMLDivElement>) => { if (grab) apply(grab, msAt(ev.clientX)) }
  const up = (ev: React.PointerEvent<HTMLDivElement>) => {
    if (!grab) return
    try { ev.currentTarget.releasePointerCapture(ev.pointerId) } catch { /* not captured */ }
    const g = grab
    setGrab(null); setFrozen(null); onScrub(false, g)
  }

  return (
    <div className="clip-tl">
      <div className={`tl-track${grab ? ' dragging' : ''}`} ref={track} onPointerDown={down} onPointerMove={move}
           onPointerUp={up} onPointerCancel={up} role="slider" aria-label="Playhead and trim range"
           aria-valuemin={0} aria-valuemax={duration} aria-valuenow={Math.round(now)}
           aria-valuetext={`at ${fmtShort(now)}, clip ${fmtShort(start)} to ${fmtShort(end)}`}>
        <div className="tl-rail" />
        <div className="tl-sel" style={{ left: pct(start), width: `calc(${pct(end)} - ${pct(start)})` }} />
        <div className={`tl-handle start${grab === 'start' ? ' on' : ''}`} style={{ left: pct(start) }} />
        <div className={`tl-handle end${grab === 'end' ? ' on' : ''}`} style={{ left: pct(end) }} />
        <div className={`tl-head${grab === 'head' ? ' on' : ''}`} style={{ left: pct(now) }} />
      </div>
      <div className="tl-scale small muted">
        <span>{fmtShort(lo)}</span>
        <span className="tl-now">{fmtShort(now)}</span>
        {duration > 15_000
          ? <button type="button" className="link small" onClick={() => setZoom(!zoom)}>
              {zoom ? 'Show whole recording' : 'Zoom to clip'}</button>
          : <span />}
        <span>{fmtShort(hi)}</span>
      </div>
    </div>
  )
}
