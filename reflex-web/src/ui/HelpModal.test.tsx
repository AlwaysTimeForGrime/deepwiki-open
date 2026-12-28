// @vitest-environment happy-dom
/* HelpModal — mounted with real hooks via Testing Library. Pins the
 * '?' toggle lifecycle through tinykeys + radix Dialog: opens on the
 * chord, closes on Escape, ignores the chord inside form fields. */

import { act, cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'

import { HelpModal } from './HelpModal.tsrx'

function press(key: string, init: KeyboardEventInit = {}) {
  act(() => {
    window.dispatchEvent(
      new KeyboardEvent('keydown', { key, bubbles: true, cancelable: true, ...init }),
    )
  })
}

afterEach(cleanup)

describe('HelpModal', () => {
  it('opens on Shift+? and shows the shortcuts dialog', () => {
    render(<HelpModal />)
    press('?', { code: 'Slash', shiftKey: true })
    const dialog = screen.getByRole('dialog')
    expect(dialog.textContent).toContain('Keyboard shortcuts')
    expect(dialog.textContent).toContain('Command palette')
  })

  it('toggles closed on a second Shift+?', () => {
    render(<HelpModal />)
    press('?', { code: 'Slash', shiftKey: true })
    press('?', { code: 'Slash', shiftKey: true })
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('closes on Escape', () => {
    render(<HelpModal />)
    press('?', { code: 'Slash', shiftKey: true })
    expect(screen.getByRole('dialog')).toBeTruthy()
    // radix DismissableLayer listens on document — window-dispatched
    // events never reach it
    act(() => {
      document.dispatchEvent(
        new KeyboardEvent('keydown', {
          key: 'Escape',
          code: 'Escape',
          bubbles: true,
          cancelable: true,
        }),
      )
    })
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('ignores the chord when a form field has focus', () => {
    render(
      <div>
        <input data-testid="field" />
        <HelpModal />
      </div>,
    )
    const field = screen.getByTestId('field')
    act(() => {
      field.dispatchEvent(
        new KeyboardEvent('keydown', {
          key: '?',
          code: 'Slash',
          shiftKey: true,
          bubbles: true,
          cancelable: true,
        }),
      )
    })
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})
