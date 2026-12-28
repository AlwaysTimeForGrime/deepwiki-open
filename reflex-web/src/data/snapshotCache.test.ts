/* snapshotCache.ts — Dexie snapshot store + HEAD-validator freshness.
 * db and fetch are mocked: these tests pin the cache decision logic
 * (hit/miss/stale/clear), not IndexedDB or HTTP. */

import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { GraphFile } from '../core/types'
import type { SnapshotRow } from '../core/db'

const h = vi.hoisted(() => ({
  kv: new Map<string, unknown>(),
  snaps: new Map<string, SnapshotRow>(),
}))

vi.mock('../core/db', () => ({
  db: {
    kv: {
      get: async (key: string) => (h.kv.has(key) ? { key, value: h.kv.get(key) } : undefined),
      put: async (row: { key: string; value: unknown }) => {
        h.kv.set(row.key, row.value)
      },
      delete: async (key: string) => {
        h.kv.delete(key)
      },
    },
    snapshots: {
      get: async (key: string) => h.snaps.get(key),
      put: async (row: SnapshotRow) => {
        h.snaps.set(row.key, row)
      },
      clear: async () => h.snaps.clear(),
    },
  },
}))

const graphJson: GraphFile = { meta: { artifactId: 'art1' }, nodes: [], edges: [] }
const ggraphBytes = new Uint8Array([1, 2, 3]).buffer

function stubFetch(head: { etag?: string; lastModified?: string } | null) {
  const calls: string[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      calls.push(`${init?.method ?? 'GET'} ${url}`)
      if (init?.method === 'HEAD') {
        if (!head) return new Response(null, { status: 404 })
        const headers = new Headers()
        if (head.etag) headers.set('etag', head.etag)
        if (head.lastModified) headers.set('last-modified', head.lastModified)
        return new Response(null, { status: 200, headers })
      }
      if (url.endsWith('.ggraph')) return new Response(ggraphBytes.slice(0))
      return new Response(JSON.stringify(graphJson), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      })
    }),
  )
  return calls
}

async function fresh() {
  vi.resetModules()
  return import('./snapshotCache')
}

function seedCache(etag: string) {
  const key = 'graph:art1'
  h.snaps.set(key, {
    key,
    ggraph: new Uint8Array([9, 9, 9]).buffer,
    graph: graphJson,
    etag,
    lastModified: 'lm1',
    savedAt: 111,
    bytes: 1234,
  })
  h.kv.set('snapshot:latest', key)
}

beforeEach(() => {
  h.kv.clear()
  h.snaps.clear()
  vi.unstubAllGlobals()
})

describe('loadSnapshot', () => {
  it('miss → network fetch, write-behind populates snapshot + pointer', async () => {
    const calls = stubFetch({ etag: 'e1' })
    const { loadSnapshot, snapshotInfo } = await fresh()
    const r = await loadSnapshot()
    expect(r.source).toBe('network')
    expect(r.graphJson.meta?.artifactId).toBe('art1')
    expect(snapshotInfo.state).toBe('miss')
    await new Promise((res) => setTimeout(res, 0))
    expect(h.snaps.has('graph:art1')).toBe(true)
    expect(h.kv.get('snapshot:latest')).toBe('graph:art1')
    expect(calls.some((c) => c.includes('.ggraph'))).toBe(true)
  })

  it('hit → returns cached payload without fetching graph bodies', async () => {
    seedCache('e1')
    const calls = stubFetch({ etag: 'e1', lastModified: 'lm1' })
    const { loadSnapshot, snapshotInfo } = await fresh()
    const r = await loadSnapshot()
    expect(r.source).toBe('idb')
    expect(new Uint8Array(r.ggraphBytes)[0]).toBe(9) // cached bytes, not network
    expect(snapshotInfo.state).toBe('hit')
    expect(snapshotInfo.artifactId).toBe('art1')
    expect(calls.filter((c) => !c.startsWith('HEAD'))).toHaveLength(0)
  })

  it('stale etag → falls back to network', async () => {
    seedCache('old-etag')
    stubFetch({ etag: 'new-etag' })
    const { loadSnapshot, snapshotInfo } = await fresh()
    const r = await loadSnapshot()
    expect(r.source).toBe('network')
    expect(snapshotInfo.state).toBe('miss')
  })

  it('no validators on HEAD → cannot prove freshness → network', async () => {
    seedCache('e1')
    stubFetch({}) // 200 but no etag/last-modified
    const { loadSnapshot } = await fresh()
    const r = await loadSnapshot()
    expect(r.source).toBe('network')
  })

  it('HEAD failure → network', async () => {
    stubFetch(null)
    const { loadSnapshot } = await fresh()
    const r = await loadSnapshot()
    expect(r.source).toBe('network')
  })
})

describe('clearSnapshotCache', () => {
  it('clears snapshots store and latest pointer', async () => {
    seedCache('e1')
    stubFetch({ etag: 'e1' })
    const { clearSnapshotCache, snapshotInfo } = await fresh()
    await clearSnapshotCache()
    expect(h.snaps.size).toBe(0)
    expect(h.kv.has('snapshot:latest')).toBe(false)
    expect(snapshotInfo.state).toBe('cleared')
  })
})
