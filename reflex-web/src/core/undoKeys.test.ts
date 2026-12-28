// @vitest-environment happy-dom
/* undoKeys.ts — Ctrl+Z chord handling. state is mocked so tests pin
 * the routing/guard logic: which targets are skipped, which chords map
 * to undo vs redo, and that non-Element targets can't throw. */

import { beforeEach, describe, expect, it, vi } from 'vitest'

const h = vi.hoisted(() => ({
  undo: vi.fn(() => true),
  redo: vi.fn(() => true),
}))

vi.mock('./state', () => ({
  undo: h.undo,
  redo: h.redo,
}))

import { handleUndoKey, installUndoKeys, isFormFieldTarget } from './undoKeys'

function key(init: KeyboardEventInit, target?: EventTarget): KeyboardEvent {
  const e = new KeyboardEvent('keydown', { bubbles: true, cancelable: true, ...init })
  if (target) Object.defineProperty(e, 'target', { value: target })
  return e
}

beforeEach(() => {
  h.undo.mockClear()
  h.redo.mockClear()
})

describe('isFormFieldTarget', () => {
  it('detects input, textarea, and contenteditable', () => {
    document.body.innerHTML =
      '<input id="i"><textarea id="t"></textarea><div id="c" contenteditable="true"></div><div id="p"></div>'
    expect(isFormFieldTarget(document.getElementById('i'))).toBe(true)
    expect(isFormFieldTarget(document.getElementById('t'))).toBe(true)
    expect(isFormFieldTarget(document.getElementById('c'))).toBe(true)
    expect(isFormFieldTarget(document.getElementById('p'))).toBe(false)
    expect(isFormFieldTarget(document.body)).toBe(false)
  })

  it('tolerates non-Element targets (window/document)', () => {
    expect(isFormFieldTarget(window)).toBe(false)
    expect(isFormFieldTarget(document)).toBe(false)
    expect(isFormFieldTarget(null)).toBe(false)
  })
})

describe('handleUndoKey', () => {
  it('ctrl+z calls undo and prevents default', () => {
    const e = key({ key: 'z', ctrlKey: true })
    expect(handleUndoKey(e)).toBe(true)
    expect(h.undo).toHaveBeenCalledTimes(1)
    expect(h.redo).not.toHaveBeenCalled()
    expect(e.defaultPrevented).toBe(true)
  })

  it('meta+z (mac) also undoes', () => {
    handleUndoKey(key({ key: 'z', metaKey: true }))
    expect(h.undo).toHaveBeenCalledTimes(1)
  })

  it('ctrl+shift+z and ctrl+y redo', () => {
    handleUndoKey(key({ key: 'z', ctrlKey: true, shiftKey: true }))
    handleUndoKey(key({ key: 'y', ctrlKey: true }))
    expect(h.redo).toHaveBeenCalledTimes(2)
    expect(h.undo).not.toHaveBeenCalled()
  })

  it('ignores non-chord keys and missing modifiers', () => {
    handleUndoKey(key({ key: 'z' }))
    handleUndoKey(key({ key: 'x', ctrlKey: true }))
    handleUndoKey(key({ key: 'z', ctrlKey: true, altKey: true })) // alt still undoes
    expect(h.undo).toHaveBeenCalledTimes(1)
    expect(h.redo).not.toHaveBeenCalled()
  })

  it('skips form fields so Ctrl+Z stays text undo', () => {
    const input = document.createElement('input')
    document.body.appendChild(input)
    const e = key({ key: 'z', ctrlKey: true }, input)
    expect(handleUndoKey(e)).toBe(false)
    expect(h.undo).not.toHaveBeenCalled()
    expect(e.defaultPrevented).toBe(false)
  })

  it('works when the event target is window (the crash regression)', () => {
    const e = key({ key: 'z', ctrlKey: true }, window)
    expect(() => handleUndoKey(e)).not.toThrow()
    expect(h.undo).toHaveBeenCalledTimes(1)
  })

  it('does not preventDefault when undo has nothing to do', () => {
    h.undo.mockReturnValueOnce(false)
    const e = key({ key: 'z', ctrlKey: true })
    expect(handleUndoKey(e)).toBe(false)
    expect(e.defaultPrevented).toBe(false)
  })
})

describe('installUndoKeys', () => {
  it('routes real dispatched keydowns and uninstalls cleanly', () => {
    const off = installUndoKeys()
    // tinykeys requires a full keyboard event — synthetic events need `code`
    const kd = () => new KeyboardEvent('keydown', { key: 'z', code: 'KeyZ', ctrlKey: true })
    window.dispatchEvent(kd())
    expect(h.undo).toHaveBeenCalledTimes(1)
    off()
    window.dispatchEvent(kd())
    expect(h.undo).toHaveBeenCalledTimes(1)
  })
})
