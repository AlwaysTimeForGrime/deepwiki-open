// @vitest-environment happy-dom
/* contextMenu — itemsFor() contract + ctxMenuStore. The hit-test math
 * needs a live gpu-graph viewer (untestable in node); what's pinned
 * here is the menu content/actions wiring and the open/close store the
 * radix island renders from. */

import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  focusNode: vi.fn(),
  expandNeighbors: vi.fn(),
  findLocalPathTo: vi.fn(),
  sceneAction: vi.fn(),
  selectPlain: vi.fn(),
}))

vi.mock('./explore', () => h)
vi.mock('../data/graph', () => ({
  byIndex: new Map([[7, { nodeKey: '["Class","main","src/a.ts"]' }]]),
}))
vi.mock('sonner', () => ({ toast: { success: vi.fn() } }))

import { itemsFor } from './contextMenu'
import { setSelected } from '../core/state'
import { closeCtxMenu, ctxMenuStore, openCtxMenu } from '../core/ctxMenuStore'

beforeEach(() => {
  for (const f of Object.values(h)) f.mockClear()
  setSelected(null)
  closeCtxMenu()
})

describe('ctxMenuStore', () => {
  it('opens with point + node id, closes to null', () => {
    openCtxMenu(100, 200, 7)
    expect(ctxMenuStore.getState()).toEqual({ x: 100, y: 200, nodeId: 7 })
    closeCtxMenu()
    expect(ctxMenuStore.getState()).toBeNull()
  })
})

describe('itemsFor', () => {
  it('returns the full action set', () => {
    const labels = itemsFor(7).map((i) => i.label)
    expect(labels).toEqual([
      'Inspect',
      'Expand 1-hop',
      'Expand 2-hop',
      'Isolate',
      'Hide',
      'Set as path start',
      'Find path from start',
      'Copy ID',
      'Copy Cypher',
    ])
  })

  it('disables "Find path from start" without a prior selection', () => {
    const item = itemsFor(7).find((i) => i.label === 'Find path from start')
    expect(item?.disabled).toBe(true)
    expect(item?.hint).toBe('Select a start node first')
  })

  it('enables it once another node is selected as path start', () => {
    setSelected(3)
    const item = itemsFor(7).find((i) => i.label === 'Find path from start')
    expect(item?.disabled).toBe(false)
    expect(item?.hint).toBeUndefined()
  })

  it('Inspect delegates to focusNode with the hit id', () => {
    itemsFor(7)
      .find((i) => i.label === 'Inspect')
      ?.run()
    expect(h.focusNode).toHaveBeenCalledWith(7)
  })

  it('Expand actions select the node then expand', () => {
    itemsFor(7)
      .find((i) => i.label === 'Expand 2-hop')
      ?.run()
    expect(h.selectPlain).toHaveBeenCalledWith(7)
    expect(h.expandNeighbors).toHaveBeenCalledWith(2)
  })
})
