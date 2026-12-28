/* ls.ts persistence facade — Dexie kv mirror + localStorage legacy
 * migration. db is mocked in-memory so these tests pin OUR logic
 * (hydration, import-forward, degraded fallback), not Dexie itself. */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { z } from 'zod'

const h = vi.hoisted(() => ({
  kv: new Map<string, unknown>(),
  putCalls: 0,
  failPut: false,
}))

vi.mock('./db', () => ({
  db: {
    kv: {
      toArray: async () => [...h.kv.entries()].map(([key, value]) => ({ key, value })),
      get: async (key: string) => (h.kv.has(key) ? { key, value: h.kv.get(key) } : undefined),
      put: async (row: { key: string; value: unknown }) => {
        h.putCalls++
        if (h.failPut) throw new Error('idb unavailable')
        h.kv.set(row.key, row.value)
      },
      delete: async (key: string) => {
        h.kv.delete(key)
      },
    },
    snapshots: {},
  },
}))

const schema = z.object({ n: z.number() })
const FALLBACK = { n: -1 }

function memStorage(): Storage {
  const m = new Map<string, string>()
  return {
    get length() {
      return m.size
    },
    clear: () => m.clear(),
    getItem: (k: string) => m.get(k) ?? null,
    key: (i: number) => [...m.keys()][i] ?? null,
    removeItem: (k: string) => void m.delete(k),
    setItem: (k: string, v: string) => void m.set(k, String(v)),
  } as Storage
}

async function freshLs() {
  vi.resetModules()
  return import('./ls')
}

beforeEach(() => {
  h.kv.clear()
  h.putCalls = 0
  h.failPut = false
  vi.stubGlobal('localStorage', memStorage())
})

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('lsGetSchema', () => {
  it('returns fallback when nothing is stored', async () => {
    const { lsGetSchema } = await freshLs()
    expect(lsGetSchema('k', schema, FALLBACK)).toEqual(FALLBACK)
  })

  it('imports a legacy localStorage value forward into Dexie and removes it', async () => {
    localStorage.setItem('k', JSON.stringify({ n: 42 }))
    const { lsGetSchema } = await freshLs()
    expect(lsGetSchema('k', schema, FALLBACK)).toEqual({ n: 42 })
    expect(localStorage.getItem('k')).toBeNull()
    expect(h.kv.get('k')).toEqual({ n: 42 })
    // second read comes from the memory mirror — no re-import
    const puts = h.putCalls
    expect(lsGetSchema('k', schema, FALLBACK)).toEqual({ n: 42 })
    expect(h.putCalls).toBe(puts)
  })

  it('returns fallback on corrupt localStorage JSON', async () => {
    localStorage.setItem('k', '{not json')
    const { lsGetSchema } = await freshLs()
    expect(lsGetSchema('k', schema, FALLBACK)).toEqual(FALLBACK)
  })

  it('returns fallback on schema mismatch but keeps the stored value', async () => {
    h.kv.set('k', { n: 'not a number' })
    const { lsReady, lsGetSchema } = await freshLs()
    await lsReady()
    expect(lsGetSchema('k', schema, FALLBACK)).toEqual(FALLBACK)
    expect(h.kv.get('k')).toEqual({ n: 'not a number' })
  })

  it('reads Dexie-hydrated values without touching localStorage', async () => {
    h.kv.set('k', { n: 7 })
    const { lsReady, lsGetSchema } = await freshLs()
    await lsReady()
    expect(lsGetSchema('k', schema, FALLBACK)).toEqual({ n: 7 })
  })
})

describe('lsSet', () => {
  it('writes the mirror + Dexie and clears any legacy localStorage shadow', async () => {
    localStorage.setItem('k', '{"n":1}')
    const { lsSet, lsGetSchema } = await freshLs()
    lsSet('k', { n: 9 })
    await Promise.resolve()
    expect(h.kv.get('k')).toEqual({ n: 9 })
    expect(localStorage.getItem('k')).toBeNull()
    expect(lsGetSchema('k', schema, FALLBACK)).toEqual({ n: 9 })
  })

  it('falls back to a localStorage shadow when the Dexie write fails', async () => {
    h.failPut = true
    const { lsSet } = await freshLs()
    lsSet('k', { n: 5 })
    await new Promise((r) => setTimeout(r, 0))
    expect(localStorage.getItem('k')).toBe(JSON.stringify({ n: 5 }))
  })
})

describe('lsGetMigratedSchema', () => {
  it('copies a legacy-key value forward on first hit', async () => {
    localStorage.setItem('old', JSON.stringify({ n: 3 }))
    const { lsGetMigratedSchema } = await freshLs()
    expect(lsGetMigratedSchema('new', 'old', schema, FALLBACK)).toEqual({ n: 3 })
    expect(h.kv.get('new')).toEqual({ n: 3 })
    expect(localStorage.getItem('old')).toBeNull()
  })

  it('prefers the new key over the legacy key', async () => {
    localStorage.setItem('old', JSON.stringify({ n: 1 }))
    h.kv.set('new', { n: 2 })
    const { lsReady, lsGetMigratedSchema } = await freshLs()
    await lsReady()
    expect(lsGetMigratedSchema('new', 'old', schema, FALLBACK)).toEqual({ n: 2 })
  })
})
