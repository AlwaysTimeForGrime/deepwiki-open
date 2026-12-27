/* Cypher workbench — pure helpers shared by the CypherDrawer.tsrx
 * component and the imperative explore controller. No DOM, no store. */

import type { SceneMode } from '../core/scene'
import type { MetaNode } from '../core/types'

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

export interface AcItem {
  /** text inserted in place of [start,end) */
  insert: string
  kind: 'label' | 'rel' | 'prop'
  /** muted right-side hint (e.g. label population) */
  detail?: string
}
export interface AcContext {
  start: number
  end: number
  items: AcItem[]
}

function escapeRe(s: string): string {
  return s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

/** Detect a cypher autocomplete trigger at the cursor and return the
 * replacement range + filtered candidates. Pure — schema is passed in. */
export function cypherContext(
  query: string,
  pos: number,
  schema: {
    labels: { name: string; count: number; props: string[] }[]
    rels: { name: string; count: number }[]
    allProps: string[]
  },
): AcContext | null {
  const before = query.slice(0, pos)
  const lower = (s: string) => s.toLowerCase()
  const matchPrefix = (name: string, partial: string) =>
    lower(name).startsWith(lower(partial))

  // relationship type: [ : partial  — checked first, it also ends in ':'
  const relBare = /\[\s*:\s*$/.test(before)
  const relM = before.match(/\[\s*:\s*([A-Za-z_]\w*)$/)
  if (relBare || relM) {
    const partial = relM?.[1] ?? ''
    return {
      start: pos - partial.length,
      end: pos,
      items: schema.rels
        .filter((r) => matchPrefix(r.name, partial))
        .slice(0, 12)
        .map((r) => ({ insert: r.name, kind: 'rel' as const })),
    }
  }

  // property: var.partial — scope to the var's label when inferable
  const propM = before.match(/([A-Za-z_]\w*)\s*\.\s*([A-Za-z_]\w*)?$/)
  if (propM) {
    const vari = propM[1]
    const partial = propM[2] ?? ''
    const lm = new RegExp(`\\b${escapeRe(vari)}\\s*:\\s*([A-Za-z_]\\w*)`).exec(
      query,
    )
    const label = lm?.[1]
    const pool =
      schema.labels.find((l) => l.name === label)?.props ?? schema.allProps
    return {
      start: pos - partial.length,
      end: pos,
      items: pool
        .filter((p) => matchPrefix(p, partial))
        .slice(0, 12)
        .map((p) => ({ insert: p, kind: 'prop' as const })),
    }
  }

  // node label: :partial — only inside an unmatched '(' pattern
  const labM = before.match(/:\s*([A-Za-z_]\w*)$/)
  const labBare = /:\s*$/.test(before)
  if (labM || labBare) {
    const partial = labM?.[1] ?? ''
    const colonIdx = before.lastIndexOf(':')
    const prefix = before.slice(0, colonIdx)
    if (prefix.lastIndexOf('(') <= prefix.lastIndexOf(')')) return null
    return {
      start: pos - partial.length,
      end: pos,
      items: schema.labels
        .filter((l) => matchPrefix(l.name, partial))
        .slice(0, 12)
        .map((l) => ({
          insert: l.name,
          kind: 'label' as const,
          detail: String(l.count),
        })),
    }
  }
  return null
}

export interface CypherDrawerApi {
  /** Load a query + params into the editor (history/saved/phrase entry). */
  applyEntry(entry: { query: string; params: Record<string, unknown> }): void
  /** Execute the editor's current query against POST /cypher. */
  run(): Promise<void>
  /** Current editor query + result view, for deep-link writes. */
  getLinkState(): { query: string; view: ResultView }
  /** Switch the result pane without running a query. */
  setResultView(view: ResultView): void
  /** Insert text at the textarea cursor and focus it (schema clicks). */
  insertCypher(text: string): void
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
