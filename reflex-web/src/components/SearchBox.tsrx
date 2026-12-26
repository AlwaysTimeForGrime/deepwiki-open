import { useMemo, useRef, useState } from 'react'
import type { ChangeEvent, KeyboardEvent } from 'react'
import Fuse from 'fuse.js'
import type { GraphNodeData } from '../graph/types'

const MAX_RESULTS = 8

export function SearchBox({
  nodes,
  onPick,
}: {
  nodes: GraphNodeData[]
  onPick: (key: string) => void
}) @{
  const [query, setQuery] = useState('')
  const [open, setOpen] = useState(false)
  const blurTimer = useRef<ReturnType<typeof setTimeout> | null>(null)

  const fuse = useMemo(
    () =>
      new Fuse(nodes, {
        keys: [
          { name: 'label', weight: 2 },
          { name: 'path', weight: 1 },
        ],
        threshold: 0.35,
        minMatchCharLength: 2,
        ignoreLocation: true,
      }),
    [nodes],
  )

  const results =
    query.trim().length >= 2
      ? fuse.search(query).slice(0, MAX_RESULTS).map((r) => r.item)
      : []

  const pick = (key: string) => {
    onPick(key)
    setQuery('')
    setOpen(false)
  }

  const onChange = (e: ChangeEvent<HTMLInputElement>) => {
    setQuery(e.target.value)
    setOpen(true)
  }

  const onKeyDown = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === 'Enter' && results.length > 0) pick(results[0].key)
    else if (e.key === 'Escape') {
      setQuery('')
      setOpen(false)
    }
  }

  const onFocus = () => {
    if (blurTimer.current) clearTimeout(blurTimer.current)
    setOpen(true)
  }

  const onBlur = () => {
    blurTimer.current = setTimeout(() => setOpen(false), 150)
  }

  <>
    <style>
      .searchbox {
        position: absolute;
        top: 8px;
        left: 50%;
        transform: translateX(-50%);
        width: 320px;
        z-index: 20;
      }
      .searchbox input {
        width: 100%;
        box-sizing: border-box;
        background: #1c1c1cd9;
        color: #eee;
        border: 1px solid #444;
        border-radius: 6px;
        font: 12px monospace;
        padding: 6px 10px;
        outline: none;
      }
      .searchbox input:focus {
        border-color: #7aa2f7;
      }
      .search-results {
        margin-top: 2px;
        background: #1c1c1ce6;
        border: 1px solid #333;
        border-radius: 6px;
        overflow: hidden;
      }
      .search-row {
        display: flex;
        align-items: center;
        gap: 6px;
        padding: 4px 9px;
        cursor: pointer;
        font: 11px monospace;
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }
      .search-row:hover {
        background: #2a3a55;
      }
      .search-dot {
        width: 8px;
        height: 8px;
        border-radius: 2px;
        flex-shrink: 0;
      }
      .search-name {
        color: #eee;
      }
      .search-path {
        color: #888;
        margin-left: auto;
        padding-left: 10px;
        overflow: hidden;
        text-overflow: ellipsis;
        direction: rtl;
      }
    </style>
    <div className="searchbox">
      <input
        type="text"
        id="symbol-search"
        name="symbol-search"
        autoComplete="off"
        placeholder="search symbols…"
        value={query}
        onChange={onChange}
        onKeyDown={onKeyDown}
        onFocus={onFocus}
        onBlur={onBlur}
      />
      @if (open && results.length > 0) {
        <div className="search-results">
          @for (const n of results; key n.key) {
            <div className="search-row" onMouseDown={() => pick(n.key)}>
              <span
                className="search-dot"
                style={{ background: n.color }}
              />
              <span className="search-name">{n.label}</span>
              <span className="search-path">{n.path}</span>
            </div>
          }
        </div>
      }
    </div>
  </>
}
