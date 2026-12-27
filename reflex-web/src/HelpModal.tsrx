/* HelpModal — '?' cheat sheet. Global keydown toggles it when focus
 * isn't inside a field; Esc or backdrop click closes. */

import { useEffect, useState } from 'react'

const SHORTCUTS: [string, string][] = [
  ['Ctrl K / ⌘K', 'command palette'],
  ['Ctrl Enter', 'run cypher query'],
  ['Esc', 'close palette / clear selection / dismiss menus'],
  ['?', 'this cheat sheet'],
  ['click node', 'inspect · second click = path'],
  ['shift+click', 'cohort toggle, or path when a node is selected'],
  ['right-click node', 'context menu (inspect, expand, path, copy)'],
  ['drag / scroll', 'pan / zoom canvas'],
  ['Tab / Enter', 'accept cypher autocomplete'],
  ['↑ ↓', 'move autocomplete / palette selection'],
]

function inField(e: KeyboardEvent): boolean {
  const t = e.target as HTMLElement | null
  return !!t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT' || t.isContentEditable)
}

export function HelpModal() {
  const [open, setOpen] = useState(false)

  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key === 'Escape' && open) {
        setOpen(false)
        return
      }
      if (e.key === '?' && !inField(e)) {
        e.preventDefault()
        setOpen((o) => !o)
      }
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [open])

  if (!open) return null
  return (
    <div
      id="help-overlay"
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) setOpen(false)
      }}
    >
      <div id="help-card">
        <div className="help-title">keyboard shortcuts</div>
        {SHORTCUTS.map(([k, d]) => (
          <div className="help-row" key={k}>
            <kbd>{k}</kbd>
            <span>{d}</span>
          </div>
        ))}
        <div className="help-foot">Esc or click outside to close</div>
      </div>
    </div>
  )
}
