/* Canvas context menu — radix-ui DropdownMenu with a virtual anchor.
 * ContextMenu can't be positioned programmatically (it anchors to the
 * pointer point captured from a real contextmenu event on its Trigger —
 * controlled open falls back to viewport 0,0 by design). A 1px Trigger
 * parked at the right-click point gives DropdownMenu the same anchor
 * rect, so the menu lands exactly where the cursor was. Root is
 * controlled by ctxMenuStore; the imperative hit-test lives in
 * render/contextMenu.ts. Radix provides item roles, keyboard nav,
 * Esc/outside-press dismissal for free. */

import { DropdownMenu } from 'radix-ui'
import { useStore } from 'zustand'

import { closeCtxMenu, ctxMenuStore } from './ctxMenuStore'
import { itemsFor } from '../render/contextMenu'

export function ContextMenuIsland() {
  const menu = useStore(ctxMenuStore)
  const items = menu ? itemsFor(menu.nodeId) : []
  return (
    <DropdownMenu.Root
      open={menu !== null}
      onOpenChange={(open) => {
        if (!open) closeCtxMenu()
      }}
    >
      <DropdownMenu.Trigger asChild>
        <div
          className="ctx-anchor"
          style={
            menu ? { left: menu.x, top: menu.y } : { left: -9999, top: -9999 }
          }
        />
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          className="ctxmenu"
          sideOffset={0}
          align="start"
          alignOffset={0}
        >
          {items.map((it) => (
            <DropdownMenu.Item
              key={it.label}
              className="ctx-item"
              disabled={it.disabled}
              onSelect={it.run}
            >
              {it.label}
              {it.hint && <span className="ctx-hint">{it.hint}</span>}
            </DropdownMenu.Item>
          ))}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  )
}
