/* Explore controller — GoF Controller for canvas interaction.
 * Owns selection/path/cohort state transitions, hover peek, BFS/path
 * search, service-backed expand, scene actions, and the transient
 * generation counters that invalidate stale async results.
 * Panel sync callbacks are injected lazily (panel.ts imports this
 * module for sceneAction/expandNeighbors — no import cycle). */

import { toast } from 'sonner'

import type { GpuGraphNodeEvent, OverlayPath, OverlayPoint } from '@lodge-labs/gpu-graph'

import { resolveServicePath } from '../data/query-identity'
import { nodeIdsForKeys } from '../data/cypher'
import {
  expandResponseSchema,
  expansionPayloadSchema,
  pathResponseSchema,
  type ExpandedNode,
} from '../data/schemas'
import { nodeInfo, nodeTip } from '../data/nodeInfo'
import {
  cohort,
  cohortClear,
  cohortToggleMany as cohortToggleManyState,
  filters,
  pathEnd,
  scene,
  selected,
  setDrawerNote,
  setExpansion,
  setPathEnd,
  setSelected,
  setSvcPath,
  svcPath,
  viewer,
} from '../core/state'
import { byIndex, GRAPH_BOUNDS, nodeKeyToIndex, RELTYPES } from '../data/graph'
import { adj, bfs, metricValue, nodeVisible } from '../data/filters'
import { graphInsets, pushOverlay, rebuild, sceneEdgesFrom } from './renderer'
import {
  describeErr,
  ServiceQueryError,
  ServiceStatusError,
  svcState,
  type QueryServiceClient,
} from '../data/service'

const tip = document.getElementById('tip') as HTMLDivElement
const container = document.getElementById('graph') as HTMLDivElement
// #cypher/#info are mounted by React islands — module-level
// getElementById can run before they exist and cache null forever.
// Query live at hover time instead.
function cypherTop(): number {
  return document.getElementById('cypher')?.getBoundingClientRect().top ?? 0
}
function infoOn(): boolean {
  return document.getElementById('info')?.classList.contains('on') ?? false
}

export interface ExploreDeps {
  svc: QueryServiceClient
}

let deps: ExploreDeps

export function initExplore(d: ExploreDeps) {
  deps = d
}

/* ---- transient exploration state (generations invalidate stale async) ---- */

let pathGen = 0
let expansionGen = 0
let hoverTimer = 0
let shiftClick = false

container.addEventListener(
  'pointerdown',
  (e) => {
    shiftClick = e.shiftKey
  },
  true,
)

/** clearExpansion + path invalidation — called by renderer.rebuild. */
export function resetTransient() {
  clearExpansion()
  pathGen++
  setSvcPath(undefined)
}

/** Full transient reset for a fresh view (applyView). Selection/pathEnd
 * are reset by the renderer via state setters; this covers the rest. */
export function clearAllTransient() {
  setSvcPath(undefined)
  pathGen++
  cohortClear()
  clearExpansion()
}

/** Service latched 'down' — drop expansion cache + path (svcFail body). */
export function onServiceDown() {
  clearExpansion()
  setSvcPath(undefined)
  pushOverlay()
}

export function clearExpansion() {
  expansionGen++
  setExpansion(null)
}

/* ---- node info / hover ---- */

export function showTip(node: GpuGraphNodeEvent | null) {
  window.clearTimeout(hoverTimer)
  // the selected node's details already live in the inspector — a hover
  // card on top of it is pure redundancy
  if (!node || selected === node.id) {
    tip.style.display = 'none'
    if (!node) {
      // hover ended: restore selection spotlight (or clear the hover dim)
      viewer?.setSpotlight(spotlightIds())
    }
    return
  }
  // keep the tip strictly above the cypher drawer's top edge so it can
  // never slide behind the bottom bar; closed drawer ≈ old 48px offset
  const cyTop = cypherTop()
  tip.style.bottom = cyTop > 0 ? `${Math.max(48, window.innerHeight - cyTop + 8)}px` : ''
  // track the rail panel's live right edge (resizable via PanelGroup)
  const rail = document.getElementById('panel')
  if (rail) tip.style.left = `${rail.getBoundingClientRect().right + 24}px`
  // inspector open → it already shows full metrics; keep the hover card
  // to identity (head) + location only
  tip.textContent = infoOn() ? nodeTip(node.id) : nodeInfo(node.id)
  tip.style.display = 'block'
  // Bloom-style peek: after a short settle, dim everything outside the
  // hovered node's 1-hop neighborhood. Selection/cohort/path state wins —
  // hover never overrides an explicit focus.
  const id = node.id
  hoverTimer = window.setTimeout(() => {
    if (selected !== null || cohort.size > 0 || pathEnd !== null) return
    if (scene.highlighted.size > 0) return // scene focus wins over hover peek
    const ids = [id]
    for (const [nid, d] of bfs(id, 1)) {
      if (d === 1) ids.push(nid)
    }
    viewer?.setSpotlight(ids)
  }, 120)
}

/* ---- path finding ---- */

function findPath(a: number, b: number): number[] | null {
  if (a === b) return [a]
  const prev = new Map<number, number>([[a, -1]])
  const queue = [a]
  while (queue.length) {
    const u = queue.shift()!
    for (const v of adj.get(u) ?? []) {
      if (prev.has(v)) continue
      prev.set(v, u)
      if (v === b) {
        const path = [v]
        let cur = u
        while (cur !== -1) {
          path.push(cur)
          cur = prev.get(cur)!
        }
        return path.reverse()
      }
      queue.push(v)
    }
  }
  return null
}

export async function fetchPath(a: number, b: number) {
  if (svcState !== 'ok') return
  const aKey = byIndex.get(a)?.nodeKey
  const bKey = byIndex.get(b)?.nodeKey
  if (!aKey || !bKey) return
  const gen = ++pathGen
  // Push the active edge-type filter down; node groups deliberately don't
  // filter paths — hiding a group is display-only, hiding a rel type is a
  // traversal intent.
  const params = new URLSearchParams({ a: aKey, b: bKey })
  if (filters.relTypes.size < RELTYPES.length) {
    params.set('types', [...filters.relTypes].join(','))
  }
  try {
    const j = await deps.svc.get(pathResponseSchema, '/path', params)
    if (gen !== pathGen || svcState !== 'ok') return
    setSvcPath(j.path ? resolveServicePath(j.path, nodeKeyToIndex, a, b) : null)
  } catch (e) {
    deps.svc.fail(e)
    if (gen === pathGen) {
      setSvcPath(e instanceof ServiceStatusError && e.status === 404 ? null : undefined)
    }
  }
  if (gen === pathGen) {
    pushOverlay()
    viewer?.setSpotlight(spotlightIds())
  }
}

export function pathBetween(a: number, b: number): number[] | null {
  return svcPath === undefined ? findPath(a, b) : svcPath
}

/** Path ids for the active selected→pathEnd pair, for the inspector's
 *  breadcrumb. Null when no path is active. */
export function currentPathIds(): number[] | null {
  if (selected === null || pathEnd === null) return null
  return pathBetween(selected, pathEnd)
}

/** Client-side shortest path to `id` — no service round-trip. With no
 *  selection this just selects; otherwise completes selected→id. */
export function findLocalPathTo(id: number) {
  if (selected === null || selected === id) {
    selectNode(id)
    return
  }
  pathGen++
  setSvcPath(findPath(selected, id))
  setPathEnd(id)
  clearExpansion()
  pushOverlay()
  viewer?.setSpotlight(spotlightIds())
}

/** Selection without the two-click path chaining — used by the context
 *  menu and inspector so inspecting a node never starts a path. */
export function selectPlain(id: number) {
  cohortClear()
  setSelected(id)
  setPathEnd(null)
  setSvcPath(undefined)
  pathGen++
  clearExpansion()
  viewer?.setSpotlight(spotlightIds())
  pushOverlay()
}

/** First filter-visible index for a service nodeKey, or null — the
 *  lookup UI callers need before landing on a service result. */
export function visibleIndexForKey(nodeKey: string): number | null {
  const id = nodeKeyToIndex.get(nodeKey)
  return id !== undefined && nodeVisible(id) ? id : null
}

/** Search-result landing: pan at search zoom (floor 8, tighter than
 *  focusNode's 6) and select with the canvas's two-click path chaining. */
export function landOnNode(id: number): boolean {
  const n = byIndex.get(id)
  if (!n || !viewer) return false
  viewer.setView({ x: n.x, y: n.y, zoom: Math.max(viewer.stats().zoom, 8) })
  selectNode(id)
  return true
}

/** Pan the camera onto a node and make it the selection. */
export function focusNode(id: number) {
  const n = byIndex.get(id)
  if (!n || !viewer) return
  viewer.setView({
    x: n.x,
    y: n.y,
    zoom: Math.max(viewer.stats().zoom, 6),
  })
  selectPlain(id)
}

/** Frame the selected node plus its visible neighbors — the "where am I"
 *  view after picking a table row or clicking the canvas. Falls back to
 *  focusNode when the neighborhood is a single point. */
export function frameSelection() {
  if (!viewer || selected === null) return
  const ids = new Set<number>([selected])
  for (const nid of adj.get(selected) ?? []) {
    if (nid !== selected && nodeVisible(nid)) ids.add(nid)
  }
  let minX = Infinity,
    minY = Infinity,
    maxX = -Infinity,
    maxY = -Infinity
  for (const id of ids) {
    const n = byIndex.get(id)
    if (!n) continue
    if (n.x < minX) minX = n.x
    if (n.x > maxX) maxX = n.x
    if (n.y < minY) minY = n.y
    if (n.y > maxY) maxY = n.y
  }
  if (!isFinite(minX) || (minX === maxX && minY === maxY)) {
    focusNode(selected)
    return
  }
  const mx = (maxX - minX) * 0.15,
    my = (maxY - minY) * 0.15
  viewer.fitBounds(
    { minX: minX + mx, minY: minY + my, maxX: maxX - mx, maxY: maxY - my },
    { insets: graphInsets() },
  )
}

/* ---- expansion ---- */

// overlay labels are never decluttered — hard cap on labeled neighbors
const EXPANSION_LABEL_CAP = 48

export async function expandNeighbors(depth = 1) {
  if (svcState !== 'ok' || pathEnd !== null) return
  // cohort expansion: one POST /expand over all member nodeKeys under a
  // single server-side budget; results merge into the scene (add mode)
  if (cohort.size > 0) {
    const keys = [...cohort].map((id) => byIndex.get(id)?.nodeKey).filter((k): k is string => !!k)
    if (!keys.length) return
    const gen = ++expansionGen
    // /expand takes ≤50 sources and requires limit ≥ source count — chunk
    // large cohorts and merge the batches under one expansion generation
    const types = filters.relTypes.size < RELTYPES.length ? [...filters.relTypes] : undefined
    const allNodes = new Set<string>()
    const allEdges: { s: string; t: string; type: string }[] = []
    try {
      for (let i = 0; i < keys.length; i += 50) {
        const chunk = keys.slice(i, i + 50)
        const payload = await deps.svc.post(
          expandResponseSchema,
          '/expand',
          {
            nodes: chunk,
            depth: 1,
            limit: Math.max(500, chunk.length),
            ...(types ? { types } : {}),
          },
          8000,
        )
        if (gen !== expansionGen || svcState !== 'ok') return
        for (const k of payload.nodeKeys) allNodes.add(k)
        allEdges.push(...payload.edges)
      }
      sceneEdgesFrom(allEdges)
      const ids = nodeIdsForKeys([...allNodes], nodeKeyToIndex)
      const mode = scene.mode
      scene.mode = 'add' // expand always accumulates, never replaces
      scene.apply(ids)
      scene.mode = mode
      pushOverlay()
      viewer?.setSpotlight(spotlightIds())
      toast.success(`expanded ${allNodes.size} nodes · ${allEdges.length} edges`)
    } catch (e) {
      if (gen === expansionGen) {
        if (!(e instanceof ServiceQueryError && e.status < 500 && e.status !== 409))
          deps.svc.fail(e)
        setDrawerNote(
          e instanceof ServiceQueryError ? `${e.code ?? 'error'}: ${e.message}` : describeErr(e),
        )
      }
    }
    return
  }
  if (selected === null) return
  const center = byIndex.get(selected)?.nodeKey
  if (!center) return
  const gen = ++expansionGen
  const params = new URLSearchParams({
    nodeKey: center,
    depth: String(depth),
    limit: depth > 1 ? '800' : '200',
  })
  if (filters.relTypes.size < RELTYPES.length) {
    params.set('types', [...filters.relTypes].join(','))
  }
  try {
    const payload = await deps.svc.get(expansionPayloadSchema, '/neighbors', params)
    if (gen !== expansionGen || svcState !== 'ok' || payload.center !== center) return
    const nodes = new Map<string, ExpandedNode>()
    // Overlay labels are never decluttered (vendor contract) — a 2-hop
    // expansion would stamp a label plate on every neighbor. Cap them:
    // top-N by the same pagerank×degree ranking the ambient label
    // pipeline uses; the rest stay unlabeled dots.
    const scored: { point: OverlayPoint; score: number }[] = []
    let filterHidden = 0
    for (const node of payload.nodes) {
      const id = nodeKeyToIndex.get(node.nodeKey)
      if (id === undefined || !nodeVisible(id)) {
        if (id !== undefined) filterHidden++
        continue
      }
      if (!Number.isFinite(node.viz_x) || !Number.isFinite(node.viz_y)) continue
      nodes.set(node.nodeKey, node)
      if (node.nodeKey !== center) {
        const pr = metricValue(id, 'pagerank')
        const deg = adj.get(id)?.length ?? 0
        scored.push({
          point: {
            x: node.viz_x,
            y: node.viz_y,
            radiusPx: 5,
            color: [120, 200, 255, 220],
            label: node.label,
          },
          score: pr !== null ? pr * 1e12 + deg : deg,
        })
      }
    }
    scored.sort((a, b) => b.score - a.score)
    const points: OverlayPoint[] = scored.map((s, i) =>
      i < EXPANSION_LABEL_CAP ? s.point : { ...s.point, label: undefined },
    )
    const paths: OverlayPath[] = []
    for (const edge of payload.edges) {
      const a = nodes.get(edge.s)
      const b = nodes.get(edge.t)
      if (a && b && filters.relTypes.has(edge.type)) {
        paths.push({
          points: [
            [a.viz_x, a.viz_y],
            [b.viz_x, b.viz_y],
          ],
          color: [120, 200, 255, 190],
          widthPx: 1.5,
        })
      }
    }
    setExpansion({ points, paths })
    pushOverlay()
    const shown = Math.max(0, nodes.size - 1) // minus the center node
    toast.success(
      `expanded ${shown} neighbor${shown === 1 ? '' : 's'}` +
        (filterHidden ? ` · ${filterHidden} hidden by filters` : ''),
    )
  } catch (error) {
    if (gen === expansionGen) deps.svc.fail(error)
  }
}

/* ---- selection / cohort / spotlight ---- */

export function spotlightIds(): number[] | null {
  if (cohort.size > 0) return [...cohort]
  if (selected === null) {
    // nothing selected: an active scene/highlight set is the focus
    return scene.highlighted.size ? [...scene.highlighted] : null
  }
  if (pathEnd !== null) {
    return pathBetween(selected, pathEnd) ?? [selected, pathEnd]
  }
  const ids = [selected]
  for (const [id, d] of bfs(selected, 1)) {
    if (d === 1) ids.push(id)
  }
  return ids
}

export function toggleCohortMany(ids: number[]) {
  cohortToggleManyState(ids)
  clearExpansion()
  pathGen++
  setSvcPath(undefined)
  if (cohort.size === 0) {
    viewer?.setSpotlight(null)
  } else {
    viewer?.setSpotlight([...cohort])
  }
  pushOverlay()
}

function toggleCohort(id: number) {
  toggleCohortMany([id])
}

export function clearSelection() {
  setSelected(null)
  setPathEnd(null)
  setSvcPath(undefined)
  pathGen++
  cohortClear()
  clearExpansion()
  viewer?.setSpotlight(null)
  viewer?.setOverlay(null)
}

export function selectNode(id: number) {
  cohortClear()
  setSvcPath(undefined)
  pathGen++
  if (selected !== null && pathEnd === null) {
    setPathEnd(id)
    void fetchPath(selected, id)
  } else if (pathEnd !== null) {
    setSelected(id)
    setPathEnd(null)
  } else {
    setSelected(id)
  }
  clearExpansion()
  viewer?.setSpotlight(spotlightIds())
  pushOverlay()
}

/* ---- GpuGraph callbacks (wired by viewer.ts into initRenderer) ---- */

export function handleNodeHover(node: GpuGraphNodeEvent | null) {
  showTip(node)
}

export function handleNodeClick(node: GpuGraphNodeEvent | null) {
  if (node && shiftClick) {
    // shift+click: path completion when a start is selected, cohort
    // toggle otherwise (client-side BFS — no service round-trip)
    if (selected !== null && selected !== node.id) {
      findLocalPathTo(node.id)
    } else {
      toggleCohort(node.id)
    }
  } else if (node) {
    selectNode(node.id)
  } else {
    clearSelection()
  }
}

/* ---- scene actions ---- */

export function frameScene() {
  if (!viewer || !scene.scene.size) return
  let minX = Infinity,
    minY = Infinity,
    maxX = -Infinity,
    maxY = -Infinity
  for (const id of scene.scene) {
    const n = byIndex.get(id)
    if (!n) continue
    if (n.x < minX) minX = n.x
    if (n.x > maxX) maxX = n.x
    if (n.y < minY) minY = n.y
    if (n.y > maxY) maxY = n.y
  }
  if (!isFinite(minX)) return
  const mx = (maxX - minX) * 0.15,
    my = (maxY - minY) * 0.15
  viewer.fitBounds(
    { minX: minX + mx, minY: minY + my, maxX: maxX - mx, maxY: maxY - my },
    { insets: graphInsets() },
  )
}

export function sceneAction(kind: string) {
  if (kind === 'pin' && selected !== null) {
    scene.pin(selected)
  } else if (kind === 'hide' && selected !== null) {
    scene.hide(selected)
    clearSelection()
    rebuild()
    return
  } else if (kind === 'clear') {
    scene.clear()
  } else if (kind === 'undo') {
    scene.undo()
  } else if (kind === 'unhide') {
    scene.unhideAll()
    rebuild()
    return
  } else if (kind === 'frame') {
    frameScene()
    return
  } else if (kind === 'resetview') {
    viewer?.fitBounds(GRAPH_BOUNDS, { insets: graphInsets() })
    return
  } else if (kind === 'isolate' && selected !== null) {
    // highlight-only scene mode: spotlight settles on node + 1-hop and
    // survives deselection; scene undo/clear reverts
    const ids = [selected]
    for (const [id, d] of bfs(selected, 1)) if (d === 1) ids.push(id)
    scene.mode = 'highlight'
    scene.apply(ids)
    pushOverlay()
    viewer?.setSpotlight(spotlightIds())
    toast.success(`isolated ${ids.length} node${ids.length === 1 ? '' : 's'}`)
    return
  } else {
    return
  }
  pushOverlay()
  viewer?.setSpotlight(spotlightIds())
}
