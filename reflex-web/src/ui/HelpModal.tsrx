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
        <Dialog.Overlay
          id="help-overlay"
          className="fixed inset-0 z-[9] flex items-center justify-center bg-[rgba(5,7,10,0.55)]"
        />
        <Dialog.Content
          id="help-card"
          className="fixed top-1/2 left-1/2 z-10 min-w-[320px] -translate-x-1/2 -translate-y-1/2 rounded-[10px] border border-line-strong bg-glass-opaque px-[22px] py-[18px] shadow-[0_12px_40px_#000c] backdrop-blur-[8px]"
        >
          <Dialog.Title className="help-title mb-2.5 text-[13px] leading-[normal] font-semibold tracking-[0.04em] text-ink">
            Keyboard shortcuts
          </Dialog.Title>
          {SHORTCUTS.map(([k, d]) => (
            <div
              className="help-row flex justify-between gap-[18px] py-[3px] text-[12px] leading-[normal] text-body"
              key={k}
            >
              <kbd className="flex-none rounded-[5px] border-line border-x border-t border-b-2 bg-control px-[7px] py-px text-[11px] text-ink [font-family:monospace]">
                {k}
              </kbd>
              <span>{d}</span>
            </div>
          ))}
          <Dialog.Description className="help-foot mt-2.5 text-[10px] text-muted">
            Esc or click outside to close
          </Dialog.Description>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  )
}
