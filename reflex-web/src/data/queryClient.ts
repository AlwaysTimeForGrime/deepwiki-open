/* QueryClient for /cypher calls — identical (query, params, artifact)
 * requests are cached for the session, so re-running a query is
 * instant and concurrent triggers dedupe. Cypher results are
 * deterministic per artifact, hence staleTime: Infinity; errors are
 * never cached and retries stay off to preserve single-attempt
 * semantics (svcFail classification depends on the first failure). */

import { QueryClient } from '@tanstack/react-query'

export const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      retry: false,
      staleTime: Infinity,
    },
  },
})
