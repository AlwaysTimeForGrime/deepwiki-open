/* Context-menu state — the canvas right-click hit-test lives in
 * render/contextMenu.ts (non-React); the menu itself is a radix-ui
 * ContextMenu island. This tiny store is the seam between them. */

import { createStore } from 'zustand/vanilla'

export interface CtxMenuState {
  x: number
  y: number
  nodeId: number
}

export const ctxMenuStore = createStore<CtxMenuState | null>(() => null)

export function openCtxMenu(x: number, y: number, nodeId: number) {
  ctxMenuStore.setState({ x, y, nodeId })
}

export function closeCtxMenu() {
  ctxMenuStore.setState(null)
}
