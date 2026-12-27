/* Graph snapshot cache — Dexie-backed (core/db.ts `snapshots` store).
 *
 * Entries are keyed by artifact id (`graph:<artifactId>`) with a `latest`
 * pointer record in `kv`. Freshness is validated with a cheap HEAD
 * request on /graph.json (etag / last-modified) before trusting the
 * cached payload, so a regenerated graph falls back to the network
 * automatically. Writes are fire-and-forget after load so they never
 * block first paint. Every path is try/catch-guarded: no IDB (private
 * mode, old browser) or a failed HEAD simply means a normal network
 * load. */

import { db, type SnapshotRow } from '../core/db'
import type { GraphFile } from '../core/types'

const LATEST_KEY = 'snapshot:latest'

export interface SnapshotInfo {
  state: 'idle' | 'hit' | 'miss' | 'error' | 'cleared'
  source: 'idb' | 'network' | ''
  artifactId?: string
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

type CachedSnapshot = Omit<SnapshotRow, 'key'>

async function headValidators(): Promise<{
  etag?: string
  lastModified?: string
} | null> {
  try {
    const r = await fetch('/graph.json', { method: 'HEAD' })
    if (!r.ok) return null
    return {
      etag: r.headers.get('etag') ?? undefined,
      lastModified: r.headers.get('last-modified') ?? undefined,
    }
  } catch {
    return null
  }
}

function matches(cached: CachedSnapshot, head: { etag?: string; lastModified?: string }): boolean {
  // require at least one validator on both sides — no way to prove
  // freshness means take the network path
  if (!head.etag && !head.lastModified) return false
  if (head.etag && cached.etag !== head.etag) return false
  if (head.lastModified && cached.lastModified !== head.lastModified) return false
  return true
}

export interface LoadedSnapshot {
  ggraphBytes: ArrayBuffer
  graphJson: GraphFile
  source: 'idb' | 'network'
}

export async function loadSnapshot(): Promise<LoadedSnapshot> {
  snapshotInfo.state = 'idle'
  const head = await headValidators()
  if (head) {
    try {
      const pointer = (await db.kv.get(LATEST_KEY))?.value as string | undefined
      if (pointer) {
        const cached = await db.snapshots.get(pointer)
        if (cached && matches(cached, head)) {
          snapshotInfo.state = 'hit'
          snapshotInfo.source = 'idb'
          snapshotInfo.bytes = cached.bytes
          snapshotInfo.savedAt = cached.savedAt
          snapshotInfo.artifactId = pointer.slice('graph:'.length)
          return {
            ggraphBytes: cached.ggraph,
            graphJson: cached.graph,
            source: 'idb',
          }
        }
      }
    } catch {
      snapshotInfo.state = 'error'
    }
  }

  const [ggraphBytes, graphJson] = await Promise.all([
    fetch('/graph.ggraph').then((r) => r.arrayBuffer()),
    fetch('/graph.json').then((r) => r.json() as Promise<GraphFile>),
  ])
  snapshotInfo.state = 'miss'
  snapshotInfo.source = 'network'

  // write-behind: cache for next boot, never block first paint
  const artifactId = graphJson.meta?.artifactId
  if (artifactId && head) {
    const key = `graph:${artifactId}`
    const entry: CachedSnapshot = {
      ggraph: ggraphBytes,
      graph: graphJson,
      etag: head.etag,
      lastModified: head.lastModified,
      savedAt: Date.now(),
      bytes: ggraphBytes.byteLength + JSON.stringify(graphJson).length,
    }
    void db.snapshots
      .put({ key, ...entry })
      .then(() => db.kv.put({ key: LATEST_KEY, value: key }))
      .then(() => {
        snapshotInfo.bytes = entry.bytes
        snapshotInfo.savedAt = entry.savedAt
      })
      .catch(() => {})
  }
  return { ggraphBytes, graphJson, source: 'network' }
}

export async function clearSnapshotCache(): Promise<void> {
  try {
    await db.snapshots.clear()
    await db.kv.delete(LATEST_KEY)
    snapshotInfo.state = 'cleared'
    snapshotInfo.source = ''
    snapshotInfo.bytes = 0
    snapshotInfo.savedAt = 0
    snapshotInfo.artifactId = undefined
  } catch {
    snapshotInfo.state = 'error'
  }
}
