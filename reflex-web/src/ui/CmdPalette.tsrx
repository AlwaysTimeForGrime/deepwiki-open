/* CmdPalette — Ctrl+K command palette on cmdk primitives. Lists
 * phrases (run cypher), perspectives (apply saved view), presets,
 * scene actions, expand, and undo/redo; substring-filtered client-side
 * (shouldFilter=false keeps our label/group/hint matching), dismissed
 * on Esc or outside click. Command data is read fresh from the library
 * on each open. */

import { Fragment, useEffect, useMemo, useRef, useState } from 'react'
import { Command } from 'cmdk'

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

interface PaletteCommand {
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
  const inputRef = useRef<HTMLInputElement | null>(null)

  const commands = useMemo<PaletteCommand[]>(() => {
    if (!open) return []
    const out: PaletteCommand[] = []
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
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  useEffect(() => {
    if (open) inputRef.current?.focus()
  }, [open])

  function run(cmd: PaletteCommand) {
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
        <Command shouldFilter={false} label="Command palette">
          <Command.Input
            ref={inputRef}
            value={q}
            onValueChange={setQ}
            placeholder="Type a command…"
            onKeyDown={(e) => {
              if (e.key === 'Escape') setOpen(false)
            }}
          />
          <Command.List className="pal-list">
            <Command.Empty>
              <div className="pal-empty">No matches</div>
            </Command.Empty>
            {filtered.map((c, i) => {
              const sect = SECTION_OF[c.group] ?? c.group
              const prevSect =
                i > 0 ? (SECTION_OF[filtered[i - 1].group] ?? filtered[i - 1].group) : null
              return (
                <Fragment key={c.id}>
                  {sect !== prevSect && <div className="pal-sect">{sect}</div>}
                  <Command.Item value={c.id} className="pal-item" onSelect={() => run(c)}>
                    <span className="pal-group">
                      {GROUP_LABEL[c.group] ?? c.group.charAt(0).toUpperCase() + c.group.slice(1)}
                    </span>
                    <span className="pal-label">{c.label}</span>
                    {c.hint && (
                      <span className="pal-hint">
                        {c.hint.charAt(0).toUpperCase() + c.hint.slice(1)}
                      </span>
                    )}
                  </Command.Item>
                </Fragment>
              )
            })}
          </Command.List>
        </Command>
      </div>
    </div>
  )
}
