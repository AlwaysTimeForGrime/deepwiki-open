/* Mount helper for the viewer panel — plain TSX so createRoot + JSX
 * live outside the .tsrx template syntax. Called once by viewer.ts;
 * returns the imperative api via apiRef for the command palette. */

import { createRoot } from 'react-dom/client'

import {
  ViewerPanel,
  type ViewerPanelApi,
  type ViewerPanelProps,
} from './ViewerPanel.tsrx'

export function mountPanel(
  container: HTMLElement,
  deps: Omit<ViewerPanelProps, 'apiRef'>,
): { apiRef: { current: ViewerPanelApi | null } } {
  const apiRef: { current: ViewerPanelApi | null } = { current: null }
  createRoot(container).render(<ViewerPanel {...deps} apiRef={apiRef} />)
  return { apiRef }
}
