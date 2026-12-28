/* UI prefs — lightweight session persistence in localStorage.
 * Survives reloads; the URL hash deep-link still wins for shareable
 * state (filters/scene/query), these are just last-used chrome. */

import { z } from 'zod'

import { lsGetSchema, lsSet } from './ls'

const KEY = 'reflex.viewer.prefs.v1'

const uiPrefsSchema = z.object({
  panelTab: z.string().optional(),
  drawerOpen: z.boolean().optional(),
  resultView: z.string().optional(),
  camera: z.object({ x: z.number(), y: z.number(), zoom: z.number() }).optional(),
  railW: z.number().optional(),
})
export type UiPrefs = z.infer<typeof uiPrefsSchema>

export function loadPrefs(): UiPrefs {
  return lsGetSchema(KEY, uiPrefsSchema, {})
}

export function savePrefs(patch: UiPrefs) {
  lsSet(KEY, { ...loadPrefs(), ...patch })
}
