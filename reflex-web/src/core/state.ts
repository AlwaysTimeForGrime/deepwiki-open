/* Shared view-model — the blackboard every module reads (GoF: shared
 * model / context object). The zustand store IS the state: actions are
 * immer producers, undo/redo is zundo temporal — no snapshot projection
 * or reconciliation layer. ESM live bindings mirror the store for
 * imperative (non-React) readers; every mutation flows action → setState
 * → subscribe sync, one direction only. */

import type { GpuGraph, OverlayPath, OverlayPoint } from '@lodge-labs/gpu-graph'
import { enableMapSet } from 'immer'
import { createStore } from 'zustand/vanilla'
import { immer } from 'zustand/middleware/immer'
import { temporal } from 'zundo'

import { SceneStore } from './scene'

// immer's Set/Map draft support is opt-in even in v11 — state holds
// Set<string>/Set<number> collections mutated inside producers.
enableMapSet()

export type SvcState = 'checking' | 'ok' | 'down'

/* ---- scene / cohort working set ---- */

export const scene = new SceneStore()
export const sceneEdgePaths: OverlayPath[] = []

/* ---- live-binding mirrors (synced from uiStore below) ----
 * Imperative modules keep their existing read syntax (`filters.groups`,
 * `selected`, `cohort.has(id)`); the bindings are stable containers whose
 * contents mirror the store, so cached references never go stale. */

export interface Filters {
  groups: Set<string>
  relTypes: Set<string>
  colorBy: string | null // metric key, null = authored colors
  sizeBy: string | null // metric key, null = authored radii
  metric: string | null // slicer metric
  range: [number, number] | null
}

// First paint hides the containment tree (Chunk nodes + CONTAINS/DECLARES/
// CHUNK_OF edges) and external calls — together they were ~32k of the 50.6k
// edges, and the external fan was the "tractor beams" pulling toward the
// residual shelf. 'All' restores everything.
export const DEFAULT_HIDDEN_GROUPS = new Set(['Chunk'])
export const DEFAULT_HIDDEN_RELS = new Set([
  'CHUNK_OF',
  'CONTAINS',
  'DECLARES',
  'CALLS_EXTERNAL',
  'REFERENCES_EXTERNAL',
])

// group/relType sets start empty — graph.ts fills them once meta loads
export const filters: Filters = {
  groups: new Set(),
  relTypes: new Set(),
  // first paint is a designed view: size by pagerank (nodes without an
  // analytic value keep their degree-modulated authored radius)
  colorBy: null,
  sizeBy: 'pagerank',
  metric: null,
  range: null,
}

/* ---- display toggles (don't change membership) ---- */

// hulls evaluated and rejected visually — off by default, checkbox remains
export let showHulls = false
export let hubEdgesOnly = true
// the residual shelf (externals + stub leaves, right of islandX) is hidden
// on first paint — 'All' and the checkbox bring it back
export let showShelf = false
// Bloom-style isolate: when on, only scene+pinned nodes stay visible
// (no-op while the scene is empty so the canvas can't blank out)
export let isolateScene = false
// corner minimap canvas — view chrome, toggled from the Debug tab
export let showMinimap = false

/* ---- workspace view (graph | table | json) ----
 * The drawer owns the React state; this store field lets non-React
 * modules (renderer suspend, deep-link) read the current workspace
 * without importing the component. */
export type WorkspaceView = 'graph' | 'table' | 'json'
export let activeView: WorkspaceView = 'graph'

/* ---- selection / path focus ---- */

export let selected: number | null = null
export let pathEnd: number | null = null

export const cohort = new Set<number>()

/* ---- service-backed path / expansion cache ---- */

export let svcPath: number[] | null | undefined
export function setSvcPath(path: number[] | null | undefined) {
  svcPath = path
}

export let expansion: {
  points: OverlayPoint[]
  paths: OverlayPath[]
} | null = null
export function setExpansion(value: { points: OverlayPoint[]; paths: OverlayPath[] } | null) {
  expansion = value
  // ephemeral — never enters undo history; just re-renders badges
  uiStore.setState((d) => {
    d.expansionCount = value?.points.length ?? 0
  })
  // debug/e2e hook — mirrors the __viewer precedent in renderer.ts
  if (typeof window !== 'undefined') {
    ;(window as unknown as { __expansion?: typeof expansion }).__expansion = expansion
  }
}

/* ---- drawer status note (#cy-note) — last writer wins, shared by the
 * cypher drawer and the expand-neighbors controller ---- */

export let drawerNote = ''

/* ---- renderer ---- */

export let viewer: GpuGraph | null = null
export function setViewer(value: GpuGraph | null) {
  viewer = value
}

/* ---- the store ----
 * Plain-data state only — the SceneStore stays outside (it's a live
 * mutable object with its own undo; freezing it inside immer state
 * would break its writes). sceneVersion is the reactivity counter for
 * scene mutations. svcPath/expansion/viewer stay out entirely: they're
 * render-side transients that never notify. */

export interface UiState {
  filters: {
    groups: Set<string>
    relTypes: Set<string>
    colorBy: string | null
    sizeBy: string | null
    metric: string | null
    range: [number, number] | null
  }
  display: {
    showHulls: boolean
    hubEdgesOnly: boolean
    showShelf: boolean
    isolateScene: boolean
    showMinimap: boolean
  }
  selected: number | null
  pathEnd: number | null
  cohort: Set<number>
  activeView: WorkspaceView
  sceneVersion: number
  svcState: SvcState
  svcErr: string
  drawerNote: string
  /** Transient /neighbors overlay size — badges show "+N expanded". */
  expansionCount: number
}

const initialState: UiState = {
  filters: {
    groups: new Set(),
    relTypes: new Set(),
    colorBy: null,
    sizeBy: 'pagerank',
    metric: null,
    range: null,
  },
  display: {
    showHulls: false,
    hubEdgesOnly: true,
    showShelf: false,
    isolateScene: false,
    showMinimap: false,
  },
  selected: null,
  pathEnd: null,
  cohort: new Set(),
  activeView: 'graph',
  sceneVersion: 0,
  svcState: 'checking',
  svcErr: '',
  drawerNote: '',
  expansionCount: 0,
}

/* ---- undo/redo (zundo temporal + immer) ----
 * Only user-meaningful slices are tracked — filters, display toggles,
 * selection, path end, cohort. Ephemeral fields (sceneVersion, svcState,
 * drawerNote, activeView) stay out of history. Immer's structural
 * sharing keeps untouched branch references stable, so a shallow field
 * compare is a complete equality check — no hand-rolled deep-equal. */

type TrackedSlice = Pick<UiState, 'filters' | 'display' | 'selected' | 'pathEnd' | 'cohort'>

export const uiStore = createStore<UiState>()(
  temporal(
    immer(() => initialState),
    {
      limit: 50,
      partialize: (s): TrackedSlice => ({
        filters: s.filters,
        display: s.display,
        selected: s.selected,
        pathEnd: s.pathEnd,
        cohort: s.cohort,
      }),
      equality: (a, b) =>
        a.filters === b.filters &&
        a.display === b.display &&
        a.selected === b.selected &&
        a.pathEnd === b.pathEnd &&
        a.cohort === b.cohort,
    },
  ),
)

function temporalState() {
  return uiStore.temporal.getState()
}

/* ---- store → live bindings sync ----
 * Set contents are copied (not referenced) so the exported containers
 * keep stable identity for any module that cached them. */

function syncSet<T>(dst: Set<T>, src: ReadonlySet<T>) {
  if (dst.size === src.size) {
    let same = true
    for (const x of src)
      if (!dst.has(x)) {
        same = false
        break
      }
    if (same) return
  }
  dst.clear()
  for (const x of src) dst.add(x)
}

// svcInfo mirrors the store's svc fields for the service module, which
// can't be imported here (service imports state — cycle).
export const svcInfo = { state: 'checking' as SvcState, err: '' }

uiStore.subscribe((s) => {
  const f = s.filters
  syncSet(filters.groups, f.groups)
  syncSet(filters.relTypes, f.relTypes)
  filters.colorBy = f.colorBy
  filters.sizeBy = f.sizeBy
  filters.metric = f.metric
  filters.range = f.range ? [f.range[0], f.range[1]] : null
  showHulls = s.display.showHulls
  hubEdgesOnly = s.display.hubEdgesOnly
  showShelf = s.display.showShelf
  isolateScene = s.display.isolateScene
  showMinimap = s.display.showMinimap
  selected = s.selected
  pathEnd = s.pathEnd
  syncSet(cohort, s.cohort)
  activeView = s.activeView
  drawerNote = s.drawerNote
  svcInfo.state = s.svcState
  svcInfo.err = s.svcErr
})

export function undo(): boolean {
  const t = temporalState()
  if (!t.pastStates.length) return false
  t.undo()
  return true
}

export function redo(): boolean {
  const t = temporalState()
  if (!t.futureStates.length) return false
  t.redo()
  return true
}

export function canUndo(): boolean {
  return temporalState().pastStates.length > 0
}

export function canRedo(): boolean {
  return temporalState().futureStates.length > 0
}

/** setRange without recording history — slider drags fire onChange per
 *  pixel, and a hundred ticks shouldn't become a hundred undo steps.
 *  The last tracked state stays pre-drag, so one undo reverts the drag. */
export function setRangeLive(range: [number, number] | null) {
  const t = temporalState()
  t.pause()
  try {
    setRange(range)
  } finally {
    t.resume()
  }
}

export function getSnapshot(): UiState {
  return uiStore.getState()
}

export function subscribe(listener: () => void): () => void {
  return uiStore.subscribe(listener)
}

// SceneStore mutations notify through the store — the scene object itself
// stays the single source of truth for its sets.
scene.onChange = () => {
  uiStore.setState((d) => {
    d.sceneVersion++
  })
}

/* ---- store actions (the only sanctioned mutation paths) ---- */

export function setActiveView(v: WorkspaceView) {
  uiStore.setState((d) => {
    d.activeView = v
  })
}

export function setDisplay(patch: {
  showHulls?: boolean
  hubEdgesOnly?: boolean
  showShelf?: boolean
  isolateScene?: boolean
  showMinimap?: boolean
}) {
  uiStore.setState((d) => {
    if (patch.showHulls !== undefined) d.display.showHulls = patch.showHulls
    if (patch.hubEdgesOnly !== undefined) d.display.hubEdgesOnly = patch.hubEdgesOnly
    if (patch.showShelf !== undefined) d.display.showShelf = patch.showShelf
    if (patch.isolateScene !== undefined) d.display.isolateScene = patch.isolateScene
    if (patch.showMinimap !== undefined) d.display.showMinimap = patch.showMinimap
  })
}

export function setSelected(id: number | null) {
  uiStore.setState((d) => {
    d.selected = id
  })
}

export function setPathEnd(id: number | null) {
  uiStore.setState((d) => {
    d.pathEnd = id
  })
}

export function setDrawerNote(note: string) {
  uiStore.setState((d) => {
    d.drawerNote = note
  })
}

export function toggleGroup(group: string, on: boolean) {
  uiStore.setState((d) => {
    if (on) d.filters.groups.add(group)
    else d.filters.groups.delete(group)
  })
}

export function toggleRelType(relType: string, on: boolean) {
  uiStore.setState((d) => {
    if (on) d.filters.relTypes.add(relType)
    else d.filters.relTypes.delete(relType)
  })
}

export function setFilterState(patch: {
  groups?: Set<string>
  relTypes?: Set<string>
  colorBy?: string | null
  sizeBy?: string | null
  metric?: string | null
  range?: [number, number] | null
}) {
  uiStore.setState((d) => {
    if (patch.groups !== undefined) d.filters.groups = new Set(patch.groups)
    if (patch.relTypes !== undefined) d.filters.relTypes = new Set(patch.relTypes)
    if (patch.colorBy !== undefined) d.filters.colorBy = patch.colorBy
    if (patch.sizeBy !== undefined) d.filters.sizeBy = patch.sizeBy
    if (patch.metric !== undefined) d.filters.metric = patch.metric
    if (patch.range !== undefined)
      d.filters.range = patch.range ? [patch.range[0], patch.range[1]] : null
  })
}

export function setRange(range: [number, number] | null) {
  uiStore.setState((d) => {
    d.filters.range = range ? [range[0], range[1]] : null
  })
}

export function cohortToggleMany(ids: number[]) {
  uiStore.setState((d) => {
    for (const id of ids) {
      if (d.cohort.has(id)) d.cohort.delete(id)
      else d.cohort.add(id)
    }
  })
}

export function cohortClear() {
  uiStore.setState((d) => {
    d.cohort.clear()
  })
}

export function setSvcInfo(state: SvcState, err = '') {
  uiStore.setState((d) => {
    d.svcState = state
    d.svcErr = err
  })
}

/** Compact scene summary for badges/status rows. */
export function sceneStatus(showSceneCount = true): string {
  const parts = showSceneCount ? [`scene ${scene.scene.size}`] : []
  if (scene.highlighted.size !== scene.scene.size) parts.push(`highlight ${scene.highlighted.size}`)
  if (scene.pinned.size) parts.push(`pin ${scene.pinned.size}`)
  if (scene.hidden.size) parts.push(`hide ${scene.hidden.size}`)
  if (isolateScene) parts.push('iso')
  return parts.join(' · ')
}
