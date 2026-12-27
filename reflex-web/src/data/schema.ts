/* Schema snapshot — computed once from the loaded graph metadata.
 * Labels are node `group`s, edge types are `relType`s, and property
 * keys are the non-layout fields carried on each node (metrics and
 * analytics columns). Feeds the Schema panel and cypher autocomplete. */

import { GROUPS, GROUP_COUNT, meta, RELTYPES } from './graph'
import type { MetaNode } from '../core/types'

export interface SchemaLabel {
  name: string
  count: number
  /** top property keys seen on nodes of this label */
  props: string[]
}
export interface SchemaRel {
  name: string
  count: number
}
export interface SchemaSnapshot {
  labels: SchemaLabel[]
  rels: SchemaRel[]
  /** union of all known property keys, most common first */
  allProps: string[]
}

// fields every node carries for rendering — not queryable properties
const FIXED_KEYS = new Set([
  'key',
  'nodeKey',
  'x',
  'y',
  'size',
  'color',
  'label',
  'rawLabel',
  'group',
  'path',
])

const PROP_CAP = 10

let cached: SchemaSnapshot | null = null

export function schemaSnapshot(): SchemaSnapshot {
  if (cached) return cached

  const relCounts = new Map<string, number>()
  for (const e of meta.edges)
    relCounts.set(e.relType, (relCounts.get(e.relType) ?? 0) + 1)
  const rels = RELTYPES.map((name) => ({
    name,
    count: relCounts.get(name) ?? 0,
  })).sort((a, b) => b.count - a.count)

  // per-label property frequency
  const propFreq = new Map<string, Map<string, number>>()
  const allFreq = new Map<string, number>()
  for (const n of meta.nodes as MetaNode[]) {
    let m = propFreq.get(n.group)
    if (!m) propFreq.set(n.group, (m = new Map()))
    for (const k of Object.keys(n)) {
      if (FIXED_KEYS.has(k)) continue
      const v = n[k]
      if (
        typeof v !== 'number' &&
        typeof v !== 'string' &&
        typeof v !== 'boolean'
      )
        continue
      m.set(k, (m.get(k) ?? 0) + 1)
      allFreq.set(k, (allFreq.get(k) ?? 0) + 1)
    }
  }
  const top = (m: Map<string, number> | undefined, cap: number) =>
    [...(m ?? new Map<string, number>())]
      .sort((a, b) => b[1] - a[1])
      .slice(0, cap)
      .map(([k]) => k)

  const labels = GROUPS.map((name) => ({
    name,
    count: GROUP_COUNT.get(name) ?? 0,
    props: top(propFreq.get(name), PROP_CAP),
  })).sort((a, b) => b.count - a.count)

  cached = {
    labels,
    rels,
    allProps: top(allFreq, PROP_CAP * 2),
  }
  return cached
}
