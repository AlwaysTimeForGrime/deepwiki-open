/* Search core — pure query parsing, client-side node matching, and
 * autocomplete suggestions. No DOM, no service calls; the SearchBar.tsrx
 * component and its overlay/service handlers live in the component. */

import { GROUPS, meta, shorten } from './graph'
import { nodeVisible } from './filters'
import type { MetaNode } from '../core/types'

export interface SearchPred {
  group?: string
  label?: string
  path?: string
  raw?: string
  text: string[]
}

export function parseQuery(q: string): SearchPred {
  const pred: SearchPred = { text: [] }
  for (const tok of q.toLowerCase().split(/\s+/)) {
    const m = /^(group|label|path|raw):(.*)$/.exec(tok)
    if (m) pred[m[1] as 'group' | 'label' | 'path' | 'raw'] = m[2]
    else pred.text.push(tok)
  }
  return pred
}

export function searchNodes(q: string): MetaNode[] {
  const p = parseQuery(q)
  return meta.nodes.filter((n) => {
    if (!nodeVisible(Number(n.key))) return false
    if (p.group && n.group.toLowerCase() !== p.group) return false
    if (p.label && !n.label.toLowerCase().includes(p.label)) return false
    if (p.path && !(n.path ?? '').toLowerCase().includes(p.path))
      return false
    if (p.raw && !n.rawLabel.toLowerCase().includes(p.raw)) return false
    return p.text.every(
      (t) =>
        n.label.toLowerCase().includes(t) ||
        n.rawLabel.toLowerCase().includes(t) ||
        (n.path ?? '').toLowerCase().includes(t),
    )
  })
}

const SEARCH_KEYS = ['group:', 'label:', 'path:', 'raw:'] as const

// Chunk labels are full paths — strip the common root wherever a suggestion
// value would show one, and keep completions substring-searchable.
export function searchSuggestions(q: string): string[] {
  const tokens = q.split(/\s+/)
  const cur = tokens[tokens.length - 1] ?? ''
  const out: string[] = []
  const m = /^(group|label|path|raw):(.*)$/.exec(cur)
  if (m) {
    const key = m[1]
    const val = m[2].toLowerCase()
    const head = cur.slice(0, cur.length - m[2].length)
    if (key === 'group') {
      for (const g of GROUPS)
        if (g.toLowerCase().startsWith(val)) out.push(head + g)
    } else {
      const field =
        key === 'path' ? 'path' : key === 'raw' ? 'rawLabel' : 'label'
      const seen = new Set<string>()
      for (const n of meta.nodes) {
        const v = shorten(String(n[field] ?? ''))
        if (v && v.toLowerCase().includes(val) && !seen.has(v)) {
          seen.add(v)
          out.push(head + v)
          if (out.length >= 8) break
        }
      }
    }
  } else {
    for (const p of SEARCH_KEYS) if (p.startsWith(cur)) out.push(p)
    const seen = new Set<string>()
    for (const n of meta.nodes) {
      const label = shorten(n.label)
      if (
        (n.label.toLowerCase().includes(cur) ||
          n.rawLabel.toLowerCase().includes(cur)) &&
        !seen.has(label)
      ) {
        seen.add(label)
        out.push(label)
        if (out.length >= 14) break
      }
    }
  }
  return out.slice(0, 10)
}
