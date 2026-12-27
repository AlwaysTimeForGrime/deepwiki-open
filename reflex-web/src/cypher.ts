/* Cypher workbench — pure helpers shared by the CypherDrawer.tsrx
 * component and the imperative explore controller. No DOM, no store. */

import type { SceneMode } from './scene'
import type { MetaNode } from './types'

export interface QueryErrorLike extends Error {
  status: number
  code?: string
}

export interface EdgeWire {
  s: string
  t: string
  type: string
}

export interface CypherResponse {
  columns: string[]
  rows: unknown[][]
  nodeKeys: string[]
  edgeKeys: EdgeWire[]
  elapsedMs: number
  truncated: boolean
  truncatedBy: 'rows' | 'bytes' | 'both' | null
}

export interface HistoryEntry {
  query: string
  params: Record<string, unknown>
  ts: number
}
export interface SavedQuery {
  name: string
  query: string
  params: Record<string, unknown>
}

export const SCENE_MODES: { value: SceneMode; label: string }[] = [
  { value: 'replace', label: 'Replace scene' },
  { value: 'add', label: 'Add to scene' },
  { value: 'intersect', label: 'Intersect' },
  { value: 'subtract', label: 'Subtract' },
  { value: 'highlight', label: 'Highlight only' },
  { value: 'off', label: 'Off (table only)' },
]

export type ResultView = 'graph' | 'table' | 'json'

export interface CypherDrawerApi {
  /** Load a query + params into the editor (history/saved/phrase entry). */
  applyEntry(entry: { query: string; params: Record<string, unknown> }): void
  /** Execute the editor's current query against POST /cypher. */
  run(): Promise<void>
  /** Current editor query + result view, for deep-link writes. */
  getLinkState(): { query: string; view: ResultView }
  /** Switch the result pane without running a query. */
  setResultView(view: ResultView): void
}

export const LS = {
  history: 'reflex.viewer.cypherHistory.v1',
  saved: 'reflex.viewer.savedQueries.v1',
} as const

export const LS_LEGACY = {
  history: 'reflex.spike.cypherHistory.v1',
  saved: 'reflex.spike.savedQueries.v1',
} as const

/** nodeKeys → canvas indices, dropping keys absent from this graph. */
export function nodeIdsForKeys(
  keys: string[],
  nodeKeyToIndex: Map<string, number>,
): number[] {
  return keys
    .map((k) => nodeKeyToIndex.get(k))
    .filter((i): i is number => i !== undefined)
}

// every nodeKey a result cell references — mirrors SnapshotCypher._cell:
// node → its key, edge → both endpoints, path → every hop, and lists/maps
// recurse so RETURN [n1, n2] or RETURN {a: n} light up too
export function cellNodeKeys(v: unknown): string[] {
  if (v === null || typeof v !== 'object') return []
  if (Array.isArray(v)) return v.flatMap(cellNodeKeys)
  const o = v as Record<string, unknown>
  if (typeof o.node === 'string') return [o.node]
  if (typeof o.edge === 'string') return [String(o.s), String(o.t)]
  if (o.path && typeof o.path === 'object') {
    const p = o.path as { nodes?: unknown[]; relationships?: unknown[] }
    return [...(p.nodes ?? []), ...(p.relationships ?? [])].flatMap(
      cellNodeKeys,
    )
  }
  return Object.values(o).flatMap(cellNodeKeys)
}

/** Recursively JSON.parse string values that hold serialized JSON
 * (service cells like `"node": "[\"Function\",\"name\"]"`). Only strings
 * starting with `{`/`[` are attempted, so plain scalars keep their type. */
export function deepParseJson<T>(v: T): T {
  if (typeof v === 'string') {
    const t = v.trim()
    if (t.startsWith('{') || t.startsWith('[')) {
      try {
        return deepParseJson(JSON.parse(t))
      } catch {
        return v
      }
    }
    return v
  }
  if (Array.isArray(v)) return v.map(deepParseJson) as T
  if (v !== null && typeof v === 'object') {
    const o: Record<string, unknown> = {}
    for (const [k, val] of Object.entries(v)) o[k] = deepParseJson(val)
    return o as T
  }
  return v
}

export function cellInfo(
  v: unknown,
  nodeKeyToIndex: Map<string, number>,
  byIndex: Map<number, MetaNode>,
): { text: string; nodeKey?: string } {
  if (v === null || v === undefined) return { text: '∅' }
  if (Array.isArray(v)) return { text: JSON.stringify(v).slice(0, 120) }
  if (typeof v === 'object') {
    const o = v as Record<string, unknown>
    if (typeof o.node === 'string') {
      return { text: String(o.label ?? o.node).slice(0, 60), nodeKey: o.node }
    }
    if (typeof o.edge === 'string') {
      const s = nodeKeyToIndex.get(String(o.s))
      const t = nodeKeyToIndex.get(String(o.t))
      const sl = s !== undefined ? byIndex.get(s)?.label : undefined
      const tl = t !== undefined ? byIndex.get(t)?.label : undefined
      return {
        text: `${o.edge} ${sl ?? '…'} → ${tl ?? '…'}`.slice(0, 80),
      }
    }
    if (o.path && typeof o.path === 'object') {
      const p = o.path as { nodes?: { label?: unknown }[] }
      const nodes = p.nodes ?? []
      const first = nodes[0]?.label
      const last = nodes[nodes.length - 1]?.label
      return {
        text: `${first ?? '?'} → ${last ?? '?'} (${Math.max(0, nodes.length - 1)} hops)`,
      }
    }
    if (o.truncated === true) return { text: '…' }
    return { text: JSON.stringify(v).slice(0, 120) }
  }
  return { text: String(v).slice(0, 120) }
}
