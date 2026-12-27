/* Shared view-model — the blackboard every module reads (GoF: shared
 * model / context object). ESM live bindings mean importers always see
 * current values; writes go through the exported setters since only
 * this module may assign the `let` exports. Const collections are
 * mutated in place by their owners. */

import type { GpuGraph, OverlayPath, OverlayPoint } from '@lodge-labs/gpu-graph'
import { createStore } from 'zustand/vanilla'
import { immer } from 'zustand/middleware/immer'
import { temporal } from 'zundo'

import { SceneStore } from './scene'

export type SvcState = 'checking' | 'ok' | 'down'

/* ---- scene / cohort working set ---- */

export const scene = new SceneStore()
export const cohort = new Set<number>()
export const sceneEdgePaths: OverlayPath[] = []

/* ---- filters: membership predicates ---- */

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
 * The drawer owns the React state; this live binding lets non-React
 * modules (renderer suspend, deep-link) read the current workspace
 * without importing the component. */
export type WorkspaceView = 'graph' | 'table' | 'json'
export let activeView: WorkspaceView = 'graph'
export function setActiveView(v: WorkspaceView) {
  if (activeView === v) return
  activeView = v
  bump()
}

export function setDisplay(patch: {
  showHulls?: boolean
  hubEdgesOnly?: boolean
  showShelf?: boolean
  isolateScene?: boolean
  showMinimap?: boolean
}) {
  if (patch.showHulls !== undefined) showHulls = patch.showHulls
  if (patch.hubEdgesOnly !== undefined) hubEdgesOnly = patch.hubEdgesOnly
  if (patch.showShelf !== undefined) showShelf = patch.showShelf
  if (patch.isolateScene !== undefined) isolateScene = patch.isolateScene
  if (patch.showMinimap !== undefined) showMinimap = patch.showMinimap
  bump()
}

/* ---- selection / path focus ---- */

export let selected: number | null = null
export let pathEnd: number | null = null

export function setSelected(id: number | null) {
  selected = id
  bump()
}
export function setPathEnd(id: number | null) {
  pathEnd = id
  bump()
}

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
}

/* ---- drawer status note (#cy-note) — last writer wins, shared by the
 * cypher drawer and the expand-neighbors controller ---- */

export let drawerNote = ''
export function setDrawerNote(note: string) {
  drawerNote = note
  bump()
}

/* ---- renderer ---- */

export let viewer: GpuGraph | null = null
export function setViewer(value: GpuGraph | null) {
  viewer = value
}

/* ---- subscribable store (zustand vanilla) ----
 * uiStore is the reactive seam for .tsrx consumers: every bump() swaps in
 * a fresh snapshot, so useStore() subscribers re-render per mutation and
 * can select slices (useStore(uiStore, s => s.selected)) for finer
 * granularity. The live bindings above remain the read API for
 * imperative callers; every mutation path funnels through an action
 * (or setter) that calls bump(). Transient fields (svcPath, expansion,
 * viewer) intentionally don't notify — they're render-side, not UI
 * state. */

export interface StoreSnapshot {
  version: number
  filters: {
    groups: ReadonlySet<string>
    relTypes: ReadonlySet<string>
    colorBy: string | null
    sizeBy: string | null
    metric: string | null
    range: readonly [number, number] | null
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
  cohort: ReadonlySet<number>
  scene: SceneStore
  sceneVersion: number
  svcState: SvcState
  svcErr: string
  drawerNote: string
}

let version = 0
let sceneVersion = 0

// svcInfo mirrors service.ts's svcState/svcErr — the store can't import
// the service module (service imports state), so the service pushes its
// transitions in via setSvcInfo.
export const svcInfo = { state: 'checking' as SvcState, err: '' }

function buildSnapshot(): StoreSnapshot {
  return {
    version,
    filters: {
      groups: new Set(filters.groups),
      relTypes: new Set(filters.relTypes),
      colorBy: filters.colorBy,
      sizeBy: filters.sizeBy,
      metric: filters.metric,
      range: filters.range ? ([...filters.range] as [number, number]) : null,
    },
    display: { showHulls, hubEdgesOnly, showShelf, isolateScene, showMinimap },
    selected,
    pathEnd,
    cohort: new Set(cohort),
    scene,
    sceneVersion,
    svcState: svcInfo.state,
    svcErr: svcInfo.err,
    drawerNote,
  }
}

/* ---- undo/redo (zundo temporal + immer) ----
 * Only user-meaningful slices are tracked — filters, display toggles,
 * selection, path end, cohort. Ephemeral fields (version counters,
 * svcState, drawerNote) stay out, and the SceneStore keeps its own
 * undo (scene.ts) since it's a live mutable object, not snapshot data.
 * equality() deep-compares the slice so unrelated bumps (notes, svc
 * transitions) don't fill the history. */

type TrackedSlice = Pick<StoreSnapshot, 'filters' | 'display' | 'selected' | 'pathEnd' | 'cohort'>

const setEq = (a: ReadonlySet<unknown>, b: ReadonlySet<unknown>) =>
  a.size === b.size && [...a].every((x) => b.has(x))

const rangeEq = (a: readonly [number, number] | null, b: readonly [number, number] | null) =>
  a === b || (a !== null && b !== null && a[0] === b[0] && a[1] === b[1])

function trackedEqual(a: TrackedSlice, b: TrackedSlice): boolean {
  return (
    a.selected === b.selected &&
    a.pathEnd === b.pathEnd &&
    a.display.showHulls === b.display.showHulls &&
    a.display.hubEdgesOnly === b.display.hubEdgesOnly &&
    a.display.showShelf === b.display.showShelf &&
    a.display.isolateScene === b.display.isolateScene &&
    a.display.showMinimap === b.display.showMinimap &&
    a.filters.colorBy === b.filters.colorBy &&
    a.filters.sizeBy === b.filters.sizeBy &&
    a.filters.metric === b.filters.metric &&
    rangeEq(a.filters.range, b.filters.range) &&
    setEq(a.filters.groups, b.filters.groups) &&
    setEq(a.filters.relTypes, b.filters.relTypes) &&
    setEq(a.cohort, b.cohort)
  )
}

export const uiStore = createStore<StoreSnapshot>()(
  temporal(
    immer(() => buildSnapshot()),
    {
      limit: 50,
      partialize: (s): TrackedSlice => ({
        filters: s.filters,
        display: s.display,
        selected: s.selected,
        pathEnd: s.pathEnd,
        cohort: s.cohort,
      }),
      equality: trackedEqual,
    },
  ),
)

function temporalState() {
  return uiStore.temporal.getState()
}

/** Copy a restored tracked slice back into the live bindings — the
 *  snapshot is a projection, so a store merge alone can't reach the
 *  imperative readers (filters.ts, renderer) that own the truth. */
function applyTracked(t: TrackedSlice) {
  filters.groups = new Set(t.filters.groups)
  filters.relTypes = new Set(t.filters.relTypes)
  filters.colorBy = t.filters.colorBy
  filters.sizeBy = t.filters.sizeBy
  filters.metric = t.filters.metric
  filters.range = t.filters.range ? ([...t.filters.range] as [number, number]) : null
  showHulls = t.display.showHulls
  hubEdgesOnly = t.display.hubEdgesOnly
  showShelf = t.display.showShelf
  isolateScene = t.display.isolateScene
  showMinimap = t.display.showMinimap
  selected = t.selected
  pathEnd = t.pathEnd
  cohort.clear()
  for (const id of t.cohort) cohort.add(id)
}

export function undo(): boolean {
  const t = temporalState()
  if (!t.pastStates.length) return false
  t.pause()
  try {
    t.undo()
    applyTracked(uiStore.getState())
    uiStore.setState(buildSnapshot())
  } finally {
    t.resume()
  }
  return true
}

export function redo(): boolean {
  const t = temporalState()
  if (!t.futureStates.length) return false
  t.pause()
  try {
    t.redo()
    applyTracked(uiStore.getState())
    uiStore.setState(buildSnapshot())
  } finally {
    t.resume()
  }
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

export function getSnapshot(): StoreSnapshot {
  return uiStore.getState()
}

export function subscribe(listener: () => void): () => void {
  return uiStore.subscribe(listener)
}

function bump() {
  version++
  uiStore.setState(buildSnapshot())
}

// SceneStore mutations notify through the store — the scene object itself
// stays the single source of truth for its sets.
scene.onChange = () => {
  sceneVersion++
  bump()
}

/* ---- store actions (the only sanctioned mutation paths) ---- */

export function toggleGroup(group: string, on: boolean) {
  if (on) filters.groups.add(group)
  else filters.groups.delete(group)
  bump()
}

export function toggleRelType(relType: string, on: boolean) {
  if (on) filters.relTypes.add(relType)
  else filters.relTypes.delete(relType)
  bump()
}

export function setFilterState(patch: {
  groups?: Set<string>
  relTypes?: Set<string>
  colorBy?: string | null
  sizeBy?: string | null
  metric?: string | null
  range?: [number, number] | null
}) {
  if (patch.groups !== undefined) filters.groups = patch.groups
  if (patch.relTypes !== undefined) filters.relTypes = patch.relTypes
  if (patch.colorBy !== undefined) filters.colorBy = patch.colorBy
  if (patch.sizeBy !== undefined) filters.sizeBy = patch.sizeBy
  if (patch.metric !== undefined) filters.metric = patch.metric
  if (patch.range !== undefined) filters.range = patch.range
  bump()
}

export function setRange(range: [number, number] | null) {
  filters.range = range
  bump()
}

export function cohortToggleMany(ids: number[]) {
  for (const id of ids) {
    if (cohort.has(id)) cohort.delete(id)
    else cohort.add(id)
  }
  bump()
}

export function cohortClear() {
  cohort.clear()
  bump()
}

export function setSvcInfo(state: SvcState, err = '') {
  svcInfo.state = state
  svcInfo.err = err
  bump()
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
