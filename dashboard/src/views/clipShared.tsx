import type { ClipCard } from '../api'

// Shared by the cards (PostView.tsx) and the full-screen feed (ScrollFeed.tsx). Its own file: those two import each
// other, and a constant used while a module loads must not come from inside that circle.

export const key = () => (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random()}`)
export const STORE = 'post-from-archive:'

export type Edits = { start: number; end: number; overlay: number; description: number }
export function loadEdits(c: ClipCard): Edits {
  const line = (text: string | null | undefined, list: string[], fallback = 0) => {
    const i = list.indexOf(text ?? '')
    return i >= 0 ? i : fallback < list.length ? fallback : 0
  }
  const overlays = c.overlays.map((o) => o.text)
  try {
    const saved = JSON.parse(localStorage.getItem(STORE + c.moment_id) ?? 'null')
    if (saved && saved.end <= c.duration_ms) {
      // by its words: the lines' order changes (new lines, or which clips it was loaded with)
      return { start: saved.start, end: saved.end,
               overlay: line(saved.overlayText, overlays, saved.overlayText ? 0 : saved.overlay),
               description: line(saved.descriptionText, c.descriptions, saved.descriptionText ? 0 : saved.description) }
    }
  } catch { /* ignore */ }
  const s = c.saved
  return { start: s?.start_ms ?? c.start_ms, end: s?.end_ms ?? c.end_ms,
           overlay: line(s?.overlay, overlays), description: line(s?.description, c.descriptions) }
}
export function storeEdits(c: ClipCard, e: Edits) {
  localStorage.setItem(STORE + c.moment_id, JSON.stringify({
    ...e, overlayText: c.overlays[e.overlay]?.text, descriptionText: c.descriptions[e.description] }))
}

// label: what the button says. keep: stays until tapped (a finished video waiting to be saved)
export type Toast = { text: string; undo?: () => void; label?: string; keep?: boolean }
export const nextToast = (now: Toast | null, next: Toast) => (now?.keep && !next.keep ? now : next)

export function ToastBar({ toast, clear }: { toast: Toast; clear: () => void }) {
  return (
    <div className="toast" role="status">
      {toast.text}
      {toast.undo && <button className="link" onClick={() => { toast.undo?.(); clear() }}>{toast.label ?? 'Undo'}</button>}
      {toast.keep && <button className="link" onClick={clear} aria-label="Dismiss">✕</button>}
    </div>
  )
}
