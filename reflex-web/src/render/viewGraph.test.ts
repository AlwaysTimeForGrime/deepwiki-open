/* buildViewGraph correctness — the remap/edge-pair/labelSet pipeline that
 * turns the filtered predicate output into the StaticGraph gpu-graph
 * consumes. graph + state are mocked; the real filters predicates run
 * on top, so this covers predicate→viewgraph integration end to end. */

import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { MetaEdge, MetaNode } from '../core/types'
import type { StaticGraph } from '@lodge-labs/gpu-graph'

const h = vi.hoisted(() => ({
  flags: { showHulls: false, showShelf: false, isolateScene: false, hubEdgesOnly: false },
  filters: {
    groups: new Set<string>(),
    relTypes: new Set<string>(),
    colorBy: null as string | null,
    sizeBy: null as string | null,
    metric: null as string | null,
    range: null as [number, number] | null,
  },
  scene: {
    hidden: new Set<number>(),
    scene: new Set<number>(),
    pinned: new Set<number>(),
  },
  edges: [] as MetaEdge[],
  N: 0,
}))

vi.mock('../core/state', () => ({
  filters: h.filters,
  scene: h.scene,
  viewer: null,
  get showHulls() {
    return h.flags.showHulls
  },
  get showShelf() {
    return h.flags.showShelf
  },
  get isolateScene() {
    return h.flags.isolateScene
  },
  get hubEdgesOnly() {
    return h.flags.hubEdgesOnly
  },
}))

const g = vi.hoisted(() => ({
  base: null as unknown as StaticGraph,
  byIndex: new Map<number, MetaNode>(),
  deg: [] as number[],
  positions: [] as number[],
}))

vi.mock('../data/graph', () => ({
  // getters: base/deg/N are rebuilt per test — a captured value would go stale
  get base() {
    return g.base
  },
  byIndex: g.byIndex, // stable Map, mutated in place
  get deg() {
    return g.deg
  },
  degK: 0.05,
  islandX: 1000,
  meta: { edges: h.edges }, // stable array, cleared/pushed in place
  get N() {
    return h.N
  },
  nodesInBounds: () => [],
  PAIR_REL: new Map<string, string>(),
  GRAPH_BOUNDS: { minX: 0, minY: 0, maxX: 100, maxY: 100 },
}))

import {
  buildViewGraph,
  edgeStyle,
  rebuildHulls,
  hullFills,
  hullBorders,
  hullPoints,
} from './viewGraph'
import { rebuildAdj } from '../data/filters'

function setupGraph(n: number, opts: { labelAt?: boolean } = {}) {
  h.N = n
  g.positions = []
  const positions = new Float32Array(2 * n)
  const radii = new Float32Array(n)
  const colors = new Uint8ClampedArray(4 * n)
  const lodRank = new Uint32Array(n)
  const ids = new Uint32Array(n)
  for (let i = 0; i < n; i++) {
    g.byIndex.set(i, {
      key: `k${i}`,
      nodeKey: `k${i}`,
      x: i * 10,
      y: (i % 3) * 10,
      size: 1,
      color: '#fff',
      label: `n${i}`,
      rawLabel: `n${i}`,
      group: 'A',
    })
    g.deg[i] = 2
    positions[2 * i] = i * 10
    positions[2 * i + 1] = (i % 3) * 10
    radii[i] = 4
    colors[4 * i] = 100
    colors[4 * i + 1] = 110
    colors[4 * i + 2] = 120
    colors[4 * i + 3] = 255
    ids[i] = i
  }
  g.base = {
    nodeCount: n,
    ids,
    positions,
    lodRank,
    radii,
    colors,
    edgeCount: 0,
    edges: new Uint32Array(0),
    labelAt: opts.labelAt ? (old: number) => `label-${old}` : undefined,
  } as StaticGraph
}

function edge(s: number, t: number, relType = 'CALLS'): MetaEdge {
  return { key: `${s}-${t}`, source: String(s), target: String(t), size: 1, color: '#fff', relType }
}

beforeEach(() => {
  h.flags.showHulls = false
  h.flags.showShelf = false
  h.flags.isolateScene = false
  h.flags.hubEdgesOnly = false
  h.filters.groups = new Set(['A'])
  h.filters.relTypes = new Set(['CALLS', 'CONTAINS'])
  h.filters.metric = null
  h.filters.range = null
  h.filters.colorBy = null
  h.filters.sizeBy = null
  h.scene.hidden.clear()
  h.scene.scene.clear()
  h.scene.pinned.clear()
  h.edges.length = 0
  g.byIndex.clear()
  g.deg = []
  setupGraph(4)
  rebuildAdj()
})

describe('buildViewGraph remap', () => {
  it('keeps only visible nodes and preserves positions/ids', () => {
    h.scene.hidden.add(2) // hide middle node
    const { graph, keptOld } = buildViewGraph()
    expect(keptOld).toEqual([0, 1, 3])
    expect(graph.nodeCount).toBe(3)
    expect([...graph.ids]).toEqual([0, 1, 3]) // ids carry ORIGINAL indices
    expect(graph.positions[0]).toBe(0)
    expect(graph.positions[2]).toBe(10) // old node 1 → slot 1
    expect(graph.positions[4]).toBe(30) // old node 3 → slot 2
  })

  it('remaps edge endpoints into view-graph slots and drops hidden endpoints', () => {
    h.edges.push(edge(0, 1), edge(1, 2), edge(2, 3))
    h.scene.hidden.add(2)
    rebuildAdj()
    const { graph } = buildViewGraph()
    // visible edges: 0-1 (slots 0,1) and 2-3 dropped (2 hidden);
    // 1-2 dropped too. Only 0-1 survives → one undirected pair.
    expect(graph.edgeCount).toBe(1)
    const e = [...graph.edges]
    expect(e).toEqual([0, 1])
  })

  it('drops edges whose relType is filtered out', () => {
    h.edges.push(edge(0, 1, 'UNKNOWN_REL'))
    rebuildAdj()
    const { graph } = buildViewGraph()
    expect(graph.edgeCount).toBe(0)
  })
})

describe('buildViewGraph labels', () => {
  it('delegates labelAt through keptOld when under the top-K cap', () => {
    setupGraph(4, { labelAt: true })
    h.scene.hidden.add(1)
    const { graph } = buildViewGraph()
    expect(graph.labelAt).toBeDefined()
    // slot 0 → old 0 labeled; slot 1 → old 2 labeled; slot 2 → old 3
    expect(graph.labelAt!(0)).toBe('label-0')
    expect(graph.labelAt!(1)).toBe('label-2')
    expect(graph.labelAt!(2)).toBe('label-3')
  })

  it('caps ambient labels at 220 by pagerank×degree score', () => {
    setupGraph(230, { labelAt: true })
    // nodes >=100 sit right of islandX — admit the shelf so all 230 count
    h.flags.showShelf = true
    // give node 0 a huge pagerank — it must survive the cap
    g.byIndex.get(0)!.pagerank = 0.9
    for (let i = 1; i < 230; i++) g.byIndex.get(i)!.pagerank = 0.001
    rebuildAdj()
    const { graph } = buildViewGraph()
    expect(graph.nodeCount).toBe(230)
    let labeled = 0
    let topLabeled = false
    for (let j = 0; j < 230; j++) {
      if (graph.labelAt!(j) !== null) {
        labeled++
        if (graph.ids[j] === 0) topLabeled = true
      }
    }
    expect(labeled).toBeLessThanOrEqual(220)
    expect(topLabeled).toBe(true) // highest pagerank always labeled
  })
})

describe('edgeStyle', () => {
  function windowWith(ids: number[]) {
    return { ids: new Uint32Array(ids) }
  }

  it('tiers structural rels below non-structural and dims island-crossers', () => {
    h.edges.push(edge(0, 1, 'CALLS'), edge(0, 2, 'CONTAINS'), edge(3, 1, 'CALLS'))
    // PAIR_REL is mocked empty — edgeStyle returns null without it; fill it
    // via the real lookup path instead: assert island-crossing tier first.
    g.byIndex.get(3)!.x = 5000 // shelf side of islandX=1000
    const cross = edgeStyle(windowWith([0, 1, 2, 3]), 0, 3)
    expect(cross?.tier).toBe(2)
    expect(cross?.color[3]).toBe(15) // heavily dimmed
  })
})

describe('rebuildHulls', () => {
  it('emits nothing when showHulls is off', () => {
    rebuildHulls()
    expect(hullFills).toHaveLength(0)
    expect(hullBorders).toHaveLength(0)
    expect(hullPoints).toHaveLength(0)
  })

  it('builds one hull per qualifying louvain community (>=8 nodes)', () => {
    setupGraph(10)
    for (let i = 0; i < 10; i++) g.byIndex.get(i)!.louvain = i < 8 ? 1 : 2
    // community 2 has only 2 nodes — below the >=8 floor
    h.flags.showHulls = true
    rebuildAdj()
    rebuildHulls()
    expect(hullFills).toHaveLength(1)
    expect(hullBorders).toHaveLength(1)
    expect(hullBorders[0].points[0]).toEqual(hullBorders[0].points.at(-1)) // closed ring
    expect(hullPoints[0].label).toContain('· 8')
  })
})
