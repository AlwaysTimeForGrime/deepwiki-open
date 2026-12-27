/* Node info formatting — pure text builders shared by the imperative
 * hover tip (explore.ts) and the React NodeInfo panel. */

import { byIndex, meta, METRICS, shorten } from './graph'
import { adj } from './filters'

export function nodeInfo(id: number): string {
  const n = byIndex.get(id)
  if (!n) return `#${id}`
  // rawLabel is a 3-line blob: "Label name\nC:/abs/path:line\nmetric=… …" —
  // take the head + location lines only (path root stripped), then append
  // our own rounded metrics so nothing prints twice
  const lines = (n.rawLabel ?? n.label).split('\n')
  const head = shorten(lines[0] ?? n.label)
  const loc = shorten(lines[1] ?? n.path ?? '')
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
