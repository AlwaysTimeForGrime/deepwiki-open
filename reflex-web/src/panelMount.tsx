/* Mount helper for the viewer panel — plain TSX so createRoot + JSX
 * live outside the .tsrx template syntax. Called once by viewer.ts. */

import { createRoot } from 'react-dom/client'

import { ViewerPanel, type ViewerPanelProps } from './ViewerPanel.tsrx'

export function mountPanel(
  container: HTMLElement,
  deps: ViewerPanelProps,
) {
  createRoot(container).render(<ViewerPanel {...deps} />)
}
