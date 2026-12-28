/* Membership predicate matrix — nodeVisible/edgeVisible are the core
 * correctness surface: every filter, scene, and shelf decision funnels
 * through them. graph + state are mocked at the module boundary so the
 * real predicate logic runs against a controlled fixture. */

import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { MetaEdge, MetaNode } from '../core/types'

const h = vi.hoisted(() => ({
  flags: { showShelf: false, isolateScene: false, hubEdgesOnly: false },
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
}))

vi.mock('../core/state', () => ({
  filters: h.filters,
  scene: h.scene,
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
  byIndex: new Map<number, MetaNode>(),
  deg: {} as Record<number, number>,
}))

vi.mock('./graph', () => ({
  byIndex: g.byIndex,
  deg: g.deg,
  HUB_DEG: 10,
  islandX: 100,
  meta: { edges: h.edges },
}))

import * as filtersMod from './filters'
const { nodeVisible, edgeVisible, rebuildAdj, bfs } = filtersMod

function node(i: number, over: Partial<MetaNode> = {}): MetaNode {
  return {
    key: `k${i}`,
    x: i * 10, // all < islandX=100 unless overridden
    y: 0,
    size: 1,
    color: '#fff',
    label: `n${i}`,
    rawLabel: `n${i}`,
    group: 'A',
    ...over,
  }
}

function edge(s: number, t: number, relType = 'CALLS'): MetaEdge {
  return { key: `${s}-${t}`, source: String(s), target: String(t), size: 1, color: '#fff', relType }
}

beforeEach(() => {
  h.flags.showShelf = false
  h.flags.isolateScene = false
  h.flags.hubEdgesOnly = false
  h.filters.groups = new Set(['A'])
  h.filters.relTypes = new Set(['CALLS'])
  h.filters.metric = null
  h.filters.range = null
  h.scene.hidden.clear()
  h.scene.scene.clear()
  h.scene.pinned.clear()
  h.edges.length = 0
  g.byIndex.clear()
  for (const k of Object.keys(g.deg)) delete g.deg[Number(k)]
  for (let i = 0; i < 6; i++) g.byIndex.set(i, node(i))
})

describe('nodeVisible', () => {
  it('admits a plain in-group main-island node', () => {
    expect(nodeVisible(0)).toBe(true)
  })

  it('rejects nodes in scene.hidden', () => {
    h.scene.hidden.add(0)
    expect(nodeVisible(0)).toBe(false)
  })

  it('rejects unknown indices and groups outside filters.groups', () => {
    expect(nodeVisible(999)).toBe(false)
    g.byIndex.set(6, node(6, { group: 'B' }))
    expect(nodeVisible(6)).toBe(false)
    h.filters.groups.add('B')
    expect(nodeVisible(6)).toBe(true)
  })

  it('hides the shelf (x >= islandX) unless showShelf is on', () => {
    g.byIndex.set(6, node(6, { x: 150 }))
    expect(nodeVisible(6)).toBe(false)
    h.flags.showShelf = true
    expect(nodeVisible(6)).toBe(true)
  })

  it('isolateScene keeps only scene + pinned members while scene is non-empty', () => {
    h.flags.isolateScene = true
    h.scene.scene.add(0)
    h.scene.pinned.add(1)
    expect(nodeVisible(0)).toBe(true)
    expect(nodeVisible(1)).toBe(true) // pinned survives isolation
    expect(nodeVisible(2)).toBe(false)
    // empty scene is a no-op — can't blank the canvas
    h.scene.scene.clear()
    expect(nodeVisible(2)).toBe(true)
  })

  it('metric range admits only in-range numeric values; missing metric rejects', () => {
    g.byIndex.set(0, node(0, { pagerank: 0.5 }))
    g.byIndex.set(1, node(1, { pagerank: 0.1 }))
    // node 2 has no pagerank at all
    h.filters.metric = 'pagerank'
    h.filters.range = [0.2, 0.8]
    expect(nodeVisible(0)).toBe(true)
    expect(nodeVisible(1)).toBe(false)
    expect(nodeVisible(2)).toBe(false)
    // cleared range disables the predicate entirely
    h.filters.range = null
    expect(nodeVisible(1)).toBe(true)
    expect(nodeVisible(2)).toBe(true)
  })
})

describe('edgeVisible', () => {
  const e = edge(0, 1)

  it('rejects relTypes outside the filter set', () => {
    expect(edgeVisible(e)).toBe(true)
    expect(edgeVisible(edge(0, 1, 'UNKNOWN'))).toBe(false)
    h.filters.relTypes.clear()
    expect(edgeVisible(e)).toBe(false)
  })

  it('rejects edges with an invisible endpoint', () => {
    h.scene.hidden.add(1)
    expect(edgeVisible(e)).toBe(false)
  })

  it('hubEdgesOnly keeps edges touching a >= HUB_DEG node', () => {
    h.flags.hubEdgesOnly = true
    g.deg[0] = 3
    g.deg[1] = 4 // both leaves
    expect(edgeVisible(e)).toBe(false)
    g.deg[1] = 10 // target is a hub
    expect(edgeVisible(e)).toBe(true)
    h.flags.hubEdgesOnly = false
    g.deg[1] = 4
    expect(edgeVisible(e)).toBe(true)
  })
})

describe('rebuildAdj + bfs', () => {
  it('builds undirected filtered adjacency and BFS respects depth', () => {
    h.edges.push(edge(0, 1), edge(1, 2), edge(2, 3, 'UNKNOWN'))
    rebuildAdj()
    // UNKNOWN edge excluded by relTypes filter; 0↔1↔2 chain remains
    expect(filtersMod.adj.get(0)).toEqual([1])
    expect(filtersMod.adj.get(1)).toEqual([0, 2])
    expect(filtersMod.adj.get(2)).toEqual([1])
    expect(filtersMod.adj.get(3)).toBeUndefined()

    const dist = bfs(0, 2)
    expect(dist.get(0)).toBe(0)
    expect(dist.get(1)).toBe(1)
    expect(dist.get(2)).toBe(2)
    expect(dist.has(3)).toBe(false) // unreachable through filtered graph
  })
})
