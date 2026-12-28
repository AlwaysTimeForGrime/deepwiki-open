// @vitest-environment happy-dom
/* LayoutIsland — the PanelGroup DOM contract: mount ids the viewer
 * queries (#panel/#cypher/#workspace/#info-mount) must exist inside the
 * panel structure, and the resize handle must render. PanelGroup needs
 * ResizeObserver, which happy-dom lacks — stubbed minimal. */

import { flushSync } from 'react-dom'
import { createRoot } from 'react-dom/client'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { LayoutIsland } from './LayoutIsland'

class RO {
  observe() {}
  unobserve() {}
  disconnect() {}
}
vi.stubGlobal('ResizeObserver', RO)

let container: HTMLDivElement
let root: ReturnType<typeof createRoot>

beforeEach(() => {
  container = document.createElement('div')
  document.body.appendChild(container)
  root = createRoot(container)
  flushSync(() => root.render(<LayoutIsland />))
})

afterEach(() => {
  flushSync(() => root.unmount())
  container.remove()
})

describe('LayoutIsland structure', () => {
  it('renders the PanelGroup with rail panel + resize handle + main panel', () => {
    expect(container.querySelector('.layout-group')).not.toBeNull()
    expect(container.querySelector('.rail-handle')).not.toBeNull()
    expect(container.querySelector('.main-panel')).not.toBeNull()
  })

  it('mount ids exist where viewer.ts queries them', () => {
    // These ids are the contract between the layout island and the
    // imperative mounts — losing any one breaks a mount at boot.
    for (const id of ['panel', 'workspace', 'cypher', 'info-mount']) {
      expect(document.getElementById(id), `#${id}`).not.toBeNull()
    }
    expect(document.querySelector('#cypher .cy-shell')).not.toBeNull()
  })

  it('workspace cards live inside .main-ctx (the positioning context)', () => {
    const ctx = container.querySelector('.main-ctx')
    expect(ctx).not.toBeNull()
    for (const id of ['workspace', 'cypher', 'info-mount']) {
      expect(ctx?.querySelector(`#${id}`), `#${id} in .main-ctx`).not.toBeNull()
    }
    // #panel must NOT be inside .main-ctx — it is the rail Panel itself
    expect(ctx?.querySelector('#panel')).toBeNull()
    expect(document.getElementById('panel')?.classList.contains('main-panel')).toBe(false)
  })
})
