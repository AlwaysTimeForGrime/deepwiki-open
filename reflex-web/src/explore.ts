/* Explore controller — GoF Controller for canvas interaction.
 * Owns selection/path/cohort state transitions, hover peek, BFS/path
 * search, service-backed expand, scene actions, and the transient
 * generation counters that invalidate stale async results.
 * Panel sync callbacks are injected lazily (panel.ts imports this
 * module for sceneAction/expandNeighbors — no import cycle). */

import type {
  GpuGraphNodeEvent,
  OverlayPath,
  OverlayPoint,
} from '@lodge-labs/gpu-graph'

import { resolveServicePath } from './query-identity'
import { nodeIdsForKeys } from './cypherDrawer'
import {
  cohort,
  filters,
  pathEnd,
  scene,
  sceneStatus,
  selected,
  setExpansion,
  setPathEnd,
  setSelected,
  setSvcPath,
  svcPath,
  viewer,
} from './state'
import { byIndex, meta, METRICS, nodeKeyToIndex, RELTYPES, shorten } from './graph'
import { adj, bfs, nodeVisible } from './filters'
import { pushOverlay, rebuild, sceneEdgesFrom } from './renderer'
import {
  describeErr,
  ServiceQueryError,
  ServiceStatusError,
  svcState,
  type QueryServiceClient,
} from './service'

const tip = document.getElementById('tip') as HTMLDivElement
const info = document.getElementById('info') as HTMLDivElement
const cyNote = document.getElementById('cy-note') as HTMLSpanElement
const cyStat = document.getElementById('cy-stat') as HTMLSpanElement
const container = document.getElementById('graph') as HTMLDivElement

export interface ExploreDeps {
  svc: QueryServiceClient
  /** Lazy — panel.ts is initialized after this module. */
  panel(): { syncSceneUI(): void; updateExpandButton(): void }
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
  cohort.clear()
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
  deps?.panel().updateExpandButton()
}

export function updateExpandButton() {
  const button = document.querySelector<HTMLButtonElement>('#expand-neighbors')
  if (button)
    button.disabled =
      svcState !== 'ok' ||
      (selected === null && cohort.size === 0) ||
      pathEnd !== null
}

/* ---- node info / hover ---- */

function nodeInfo(id: number): string {
  const n = byIndex.get(id)
  if (!n) return `#${id}`
  // rawLabel is a 3-line blob: "Label name\nC:/abs/path:line\nmetric=… …" —
  // take the head + location lines only (path root stripped), then append
  // our own rounded metrics so nothing prints twice
  const lines = (n.rawLabel ?? n.label).split('\n')
  const head = shorten(lines[0] ?? n.label)
  const loc = shorten(lines[1] ?? n.path ?? '')
  const METRIC_SET = new Set(METRICS)
  const metrics = Object.entries(n)
    .filter(
      ([k, v]) =>
        typeof v === 'number' &&
        !['x', 'y', 'size'].includes(k) &&
        METRIC_SET.has(k),
    )
    .map(([k, v]) => {
      const num = v as number
      return `${k}=${Number.isInteger(num) ? num : Number(num.toPrecision(4))}`
    })
    .join(' ')
  return [head, loc, metrics].filter(Boolean).join('\n')
}

export function showTip(node: GpuGraphNodeEvent | null) {
  window.clearTimeout(hoverTimer)
  if (!node) {
    tip.style.display = 'none'
    // hover ended: restore selection spotlight (or clear the hover dim)
    viewer?.setSpotlight(spotlightIds())
    return
  }
  tip.textContent = nodeInfo(node.id)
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
    const j = await deps.svc.get<{ path: string[] | null }>('/path', params)
    if (gen !== pathGen || svcState !== 'ok') return
    setSvcPath(j.path ? resolveServicePath(j.path, nodeKeyToIndex, a, b) : null)
  } catch (e) {
    deps.svc.fail(e)
    if (gen === pathGen) {
      setSvcPath(
        e instanceof ServiceStatusError && e.status === 404 ? null : undefined,
      )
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

/* ---- expansion ---- */

interface ExpandedNode {
  nodeKey: string
  viz_x: number
  viz_y: number
  label: string
}
interface ExpansionPayload {
  center: string
  nodes: ExpandedNode[]
  edges: { s: string; t: string; type: string }[]
}

export async function expandNeighbors() {
  if (svcState !== 'ok' || pathEnd !== null) return
  // cohort expansion: one POST /expand over all member nodeKeys under a
  // single server-side budget; results merge into the scene (add mode)
  if (cohort.size > 0) {
    const keys = [...cohort]
      .map((id) => byIndex.get(id)?.nodeKey)
      .filter((k): k is string => !!k)
    if (!keys.length) return
    const gen = ++expansionGen
    // /expand takes ≤50 sources and requires limit ≥ source count — chunk
    // large cohorts and merge the batches under one expansion generation
    const types =
      filters.relTypes.size < RELTYPES.length
        ? [...filters.relTypes]
        : undefined
    const allNodes = new Set<string>()
    const allEdges: { s: string; t: string; type: string }[] = []
    try {
      for (let i = 0; i < keys.length; i += 50) {
        const chunk = keys.slice(i, i + 50)
        const payload = await deps.svc.post<{
          nodeKeys: string[]
          edges: { s: string; t: string; type: string }[]
        }>(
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
      deps.panel().syncSceneUI()
      cyStat.textContent = sceneStatus()
      cyNote.textContent = `expanded ${allNodes.size} nodes · ${allEdges.length} edges`
    } catch (e) {
      if (gen === expansionGen) {
        if (
          !(
            e instanceof ServiceQueryError &&
            e.status < 500 &&
            e.status !== 409
          )
        )
          deps.svc.fail(e)
        cyNote.textContent =
          e instanceof ServiceQueryError
            ? `${e.code ?? 'error'}: ${e.message}`
            : describeErr(e)
      }
    }
    return
  }
  if (selected === null) return
  const center = byIndex.get(selected)?.nodeKey
  if (!center) return
  const gen = ++expansionGen
  const params = new URLSearchParams({ nodeKey: center, depth: '1', limit: '200' })
  if (filters.relTypes.size < RELTYPES.length) {
    params.set('types', [...filters.relTypes].join(','))
  }
  try {
    const payload = await deps.svc.get<ExpansionPayload>('/neighbors', params)
    if (gen !== expansionGen || svcState !== 'ok' || payload.center !== center)
      return
    const nodes = new Map<string, ExpandedNode>()
    const points: OverlayPoint[] = []
    for (const node of payload.nodes) {
      const id = nodeKeyToIndex.get(node.nodeKey)
      if (id === undefined || !nodeVisible(id)) continue
      if (!Number.isFinite(node.viz_x) || !Number.isFinite(node.viz_y)) continue
      nodes.set(node.nodeKey, node)
      if (node.nodeKey !== center) {
        points.push({
          x: node.viz_x,
          y: node.viz_y,
          radiusPx: 5,
          color: [120, 200, 255, 220],
          label: node.label,
        })
      }
    }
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
  for (const id of ids) {
    if (cohort.has(id)) cohort.delete(id)
    else cohort.add(id)
  }
  clearExpansion()
  pathGen++
  setSvcPath(undefined)
  if (cohort.size === 0) {
    viewer?.setSpotlight(null)
  } else {
    viewer?.setSpotlight([...cohort])
  }
  info.textContent =
    cohort.size > 0
      ? `${cohort.size} nodes in cohort\n${[...cohort].map((id) => `#${id}`).join(' ')}`
      : ''
  info.style.display = cohort.size > 0 ? 'block' : 'none'
  updateExpandButton()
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
  cohort.clear()
  clearExpansion()
  viewer?.setSpotlight(null)
  viewer?.setOverlay(null)
  info.textContent = ''
  info.style.display = 'none'
  updateExpandButton()
}

export function selectNode(id: number) {
  cohort.clear()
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
  // adj lists can hold parallel-edge duplicates — count distinct neighbors
  const nb = new Set(adj.get(selected!) ?? []).size
  // adj respects display filters — count unfiltered neighbors too so a
  // filtered-out leaf doesn't read as "0 neighbors"
  const seen = new Set<number>()
  for (const e of meta.edges) {
    const s = Number(e.source)
    const t = Number(e.target)
    if (s === selected) seen.add(t)
    else if (t === selected) seen.add(s)
  }
  const total = seen.size
  const nbText =
    nb === total
      ? `${nb} neighbors`
      : `${nb} visible / ${total} neighbors (${total - nb} hidden by filters)`
  info.textContent =
    `selected #${selected}${pathEnd !== null ? ` → #${pathEnd}` : ''}\n` +
    `${nbText}\n` +
    nodeInfo(selected!)
  info.style.display = 'block'
  updateExpandButton()
  pushOverlay()
}

/* ---- GpuGraph callbacks (wired by spike into initRenderer) ---- */

export function handleNodeHover(node: GpuGraphNodeEvent | null) {
  showTip(node)
}

export function handleNodeClick(node: GpuGraphNodeEvent | null) {
  if (node && shiftClick) {
    toggleCohort(node.id)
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
    { insets: { left: 296 } },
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
  } else {
    return
  }
  pushOverlay()
  viewer?.setSpotlight(spotlightIds())
  deps.panel().syncSceneUI()
}
