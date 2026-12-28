/* Rail resize — drag handle on the control panel's right edge. The
 * layout is fixed-position glass overlays (not a flex pane tree), so
 * react-resizable-panels' PanelGroup model doesn't apply; instead the
 * width lives in the --rail-w CSS var consumed by #panel/#cypher/
 * #workspace/#tip, persisted via ui prefs. */

import { loadPrefs, savePrefs } from '../core/prefs'

export const RAIL_MIN = 200
export const RAIL_MAX = 560
export const RAIL_DEFAULT = 264

export function installRailResize() {
  const handle = document.getElementById('rail-handle')
  if (!handle) return
  const root = document.documentElement

  const apply = (w: number) => {
    root.style.setProperty('--rail-w', `${Math.round(w)}px`)
  }
  const saved = loadPrefs().railW
  if (saved !== undefined && saved >= RAIL_MIN && saved <= RAIL_MAX) apply(saved)

  handle.addEventListener('mousedown', (e) => {
    if (e.button !== 0) return
    e.preventDefault()
    const startX = e.clientX
    const startW =
      parseFloat(getComputedStyle(document.getElementById('panel') as HTMLElement).width) ||
      RAIL_DEFAULT
    document.body.classList.add('rail-resizing')

    const move = (ev: MouseEvent) => {
      apply(Math.min(RAIL_MAX, Math.max(RAIL_MIN, startW + ev.clientX - startX)))
    }
    const up = () => {
      window.removeEventListener('mousemove', move)
      window.removeEventListener('mouseup', up)
      document.body.classList.remove('rail-resizing')
      const w = parseFloat(root.style.getPropertyValue('--rail-w'))
      if (Number.isFinite(w)) savePrefs({ railW: Math.round(w) })
    }
    window.addEventListener('mousemove', move)
    window.addEventListener('mouseup', up)
  })

  handle.addEventListener('dblclick', () => {
    apply(RAIL_DEFAULT)
    savePrefs({ railW: RAIL_DEFAULT })
  })
}
