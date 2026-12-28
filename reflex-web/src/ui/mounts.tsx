/* Mount helpers for every React island — plain TSX so createRoot + JSX
 * live outside the .tsrx template syntax. Called once by viewer.ts;
 * helpers that expose imperative handles return them via apiRef. */

import { createRoot } from 'react-dom/client'
import { flushSync } from 'react-dom'
import { QueryClientProvider } from '@tanstack/react-query'
import { NuqsAdapter } from 'nuqs/adapters/react'
import { Toaster } from 'sonner'

import { queryClient } from '../data/queryClient'
import type { CypherDrawerApi } from '../data/cypher'
import { CypherDrawer, type CypherDrawerDeps, type CypherDrawerProps } from './CypherDrawer.tsrx'
import { CmdPalette, type CmdPaletteProps } from './CmdPalette.tsrx'
import { ContextMenuIsland } from './ContextMenuIsland'
import { HelpModal } from './HelpModal.tsrx'
import { LayoutIsland } from './LayoutIsland'
import { NodeInfo } from './NodeInfo.tsrx'
import { SearchBar, type SearchBarProps } from './SearchBar.tsrx'
import { ViewerPanel, type ViewerPanelApi, type ViewerPanelProps } from './ViewerPanel.tsrx'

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

export function mountContextMenu(container: HTMLElement) {
  createRoot(container).render(<ContextMenuIsland />)
}

/* The layout owns #panel/#cypher/#workspace/#info-mount — flushSync so
 * the mount points exist before viewer.ts queries them. */
export function mountLayout(container: HTMLElement) {
  const root = createRoot(container)
  flushSync(() => root.render(<LayoutIsland />))
}

export function mountPanel(
  container: HTMLElement,
  deps: Omit<ViewerPanelProps, 'apiRef'>,
): { apiRef: { current: ViewerPanelApi | null } } {
  const apiRef: { current: ViewerPanelApi | null } = { current: null }
  createRoot(container).render(<ViewerPanel {...deps} apiRef={apiRef} />)
  return { apiRef }
}

export function mountCypherDrawer(
  container: HTMLElement,
  deps: CypherDrawerDeps,
): { apiRef: { current: CypherDrawerApi | null } } {
  const apiRef: { current: CypherDrawerApi | null } = { current: null }
  const props: CypherDrawerProps = { deps, apiRef }
  createRoot(container).render(
    <NuqsAdapter>
      <QueryClientProvider client={queryClient}>
        <CypherDrawer {...props} />
      </QueryClientProvider>
    </NuqsAdapter>,
  )
  return { apiRef }
}
