/* CmdPalette — Ctrl+K command palette. Lists phrases (run cypher),
 * perspectives (apply saved view), presets, scene actions, and expand;
 * fuzzy-substring filtered, keyboard navigable, Esc/click-outside to
 * dismiss. Command data is read fresh from the library on each open. */

import { Fragment, useEffect, useMemo, useRef, useState } from 'react'

import { canRedo, canUndo, redo, undo } from '../core/state'
import type { CypherDrawerApi } from '../data/cypher'
import {
  loadPhrases,
  loadPerspectives,
  PRESET_QUERIES,
  type Perspective,
  type Phrase,
} from '../data/library'
import { PRESET_NAMES, SCENE_BTNS, type ViewerPanelApi } from './ViewerPanel.tsrx'

export interface CmdPaletteProps {
  drawerApi: CypherDrawerApi
  panelApi: { current: ViewerPanelApi | null }
  sceneAction: (kind: string) => void
  expandNeighbors: () => Promise<void> | void
}

interface Command {
  id: string
  group: string
  label: string
  hint?: string
  run: () => void
}

/* section headers group the flat command list — commands are built in
 * an order that keeps each section contiguous */
const SECTION_OF: Record<string, string> = {
  query: 'Queries',
  phrase: 'Queries',
  perspective: 'Navigation',
  preset: 'Actions',
  scene: 'Actions',
  action: 'Actions',
}
const GROUP_LABEL: Record<string, string> = {
  query: 'Preset',
  phrase: 'Phrase',
  perspective: 'View',
  preset: 'Filter',
  scene: 'Scene',
  action: 'Action',
}

export function CmdPalette(props: CmdPaletteProps) {
  const [open, setOpen] = useState(false)
  const [q, setQ] = useState('')
  const [sel, setSel] = useState(0)
  const inputRef = useRef<HTMLInputElement | null>(null)
  const listRef = useRef<HTMLDivElement | null>(null)

  const commands = useMemo<Command[]>(() => {
    if (!open) return []
    const out: Command[] = []
    for (const p of PRESET_QUERIES) {
      out.push({
        id: `query:${p.id}`,
        group: 'query',
        label: p.label,
        hint: 'preset · run cypher',
        run: () => {
          props.drawerApi.applyEntry({ query: p.query, params: {} })
          void props.drawerApi.run()
        },
      })
    }
    for (const p of loadPhrases() as Phrase[]) {
      out.push({
        id: `phrase:${p.id}`,
        group: 'phrase',
        label: p.label,
        hint: 'run query',
        run: () => {
          props.drawerApi.applyEntry({
            query: p.query,
            params: { ...(p.params ?? {}) },
          })
          void props.drawerApi.run()
        },
      })
    }
    for (const p of loadPerspectives() as Perspective[]) {
      out.push({
        id: `view:${p.name}`,
        group: 'perspective',
        label: p.name,
        hint: 'apply saved view',
        run: () => props.panelApi.current?.applyPerspective(p),
      })
    }
    for (const name of PRESET_NAMES) {
      out.push({
        id: `preset:${name}`,
        group: 'preset',
        label: name,
        hint: 'filter preset',
        run: () => props.panelApi.current?.applyPreset(name),
      })
    }
    for (const [id, label, title] of SCENE_BTNS) {
      out.push({
        id: `scene:${id}`,
        group: 'scene',
        label,
        hint: title,
        run: () => props.sceneAction(id.slice(3)),
      })
    }
    out.push({
      id: 'expand',
      group: 'action',
      label: 'Expand neighbors',
      hint: 'service /expand on selection or cohort',
      run: () => void props.expandNeighbors(),
    })
    if (canUndo()) {
      out.push({
        id: 'action:undo',
        group: 'action',
        label: 'Undo',
        hint: 'revert last filter/selection change',
        run: () => {
          undo()
        },
      })
    }
    if (canRedo()) {
      out.push({
        id: 'action:redo',
        group: 'action',
        label: 'Redo',
        hint: 'reapply undone change',
        run: () => {
          redo()
        },
      })
    }
    return out
  }, [open, props])

  const filtered = useMemo(() => {
    const needle = q.trim().toLowerCase()
    if (!needle) return commands
    return commands.filter(
      (c) =>
        c.label.toLowerCase().includes(needle) ||
        c.group.includes(needle) ||
        (c.hint ?? '').toLowerCase().includes(needle),
    )
  }, [commands, q])

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault()
        setOpen((o) => !o)
        setQ('')
        setSel(0)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  useEffect(() => {
    if (open) inputRef.current?.focus()
  }, [open])

  useEffect(() => setSel(0), [q])

  // keep the keyboard-selected row inside the scrollable list
  useEffect(() => {
    listRef.current
      ?.querySelector('.pal-item.sel')
      ?.scrollIntoView({ block: 'nearest', inline: 'nearest' })
  }, [sel, filtered])

  function run(cmd: Command | undefined) {
    if (!cmd) return
    setOpen(false)
    setQ('')
    cmd.run()
  }

  if (!open) return null

  return (
    <div
      id="palette-overlay"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) setOpen(false)
      }}
    >
      <div id="palette">
        <input
          ref={inputRef}
          placeholder="Type a command…"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') setOpen(false)
            else if (e.key === 'ArrowDown') {
              e.preventDefault()
              setSel((s) => Math.min(s + 1, filtered.length - 1))
            } else if (e.key === 'ArrowUp') {
              e.preventDefault()
              setSel((s) => Math.max(s - 1, 0))
            } else if (e.key === 'Enter') {
              e.preventDefault()
              run(filtered[sel])
            }
          }}
        />
        <div id="palette-list" ref={listRef}>
          {filtered.map((c, i) => {
            const sect = SECTION_OF[c.group] ?? c.group
            const prevSect =
              i > 0 ? (SECTION_OF[filtered[i - 1].group] ?? filtered[i - 1].group) : null
            return (
              <Fragment key={c.id}>
                {sect !== prevSect && <div className="pal-sect">{sect}</div>}
                <div
                  className={`pal-item${i === sel ? ' sel' : ''}`}
                  onMouseEnter={() => setSel(i)}
                  onMouseDown={(e) => {
                    e.preventDefault()
                    run(c)
                  }}
                >
                  <span className="pal-group">
                    {GROUP_LABEL[c.group] ?? c.group.charAt(0).toUpperCase() + c.group.slice(1)}
                  </span>
                  <span className="pal-label">{c.label}</span>
                  {c.hint && (
                    <span className="pal-hint">
                      {c.hint.charAt(0).toUpperCase() + c.hint.slice(1)}
                    </span>
                  )}
                </div>
              </Fragment>
            )
          })}
          {filtered.length === 0 && <div className="pal-empty">No matches</div>}
        </div>
      </div>
    </div>
  )
}
