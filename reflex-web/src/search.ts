/* Search view — GoF View for the #search/#suggest widgets.
 * Pattern queries ("group:Function label:parse"), client-side filtering,
 * autocomplete dropdown, service /search fast path, and result overlay
 * pills with greedy screen-space label placement. */

import { byIndex, GROUPS, meta, nodeKeyToIndex, shorten } from './graph'
import { nodeVisible } from './filters'
import { pushOverlay } from './renderer'
import { selectNode } from './explore'
import { viewer } from './state'
import { svcState, type QueryServiceClient } from './service'
import type { MetaNode } from './types'

const search = document.getElementById('search') as HTMLInputElement
const suggest = document.getElementById('suggest') as HTMLDivElement

export interface SearchDeps {
  svc: QueryServiceClient
}

let deps: SearchDeps

export function initSearch(d: SearchDeps) {
  deps = d
}

/* ---- pattern queries: "group:Function label:parse path:reflex" ---- */

function parseQuery(q: string) {
  const pred: {
    group?: string
    label?: string
    path?: string
    raw?: string
    text: string[]
  } = { text: [] }
  for (const tok of q.toLowerCase().split(/\s+/)) {
    const m = /^(group|label|path|raw):(.*)$/.exec(tok)
    if (m) pred[m[1] as 'group' | 'label' | 'path' | 'raw'] = m[2]
    else pred.text.push(tok)
  }
  return pred
}

function searchNodes(q: string): MetaNode[] {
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

/* ---- autocomplete ---- */

const SEARCH_KEYS = ['group:', 'label:', 'path:', 'raw:'] as const

// Chunk labels are full paths — strip the common root wherever a suggestion
// value would show one, and keep completions substring-searchable.
function searchSuggestions(q: string): string[] {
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

function renderSuggestions(q: string) {
  if (!suggest) return
  const items = q.trim() ? searchSuggestions(q) : []
  suggest.innerHTML = ''
  if (!items.length) {
    suggest.style.display = 'none'
    return
  }
  for (const s of items) {
    const d = document.createElement('div')
    // path-like completions: muted ellipsized dir + always-visible basename
    const slash = s.lastIndexOf('/')
    if (slash > 0 && s.length - slash > 1) {
      const dir = document.createElement('span')
      dir.className = 'sdir'
      dir.textContent = s.slice(0, slash + 1)
      const base = document.createElement('span')
      base.className = 'sbase'
      base.textContent = s.slice(slash + 1)
      d.append(dir, base)
    } else {
      d.textContent = s
    }
    d.addEventListener('mousedown', (e) => {
      e.preventDefault()
      const tokens = search.value.split(/\s+/)
      tokens[tokens.length - 1] = s
      search.value = tokens.join(' ')
      suggest.style.display = 'none'
      search.dispatchEvent(new Event('input'))
    })
    suggest.append(d)
  }
  suggest.style.display = 'block'
}

search.addEventListener('input', () => {
  renderSuggestions(search.value)
  const q = search.value.trim()
  if (!q) {
    // restore selection overlay if any
    pushOverlay()
    return
  }
  const hits = searchNodes(q).slice(0, 80)
  // Greedy screen-space label placement: hits in the same file disk stack at
  // identical positions, so require ~140px of separation at the current zoom
  // before granting a pill. Layout distance = px / pxPerUnit.
  const pxPerUnit = Math.pow(2, viewer?.stats().zoom ?? 0)
  const minDist = 140 / pxPerUnit
  const labeled: { x: number; y: number }[] = []
  viewer?.setOverlay({
    points: hits.map((n) => {
      let label: string | undefined
      const clear = labeled.every(
        (p) => (p.x - n.x) ** 2 + (p.y - n.y) ** 2 >= minDist * minDist,
      )
      if (clear && labeled.length < 24) {
        labeled.push({ x: n.x, y: n.y })
        label =
          n.label.length > 40 ? `${n.label.slice(0, 39)}…` : n.label
      }
      return {
        x: n.x,
        y: n.y,
        radiusPx: 4,
        color: [140, 255, 140, 220] as const,
        label,
      }
    }),
  })
})

search.addEventListener('keydown', async (e) => {
  if (e.key === 'Escape') {
    if (suggest) suggest.style.display = 'none'
    return
  }
  if (e.key !== 'Enter') return
  if (suggest) suggest.style.display = 'none'
  const q = search.value.trim()

  // Service path: bare terms and group: only — the service searches
  // name/path/signature and filters labels(n); label:/path:/raw: prefixes
  // are client-side fields it doesn't know.
  let svcHit: number | null = null
  if (svcState === 'ok' && q) {
    const p = parseQuery(q)
    const unsupported =
      p.label !== undefined || p.path !== undefined || p.raw !== undefined
    if (!unsupported && (p.text.length > 0 || p.group)) {
      const params = new URLSearchParams({
        q: p.text.join(' '),
        limit: '25',
      })
      if (p.group) params.set('label', p.group)
      try {
        const j = await deps.svc.get<{ results: { nodeKey: string }[] }>(
          '/search',
          params,
        )
        if (svcState === 'ok') {
          for (const result of j.results) {
            const index = nodeKeyToIndex.get(result.nodeKey)
            if (index !== undefined && nodeVisible(index)) {
              svcHit = index
              break
            }
          }
        }
      } catch (e) {
        deps.svc.fail(e)
        svcHit = null
      }
    }
  }

  if (search.value.trim() !== q) return
  const hit = svcHit !== null ? byIndex.get(svcHit) : searchNodes(q)[0]
  if (hit && viewer) {
    const id = Number(hit.key)
    const n = byIndex.get(id)!
    viewer.setView({ x: n.x, y: n.y, zoom: Math.max(viewer.stats().zoom, 8) })
    selectNode(id)
  }
})
