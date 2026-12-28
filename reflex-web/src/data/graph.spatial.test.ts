/* graph.ts spatial index — nodesInBounds over the Flatbush R-tree.
 * gpu-graph and the snapshot loader are mocked so loadGraph runs on a
 * tiny fixture. Keys are sequential per the matchesBinaryGraph contract
 * (node.key === String(index)) enforced at loadGraph boot. */

import { beforeAll, describe, expect, it, vi } from 'vitest'

const nodes = [
  { key: '0', x: 0, y: 0, size: 1, color: '#fff', label: 'a', rawLabel: 'a', group: 'G' },
  { key: '1', x: 10, y: 0, size: 1, color: '#fff', label: 'b', rawLabel: 'b', group: 'G' },
  { key: '2', x: 20, y: 5, size: 1, color: '#fff', label: 'c', rawLabel: 'c', group: 'G' },
]

const graphJson = {
  meta: { artifactId: 'art-test' },
  nodes,
  edges: [],
}

const base = {
  nodeCount: nodes.length,
  edgeCount: 0,
  ids: new Uint32Array([0, 1, 2]),
  positions: new Float32Array([0, 0, 10, 0, 20, 5]),
  edges: new Uint32Array(0),
}

vi.mock('@lodge-labs/gpu-graph', () => ({
  decodeGraph: () => base,
}))

vi.mock('./snapshotCache', () => ({
  loadSnapshot: async () => ({
    ggraphBytes: new ArrayBuffer(8),
    graphJson,
  }),
  bustSnapshotCache: async () => {},
}))

describe('nodesInBounds', () => {
  it('returns [] before the graph loads', async () => {
    const { nodesInBounds } = await import('./graph')
    expect(nodesInBounds(-1e9, -1e9, 1e9, 1e9)).toEqual([])
  })

  describe('after loadGraph', () => {
    let nodesInBounds: typeof import('./graph').nodesInBounds

    beforeAll(async () => {
      const g = await import('./graph')
      await g.loadGraph()
      nodesInBounds = g.nodesInBounds
    })

    it('world-size bounds return every node index', () => {
      expect(nodesInBounds(-1e9, -1e9, 1e9, 1e9).sort((a, b) => a - b)).toEqual([0, 1, 2])
    })

    it('a tight rect returns only the enclosed node', () => {
      expect(nodesInBounds(5, -1, 15, 1)).toEqual([1])
    })

    it('boundary-touching boxes are included', () => {
      // node 1 sits exactly at x=10 — a zero-width query on it hits
      expect(nodesInBounds(10, -1, 10, 1)).toContain(1)
    })

    it('empty regions return []', () => {
      expect(nodesInBounds(100, 100, 200, 200)).toEqual([])
    })
  })
})
