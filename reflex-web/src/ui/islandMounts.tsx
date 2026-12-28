/* Mount helpers for the small React islands — plain TSX so createRoot +
 * JSX live outside the .tsrx template syntax. Called once by viewer.ts. */

import { createRoot } from 'react-dom/client'
import { flushSync } from 'react-dom'

import { LayoutIsland } from './LayoutIsland'
import { ContextMenuIsland } from './ContextMenuIsland'
import { NodeInfo } from './NodeInfo.tsrx'
import { HelpModal } from './HelpModal.tsrx'
import { SearchBar, type SearchBarProps } from './SearchBar.tsrx'
import { CmdPalette, type CmdPaletteProps } from './CmdPalette.tsrx'
import { Toaster } from 'sonner'

export function mountNodeInfo(container: HTMLElement) {
  createRoot(container).render(<NodeInfo />)
}

export function mountSearchBar(container: HTMLElement, props: SearchBarProps) {
  createRoot(container).render(<SearchBar {...props} />)
}

export function mountCmdPalette(container: HTMLElement, props: CmdPaletteProps) {
  createRoot(container).render(<CmdPalette {...props} />)
}

export function mountHelpModal(container: HTMLElement) {
  createRoot(container).render(<HelpModal />)
}

export function mountToaster(container: HTMLElement) {
  createRoot(container).render(<Toaster theme="dark" position="bottom-right" />)
}

/* The layout owns #panel/#cypher/#workspace/#info-mount — flushSync so
 * the mount points exist before viewer.ts queries them. */
export function mountLayout(container: HTMLElement) {
  const root = createRoot(container)
  flushSync(() => root.render(<LayoutIsland />))
}

export function mountContextMenu(container: HTMLElement) {
  createRoot(container).render(<ContextMenuIsland />)
}
