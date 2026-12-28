/* SearchBar — the bottom search input + autocomplete dropdown.
 * Pattern queries ("group:Function label:parse"), client-side filtering,
 * service /search fast path on Enter, and result overlay pills with
 * greedy screen-space label placement. */

import { useState } from 'react'
import { Button } from '@astryxdesign/core/Button'

import { pushOverlay, showPointOverlay, viewerStats } from '../render/renderer'
import { landOnNode, visibleIndexForKey } from '../render/explore'
import { svcState, type QueryServiceClient } from '../data/service'
import { parseQuery, searchNodes, searchSuggestions } from '../data/searchCore'
import { loadPhrases } from '../data/library'
import { searchResponseSchema } from '../data/schemas'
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
    const pxPerUnit = Math.pow(2, viewerStats()?.zoom ?? 0)
    const minDist = 140 / pxPerUnit
    const labeled: { x: number; y: number }[] = []
    showPointOverlay(
      hits.map((n) => {
        let label: string | undefined
        const clear = labeled.every((p) => (p.x - n.x) ** 2 + (p.y - n.y) ** 2 >= minDist * minDist)
        if (clear && labeled.length < 24) {
          labeled.push({ x: n.x, y: n.y })
          label = n.label.length > 40 ? `${n.label.slice(0, 39)}…` : n.label
        }
        return {
          x: n.x,
          y: n.y,
          radiusPx: 4,
          color: [140, 255, 140, 220] as const,
          label,
        }
      }),
    )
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
      const unsupported = p.label !== undefined || p.path !== undefined || p.raw !== undefined
      if (!unsupported && (p.text.length > 0 || p.group)) {
        const params = new URLSearchParams({
          q: p.text.join(' '),
          limit: '25',
        })
        if (p.group) params.set('label', p.group)
        try {
          const j = await props.svc.get(searchResponseSchema, '/search', params)
          if (svcState === 'ok') {
            for (const result of j.results) {
              const index = visibleIndexForKey(result.nodeKey)
              if (index !== null) {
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
    let id = svcHit
    if (id === null) {
      const first = searchNodes(q)[0]
      id = first ? Number(first.key) : null
    }
    if (id !== null) landOnNode(id)
  }

  return (
    <>
      <input
        id="search"
        className={`w-full rounded-lg border bg-glass py-2 pl-3.5 pr-[78px] text-[13px] leading-[normal] text-ink outline-none backdrop-blur-[8px] focus:border-brand-line ${
          query.trim()
            ? 'border-brand focus:border-brand shadow-[0_0_0_1px_color-mix(in_srgb,var(--color-brand)_30%,transparent)]'
            : 'border-line-strong'
        }`}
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
      {!query && (
        <kbd
          id="search-kbd"
          className="pointer-events-none absolute top-1/2 right-3 -translate-y-1/2 rounded-[5px] border-line-strong border-x border-t border-b-2 bg-control px-[7px] py-0.5 text-[10px] leading-[normal] tracking-[0.04em] text-body select-none"
        >
          Ctrl K
        </kbd>
      )}
      <div
        id="suggest"
        className={`${suggestions.length || chips.length ? 'block' : 'hidden'} absolute top-[calc(100%+6px)] left-0 z-[4] max-h-[260px] w-full overflow-y-auto rounded-lg border border-line-strong bg-glass-opaque scrollbar-app`}
      >
        {chips.length > 0 && (
          <div className="chip-row flex flex-wrap gap-[5px] border-b border-line px-2.5 py-2">
            {chips.map((p) => (
              <Button
                key={p.id}
                label={p.label}
                variant="ghost"
                size="sm"
                onMouseDown={(e) => {
                  e.preventDefault()
                  setOpen(false)
                  props.drawerApi.applyEntry({
                    query: p.query,
                    params: { ...(p.params ?? {}) },
                  })
                  void props.drawerApi.run()
                }}
              />
            ))}
          </div>
        )}
        {suggestions.map((s) => {
          const slash = s.lastIndexOf('/')
          return (
            <div
              key={s}
              className="flex cursor-pointer px-3 py-[5px] text-[12px] leading-[normal] whitespace-nowrap text-ellipsis overflow-hidden text-body hover:bg-control-hover hover:text-ink"
              onMouseDown={(e) => {
                e.preventDefault()
                pick(s)
              }}
            >
              {slash > 0 && s.length - slash > 1 ? (
                <>
                  <span className="min-w-0 overflow-hidden text-ellipsis whitespace-nowrap text-body">
                    {s.slice(0, slash + 1)}
                  </span>
                  <span className="flex-none text-ink">{s.slice(slash + 1)}</span>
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
