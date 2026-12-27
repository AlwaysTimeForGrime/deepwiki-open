/* Dexie database — the single typed persistence layer for reflex-web.
 *
 * `snapshots` holds graph payloads: multi-MB .ggraph ArrayBuffers plus
 * their graph.json metadata, keyed by artifact so metadata queries never
 * pull geometry buffers. `kv` holds every small JSON value (prefs,
 * phrases, perspectives, query history, saved queries, cache pointers)
 * behind the synchronous ls.ts facade. */

import Dexie, { type Table } from 'dexie'

import type { GraphFile } from './types'

export interface SnapshotRow {
  key: string
  ggraph: ArrayBuffer
  graph: GraphFile
  etag?: string
  lastModified?: string
  savedAt: number
  bytes: number
}

export interface KvRow {
  key: string
  value: unknown
}

export const db = new Dexie('reflex_web') as Dexie & {
  snapshots: Table<SnapshotRow, string>
  kv: Table<KvRow, string>
}

db.version(1).stores({
  snapshots: 'key',
  kv: 'key',
})
