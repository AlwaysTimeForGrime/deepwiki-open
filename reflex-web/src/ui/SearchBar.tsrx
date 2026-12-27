/* SearchBar — the bottom search input + autocomplete dropdown.
 * Pattern queries ("group:Function label:parse"), client-side filtering,
 * service /search fast path on Enter, and result overlay pills with
 * greedy screen-space label placement. */

import { useState } from 'react'

import { byIndex, nodeKeyToIndex } from '../data/graph'
import { nodeVisible } from '../data/filters'
import { pushOverlay } from '../render/renderer'
import { selectNode } from '../render/explore'
import { viewer } from '../core/state'
import { svcState, type QueryServiceClient } from '../data/service'
import { parseQuery, searchNodes, searchSuggestions } from '../data/searchCore'
import { loadPhrases } from '../data/library'
import type { CypherDrawerApi } from '../data/cypher'

export interface SearchBarProps {
  svc: QueryServiceClient
  drawerApi: CypherDrawerApi
}

export function SearchBar(props: SearchBarProps) {
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const suggestions = open && query.trim() ? searchSuggestions(query) : []
  // empty input → phrase quick-pick chips instead of text suggestions
  const chips = open && !query.trim() ? loadPhrases().slice(0, 8) : []

  function applyInput(value: string) {
    setQuery(value)
    setOpen(true)
    const q = value.trim()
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
  }

  function pick(s: string) {
    const tokens = query.split(/\s+/)
    tokens[tokens.length - 1] = s
    const value = tokens.join(' ')
    setQuery(value)
    setOpen(false)
    applyInput(value)
  }

  async function onEnter() {
    setOpen(false)
    const q = query.trim()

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
          const j = await props.svc.get<{ results: { nodeKey: string }[] }>(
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
          props.svc.fail(e)
          svcHit = null
        }
      }
    }

    if (query.trim() !== q) return
    const hit = svcHit !== null ? byIndex.get(svcHit) : searchNodes(q)[0]
    if (hit && viewer) {
      const id = Number(hit.key)
      const n = byIndex.get(id)!
      viewer.setView({ x: n.x, y: n.y, zoom: Math.max(viewer.stats().zoom, 8) })
      selectNode(id)
    }
  }

  return (
    <>
      <input
        id="search"
        className={query.trim() ? 'active' : undefined}
        title={
          query.trim()
            ? 'live filter active — clear to return to idle'
            : 'search or Ctrl+K commands…'
        }
        placeholder="Search or Ctrl+K commands…"
        autoComplete="off"
        value={query}
        onFocus={() => setOpen(true)}
        onChange={(e) => applyInput(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            setOpen(false)
            return
          }
          if (e.key === 'Enter') void onEnter()
        }}
        onBlur={() => setOpen(false)}
      />
      {!query && <kbd id="search-kbd">Ctrl K</kbd>}
      <div
        id="suggest"
        style={{
          display: suggestions.length || chips.length ? 'block' : 'none',
        }}
      >
        {chips.length > 0 && (
          <div className="chip-row">
            {chips.map((p) => (
              <button
                key={p.id}
                type="button"
                className="chip"
                onMouseDown={(e) => {
                  e.preventDefault()
                  setOpen(false)
                  props.drawerApi.applyEntry({
                    query: p.query,
                    params: { ...(p.params ?? {}) },
                  })
                  void props.drawerApi.run()
                }}
              >
                {p.label}
              </button>
            ))}
          </div>
        )}
        {suggestions.map((s) => {
          const slash = s.lastIndexOf('/')
          return (
            <div
              key={s}
              onMouseDown={(e) => {
                e.preventDefault()
                pick(s)
              }}
            >
              {slash > 0 && s.length - slash > 1 ? (
                <>
                  <span className="sdir">{s.slice(0, slash + 1)}</span>
                  <span className="sbase">{s.slice(slash + 1)}</span>
                </>
              ) : (
                s
              )}
            </div>
          )
        })}
      </div>
    </>
  )
}
