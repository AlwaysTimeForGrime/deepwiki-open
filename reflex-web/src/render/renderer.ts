/* Renderer — GoF Builder + Facade over vendor/gpu-graph.
 * Owns the GpuGraph lifecycle (rebuild/applyView debounce), the overlay
 * composer (pushOverlay merges scene edges, cohort, path, expansion,
 * hulls, pins), and sceneEdgesFrom (wire edges → canvas paths).
 * Interaction callbacks are injected so this module never imports
 * explore.ts. */

import {
  createInMemoryWindowSource,
  GpuGraph,
  type GpuGraphNodeEvent,
  type OverlayPath,
  type OverlayPoint,
  type StaticGraph,
} from '@lodge-labs/gpu-graph'

import {
  activeView,
  cohort,
  expansion,
  pathEnd,
  scene,
  sceneEdgePaths,
  selected,
  setPathEnd,
  setSelected,
  setSvcPath,
  setViewer,
  viewer,
} from '../core/state'
import { byIndex, GRAPH_BOUNDS, meta, nodeKeyToIndex } from '../data/graph'
import { debugInfo } from '../core/debugInfo'
import { adj, bfs, metricValue, rebuildAdj } from '../data/filters'
import {
  buildViewGraph,
  edgeStyle,
  hullBorders,
  hullFills,
  hullPoints,
  rebuildHulls,
} from './viewGraph'

const container = document.getElementById('graph') as HTMLDivElement

// #panel is a resizable overlay at left:8px — fit bounds clear its live
// right edge (+8px gap). Fallback 296 = 8 + 280 default width + 8, used
// before the panel island mounts or where layout isn't measurable.
const RAIL_INSET_FALLBACK = 296
export function graphInsets(): { left: number } {
  const right = document.getElementById('panel')?.getBoundingClientRect().right ?? 0
  return { left: right > 0 ? Math.ceil(right) + 8 : RAIL_INSET_FALLBACK }
}

export interface RendererDeps {
  onNodeHover: (node: GpuGraphNodeEvent | null) => void
  onNodeClick: (node: GpuGraphNodeEvent | null) => void
  /** clearExpansion + path invalidation — explore-owned transient state. */
  resetTransient: () => void
  /** Full transient reset for a fresh view (selection/cohort/path/expansion). */
  clearAllTransient: () => void
  spotlightIds: () => number[] | null
  pathBetween: (a: number, b: number) => number[] | null
}

let deps: RendererDeps

export function initRenderer(d: RendererDeps) {
  deps = d
}

/* ---- scene edge overlay (shared by /expand and /cypher results) ---- */

export function sceneEdgesFrom(edgeKeys: { s: string; t: string; type: string }[]) {
  sceneEdgePaths.length = 0
  const seen = new Set<string>()
  for (const e of edgeKeys.slice(0, 500)) {
    const a = nodeKeyToIndex.get(e.s)
    const b = nodeKeyToIndex.get(e.t)
    if (a === undefined || b === undefined) continue
    const na = byIndex.get(a)
    const nb = byIndex.get(b)
    if (!na || !nb) continue
    const k = `${a},${b}`
    if (seen.has(k)) continue
    seen.add(k)
    sceneEdgePaths.push({
      points: [[na.x, na.y] as const, [nb.x, nb.y] as const],
      color: [120, 200, 255, 170],
      widthPx: 1,
    })
  }
}

let rebuildTimer = 0
let pendingGraph: StaticGraph | null = null

// cheap: adjacency + view graph; expensive viewer swap is debounced
export function rebuild() {
  deps?.resetTransient()
  pushOverlay()
  rebuildAdj()
  rebuildHulls()
  pendingGraph = buildViewGraph().graph
  window.clearTimeout(rebuildTimer)
  rebuildTimer = window.setTimeout(applyView, 120)
}

export function applyView() {
  if (!deps || !pendingGraph) return
  const graph = pendingGraph
  pendingGraph = null
  viewer?.destroy()
  const v = new GpuGraph({
    container,
    source: createInMemoryWindowSource(graph),
    glow: true,
    directed: true, // edge direction matters for CALLS/INHERITS semantics
    edgeInk: 0.35,
    edgeStyle,
    // ambient labels rank by pagerank first (×1e12 dominates any degree
    // tiebreak), degree breaks ties and orders unscored nodes
    labelScore: (id) => {
      const pr = metricValue(id, 'pagerank')
      const deg = adj.get(id)?.length ?? 0
      return pr !== null ? pr * 1e12 + deg : deg
    },
    onNodeHover: (node) => deps.onNodeHover(node),
    onNodeClick: (node) => deps.onNodeClick(node),
  })
  setViewer(v)
  // a rebuilt viewer starts unsuspended — re-apply the workspace view so
  // a Table/JSON session keeps the hidden canvas from drawing
  v.setSuspended(activeView !== 'graph')
  setSelected(null)
  setPathEnd(null)
  setSvcPath(undefined)
  deps.clearAllTransient()
  ;(window as unknown as { __viewer?: GpuGraph }).__viewer = v // debug hook
  v.fitBounds(GRAPH_BOUNDS, { insets: graphInsets() })
  v.setSpotlight(deps.spotlightIds()) // restore scene/selection focus
  pushOverlay() // hulls + any restored selection state
  debugInfo.renderedNodes = graph.nodeCount
  debugInfo.renderedEdges = graph.edgeCount
}

/* ---- viewer command/query surface (the only viewer access UI gets) ---- */

export type ViewerStats = ReturnType<GpuGraph['stats']>

export function viewerStats(): ViewerStats | null {
  return viewer?.stats() ?? null
}

export function viewerSettled(): boolean {
  return viewer?.isSettled() ?? false
}

/** Label-layer internals not on the public GpuGraph API. */
export function viewerLabelStats(): { labels: number; hovered: number | null } {
  const vi = viewer as unknown as { labels?: unknown[]; hovered?: number | null } | null
  return { labels: vi?.labels?.length ?? 0, hovered: vi?.hovered ?? null }
}

/** Raw point overlay (search pills etc.) — bypasses scene merge by
 *  design; callers own clearing it via pushOverlay. */
export function showPointOverlay(points: OverlayPoint[]) {
  viewer?.setOverlay({ points })
}

/** Workspace suspend — Table/JSON views stop the canvas drawing. */
export function suspendViewer(suspended: boolean) {
  viewer?.setSuspended(suspended)
}

/** Bloom-style focus dim — null restores the unspotlighted scene. */
export function spotlightViewer(ids: number[] | null) {
  viewer?.setSpotlight(ids)
}

export function pushOverlay() {
  const paths: OverlayPath[] = [...sceneEdgePaths]
  const points: OverlayPoint[] = []
  // pinned nodes get a persistent gold marker in every overlay state
  for (const id of scene.pinned) {
    const n = byIndex.get(id)
    if (n) {
      points.push({
        x: n.x,
        y: n.y,
        radiusPx: 5,
        color: [255, 210, 80, 255],
        label: n.label.length > 30 ? `${n.label.slice(0, 29)}…` : n.label,
      })
    }
  }
  const underlay =
    hullFills.length || hullBorders.length ? { fills: hullFills, paths: hullBorders } : undefined

  if (cohort.size > 0) {
    // Reveal relationships: every edge with both ends in the cohort.
    let drawn = 0
    for (const e of meta.edges) {
      if (drawn >= 400) break
      const s = Number(e.source)
      const t = Number(e.target)
      if (!cohort.has(s) || !cohort.has(t)) continue
      const a = byIndex.get(s)!
      const b = byIndex.get(t)!
      paths.push({
        points: [[a.x, a.y] as const, [b.x, b.y] as const],
        color: [110, 240, 190, 230],
        widthPx: 1.5,
      })
      drawn++
    }
    for (const id of cohort) {
      const n = byIndex.get(id)
      if (!n) continue
      points.push({
        x: n.x,
        y: n.y,
        radiusPx: 6,
        color: [110, 240, 190, 255],
        label: n.label,
      })
    }
    viewer?.setOverlay({
      paths,
      points: [...hullPoints, ...points],
      underlay,
    })
    return
  }

  if (pathEnd !== null && selected !== null) {
    const path = deps?.pathBetween(selected, pathEnd) ?? null
    if (path) {
      paths.push({
        points: path.map((id) => {
          const n = byIndex.get(id)!
          return [n.x, n.y] as const
        }),
        color: [255, 200, 60, 255],
        widthPx: 2.5,
      })
      for (const id of [selected, pathEnd]) {
        const n = byIndex.get(id)!
        points.push({
          x: n.x,
          y: n.y,
          radiusPx: 7,
          color: [255, 200, 60, 255],
          label: byIndex.get(id)!.label,
        })
      }
    }
  } else if (selected !== null) {
    const n = byIndex.get(selected)!
    points.push({
      x: n.x,
      y: n.y,
      radiusPx: 7,
      color: [120, 200, 255, 255],
      label: n.label,
    })
    if (expansion) {
      paths.push(...expansion.paths)
      points.push(...expansion.points)
    } else {
      const dist = bfs(selected, 1)
      const ctxIds = new Set<number>([selected])
      for (const [id, d] of dist) {
        if (d !== 1) continue
        const m = byIndex.get(id)
        if (!m) continue
        ctxIds.add(id)
        points.push({ x: m.x, y: m.y, radiusPx: 4, color: [120, 200, 255, 140] })
      }
      // reveal relationships: edges hidden inside the 1-hop neighborhood are
      // drawn as overlay paths (Bloom's reveal-on-select), capped for hubs
      let drawn = 0
      for (const e of meta.edges) {
        if (drawn >= 250) break
        const s = Number(e.source)
        const t = Number(e.target)
        if (!ctxIds.has(s) || !ctxIds.has(t)) continue
        const a = byIndex.get(s)
        const b = byIndex.get(t)
        if (!a || !b) continue
        paths.push({
          points: [[a.x, a.y] as const, [b.x, b.y] as const],
          color: [120, 200, 255, 150],
          widthPx: 1,
        })
        drawn++
      }
    }
  }
  viewer?.setOverlay(
    underlay || hullPoints.length || paths.length || points.length
      ? {
          paths,
          points: [...hullPoints, ...points],
          underlay,
        }
      : null,
  )
}
