/* loadGraph pair-integrity paths — every loaded pair must pass
 * matchesBinaryGraph before it is trusted. The Workbox SW owns
 * persistence; on mismatch we bust the runtime cache and refetch once
 * (fresh), and a still-bad pair fails the boot loudly. */

import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  snaps: [] as unknown[],
  busts: 0,
}))

const goodNodes = [
  { key: '0', x: 0, y: 0, size: 1, color: '#fff', label: 'a', rawLabel: 'a', group: 'G' },
  { key: '1', x: 10, y: 0, size: 1, color: '#fff', label: 'b', rawLabel: 'b', group: 'G' },
]
const goodGraphJson = { meta: { artifactId: 'art-good' }, nodes: goodNodes, edges: [] }
const goodBase = {
  nodeCount: 2,
  edgeCount: 0,
  ids: new Uint32Array([0, 1]),
  positions: new Float32Array([0, 0, 10, 0]),
  edges: new Uint32Array(0),
}
// mismatched pair: metadata claims 2 nodes, binary decodes 1
const badBase = {
  ...goodBase,
  nodeCount: 1,
  ids: new Uint32Array([0]),
  positions: new Float32Array(2),
}

let decodeCalls = 0
vi.mock('@lodge-labs/gpu-graph', () => ({
  // first decode serves the corrupt pair, later decodes the good one
  decodeGraph: () => (++decodeCalls === 1 ? badBase : goodBase),
}))

vi.mock('./snapshotCache', () => ({
  loadSnapshot: vi.fn(async () => h.snaps.shift()),
  bustSnapshotCache: vi.fn(async () => {
    h.busts++
  }),
}))

const snap = (graphJson: unknown) => ({
  ggraphBytes: new ArrayBuffer(8),
  graphJson,
})

beforeEach(() => {
  h.snaps = []
  h.busts = 0
  decodeCalls = 0
  vi.clearAllMocks()
})

describe('loadGraph pair integrity', () => {
  it('mismatched pair → cache busted, fresh refetch, second pair trusted', async () => {
    h.snaps.push(snap(goodGraphJson), snap(goodGraphJson))
    const { loadGraph } = await import('./graph')
    const cache = await import('./snapshotCache')
    await loadGraph()
    expect(cache.loadSnapshot).toHaveBeenCalledTimes(2)
    expect(cache.loadSnapshot).toHaveBeenLastCalledWith(true)
    expect(cache.bustSnapshotCache).toHaveBeenCalledTimes(1)
  })

  it('both pairs mismatched → throws, cache already busted', async () => {
    const { loadGraph } = await import('./graph')
    const cache = await import('./snapshotCache')
    // an edge the binary doesn't have — meta.edges ≠ base.edgeCount on
    // every decode, so both attempts fail matchesBinaryGraph
    const badGraphJson = {
      ...goodGraphJson,
      edges: [{ source: '0', target: '1', relType: 'X' }],
    }
    h.snaps.push(snap(badGraphJson), snap(badGraphJson))
    await expect(loadGraph()).rejects.toThrow('does not match')
    expect(cache.bustSnapshotCache).toHaveBeenCalledTimes(1)
    expect(cache.loadSnapshot).toHaveBeenCalledTimes(2)
  })

  it('good pair → single load, no bust', async () => {
    decodeCalls = 1 // next decodeGraph() returns goodBase
    h.snaps.push(snap(goodGraphJson))
    const { loadGraph } = await import('./graph')
    const cache = await import('./snapshotCache')
    await loadGraph()
    expect(cache.loadSnapshot).toHaveBeenCalledTimes(1)
    expect(cache.loadSnapshot).toHaveBeenCalledWith()
    expect(cache.bustSnapshotCache).not.toHaveBeenCalled()
  })
})
