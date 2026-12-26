import { useCallback, useRef, useState } from 'react'

/** Answers can arrive out of order (a slow "last 14 days" after a quick "today"). Only the newest request counts:
 * `ok` and `bad` are not called for an older one. */
export function useLatest() {
  const turn = useRef(0)
  return useCallback(<T,>(request: Promise<T>, ok: (value: T) => void, bad: (error: unknown) => void) => {
    const mine = ++turn.current
    return request.then((v) => { if (mine === turn.current) ok(v) }, (e) => { if (mine === turn.current) bad(e) })
  }, [])
}

/** A save button: a second tap while the first is still saving does nothing (it would add a second copy). */
export function useSaving(): [boolean, (save: () => Promise<void>) => Promise<void>] {
  const busy = useRef(false)
  const [saving, setSaving] = useState(false)
  const run = useCallback(async (save: () => Promise<void>) => {
    if (busy.current) return
    busy.current = true
    setSaving(true)
    try { await save() } finally { busy.current = false; setSaving(false) }
  }, [])
  return [saving, run]
}
