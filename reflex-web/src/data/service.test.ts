// @vitest-environment happy-dom
/* service.ts — transport + state machine over real fetch, intercepted
 * by MSW. Pins: artifact param injection, schema parsing, HTTP vs
 * transport failure classification, error-code extraction, and the
 * up/down latch semantics. */

import { http, HttpResponse } from 'msw'
import { setupServer } from 'msw/node'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest'

import { z } from 'zod'

const server = setupServer()
beforeAll(() => server.listen({ onUnhandledRequest: 'error' }))
afterEach(() => server.resetHandlers())
afterAll(() => server.close())

import {
  createQueryService,
  describeErr,
  normalizeServiceUrl,
  resolveServiceBaseUrl,
  ServiceQueryError,
  type ServiceStorage,
  ServiceStatusError,
  SVC,
  svcState,
  svcText,
} from './service'
import { cypherResponseSchema } from './schemas'

const deps = {
  artifactId: () => 'art-1',
  graphReady: () => null,
  onFail: vi.fn(),
}
import { vi } from 'vitest'

const okBody = {
  columns: ['n'],
  rows: [[1]],
  nodeKeys: ['["A","x"]'],
  edgeKeys: [],
  elapsedMs: 1,
  truncated: false,
  truncatedBy: null,
}

beforeEach(() => {
  deps.onFail.mockClear()
})

describe('probe', () => {
  it('latches ok on a healthy matching artifact', async () => {
    server.use(http.get('*/svc/health', () => HttpResponse.json({ artifactId: 'art-1' })))
    const svc = createQueryService(deps)
    await svc.probe()
    expect(svcState).toBe('ok')
  })

  it('latches down on artifact mismatch', async () => {
    server.use(http.get('*/svc/health', () => HttpResponse.json({ artifactId: 'other' })))
    const svc = createQueryService(deps)
    await svc.probe()
    expect(svcState).toBe('down')
  })

  it('latches down when graph is not ready, without fetching', async () => {
    const svc = createQueryService({ ...deps, graphReady: () => 'no graph loaded' })
    await svc.probe()
    expect(svcState).toBe('down')
  })
})

describe('get', () => {
  it('injects the artifact param and parses through the schema', async () => {
    let seen = ''
    server.use(
      http.get('*/svc/search', ({ request }) => {
        seen = new URL(request.url).search
        return HttpResponse.json({ results: [{ nodeKey: 'k' }] })
      }),
    )
    const svc = createQueryService(deps)
    const out = await svc.get(
      z.object({ results: z.array(z.object({ nodeKey: z.string() })) }),
      '/search',
      new URLSearchParams('q=x'),
    )
    expect(out.results[0].nodeKey).toBe('k')
    expect(seen).toContain('artifact=art-1')
    expect(seen).toContain('q=x')
  })

  it('throws ServiceStatusError on HTTP failure', async () => {
    server.use(http.get('*/svc/search', () => new HttpResponse(null, { status: 503 })))
    const svc = createQueryService(deps)
    await expect(svc.get(z.any(), '/search', new URLSearchParams())).rejects.toBeInstanceOf(
      ServiceStatusError,
    )
  })
})

describe('post', () => {
  it('parses a cypher response and forwards the artifact', async () => {
    let body: unknown = null
    server.use(
      http.post('*/svc/cypher', async ({ request }) => {
        body = await request.json()
        expect(new URL(request.url).searchParams.get('artifact')).toBe('art-1')
        return HttpResponse.json(okBody)
      }),
    )
    const svc = createQueryService(deps)
    const out = await svc.post(cypherResponseSchema, '/cypher', { query: 'MATCH (n) RETURN n' })
    expect(out.columns).toEqual(['n'])
    expect(body).toEqual({ query: 'MATCH (n) RETURN n' })
  })

  it('extracts the server error code into ServiceQueryError', async () => {
    server.use(
      http.post('*/svc/cypher', () =>
        HttpResponse.json({ error: 'read-only snapshot', code: 'readonly' }, { status: 403 }),
      ),
    )
    const svc = createQueryService(deps)
    const err: unknown = await svc
      .post(cypherResponseSchema, '/cypher', {})
      .catch((e: unknown) => e)
    expect(err).toBeInstanceOf(ServiceQueryError)
    const qe = err as ServiceQueryError
    expect(qe.code).toBe('readonly')
    expect(qe.message).toBe('read-only snapshot')
  })
})

describe('fail latch', () => {
  it('only latches down from ok, and reports once', async () => {
    server.use(http.get('*/svc/health', () => HttpResponse.json({ artifactId: 'art-1' })))
    const svc = createQueryService(deps)
    await svc.probe()
    expect(svcState).toBe('ok')

    svc.fail(new ServiceStatusError(503))
    expect(svcState).toBe('down')
    expect(deps.onFail).toHaveBeenCalledTimes(1)

    // already down — second failure is a no-op
    svc.fail(new Error('again'))
    expect(deps.onFail).toHaveBeenCalledTimes(1)
  })

  it('ignores client errors that are not 409', async () => {
    server.use(http.get('*/svc/health', () => HttpResponse.json({ artifactId: 'art-1' })))
    const svc = createQueryService(deps)
    await svc.probe()
    svc.fail(new ServiceStatusError(404))
    expect(svcState).toBe('ok')
    expect(deps.onFail).not.toHaveBeenCalled()
  })
})

describe('describeErr', () => {
  it('classifies timeout/unreachable/generic', () => {
    expect(describeErr(new DOMException('t', 'TimeoutError'))).toBe('timeout')
    expect(describeErr(new TypeError('fetch failed'))).toBe('unreachable')
    expect(describeErr(new Error('boom'))).toBe('boom')
  })
})

function memoryServiceStorage(): ServiceStorage {
  const map = new Map<string, string>()
  return {
    getItem: (key) => map.get(key) ?? null,
    setItem: (key, value) => {
      map.set(key, value)
    },
  }
}

describe('resolveServiceBaseUrl', () => {
  it('accepts loopback ?svc= overrides cleanly, persists across navigation, and falls back to /svc', () => {
    expect(normalizeServiceUrl('http://127.0.0.1:54321/')).toBe('http://127.0.0.1:54321')
    expect(normalizeServiceUrl('https://evil.example:443')).toBeNull()

    const store = memoryServiceStorage()
    expect(resolveServiceBaseUrl('', store)).toBe(SVC)
    expect(resolveServiceBaseUrl('?svc=https://evil.example:443', store)).toBe(SVC)
    expect(resolveServiceBaseUrl('?svc=http://127.0.0.1:54321', store)).toBe(
      'http://127.0.0.1:54321',
    )
    expect(resolveServiceBaseUrl('', store)).toBe('http://127.0.0.1:54321')
  })

  it('probes an explicit loopback service base URL and displays its port when down', async () => {
    server.use(
      http.get('http://127.0.0.1:54321/health', () => HttpResponse.json({ artifactId: 'art-1' })),
    )
    const svc = createQueryService({ ...deps, baseUrl: 'http://127.0.0.1:54321' })
    await svc.probe()
    expect(svcState).toBe('ok')
    expect(svcText()).toBe('Graph service connected')

    svc.fail(new TypeError('fetch failed'))
    expect(svcState).toBe('down')
    expect(svcText()).toContain('svc :54321 offline')
  })
})
