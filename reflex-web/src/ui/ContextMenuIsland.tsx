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

import { closeCtxMenu, ctxMenuStore } from '../core/ctxMenuStore'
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
          className="ctx-anchor pointer-events-none fixed h-px w-px"
          style={menu ? { left: menu.x, top: menu.y } : { left: -9999, top: -9999 }}
        />
      </DropdownMenu.Trigger>
      <DropdownMenu.Portal>
        <DropdownMenu.Content
          className="ctxmenu z-[8] min-w-[170px] rounded-lg border border-line-strong bg-glass-opaque p-1 shadow-[0_8px_24px_#000a] backdrop-blur-[8px]"
          sideOffset={0}
          align="start"
          alignOffset={0}
        >
          {items.map((it) => (
            <DropdownMenu.Item
              key={it.label}
              className="ctx-item flex cursor-pointer items-center justify-between gap-3.5 rounded-[5px] px-2.5 py-1.5 text-[12px] leading-[normal] text-ink outline-none select-none data-[highlighted]:bg-control-hover data-[disabled]:cursor-default data-[disabled]:text-muted data-[disabled]:data-[highlighted]:bg-transparent"
              disabled={it.disabled}
              onSelect={it.run}
            >
              {it.label}
              {it.hint && (
                <span className="ctx-hint text-[10px] text-muted whitespace-nowrap">{it.hint}</span>
              )}
            </DropdownMenu.Item>
          ))}
        </DropdownMenu.Content>
      </DropdownMenu.Portal>
    </DropdownMenu.Root>
  )
}
