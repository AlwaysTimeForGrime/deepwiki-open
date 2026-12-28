/* @vitest-environment happy-dom */
/* Async invalidation races — expansionGen/pathGen exist so a stale
 * in-flight service response can never overwrite newer state. These
 * tests drive expandNeighbors with deferred promises and assert the
 * generation guard actually discards out-of-order resolutions. */

import { beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  svcState: 'ok' as 'checking' | 'ok' | 'down',
  getCalls: [] as { path: string; params: URLSearchParams }[],
}))

vi.mock('../data/service', async (importActual) => {
  const actual = await importActual<typeof import('../data/service')>()
  return {
    ...actual,
    get svcState() {
      return h.svcState
    },
    get svcErr() {
      return ''
    },
  }
})

vi.mock('sonner', () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}))

vi.mock('../data/graph', () => {
  const byIndex = new Map<number, Record<string, unknown>>()
  const nodeKeyToIndex = new Map<string, number>()
  for (let i = 0; i < 4; i++) {
    byIndex.set(i, { nodeKey: `k${i}`, group: 'A', x: i, y: 0, label: `n${i}` })
    nodeKeyToIndex.set(`k${i}`, i)
  }
  return {
    byIndex,
    nodeKeyToIndex,
    GRAPH_BOUNDS: { minX: 0, minY: 0, maxX: 10, maxY: 10 },
    RELTYPES: ['CALLS', 'IMPORTS'],
  }
})

vi.mock('../data/filters', () => ({
  adj: new Map<number, number[]>(),
  bfs: () => new Map<number, number>(),
  metricValue: () => null,
  nodeVisible: () => true,
}))

vi.mock('./renderer', () => ({
  graphInsets: () => ({ left: 296 }),
  pushOverlay: vi.fn(),
  rebuild: vi.fn(),
  sceneEdgesFrom: vi.fn(),
}))

vi.mock('../data/cypher', () => ({ nodeIdsForKeys: vi.fn(() => []) }))
vi.mock('../data/query-identity', () => ({ resolveServicePath: vi.fn() }))
vi.mock('../data/nodeInfo', () => ({ nodeInfo: () => '', nodeTip: () => '' }))

// explore.ts binds #graph/#tip at module scope — the DOM must exist
// before the dynamic import below.
document.body.innerHTML = '<div id="graph"></div><div id="tip"></div>'

let explore: typeof import('./explore')
let state: typeof import('../core/state')

function deferred<T>() {
  let resolve!: (v: T) => void
  let reject!: (e: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function payload(center: string, nodeKeys: string[]) {
  return {
    center,
    nodes: nodeKeys.map((k, i) => ({
      nodeKey: k,
      viz_x: i + 1,
      viz_y: i + 2,
      label: `lbl-${k}`,
    })),
    edges: [{ s: nodeKeys[0], t: nodeKeys[1], type: 'CALLS' }],
  }
}

beforeAll(async () => {
  explore = await import('./explore')
  state = await import('../core/state')
})

beforeEach(() => {
  h.svcState = 'ok'
  h.getCalls.length = 0
  state.cohortClear()
  state.setSelected(0)
  state.setPathEnd(null)
  explore.clearExpansion()
  state.filters.relTypes = new Set(['CALLS'])
})

describe('expandNeighbors generation guard', () => {
  it('discards a stale response that resolves after a newer expansion', async () => {
    const d1 = deferred<ReturnType<typeof payload>>()
    const d2 = deferred<ReturnType<typeof payload>>()
    const svc = {
      get: vi.fn().mockReturnValueOnce(d1.promise).mockReturnValueOnce(d2.promise),
      post: vi.fn(),
      ok: vi.fn(),
      fail: vi.fn(),
    }
    explore.initExplore({ svc: svc as never })

    const p1 = explore.expandNeighbors(1) // gen 1
    const p2 = explore.expandNeighbors(1) // gen 2 — invalidates p1

    d2.resolve(payload('k0', ['k1', 'k2']))
    await p2
    expect(state.expansion?.points).toHaveLength(2)
    expect(state.expansion?.points[0].x).toBe(1)

    d1.resolve(payload('k0', ['k3'])) // stale — must be dropped
    await p1
    expect(state.expansion?.points).toHaveLength(2) // unchanged
    expect(state.expansion?.points[0].x).toBe(1)
  })

  it('clearExpansion invalidates an in-flight request', async () => {
    const d = deferred<ReturnType<typeof payload>>()
    const svc = {
      get: vi.fn().mockReturnValue(d.promise),
      post: vi.fn(),
      ok: vi.fn(),
      fail: vi.fn(),
    }
    explore.initExplore({ svc: svc as never })

    const p = explore.expandNeighbors(1)
    explore.clearExpansion() // user cleared / new view — gen bumps
    d.resolve(payload('k0', ['k1']))
    await p
    expect(state.expansion).toBeNull()
  })

  it('no-ops while the service is not ok', async () => {
    h.svcState = 'down'
    const svc = { get: vi.fn(), post: vi.fn(), ok: vi.fn(), fail: vi.fn() }
    explore.initExplore({ svc: svc as never })
    await explore.expandNeighbors(1)
    expect(svc.get).not.toHaveBeenCalled()
    expect(state.expansion).toBeNull()
  })

  it('rejects a payload whose center does not match the request', async () => {
    const d = deferred<ReturnType<typeof payload>>()
    const svc = {
      get: vi.fn().mockReturnValue(d.promise),
      post: vi.fn(),
      ok: vi.fn(),
      fail: vi.fn(),
    }
    explore.initExplore({ svc: svc as never })

    const p = explore.expandNeighbors(1)
    d.resolve(payload('DIFFERENT_CENTER', ['k1']))
    await p
    expect(state.expansion).toBeNull()
  })
})
