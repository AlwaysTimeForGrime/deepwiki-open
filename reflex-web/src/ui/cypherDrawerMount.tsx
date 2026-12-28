/* Mount helper for the cypher drawer — plain TSX so createRoot + JSX
 * live outside the .tsrx template syntax. Called once by viewer.ts;
 * returns the imperative api via apiRef for phrase/perspective callers. */

import { createRoot } from 'react-dom/client'
import { QueryClientProvider } from '@tanstack/react-query'
import { NuqsAdapter } from 'nuqs/adapters/react'

import { queryClient } from '../data/queryClient'
import { CypherDrawer, type CypherDrawerDeps, type CypherDrawerProps } from './CypherDrawer.tsrx'
import type { CypherDrawerApi } from '../data/cypher'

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
