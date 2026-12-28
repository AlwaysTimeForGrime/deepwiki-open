import { describe, expect, it } from 'vitest'

import { resolveServicePath } from './query-identity'

describe('resolveServicePath', () => {
  it('resolves service identities to dense indices in both endpoint positions', () => {
    const dense = new Map([
      ['z', 2],
      ['a', 0],
      ['b', 1],
    ])
    expect(resolveServicePath(['z', 'a', 'b'], dense, 2, 1)).toEqual([2, 0, 1])
    expect(resolveServicePath(['a', 'z', 'b'], dense, 2, 1)).toBeNull()
  })

  it('rejects the whole path when an intermediate node is absent', () => {
    const dense = new Map([
      ['z', 2],
      ['b', 1],
    ])
    expect(resolveServicePath(['z', 'missing', 'b'], dense, 2, 1)).toBeNull()
    expect(resolveServicePath([], dense, 2, 1)).toBeNull()
  })
})
