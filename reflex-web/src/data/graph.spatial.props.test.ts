/* nodesInBounds — property test against brute force. Flatbush returns
 * slot indices mapped through nodeOrder; a random-rect sweep verifies
 * the index returns exactly the nodes whose points fall inside, with
 * boundary-inclusive semantics, for arbitrary node keys/order. */

import { beforeAll, describe, expect, it, vi } from 'vitest'
import fc from 'fast-check'

// deterministic LCG — fixture must be stable across runs
function lcg(seed: number) {
  let s = seed
  return () => (s = (s * 1664525 + 1013904223) >>> 0) / 2 ** 32
}
const rand = lcg(42)
const COUNT = 80
const nodes = Array.from({ length: COUNT }, (_, i) => ({
  // non-sequential keys prove the slot->index map isn't positional
  key: String((i * 37) % COUNT),
  x: Math.floor(rand() * 400),
  y: Math.floor(rand() * 400),
  size: 1,
  color: '#fff',
  label: `n${i}`,
  rawLabel: `n${i}`,
  group: 'G',
}))

const graphJson = { meta: { artifactId: 'art-props' }, nodes, edges: [] }
const base = {
  nodeCount: COUNT,
  edgeCount: 0,
  ids: new Uint32Array(COUNT),
  positions: new Float32Array(COUNT * 2),
  edges: new Uint32Array(0),
}

vi.mock('@lodge-labs/gpu-graph', () => ({ decodeGraph: () => base }))
vi.mock('./snapshotCache', () => ({
  loadSnapshot: async () => ({
    ggraphBytes: new ArrayBuffer(8),
    graphJson,
    source: 'network' as const,
  }),
}))

import { loadGraph, nodesInBounds } from './graph'

const rect = fc
  .tuple(
    fc.double({ min: -50, max: 450, noNaN: true }),
    fc.double({ min: -50, max: 450, noNaN: true }),
    fc.double({ min: 0, max: 500, noNaN: true }),
    fc.double({ min: 0, max: 500, noNaN: true }),
  )
  .map(([x, y, w, h]) => ({ minX: x, minY: y, maxX: x + w, maxY: y + h }))

// brute-force reference: point-in-rect, boundary inclusive (flatbush
// search intersects; point boxes make intersect == contains)
function expected(minX: number, minY: number, maxX: number, maxY: number): Set<number> {
  const out = new Set<number>()
  for (const n of nodes) {
    if (n.x >= minX && n.x <= maxX && n.y >= minY && n.y <= maxY) out.add(Number(n.key))
  }
  return out
}

describe('nodesInBounds (property)', () => {
  beforeAll(async () => {
    await loadGraph()
  })

  it('matches brute-force point-in-rect for arbitrary rectangles', () => {
    fc.assert(
      fc.property(rect, ({ minX, minY, maxX, maxY }) => {
        const got = new Set(nodesInBounds(minX, minY, maxX, maxY))
        expect(got).toEqual(expected(minX, minY, maxX, maxY))
      }),
      { numRuns: 300 },
    )
  })

  it('returns every node for a world-covering rect', () => {
    fc.assert(
      fc.property(fc.integer(), (seed) => {
        const r = lcg(seed)
        const minX = -r() * 1000
        const minY = -r() * 1000
        expect(nodesInBounds(minX, minY, 2000, 2000).length).toBe(COUNT)
      }),
      { numRuns: 50 },
    )
  })
})
