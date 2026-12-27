import { describe, expect, it } from 'vitest'

import { SceneStore } from './scene'

const ids = (s: Set<number>) => [...s].sort((a, b) => a - b)

describe('SceneStore', () => {
  it('replace sets scene and highlight, keeping pinned', () => {
    const s = new SceneStore()
    s.apply([1, 2, 3])
    s.pin(9)
    s.apply([4, 5])
    expect(ids(s.scene)).toEqual([4, 5, 9])
    expect(ids(s.highlighted)).toEqual([4, 5, 9])
  })

  it('add unions into the scene', () => {
    const s = new SceneStore()
    s.apply([1, 2])
    s.mode = 'add'
    s.apply([2, 3])
    expect(ids(s.scene)).toEqual([1, 2, 3])
  })

  it('intersect narrows but keeps pinned', () => {
    const s = new SceneStore()
    s.apply([1, 2, 3, 4])
    s.pin(4)
    s.mode = 'intersect'
    s.apply([2, 4, 9])
    expect(ids(s.scene)).toEqual([2, 4])
  })

  it('subtract removes non-pinned hits', () => {
    const s = new SceneStore()
    s.apply([1, 2, 3])
    s.pin(2)
    s.mode = 'subtract'
    s.apply([2, 3])
    expect(ids(s.scene)).toEqual([1, 2])
  })

  it('highlight moves the spotlight without touching the scene', () => {
    const s = new SceneStore()
    s.apply([1, 2, 3])
    s.mode = 'highlight'
    s.apply([7, 8])
    expect(ids(s.scene)).toEqual([1, 2, 3])
    expect(ids(s.highlighted)).toEqual([7, 8])
  })

  it('off mode is a no-op for scene state', () => {
    const s = new SceneStore()
    s.apply([1])
    s.mode = 'off'
    s.apply([5, 6])
    expect(ids(s.scene)).toEqual([1])
    expect(ids(s.highlighted)).toEqual([1])
  })

  it('hidden nodes are dropped from hits and excluded later', () => {
    const s = new SceneStore()
    s.hide(2)
    s.apply([1, 2, 3])
    expect(ids(s.scene)).toEqual([1, 3])
    s.unhideAll()
    s.mode = 'add'
    s.apply([2])
    expect(ids(s.scene)).toEqual([1, 2, 3])
  })

  it('hide removes from scene, highlight, and pinned', () => {
    const s = new SceneStore()
    s.apply([1, 2])
    s.pin(2)
    s.hide(2)
    expect(s.scene.has(2)).toBe(false)
    expect(s.highlighted.has(2)).toBe(false)
    expect(s.pinned.has(2)).toBe(false)
    expect(s.hidden.has(2)).toBe(true)
  })

  it('undo restores the previous scene', () => {
    const s = new SceneStore()
    s.apply([1, 2])
    s.apply([3])
    expect(s.undo()).toBe(true)
    expect(ids(s.scene)).toEqual([1, 2])
    expect(s.undo()).toBe(true)
    expect(ids(s.scene)).toEqual([])
    expect(s.undo()).toBe(false)
  })

  it('clear empties scene and highlight but is undoable', () => {
    const s = new SceneStore()
    s.apply([1, 2])
    s.clear()
    expect(s.scene.size).toBe(0)
    expect(s.undo()).toBe(true)
    expect(ids(s.scene)).toEqual([1, 2])
  })
})
