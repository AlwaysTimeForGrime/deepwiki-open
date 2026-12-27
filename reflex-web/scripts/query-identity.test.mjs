import assert from 'node:assert/strict'
import { test } from 'node:test'
import { resolveServicePath } from '../src/data/query-identity.ts'

void test('resolve service identities to dense indices in both endpoint positions', () => {
  const dense = new Map([
    ['z', 2],
    ['a', 0],
    ['b', 1],
  ])
  assert.deepEqual(resolveServicePath(['z', 'a', 'b'], dense, 2, 1), [2, 0, 1])
  assert.equal(resolveServicePath(['a', 'z', 'b'], dense, 2, 1), null)
})

void test('reject the whole path when an intermediate node is absent', () => {
  const dense = new Map([
    ['z', 2],
    ['b', 1],
  ])
  assert.equal(resolveServicePath(['z', 'missing', 'b'], dense, 2, 1), null)
  assert.equal(resolveServicePath([], dense, 2, 1), null)
})
