/* Persisted-state helpers — synchronous facade over the Dexie `kv`
 * store (core/db.ts). Reads validate through zod; storage failures and
 * schema mismatches are non-fatal for a dev tool (the fallback wins,
 * same as a corrupt entry always has).
 *
 * lsReady() hydrates an in-memory mirror from Dexie; viewer.ts awaits
 * it before mounting so useState initializers see persisted values.
 * localStorage remains only as a legacy import source and a degraded-
 * environment fallback (private mode, no IndexedDB). */

import type { z } from 'zod'

import { db } from './db'

const mem = new Map<string, unknown>()
let ready: Promise<void> | null = null

export function lsReady(): Promise<void> {
  ready ??= db.kv
    .toArray()
    .then((rows) => {
      for (const r of rows) {
        // legacy `snapshot:*` pointer rows (pre-Service-Worker cache)
        // are not prefs and must not enter the synchronous mirror
        if (!r.key.startsWith('snapshot:')) mem.set(r.key, r.value)
      }
    })
    .catch(() => {
      /* IDB unavailable — memory mirror stays empty, fallbacks rule */
    })
  return ready
}

function legacyImport(key: string): unknown {
  try {
    const raw = localStorage.getItem(key)
    if (raw === null) return undefined
    const v = JSON.parse(raw) as unknown
    mem.set(key, v)
    void db.kv.put({ key, value: v }).catch(() => {})
    localStorage.removeItem(key)
    return v
  } catch {
    return undefined
  }
}

export function lsGetSchema<S extends z.ZodType>(
  key: string,
  schema: S,
  fallback: z.infer<S>,
): z.infer<S> {
  let raw = mem.get(key)
  if (raw === undefined) raw = legacyImport(key)
  if (raw === undefined) return fallback
  const parsed = schema.safeParse(raw)
  return parsed.success ? parsed.data : fallback
}

export function lsSet(key: string, value: unknown) {
  mem.set(key, value)
  void db.kv.put({ key, value }).catch(() => {
    /* IDB unavailable — keep the legacy shadow so reloads don't lose it */
    try {
      localStorage.setItem(key, JSON.stringify(value))
    } catch {
      /* storage full or unavailable */
    }
  })
  try {
    localStorage.removeItem(key)
  } catch {
    /* ignore */
  }
}

/* Read `key`, falling back to a legacy key's value (copied forward on
 * first hit) — used once to migrate reflex.spike.* storage to
 * reflex.viewer.*. */
export function lsGetMigratedSchema<S extends z.ZodType>(
  key: string,
  legacy: string,
  schema: S,
  fallback: z.infer<S>,
): z.infer<S> {
  const item = schema.nullable()
  const v = lsGetSchema(key, item, null)
  if (v !== null) return v
  const old = lsGetSchema(legacy, item, null)
  if (old !== null) {
    lsSet(key, old)
    return old
  }
  return fallback
}
