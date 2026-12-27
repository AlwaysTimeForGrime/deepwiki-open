/* Shared view-model — the blackboard every module reads (GoF: shared
 * model / context object). ESM live bindings mean importers always see
 * current values; writes go through the exported setters since only
 * this module may assign the `let` exports. Const collections are
 * mutated in place by their owners. */

import type { GpuGraph, OverlayPath, OverlayPoint } from '@lodge-labs/gpu-graph'
import { createStore } from 'zustand/vanilla'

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

export const uiStore = createStore<StoreSnapshot>(() => buildSnapshot())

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
