/* uiStore temporal (zundo) + live-binding reconciliation.
 * These tests pin the undo contract: which slices are tracked, that
 * ephemeral bumps never enter history, and that undo/redo restores
 * the imperative bindings — not just the snapshot projection. */

import { beforeEach, describe, expect, it } from 'vitest'

import {
  canRedo,
  canUndo,
  cohort,
  cohortClear,
  cohortToggleMany,
  filters,
  redo,
  selected,
  setDisplay,
  setDrawerNote,
  setFilterState,
  setPathEnd,
  setRange,
  setRangeLive,
  setSelected,
  setSvcInfo,
  showHulls,
  toggleGroup,
  uiStore,
  undo,
} from './state'

function pastDepth() {
  return uiStore.temporal.getState().pastStates.length
}

beforeEach(() => {
  // deterministic baseline, then wipe the history those resets created
  setDisplay({
    showHulls: false,
    hubEdgesOnly: true,
    showShelf: false,
    isolateScene: false,
    showMinimap: false,
  })
  setFilterState({
    groups: new Set(),
    relTypes: new Set(),
    colorBy: null,
    sizeBy: null,
    metric: null,
    range: null,
  })
  cohortClear()
  setSelected(null)
  setPathEnd(null)
  uiStore.temporal.getState().clear()
})

describe('history tracking', () => {
  it('ignores ephemeral bumps (drawer note, svc state)', () => {
    setDrawerNote('a note')
    setSvcInfo('ok', '')
    setDrawerNote('another')
    expect(canUndo()).toBe(false)
  })

  it('does not double-record an identical tracked value', () => {
    setDisplay({ showHulls: true })
    const depth = pastDepth()
    setDisplay({ showHulls: true }) // same value → equality skips it
    expect(pastDepth()).toBe(depth)
  })

  it('records display, filter, selection, and cohort changes', () => {
    setDisplay({ showHulls: true })
    expect(canUndo()).toBe(true)
    undo()
    expect(canUndo()).toBe(false)
    expect(canRedo()).toBe(true)
  })
})

describe('undo/redo reconciliation', () => {
  it('restores live display bindings, not just the snapshot', () => {
    setDisplay({ showHulls: true })
    expect(showHulls).toBe(true)
    undo()
    expect(showHulls).toBe(false)
    redo()
    expect(showHulls).toBe(true)
  })

  it('restores filter set membership', () => {
    toggleGroup('Function', true)
    expect(filters.groups.has('Function')).toBe(true)
    undo()
    expect(filters.groups.has('Function')).toBe(false)
    redo()
    expect(filters.groups.has('Function')).toBe(true)
  })

  it('restores selection and path end', () => {
    setSelected(42)
    setPathEnd(7)
    undo() // pathEnd
    expect(selected).toBe(42)
    undo() // selected
    expect(selected).toBe(null)
    redo()
    expect(selected).toBe(42)
  })

  it('restores cohort membership', () => {
    cohortToggleMany([1, 2, 3])
    expect(cohort.size).toBe(3)
    undo()
    expect(cohort.size).toBe(0)
    redo()
    expect(cohort.size).toBe(3)
  })

  it('returns false with empty history instead of throwing', () => {
    expect(undo()).toBe(false)
    expect(redo()).toBe(false)
  })
})

describe('setRangeLive (slider drags)', () => {
  it('collapses a drag into zero history entries — one undo reverts all of it', () => {
    setFilterState({ metric: 'pagerank', range: [0, 1] })
    const depth = pastDepth()
    setRangeLive([2, 3])
    setRangeLive([4, 5])
    setRangeLive([6, 7])
    expect(filters.range).toEqual([6, 7])
    expect(pastDepth()).toBe(depth) // live sets recorded nothing
    undo() // single step crosses the setFilterState too
    expect(filters.metric).toBe(null)
    expect(filters.range).toBe(null)
  })

  it('discrete setRange still records history', () => {
    setRange([1, 2])
    expect(canUndo()).toBe(true)
    undo()
    expect(filters.range).toBe(null)
  })
})
