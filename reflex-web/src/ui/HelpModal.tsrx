/* HelpModal — '?' cheat sheet as a radix Dialog (focus trap, Esc and
 * backdrop dismissal, aria-modal for free). '?' toggles via tinykeys
 * when focus isn't inside a field. */

import { useEffect, useState } from 'react'
import { Dialog } from 'radix-ui'
import { tinykeys } from 'tinykeys'

const SHORTCUTS: [string, string][] = [
  ['Ctrl K / ⌘K', 'Command palette'],
  ['Ctrl Enter', 'Run cypher query'],
  ['Esc', 'Close palette / clear selection / dismiss menus'],
  ['?', 'This cheat sheet'],
  ['Click node', 'Inspect · second click = path'],
  ['Shift+click', 'Cohort toggle, or path when a node is selected'],
  ['Right-click node', 'Context menu (inspect, expand, path, copy)'],
  ['Drag / scroll', 'Pan / zoom canvas'],
  ['Tab / Enter', 'Accept cypher autocomplete'],
  ['↑ ↓', 'Move autocomplete / palette selection'],
]

function inField(e: KeyboardEvent): boolean {
  const t = e.target as HTMLElement | null
  return (
    !!t &&
    (t.tagName === 'INPUT' ||
      t.tagName === 'TEXTAREA' ||
      t.tagName === 'SELECT' ||
      t.isContentEditable)
  )
}

export function HelpModal() {
  const [open, setOpen] = useState(false)

  useEffect(() => {
    return tinykeys(
      window,
      {
        // '?' only exists with Shift on US layouts — optional modifier
        // keeps it working on layouts where it doesn't
        '[Shift]+?': (e) => {
          if (!inField(e)) {
            e.preventDefault()
            setOpen((o) => !o)
          }
        },
      },
      { ignore: (e) => e.repeat || e.isComposing },
    )
  }, [])

  return (
    <Dialog.Root open={open} onOpenChange={setOpen}>
      <Dialog.Portal>
        <Dialog.Overlay id="help-overlay" />
        <Dialog.Content id="help-card">
          <Dialog.Title className="help-title">Keyboard shortcuts</Dialog.Title>
          {SHORTCUTS.map(([k, d]) => (
            <div className="help-row" key={k}>
              <kbd>{k}</kbd>
              <span>{d}</span>
            </div>
          ))}
          <Dialog.Description className="help-foot">
            Esc or click outside to close
          </Dialog.Description>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
