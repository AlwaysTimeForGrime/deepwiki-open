/* Dexie database — the single typed persistence layer for reflex-web.
 *
 * `kv` holds every small JSON value (prefs, phrases, perspectives,
 * query history, saved queries) behind the synchronous ls.ts facade.
 * Graph snapshots no longer live here: the Workbox service worker
 * (vite-plugin-pwa) runtime-caches /graph.json + /graph.ggraph in Cache
 * Storage — see data/snapshotCache.ts. Version 2 drops the legacy
 * `snapshots` table and its `snapshot:latest` pointer. */

import Dexie, { type Table } from 'dexie'

export interface KvRow {
  key: string
  value: unknown
}

export const db = new Dexie('reflex_web') as Dexie & {
  kv: Table<KvRow, string>
}

db.version(1).stores({
  snapshots: 'key',
  kv: 'key',
})

// v2: graph snapshots moved to the Workbox service worker's Cache
// Storage — drop the Dexie table and its data.
db.version(2).stores({
  kv: 'key',
})
