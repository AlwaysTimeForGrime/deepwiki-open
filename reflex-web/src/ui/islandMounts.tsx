/* Mount helpers for the small React islands — plain TSX so createRoot +
 * JSX live outside the .tsrx template syntax. Called once by viewer.ts. */

import { createRoot } from 'react-dom/client'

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
