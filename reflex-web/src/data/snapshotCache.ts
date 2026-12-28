/* Graph snapshot loading — the Workbox service worker installed by
 * vite-plugin-pwa runtime-caches /graph.json + /graph.ggraph with a
 * NetworkFirst strategy: every boot revalidates over the network, an
 * unreachable service falls back to Cache Storage, and Workbox
 * expiration evicts stale entries. This module is the page-side shim:
 * it fetches the pair manifest-first, reports telemetry for DebugStats,
 * and can evict the SW cache entries when pair integrity fails. */

import type { GraphFile } from '../core/types'

export interface SnapshotInfo {
  state: 'idle' | 'ready' | 'error' | 'cleared'
  source: 'sw' | ''
  bytes: number
  savedAt: number
}

// live binding — DebugStats polls this; not store state (telemetry)
export const snapshotInfo: SnapshotInfo = {
  state: 'idle',
  source: '',
  bytes: 0,
  savedAt: 0,
}

export interface LoadedSnapshot {
  ggraphBytes: ArrayBuffer
  graphJson: GraphFile
}

const GRAPH_URLS = ['/graph.json', '/graph.ggraph'] as const

async function get(url: string, fresh = false): Promise<Response> {
  const r = await fetch(url, fresh ? { cache: 'reload' } : undefined)
  if (!r.ok) throw new Error(`${url} → ${r.status}`)
  return r
}

/* Manifest-then-payload: graph.json carries the artifact identity, the
 * .ggraph binary is the geometry. Sequential fetch keeps the window
 * where a mid-regeneration pair can be assembled minimal — the same
 * ordering CDNs use. `fresh` bypasses HTTP cache on retry after a
 * poisoned cache entry was evicted. */
export async function loadSnapshot(fresh = false): Promise<LoadedSnapshot> {
  snapshotInfo.state = 'idle'
  try {
    const graphJsonRes = await get('/graph.json', fresh)
    const graphJson = (await graphJsonRes.json()) as GraphFile
    const ggraphRes = await get('/graph.ggraph', fresh)
    const ggraphBytes = await ggraphRes.arrayBuffer()
    const bytes =
      ggraphBytes.byteLength +
      Number(graphJsonRes.headers.get('content-length') ?? 0) +
      Number(ggraphRes.headers.get('content-length') ?? 0)
    snapshotInfo.state = 'ready'
    snapshotInfo.source = 'sw'
    snapshotInfo.bytes = bytes || ggraphBytes.byteLength
    snapshotInfo.savedAt = Date.now()
    return { ggraphBytes, graphJson }
  } catch {
    snapshotInfo.state = 'error'
    throw new Error('failed to load graph.json / graph.ggraph')
  }
}

/* Evict the runtime-cached graph pair from every Cache Storage bucket —
 * used when matchesBinaryGraph() proves the served pair inconsistent,
 * so a poisoned entry can't be served again. The SW's own cache and
 * the page share the same Cache Storage, so this works page-side. */
export async function bustSnapshotCache(): Promise<void> {
  try {
    const keys = await caches.keys()
    await Promise.all(
      keys.map((name) =>
        caches.open(name).then((cache) => Promise.all(GRAPH_URLS.map((url) => cache.delete(url)))),
      ),
    )
    snapshotInfo.state = 'cleared'
    snapshotInfo.source = ''
    snapshotInfo.bytes = 0
    snapshotInfo.savedAt = 0
  } catch {
    /* Cache Storage unavailable — refetch still goes network-first */
  }
}

export async function clearSnapshotCache(): Promise<void> {
  await bustSnapshotCache()
}
