/* Mount helper for the spike panel — plain TSX so createRoot + JSX
 * live outside the .tsrx template syntax. Called once by spike.ts. */

import { createRoot } from 'react-dom/client'

import { SpikePanel, type SpikePanelProps } from './SpikePanel.tsrx'

export function mountSpikePanel(
  container: HTMLElement,
  deps: SpikePanelProps,
) {
  createRoot(container).render(<SpikePanel {...deps} />)
}
