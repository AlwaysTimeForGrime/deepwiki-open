/* snapshotCache.ts — page-side shim over the Workbox runtime cache.
 * fetch and the Cache Storage API are mocked: these tests pin the
 * fetch ordering, telemetry, and cache-eviction behavior, not HTTP
 * or Service Worker internals (those belong to Workbox). */

import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { GraphFile } from '../core/types'

const graphJson: GraphFile = { meta: { artifactId: 'art1' }, nodes: [], edges: [] }
const ggraphBytes = new Uint8Array([1, 2, 3]).buffer

const h = vi.hoisted(() => ({
  cacheNames: [] as string[],
  deleted: [] as string[],
}))

function stubFetch(fail = false) {
  const calls: { method: string; url: string; cache?: string }[] = []
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
      calls.push({ method: init?.method ?? 'GET', url, cache: init?.cache })
      if (fail) return new Response(null, { status: 500 })
      if (url.endsWith('.ggraph')) {
        return new Response(ggraphBytes.slice(0), {
          status: 200,
          headers: { 'content-length': '3' },
        })
      }
      return new Response(JSON.stringify(graphJson), {
        status: 200,
        headers: { 'content-length': '42', 'content-type': 'application/json' },
      })
    }),
  )
  return calls
}

async function fresh() {
  vi.resetModules()
  return import('./snapshotCache')
}

beforeEach(() => {
  h.cacheNames = []
  h.deleted = []
  vi.unstubAllGlobals()
})

function stubCaches() {
  vi.stubGlobal('caches', {
    keys: async () => h.cacheNames,
    open: async (name: string) => ({
      delete: async (url: string) => {
        h.deleted.push(`${name}:${url}`)
        return true
      },
    }),
  })
}

describe('loadSnapshot', () => {
  it('fetches manifest then payload and reports ready/sw telemetry', async () => {
    const calls = stubFetch()
    const { loadSnapshot, snapshotInfo } = await fresh()
    const r = await loadSnapshot()
    expect(r.graphJson.meta?.artifactId).toBe('art1')
    expect(new Uint8Array(r.ggraphBytes)).toEqual(new Uint8Array([1, 2, 3]))
    expect(calls.map((c) => c.url)).toEqual(['/graph.json', '/graph.ggraph'])
    expect(snapshotInfo.state).toBe('ready')
    expect(snapshotInfo.source).toBe('sw')
    expect(snapshotInfo.bytes).toBe(3 + 42 + 3)
    expect(snapshotInfo.savedAt).toBeGreaterThan(0)
  })

  it('fresh=true bypasses HTTP cache on both fetches', async () => {
    const calls = stubFetch()
    const { loadSnapshot } = await fresh()
    await loadSnapshot(true)
    expect(calls.every((c) => c.cache === 'reload')).toBe(true)
  })

  it('HTTP failure → error state and a thrown boot error', async () => {
    stubFetch(true)
    const { loadSnapshot, snapshotInfo } = await fresh()
    await expect(loadSnapshot()).rejects.toThrow('graph.json')
    expect(snapshotInfo.state).toBe('error')
  })
})

describe('bustSnapshotCache', () => {
  it('deletes both graph URLs from every cache bucket', async () => {
    stubFetch()
    h.cacheNames = ['graph-snapshot', 'workbox-precache-v2']
    stubCaches()
    const { bustSnapshotCache, snapshotInfo } = await fresh()
    await bustSnapshotCache()
    expect(h.deleted).toEqual([
      'graph-snapshot:/graph.json',
      'graph-snapshot:/graph.ggraph',
      'workbox-precache-v2:/graph.json',
      'workbox-precache-v2:/graph.ggraph',
    ])
    expect(snapshotInfo.state).toBe('cleared')
  })

  it('no caches API → silent no-op', async () => {
    stubFetch()
    vi.stubGlobal('caches', undefined)
    const { bustSnapshotCache } = await fresh()
    await expect(bustSnapshotCache()).resolves.toBeUndefined()
  })
})

describe('clearSnapshotCache', () => {
  it('evicts the pair and reports cleared', async () => {
    stubFetch()
    h.cacheNames = ['graph-snapshot']
    stubCaches()
    const { clearSnapshotCache, snapshotInfo } = await fresh()
    await clearSnapshotCache()
    expect(h.deleted).toContain('graph-snapshot:/graph.json')
    expect(snapshotInfo.state).toBe('cleared')
  })
})
