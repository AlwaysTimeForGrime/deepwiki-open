/* Global undo/redo keys — Ctrl+Z / Ctrl+Shift+Z / Ctrl+Y (Cmd on mac).
 * Skips form fields where the chord means text undo, and tolerates
 * non-Element event targets (window/document) without throwing. */

import { redo, undo } from './state'

export function isFormFieldTarget(target: EventTarget | null): boolean {
  return (
    target instanceof Element &&
    target.closest('input, textarea, [contenteditable="true"]') !== null
  )
}

/** Returns true when the event was consumed as an undo/redo chord. */
export function handleUndoKey(e: KeyboardEvent): boolean {
  if (!(e.ctrlKey || e.metaKey)) return false
  const k = e.key.toLowerCase()
  if (k !== 'z' && k !== 'y') return false
  if (isFormFieldTarget(e.target)) return false
  const done = k === 'y' || e.shiftKey ? redo() : undo()
  if (done) e.preventDefault()
  return done
}

export function installUndoKeys(): () => void {
  const onKey = (e: KeyboardEvent) => {
    handleUndoKey(e)
  }
  window.addEventListener('keydown', onKey)
  return () => window.removeEventListener('keydown', onKey)
}
