import { describe, expect, it, vi } from 'vitest'

import {
  type BridgeStorage,
  normalizeBridgeUrl,
  openInIde,
  resolveIdeBridgeUrl,
  vscodeUriFor,
} from './ideBridge'

function memoryStorage(): BridgeStorage {
  const map = new Map<string, string>()
  return {
    getItem: (key) => map.get(key) ?? null,
    setItem: (key, value) => {
      map.set(key, value)
    },
  }
}

describe('ideBridge', () => {
  it('validates loopback bridge URLs strictly and remembers ?ideBridge across navigation', () => {
    expect(normalizeBridgeUrl('http://127.0.0.1:54321/')).toBe('http://127.0.0.1:54321')
    expect(normalizeBridgeUrl('http://localhost:9000')).toBe('http://localhost:9000')
    expect(normalizeBridgeUrl('https://evil.example:443')).toBeNull()
    expect(normalizeBridgeUrl('http://192.168.1.5:5000')).toBeNull()

    const store = memoryStorage()
    expect(resolveIdeBridgeUrl('?ideBridge=http://127.0.0.1:51234', store)).toBe(
      'http://127.0.0.1:51234',
    )
    expect(resolveIdeBridgeUrl('', store)).toBe('http://127.0.0.1:51234')
    expect(vscodeUriFor({ path: 'src/mod.py', line: 12 })).toBe('vscode://file/src/mod.py:12')
  })

  it('POSTs /open to the loopback bridge and falls back cleanly on error or absence', async () => {
    const fallback = vi.fn()
    const okFetch = vi.fn(async () => new Response(JSON.stringify({ ok: true }), { status: 200 }))
    const mode = await openInIde(
      { path: 'pkg/mod.py', line: 7 },
      { bridgeUrl: 'http://127.0.0.1:55000', fetchImpl: okFetch, openFallback: fallback },
    )
    expect(mode).toBe('bridge')
    expect(okFetch).toHaveBeenCalledWith('http://127.0.0.1:55000/open', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ path: 'pkg/mod.py', line: 7 }),
    })
    expect(fallback).not.toHaveBeenCalled()

    const failFetch = vi.fn(async () => new Response('boom', { status: 500 }))
    const fallbackMode = await openInIde(
      { path: 'pkg/mod.py', line: 7 },
      { bridgeUrl: 'http://127.0.0.1:55000', fetchImpl: failFetch, openFallback: fallback },
    )
    expect(fallbackMode).toBe('uri')
    expect(fallback).toHaveBeenCalledWith('vscode://file/pkg/mod.py:7')
  })
})
