/* Mount helpers for every React island — plain TSX so createRoot + JSX
 * live outside the .tsrx template syntax. Called once by viewer.ts;
 * helpers that expose imperative handles return them via apiRef. */

import { createRoot } from 'react-dom/client'
import { flushSync } from 'react-dom'
import type { ReactNode } from 'react'
import { QueryClientProvider } from '@tanstack/react-query'
import { NuqsAdapter } from 'nuqs/adapters/react'
import { Toaster } from 'sonner'
import { Theme } from '@astryxdesign/core/theme'
import { neutralTheme } from '@astryxdesign/theme-neutral/built'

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

/* Every island is its own React root, so Theme context doesn't cross
 * between them — wrap each tree. The root Theme in each tree syncs
 * data-theme/data-astryx-theme to <html> (idempotent, same values),
 * which is what lets @scope'd Astryx CSS reach portals and siblings. */
function astryx(node: ReactNode) {
  return (
    <Theme theme={neutralTheme} mode="dark">
      {node}
    </Theme>
  )
}

export function mountNodeInfo(container: HTMLElement) {
  createRoot(container).render(astryx(<NodeInfo />))
}

export function mountSearchBar(container: HTMLElement, props: SearchBarProps) {
  createRoot(container).render(astryx(<SearchBar {...props} />))
}

export function mountCmdPalette(container: HTMLElement, props: CmdPaletteProps) {
  createRoot(container).render(astryx(<CmdPalette {...props} />))
}

export function mountHelpModal(container: HTMLElement) {
  createRoot(container).render(astryx(<HelpModal />))
}

export function mountToaster(container: HTMLElement) {
  createRoot(container).render(astryx(<Toaster theme="dark" position="bottom-right" />))
}

export function mountContextMenu(container: HTMLElement) {
  createRoot(container).render(astryx(<ContextMenuIsland />))
}

/* The layout owns #panel/#cypher/#workspace/#info-mount — flushSync so
 * the mount points exist before viewer.ts queries them. */
export function mountLayout(container: HTMLElement) {
  const root = createRoot(container)
  flushSync(() => root.render(astryx(<LayoutIsland />)))
}

export function mountPanel(
  container: HTMLElement,
  deps: Omit<ViewerPanelProps, 'apiRef'>,
): { apiRef: { current: ViewerPanelApi | null } } {
  const apiRef: { current: ViewerPanelApi | null } = { current: null }
  createRoot(container).render(astryx(<ViewerPanel {...deps} apiRef={apiRef} />))
  return { apiRef }
}

export function mountCypherDrawer(
  container: HTMLElement,
  deps: CypherDrawerDeps,
): { apiRef: { current: CypherDrawerApi | null } } {
  const apiRef: { current: CypherDrawerApi | null } = { current: null }
  const props: CypherDrawerProps = { deps, apiRef }
  createRoot(container).render(
    astryx(
      <NuqsAdapter>
        <QueryClientProvider client={queryClient}>
          <CypherDrawer {...props} />
        </QueryClientProvider>
      </NuqsAdapter>,
    ),
  )
  return { apiRef }
}
