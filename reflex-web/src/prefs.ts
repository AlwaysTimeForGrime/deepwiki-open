/* UI prefs — lightweight session persistence in localStorage.
 * Survives reloads; the URL hash deep-link still wins for shareable
 * state (filters/scene/query), these are just last-used chrome. */

import { lsGet, lsSet } from './ls'

const KEY = 'reflex.viewer.prefs.v1'

export interface UiPrefs {
  panelTab?: string
  drawerOpen?: boolean
  resultView?: string
  camera?: { x: number; y: number; zoom: number }
}

export function loadPrefs(): UiPrefs {
  return lsGet<UiPrefs>(KEY, {})
}

export function savePrefs(patch: UiPrefs) {
  lsSet(KEY, { ...loadPrefs(), ...patch })
}
