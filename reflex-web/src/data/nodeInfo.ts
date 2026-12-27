/* Node info formatting — pure text builders shared by the imperative
 * hover tip (explore.ts) and the React NodeInfo panel. */

import { byIndex, meta, METRICS, shorten } from './graph'
import { adj, edgeVisible } from './filters'
import type { MetaNode } from '../core/types'

export function nodeInfo(id: number, compact = false): string {
  const n = byIndex.get(id)
  if (!n) return `#${id}`
  // rawLabel is a 3-line blob: "Label name\nC:/abs/path:line\nmetric=… …" —
  // take the head + location lines only (path root stripped), then append
  // our own rounded metrics so nothing prints twice. Compact mode (the
  // inspector panel) drops the name — the title already shows it — and
  // the location line, which the panel renders separately.
  const lines = (n.rawLabel ?? n.label).split('\n')
  let headRaw = lines[0] ?? n.label
  if (compact && n.label && headRaw.endsWith(` ${n.label}`))
    headRaw = headRaw.slice(0, headRaw.length - n.label.length - 1)
  const head = shorten(headRaw)
  const loc = compact ? '' : shorten(lines[1] ?? n.path ?? '')
  const METRIC_SET = new Set(METRICS)
  const metrics = Object.entries(n)
    .filter(
      ([k, v]) =>
        typeof v === 'number' &&
        !['x', 'y', 'size'].includes(k) &&
        METRIC_SET.has(k),
    )
    .map(([k, v]) => {
      const num = v as number
      return `${k}=${Number.isInteger(num) ? num : Number(num.toPrecision(4))}`
    })
    .join(' ')
  return [head, loc, metrics].filter(Boolean).join('\n')
}

/** Minimal hover card — head + location only, no metric dump. Used when
 *  the inspector is open and already owns the full property list. */
export function nodeTip(id: number): string {
  const n = byIndex.get(id)
  if (!n) return `#${id}`
  const lines = (n.rawLabel ?? n.label).split('\n')
  const head = shorten(lines[0] ?? n.label)
  const loc = shorten(lines[1] ?? n.path ?? '')
  return [head, loc].filter(Boolean).join('\n')
}

/** "N neighbors" / "N visible / M neighbors (K hidden by filters)". */
export function neighborText(id: number): string {
  // adj lists can hold parallel-edge duplicates — count distinct neighbors
  const nb = new Set(adj.get(id) ?? []).size
  // adj respects display filters — count unfiltered neighbors too so a
  // filtered-out leaf doesn't read as "0 neighbors"
  const seen = new Set<number>()
  for (const e of meta.edges) {
    const s = Number(e.source)
    const t = Number(e.target)
    if (s === id) seen.add(t)
    else if (t === id) seen.add(s)
  }
  const total = seen.size
  return nb === total
    ? `${nb} neighbors`
    : `${nb} visible / ${total} neighbors (${total - nb} hidden by filters)`
}

function rawLocation(n: MetaNode): {
  path?: string
  line?: number
} {
  const loc = (n.rawLabel ?? n.label).split('\n')[1] ?? n.path ?? ''
  const m = /^(.*?):(\d+)$/.exec(loc.trim())
  if (m) return { path: m[1], line: Number(m[2]) }
  return { path: loc || n.path }
}

/* Module nodes carry no location line — their rawLabel is just
 * "Module a.b.c". Recover the file path by suffix-matching the dotted
 * name against every other node's location path
 * ("a.b.c" -> "a/b/c.py"), longest tail first. Index is rebuilt when the
 * loaded graph changes (meta identity). */
let locIndexMeta: unknown = null
let locPaths: string[] = []

function locationPaths(): string[] {
  if (locIndexMeta === meta) return locPaths
  locIndexMeta = meta
  locPaths = []
  for (const n of byIndex.values()) {
    const p = rawLocation(n).path
    if (p) locPaths.push(p.replace(/\\/g, '/'))
  }
  return locPaths
}

function modulePath(n: MetaNode): string | undefined {
  if (n.group !== 'Module') return undefined
  const segs = n.label.split('.')
  const paths = locationPaths()
  for (let k = segs.length; k >= 1; k--) {
    const tail = segs.slice(-k).join('/') + '.py'
    const hit = paths.find((p) => p === tail || p.endsWith(`/${tail}`))
    if (hit) return hit
  }
  return undefined
}

/** Absolute path + optional trailing :line from rawLabel's location line
 *  (falls back to n.path, then to a dotted-name -> file suffix match for
 *  Modules). Windows drive letters are safe — only a trailing :<digits>
 *  is treated as a line number. */
export function nodeLocation(n: MetaNode): {
  path?: string
  line?: number
} {
  const loc = rawLocation(n)
  if (loc.path) return loc
  const mp = modulePath(n)
  return mp ? { path: mp } : loc
}

export interface NeighborRef {
  id: number
  rel: string
  label: string
}

/** Directional neighbor lists for the inspector: `out` = edges where the
 *  node is source, `in` = where it's target (rel types vary, so the UI
 *  labels them generically). Filtered to currently visible nodes. */
export function inOutNeighbors(id: number): {
  into: NeighborRef[]
  out: NeighborRef[]
} {
  const into = new Map<number, string>()
  const out = new Map<number, string>()
  for (const e of meta.edges) {
    // edgeVisible covers rel-type filters, hub-edge mode, and both
    // endpoints' node visibility — same predicate adj/neighborText use,
    // so the jump list never contradicts the "N visible" count
    if (!edgeVisible(e)) continue
    const s = Number(e.source)
    const t = Number(e.target)
    if (s === id && t !== id && !out.has(t)) out.set(t, e.relType)
    else if (t === id && s !== id && !into.has(s)) into.set(s, e.relType)
  }
  const ref = ([nid, rel]: [number, string]): NeighborRef => ({
    id: nid,
    rel,
    label: byIndex.get(nid)?.label ?? `#${nid}`,
  })
  return {
    into: [...into.entries()].map(ref),
    out: [...out.entries()].map(ref),
  }
}
