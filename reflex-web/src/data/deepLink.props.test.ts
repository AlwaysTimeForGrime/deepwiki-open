/* deepLink codec — property round-trip: decode(encode(s)) === s for
 * arbitrary schema-valid LinkState. This is the shareable-link
 * contract; a silent asymmetry breaks every shared URL. */

import { describe, expect, it, vi } from 'vitest'
import fc from 'fast-check'

vi.mock('./graph', () => ({
  artifactId: 'art-1',
  GROUPS: ['Class', 'Function'],
  RELTYPES: ['CALLS', 'IMPORTS'],
}))

import { decodeLink, encodeLink } from './deepLink'
import type { LinkState } from './deepLink'

const str = fc.string({ maxLength: 40 })
const strList = fc.array(str, { maxLength: 4 })
const numList = fc.array(fc.integer({ min: -1000, max: 1000 }), { maxLength: 6 })
const rg = fc.tuple(
  fc.double({ min: 0, max: 1, noNaN: true }),
  fc.double({ min: 0, max: 1, noNaN: true }),
)

const linkState: fc.Arbitrary<LinkState> = fc.record({
  v: fc.constant(1),
  a: fc.option(str, { nil: undefined }),
  f: fc.option(
    fc.record({
      g: fc.option(strList, { nil: undefined }),
      r: fc.option(strList, { nil: undefined }),
      cb: fc.option(str, { nil: null }),
      sb: fc.option(str, { nil: null }),
      mt: fc.option(str, { nil: null }),
      rg: fc.option(rg, { nil: null }),
    }),
    { nil: undefined },
  ),
  d: fc.option(
    fc.record({
      h: fc.option(fc.boolean(), { nil: undefined }),
      hub: fc.option(fc.boolean(), { nil: undefined }),
      shelf: fc.option(fc.boolean(), { nil: undefined }),
      iso: fc.option(fc.boolean(), { nil: undefined }),
      mm: fc.option(fc.boolean(), { nil: undefined }),
    }),
    { nil: undefined },
  ),
  q: fc.option(str, { nil: undefined }),
  vw: fc.option(fc.constantFrom('graph', 'table', 'json' as const), { nil: undefined }),
  sc: fc.option(numList, { nil: undefined }),
  hd: fc.option(numList, { nil: undefined }),
  pn: fc.option(numList, { nil: undefined }),
})

describe('deepLink codec (property)', () => {
  it('decode(encode(s)) round-trips arbitrary valid link states', () => {
    fc.assert(
      fc.property(linkState, (s) => {
        const hash = encodeLink(s)
        expect(hash.startsWith('#v1=')).toBe(true)
        expect(decodeLink(hash)).toEqual(s)
      }),
      { numRuns: 300 },
    )
  })

  it('encode output is always decodable (totality)', () => {
    fc.assert(
      fc.property(linkState, (s) => {
        expect(decodeLink(encodeLink(s))).not.toBeNull()
      }),
      { numRuns: 200 },
    )
  })
})
