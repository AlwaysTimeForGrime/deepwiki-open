/* Shared view-model — the blackboard every module reads (GoF: shared
 * model / context object). ESM live bindings mean importers always see
 * current values; writes go through the exported setters since only
 * this module may assign the `let` exports. Const collections are
 * mutated in place by their owners. */

import type { GpuGraph, OverlayPath, OverlayPoint } from '@lodge-labs/gpu-graph'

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

export function setDisplay(patch: {
  showHulls?: boolean
  hubEdgesOnly?: boolean
  showShelf?: boolean
  isolateScene?: boolean
}) {
  if (patch.showHulls !== undefined) showHulls = patch.showHulls
  if (patch.hubEdgesOnly !== undefined) hubEdgesOnly = patch.hubEdgesOnly
  if (patch.showShelf !== undefined) showShelf = patch.showShelf
  if (patch.isolateScene !== undefined) isolateScene = patch.isolateScene
}

/* ---- selection / path focus ---- */

export let selected: number | null = null
export let pathEnd: number | null = null

export function setSelected(id: number | null) {
  selected = id
}
export function setPathEnd(id: number | null) {
  pathEnd = id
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
export function setExpansion(
  value: { points: OverlayPoint[]; paths: OverlayPath[] } | null,
) {
  expansion = value
}

/* ---- renderer ---- */

export let viewer: GpuGraph | null = null
export function setViewer(value: GpuGraph | null) {
  viewer = value
}

/** Compact scene summary for badges/status rows. */
export function sceneStatus(): string {
  const parts = [`scene ${scene.scene.size}`]
  if (scene.highlighted.size !== scene.scene.size)
    parts.push(`hi ${scene.highlighted.size}`)
  if (scene.pinned.size) parts.push(`pin ${scene.pinned.size}`)
  if (scene.hidden.size) parts.push(`hide ${scene.hidden.size}`)
  if (isolateScene) parts.push('iso')
  return parts.join(' · ')
}
