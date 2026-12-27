/* Mount helpers for the small React islands — plain TSX so createRoot +
 * JSX live outside the .tsrx template syntax. Called once by viewer.ts. */

import { createRoot } from 'react-dom/client'

import { NodeInfo } from './NodeInfo.tsrx'
import { SceneBadge } from './SceneBadge.tsrx'
import { SearchBar, type SearchBarProps } from './SearchBar.tsrx'

export function mountNodeInfo(container: HTMLElement) {
  createRoot(container).render(<NodeInfo />)
}

export function mountSceneBadge(container: HTMLElement) {
  createRoot(container).render(<SceneBadge />)
}

export function mountSearchBar(
  container: HTMLElement,
  props: SearchBarProps,
) {
  createRoot(container).render(<SearchBar {...props} />)
}
