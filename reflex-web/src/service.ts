/* Snapshot query service client — GoF Gateway + State.
 *
 * Owns the /svc transport (GET + POST), the up/down/checking state
 * machine, and failure latching. Callers inject the artifact id, a
 * graph-readiness preflight, and change/fail callbacks so this module
 * never touches the DOM or canvas. `svcState`/`svcErr` are live
 * bindings: importers always read the current values. */

import { setSvcInfo, type SvcState } from './state'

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
  /** Called after state transitions so views can repaint (svc pill etc.). */
  onChange: () => void
  /** Called when the service latches 'down' — clears expansion caches. */
  onFail: () => void
}

export interface QueryServiceClient {
  probe(): Promise<void>
  get<T>(path: string, params: URLSearchParams): Promise<T>
  post<T>(path: string, body: object, timeoutMs?: number): Promise<T>
  fail(e: unknown): void
}

export function createQueryService(deps: ServiceDeps): QueryServiceClient {
  function setState(state: SvcState, err = '') {
    svcState = state
    svcErr = err
    setSvcInfo(state, err) // mirror into the subscribable store
    deps.onChange()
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
      const health = (await r.json()) as { artifactId?: string }
      if (health.artifactId !== deps.artifactId())
        throw new Error('snapshot artifact mismatch')
      setState('ok')
    } catch (e) {
      setState('down', describeErr(e))
    }
  }

  async function get<T>(path: string, params: URLSearchParams): Promise<T> {
    const artifactId = deps.artifactId()
    if (!artifactId) throw new Error('missing snapshot artifact ID')
    params.set('artifact', artifactId)
    const r = await fetch(`${SVC}${path}?${params}`, {
      signal: AbortSignal.timeout(SVC_TIMEOUT_MS),
    })
    if (!r.ok) throw new ServiceStatusError(r.status)
    return (await r.json()) as T
  }

  async function post<T>(
    path: string,
    body: object,
    timeoutMs = 12000,
  ): Promise<T> {
    const artifactId = deps.artifactId()
    if (!artifactId) throw new Error('missing snapshot artifact ID')
    const r = await fetch(
      `${SVC}${path}?artifact=${encodeURIComponent(artifactId)}`,
      {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        signal: AbortSignal.timeout(timeoutMs),
      },
    )
    if (!r.ok) {
      const j = (await r.json().catch(() => ({}))) as {
        error?: string
        code?: string
      }
      throw new ServiceQueryError(r.status, j.error ?? `HTTP ${r.status}`, j.code)
    }
    return (await r.json()) as T
  }

  function fail(e: unknown) {
    if (
      e instanceof ServiceStatusError &&
      e.status !== 409 &&
      e.status < 500
    )
      return
    if (svcState !== 'ok') return
    svcState = 'down'
    svcErr =
      e instanceof ServiceStatusError && e.status === 409
        ? 'snapshot artifact mismatch'
        : describeErr(e)
    setSvcInfo('down', svcErr)
    deps.onChange()
    deps.onFail()
  }

  return { probe, get, post, fail }
}
