/* Canvas right-click context menu — node picking is geometric: the
 * gpu-graph Deck doesn't expose pickObject outside click handling, so we
 * invert the orthographic view transform ourselves and take the nearest
 * visible node within a screen-space radius. The menu chrome itself is
 * a radix-ui ContextMenu island (ui/ContextMenuIsland.tsx) driven by
 * ctxMenuStore — this module owns hit-testing and the item actions. */

import { toast } from 'sonner'

import { viewer } from '../core/state'
import { byIndex } from '../data/graph'
import { nodeVisible } from '../data/filters'
import { expandNeighbors, findLocalPathTo, focusNode, sceneAction, selectPlain } from './explore'
import { selected } from '../core/state'
import { openCtxMenu } from '../core/ctxMenuStore'

const container = document.getElementById('graph') as HTMLDivElement

const PICK_RADIUS_PX = 14

/** World coords under a client point, inverting viewer.getView().
 *  gpu-graph's zoom is log2 scale: pixelsPerUnit = 2**zoom. */
function worldAt(clientX: number, clientY: number) {
  const v = viewer
  if (!v) return null
  const view = v.getView()
  const rect = container.getBoundingClientRect()
  const scale = 2 ** view.zoom
  return {
    x: view.x + (clientX - rect.left - rect.width / 2) / scale,
    // orthographic y is up in deck.gl space; layout y grows downward
    y: view.y - (clientY - rect.top - rect.height / 2) / scale,
  }
}

function nodeAtClient(clientX: number, clientY: number): number | null {
  const w = worldAt(clientX, clientY)
  if (!w) return null
  const scale = 2 ** (viewer?.stats().zoom ?? 0)
  const thresh = PICK_RADIUS_PX / scale
  const thresh2 = thresh * thresh
  let best = -1
  let bestD = Infinity
  for (const [id, n] of byIndex) {
    if (!nodeVisible(id)) continue
    const dx = n.x - w.x
    const dy = n.y - w.y
    const d = dx * dx + dy * dy
    if (d < bestD) {
      bestD = d
      best = id
    }
  }
  return bestD <= thresh2 ? best : null
}

export interface MenuItem {
  label: string
  hint?: string
  disabled?: boolean
  run: () => void
}

function copy(text: string, what: string) {
  void navigator.clipboard
    .writeText(text)
    .catch(() => {})
    .finally(() => toast.success(`copied ${what}`))
}

function cypherFor(id: number): string {
  const n = byIndex.get(id)
  const key = n?.nodeKey
  if (!key) return `MATCH (n) WHERE id(n) = ${id} RETURN n`
  try {
    const parts = JSON.parse(key) as unknown[]
    const labels = Array.isArray(parts[0]) ? (parts[0] as string[]) : []
    const name = typeof parts[1] === 'string' ? parts[1] : null
    const path = typeof parts[2] === 'string' ? parts[2] : null
    const label = labels[0] ? `:${labels[0]}` : ''
    const esc = (s: string) => s.replace(/\\/g, '\\\\').replace(/"/g, '\\"')
    const conds = [
      name !== null ? `n.name = "${esc(name)}"` : null,
      path !== null ? `n.path = "${esc(path)}"` : null,
    ].filter(Boolean)
    return conds.length
      ? `MATCH (n${label}) WHERE ${conds.join(' AND ')} RETURN n`
      : `MATCH (n${label}) RETURN n LIMIT 1`
  } catch {
    return `MATCH (n) RETURN n LIMIT 1`
  }
}

export function itemsFor(id: number): MenuItem[] {
  const n = byIndex.get(id)
  const hasStart = selected !== null && selected !== id
  return [
    { label: 'Inspect', run: () => focusNode(id) },
    {
      label: 'Expand 1-hop',
      run: () => {
        selectPlain(id)
        void expandNeighbors(1)
      },
    },
    {
      label: 'Expand 2-hop',
      run: () => {
        selectPlain(id)
        void expandNeighbors(2)
      },
    },
    {
      label: 'Isolate',
      hint: 'highlight node + 1-hop',
      run: () => {
        selectPlain(id)
        sceneAction('isolate')
      },
    },
    {
      label: 'Hide',
      run: () => {
        selectPlain(id)
        sceneAction('hide')
      },
    },
    { label: 'Set as path start', run: () => selectPlain(id) },
    {
      label: 'Find path from start',
      hint: hasStart ? undefined : 'Select a start node first',
      disabled: !hasStart,
      run: () => {
        if (hasStart) findLocalPathTo(id)
        else selectPlain(id)
      },
    },
    {
      label: 'Copy ID',
      run: () => copy(`#${id}${n?.nodeKey ? ` ${n.nodeKey}` : ''}`, 'node id'),
    },
    {
      label: 'Copy Cypher',
      run: () => copy(cypherFor(id), 'cypher'),
    },
  ]
}

export function initContextMenu() {
  container.addEventListener('contextmenu', (e) => {
    e.preventDefault()
    const id = nodeAtClient(e.clientX, e.clientY)
    if (id === null) return
    // NOTE: deliberately no selectPlain here — 'Find path from start'
    // needs the previous selection to survive as the path start
    openCtxMenu(e.clientX, e.clientY, id)
  })
}
