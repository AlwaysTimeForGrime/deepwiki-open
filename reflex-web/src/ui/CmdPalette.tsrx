/* CmdPalette — Ctrl+K command palette on cmdk primitives. Lists
 * phrases (run cypher), perspectives (apply saved view), presets,
 * scene actions, expand, and undo/redo. Filtering, scoring, grouping,
 * and keyboard nav are all cmdk-native: items carry `keywords` for
 * matching and Command.Group auto-hides empty sections. Command data
 * is read fresh from the library on each open. */

import { useEffect, useMemo, useRef, useState } from 'react'
import { Command } from 'cmdk'
import { tinykeys } from 'tinykeys'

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
 * an order that keeps each section contiguous, and Command.Group
 * collapses when a filter empties it */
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

  const sections = useMemo(() => {
    const out: { title: string; items: PaletteCommand[] }[] = []
    for (const c of commands) {
      const title = SECTION_OF[c.group] ?? c.group
      const last = out[out.length - 1]
      if (last && last.title === title) last.items.push(c)
      else out.push({ title, items: [c] })
    }
    return out
  }, [commands])

  useEffect(() => {
    return tinykeys(
      window,
      {
        '$mod+k': (e) => {
          e.preventDefault()
          setOpen((o) => !o)
        },
      },
      { ignore: (e) => e.repeat || e.isComposing },
    )
  }, [])

  useEffect(() => {
    if (open) inputRef.current?.focus()
  }, [open])

  function run(cmd: PaletteCommand) {
    setOpen(false)
    cmd.run()
  }

  if (!open) return null

  return (
    <div
      id="palette-overlay"
      className="fixed inset-0 z-10 flex items-start justify-center bg-[#0008] pt-[14vh] backdrop-blur-[2px]"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) setOpen(false)
      }}
    >
      <div
        id="palette"
        className="w-[520px] max-w-[92vw] overflow-hidden rounded-[10px] border border-line bg-glass-opaque shadow-[0_12px_40px_#000a]"
      >
        <Command label="Command palette">
          <Command.Input
            ref={inputRef}
            className="w-full border-b border-line bg-transparent px-3.5 py-3 text-[14px] leading-[normal] text-ink outline-none"
            placeholder="Type a command…"
            onKeyDown={(e) => {
              if (e.key === 'Escape') setOpen(false)
            }}
          />
          <Command.List className="pal-list box-border max-h-[310px] overflow-y-auto px-1 pt-1 pb-0 scrollbar-app">
            <Command.Empty>
              <div className="pal-empty p-3.5 text-center text-[12px] text-muted">No matches</div>
            </Command.Empty>
            {sections.map((s) => (
              <Command.Group key={s.title} heading={s.title}>
                {s.items.map((c) => (
                  <Command.Item
                    key={c.id}
                    value={c.id}
                    keywords={[c.label, c.hint ?? '', GROUP_LABEL[c.group] ?? c.group]}
                    className="flex h-[34px] cursor-pointer items-center gap-2 rounded-md px-2.5 text-[12px] leading-[normal] text-ink box-border aria-selected:bg-control-hover"
                    onSelect={() => run(c)}
                  >
                    <span className="pal-group w-[76px] flex-none text-[10px] font-bold tracking-[0.06em] text-muted uppercase">
                      {GROUP_LABEL[c.group] ?? c.group.charAt(0).toUpperCase() + c.group.slice(1)}
                    </span>
                    <span className="pal-label flex-1 overflow-hidden text-ellipsis whitespace-nowrap">
                      {c.label}
                    </span>
                    {c.hint && (
                      <span className="pal-hint max-w-[45%] flex-none overflow-hidden text-ellipsis text-[10px] whitespace-nowrap text-muted">
                        {c.hint.charAt(0).toUpperCase() + c.hint.slice(1)}
                      </span>
                    )}
                  </Command.Item>
                ))}
              </Command.Group>
            ))}
          </Command.List>
        </Command>
      </div>
    </div>
  )
}
