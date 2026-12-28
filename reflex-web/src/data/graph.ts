/* Graph repository — loads graph.ggraph + graph.json once and owns every
 * derived index (GoF: Repository / loaded-model). All exports are live
 * bindings populated by loadGraph(); importers read current values. */

import { decodeGraph, type StaticGraph } from '@lodge-labs/gpu-graph'
import Flatbush from 'flatbush'

import { bustSnapshotCache, loadSnapshot } from './snapshotCache'
import { DEFAULT_HIDDEN_GROUPS, DEFAULT_HIDDEN_RELS, setFilterState } from '../core/state'
import type { GraphFile, MetaNode } from '../core/types'

export let base: StaticGraph
export let meta: GraphFile
export let N = 0
export let artifactId: string | undefined

export const byIndex = new Map<number, MetaNode>()
export const nodeKeyToIndex = new Map<string, number>()

// The layout parks externals/stubs in an island right of the code clusters,
// separated by the largest x-gap in the node set. Edges crossing that
// boundary are the "tractor beams" — muted unless a spotlight keeps them.
export let islandX = Infinity

// Longest common directory prefix across node paths — stripped from path:
// suggestions so completions read repo-relative instead of C:/Projects/...
export let PATH_ROOT = ''

/** Strip the common path root so completions read repo-relative. */
export function shorten(s: string): string {
  return PATH_ROOT ? s.split(PATH_ROOT).join('') : s
}

// First paint frames the graph inset ~30% — the full-extent fit reduced the
// weighted continents to an unreadable disc; a slightly closer default reads
// as a neighborhood map while pan/zoom still reaches everything.
export let GRAPH_BOUNDS = {
  minX: 0,
  minY: 0,
  maxX: 0,
  maxY: 0,
}

export function matchesBinaryGraph(): boolean {
  return (
    meta.nodes.length === N &&
    meta.edges.length === base.edgeCount &&
    meta.nodes.every(
      (node, i) =>
        node.key === String(i) &&
        base.ids[i] === i &&
        base.positions[2 * i] === Math.fround(node.x) &&
        base.positions[2 * i + 1] === Math.fround(node.y),
    ) &&
    meta.edges.every(
      (edge, i) =>
        base.edges[2 * i] === Number(edge.source) && base.edges[2 * i + 1] === Number(edge.target),
    )
  )
}

// undirected degree — drives default radius modulation (hubs vs leaves)
export let deg = new Uint32Array(0)
export let degMax = 0
export let degK = 0
// hub threshold: degree at the 85th percentile — 'hub edges' keeps any edge
// touching a hub, which is the skeleton that carries most meaning
export let HUB_DEG = 1

export let GROUPS: string[] = []
// legend data: representative authored color + population per group
export const GROUP_COLOR = new Map<string, string>()
export const GROUP_COUNT = new Map<string, number>()
export let RELTYPES: string[] = []
export let METRICS: string[] = []

// (sourceId,targetId) -> relType. First edge wins on multi-edges; the window
// contract carries no edge identity, so same-pair different-type edges share
// the first type's color — acceptable at this scale, noted for the format
// extension later.
export const PAIR_REL = new Map<string, string>()

/* Static R-tree over the baked (x, y) layout — CPU-side bbox queries
 * (viewport counts, future box-select/snapping) that complement GPU
 * picking. Indices line up with node indices: matchesBinaryGraph()
 * enforces node.key === String(i). */
let nodeIndex: Flatbush | null = null
// flatbush slot -> node index (Number(node.key)); keeps nodesInBounds
// correct even if meta.nodes order ever diverges from key order
let nodeOrder: number[] = []

export function nodesInBounds(minX: number, minY: number, maxX: number, maxY: number): number[] {
  if (!nodeIndex) return []
  return nodeIndex.search(minX, minY, maxX, maxY).map((i) => nodeOrder[i])
}

function applySnapshot(ggraphBytes: ArrayBuffer, graphJson: GraphFile): void {
  base = decodeGraph(ggraphBytes)
  meta = graphJson
  N = base.nodeCount
  artifactId = meta.meta?.artifactId

  byIndex.clear()
  nodeKeyToIndex.clear()
  for (const n of meta.nodes) {
    const index = Number(n.key)
    byIndex.set(index, n)
    if (n.nodeKey) nodeKeyToIndex.set(n.nodeKey, index)
  }

  {
    const xs = meta.nodes.map((n) => n.x).sort((a, b) => a - b)
    // largest x-gap with a real population on both sides — the residual
    // island sits right of the skeleton; lone pins are ignored
    let best = 0
    for (let i = 1; i < xs.length; i++) {
      const gap = xs[i] - xs[i - 1]
      if (gap > best && i >= 100 && xs.length - i >= 100) {
        best = gap
        islandX = (xs[i] + xs[i - 1]) / 2
      }
    }
    if (best < 40) islandX = Infinity // no real island separation
  }

  {
    const paths = meta.nodes.map((n) => n.path).filter((p): p is string => !!p)
    if (paths.length) {
      let root = paths[0].slice(0, paths[0].lastIndexOf('/') + 1)
      for (const p of paths) {
        while (root && !p.startsWith(root)) {
          root = root.slice(0, root.lastIndexOf('/', root.length - 2) + 1)
        }
      }
      PATH_ROOT = root
    }
  }

  {
    let minX = Infinity,
      minY = Infinity,
      maxX = -Infinity,
      maxY = -Infinity
    for (const n of meta.nodes) {
      if (n.x < minX) minX = n.x
      if (n.x > maxX) maxX = n.x
      if (n.y < minY) minY = n.y
      if (n.y > maxY) maxY = n.y
    }
    const mx = (maxX - minX) * 0.3,
      my = (maxY - minY) * 0.3
    GRAPH_BOUNDS = {
      minX: minX + mx,
      minY: minY + my,
      maxX: maxX - mx,
      maxY: maxY - my,
    }
  }

  deg = new Uint32Array(N)
  for (const e of meta.edges) {
    const s = Number(e.source)
    const t = Number(e.target)
    if (s < N && t < N) {
      deg[s]++
      deg[t]++
    }
  }
  degMax = 0
  for (let i = 0; i < N; i++) if (deg[i] > degMax) degMax = deg[i]
  degK = degMax > 0 ? 1 / Math.sqrt(degMax) : 0
  const degSorted = Array.from(deg).sort((a, b) => a - b)
  HUB_DEG = degSorted[Math.floor(degSorted.length * 0.85)] || 1

  GROUPS = [...new Set(meta.nodes.map((n) => n.group))].sort()
  GROUP_COLOR.clear()
  GROUP_COUNT.clear()
  for (const n of meta.nodes) {
    GROUP_COUNT.set(n.group, (GROUP_COUNT.get(n.group) ?? 0) + 1)
    if (!GROUP_COLOR.has(n.group)) GROUP_COLOR.set(n.group, n.color)
  }
  RELTYPES = [...new Set(meta.edges.map((e) => e.relType))].sort()
  METRICS = [
    'pagerank',
    'inDegree',
    'outDegree',
    'callSites',
    'betweenness',
    'closeness',
    'eigenvector',
    'katzCentrality',
    'authorityScore',
    'hubScore',
    'triangles',
    'clustering',
    'louvain',
    'leiden',
    'effectiveSize',
    'localConstraint',
    'diversity',
    'eccentricity',
    'componentSize',
    'sccSize',
    'subgraphCentrality',
    'weightedPagerank',
    'harmonicCentrality',
    'dagLevel',
    'core',
    'inCycle',
  ].filter((m) => meta.nodes.some((n) => typeof n[m] === 'number'))

  PAIR_REL.clear()
  for (const e of meta.edges) {
    const k = `${e.source},${e.target}`
    if (!PAIR_REL.has(k)) PAIR_REL.set(k, e.relType)
  }

  // membership sets derive from the loaded label universe
  setFilterState({
    groups: new Set(GROUPS.filter((g) => !DEFAULT_HIDDEN_GROUPS.has(g))),
    relTypes: new Set(RELTYPES.filter((r) => !DEFAULT_HIDDEN_RELS.has(r))),
  })

  nodeOrder = meta.nodes.map((n) => Number(n.key))
  nodeIndex = new Flatbush(meta.nodes.length)
  for (const n of meta.nodes) nodeIndex.add(n.x, n.y, n.x, n.y)
  nodeIndex.finish()
}

const PAIR_ERROR =
  'graph.ggraph does not match graph.json — regenerate graph.ggraph from graph.json'

/* Integrity gate: every loaded pair — SW-cached or fresh — must prove
 * itself via matchesBinaryGraph before it is trusted. A poisoned cache
 * entry is evicted and the pair refetched once (network-first through
 * the SW); a bad pair fails the boot loudly instead of rendering wrong
 * geometry until the first Cypher query trips graphReady(). */
export async function loadGraph(): Promise<void> {
  let snap = await loadSnapshot()
  applySnapshot(snap.ggraphBytes, snap.graphJson)
  if (!matchesBinaryGraph()) {
    await bustSnapshotCache()
    snap = await loadSnapshot(true)
    applySnapshot(snap.ggraphBytes, snap.graphJson)
    if (!matchesBinaryGraph()) throw new Error(PAIR_ERROR)
  }
}
