/* deepLink codec — encode/decode round-trips and rejection of
 * malformed hashes. The codec is the shareable-state contract: a drift
 * here silently breaks every shared link. graph.ts is mocked to just
 * the constants applyLink validates against. */

import { describe, expect, it, vi } from 'vitest'

vi.mock('./graph', () => ({
  artifactId: 'art-1',
  GROUPS: ['Class', 'Function'],
  RELTYPES: ['CALLS', 'IMPORTS'],
}))

import { decodeLink, encodeLink, type LinkState } from './deepLink'

describe('deepLink codec', () => {
  it('round-trips a full link state', () => {
    const s: LinkState = {
      v: 1,
      a: 'art-1',
      f: {
        g: ['Class'],
        r: ['CALLS'],
        cb: 'pagerank',
        sb: null,
        mt: null,
        rg: [0.1, 0.9],
      },
      d: { h: true, hub: false, shelf: true, iso: false, mm: true },
      q: 'MATCH (n) RETURN n',
      vw: 'table',
      sc: [1, 2, 3],
      hd: [4],
      pn: [5],
    }
    const hash = encodeLink(s)
    expect(hash.startsWith('#v1=')).toBe(true)
    expect(decodeLink(hash)).toEqual(s)
  })

  it('round-trips a minimal link', () => {
    const s: LinkState = { v: 1 }
    expect(decodeLink(encodeLink(s))).toEqual(s)
  })

  it('rejects non-#v1 hashes and malformed payloads', () => {
    expect(decodeLink('')).toBeNull()
    expect(decodeLink('#other=1')).toBeNull()
    expect(decodeLink('#v1=not-json')).toBeNull()
    expect(decodeLink('#v1=' + encodeURIComponent('{"vw":"bogus"}'))).toBeNull()
    expect(decodeLink('#v1=' + encodeURIComponent('42'))).toBeNull()
  })

  it('strips unknown fields via the schema', () => {
    const decoded = decodeLink(
      '#v1=' +
        encodeURIComponent(JSON.stringify({ v: 1, bogus: 'x', f: { g: ['Class'], extra: 1 } })),
    )
    expect(decoded).toEqual({ v: 1, f: { g: ['Class'] } })
  })
})
