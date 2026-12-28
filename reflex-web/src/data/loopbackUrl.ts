/* Shared loopback URL validator + sessionStorage resolver for ?ideBridge and ?svc params. */

const LOOPBACK_URL_RE = /^http:\/\/(127\.0\.0\.1|localhost):\d+$/

export interface LoopbackStorage {
  getItem(key: string): string | null
  setItem(key: string, value: string): void
}

export function normalizeLoopbackUrl(raw: string | null | undefined): string | null {
  if (!raw) return null
  const trimmed = raw.trim().replace(/\/+$/, '')
  return LOOPBACK_URL_RE.test(trimmed) ? trimmed : null
}

export function resolveLoopbackUrl(options: {
  paramName: string
  storageKey: string
  search?: string
  storage?: LoopbackStorage | null
}): string | null {
  const query = options.search ?? (typeof window !== 'undefined' ? window.location.search : '')
  const store =
    options.storage !== undefined
      ? options.storage
      : typeof window !== 'undefined'
        ? window.sessionStorage
        : null
  const fromParam = normalizeLoopbackUrl(new URLSearchParams(query).get(options.paramName))
  if (fromParam) {
    try {
      store?.setItem(options.storageKey, fromParam)
    } catch {
      /* sessionStorage unavailable — query value still applies for this load */
    }
    return fromParam
  }
  try {
    return normalizeLoopbackUrl(store?.getItem(options.storageKey) ?? null)
  } catch {
    return null
  }
}
