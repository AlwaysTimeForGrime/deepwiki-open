/* Snapshot query service client — GoF Gateway + State.
 *
 * Owns the /svc transport (GET + POST), the up/down/checking state
 * machine, and failure latching. Callers inject the artifact id, a
 * graph-readiness preflight, and change/fail callbacks so this module
 * never touches the DOM or canvas. `svcState`/`svcErr` are live
 * bindings: importers always read the current values. */

import type { z } from 'zod'

import { setSvcInfo, type SvcState } from '../core/state'
import { healthSchema, serviceErrorSchema } from './schemas'

export const SVC = '/svc'
const SVC_TIMEOUT_MS = 2500

export let svcState: SvcState = 'checking'
export let svcErr = ''

export function describeErr(e: unknown): string {
  if (e instanceof DOMException && e.name === 'TimeoutError') return 'timeout'
  if (e instanceof TypeError) return 'unreachable'
  return e instanceof Error ? e.message : 'error'
}

export function svcText(): string {
  if (svcState === 'ok') return 'Graph service connected'
  if (svcState === 'checking') return 'svc :5300 probing…'
  return `svc :5300 offline (${svcErr}) — client-side, click to retry`
}

// Every service call is time-boxed; a transport failure/timeout marks the
// service down immediately (fail fast, stop paying the latency). An HTTP
// error means the service answered — that call falls back, state stays.
export class ServiceStatusError extends Error {
  readonly status: number
  constructor(status: number) {
    super(`HTTP ${status}`)
    this.status = status
  }
}

// POST counterpart to svcJson — used by /cypher and /expand. Carries the
// server's error `code` (readonly/syntax/timeout) so the UI can show it.
export class ServiceQueryError extends ServiceStatusError {
  readonly code?: string
  constructor(status: number, message: string, code?: string) {
    super(status)
    this.message = message
    this.code = code
  }
}

export interface ServiceDeps {
  artifactId: () => string | undefined
  /** Returns an error reason when the loaded graph can't serve queries. */
  graphReady: () => string | null
  /** Called when the service latches 'down' — clears expansion caches. */
  onFail: () => void
}

export interface QueryServiceClient {
  probe(): Promise<void>
  get<S extends z.ZodType>(schema: S, path: string, params: URLSearchParams): Promise<z.infer<S>>
  post<S extends z.ZodType>(
    schema: S,
    path: string,
    body: object,
    timeoutMs?: number,
  ): Promise<z.infer<S>>
  fail(e: unknown): void
}

export function createQueryService(deps: ServiceDeps): QueryServiceClient {
  function setState(state: SvcState, err = '') {
    svcState = state
    svcErr = err
    setSvcInfo(state, err) // mirror into the subscribable store
  }

  async function probe() {
    setState('checking')
    try {
      const notReady = deps.graphReady()
      if (notReady) throw new Error(notReady)
      const r = await fetch(`${SVC}/health`, {
        signal: AbortSignal.timeout(2000),
      })
      if (!r.ok) throw new Error(`HTTP ${r.status}`)
      const health = healthSchema.parse(await r.json())
      if (health.artifactId !== deps.artifactId()) throw new Error('snapshot artifact mismatch')
      setState('ok')
    } catch (e) {
      setState('down', describeErr(e))
    }
  }

  async function get<S extends z.ZodType>(
    schema: S,
    path: string,
    params: URLSearchParams,
  ): Promise<z.infer<S>> {
    const artifactId = deps.artifactId()
    if (!artifactId) throw new Error('missing snapshot artifact ID')
    params.set('artifact', artifactId)
    const r = await fetch(`${SVC}${path}?${params}`, {
      signal: AbortSignal.timeout(SVC_TIMEOUT_MS),
    })
    if (!r.ok) throw new ServiceStatusError(r.status)
    return schema.parse(await r.json())
  }

  async function post<S extends z.ZodType>(
    schema: S,
    path: string,
    body: object,
    timeoutMs = 12000,
  ): Promise<z.infer<S>> {
    const artifactId = deps.artifactId()
    if (!artifactId) throw new Error('missing snapshot artifact ID')
    const r = await fetch(`${SVC}${path}?artifact=${encodeURIComponent(artifactId)}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(timeoutMs),
    })
    if (!r.ok) {
      const j = serviceErrorSchema.catch({}).parse(await r.json().catch(() => ({})))
      throw new ServiceQueryError(r.status, j.error ?? `HTTP ${r.status}`, j.code)
    }
    return schema.parse(await r.json())
  }

  function fail(e: unknown) {
    if (e instanceof ServiceStatusError && e.status !== 409 && e.status < 500) return
    if (svcState !== 'ok') return
    svcState = 'down'
    svcErr =
      e instanceof ServiceStatusError && e.status === 409
        ? 'snapshot artifact mismatch'
        : describeErr(e)
    setSvcInfo('down', svcErr)
    deps.onFail()
  }

  return { probe, get, post, fail }
}
