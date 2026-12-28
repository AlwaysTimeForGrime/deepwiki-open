/* Browser -> VSCodium loopback jump helper (`POST /open` with `vscode://` fallback). */

export interface EditorLocation {
  path: string
  line?: number | undefined
}

const LOOPBACK_BRIDGE_RE = /^http:\/\/(127\.0\.0\.1|localhost):\d+$/
const BRIDGE_STORAGE_KEY = 'cerberus:ideBridge'

export function normalizeBridgeUrl(raw: string | null | undefined): string | null {
  if (!raw) return null
  const trimmed = raw.trim().replace(/\/+$/, '')
  return LOOPBACK_BRIDGE_RE.test(trimmed) ? trimmed : null
}

export interface BridgeStorage {
  getItem(key: string): string | null
  setItem(key: string, value: string): void
}

export function resolveIdeBridgeUrl(
  search?: string,
  storage?: BridgeStorage | null,
): string | null {
  const query = search ?? (typeof window !== 'undefined' ? window.location.search : '')
  const store =
    storage !== undefined ? storage : typeof window !== 'undefined' ? window.sessionStorage : null
  const fromParam = normalizeBridgeUrl(new URLSearchParams(query).get('ideBridge'))
  if (fromParam) {
    try {
      store?.setItem(BRIDGE_STORAGE_KEY, fromParam)
    } catch {
      /* sessionStorage unavailable — query value still applies for this load */
    }
    return fromParam
  }
  try {
    return normalizeBridgeUrl(store?.getItem(BRIDGE_STORAGE_KEY) ?? null)
  } catch {
    return null
  }
}

export function vscodeUriFor(loc: EditorLocation): string {
  return `vscode://file/${loc.path}${loc.line ? `:${loc.line}` : ''}`
}

export interface OpenInIdeOptions {
  bridgeUrl?: string | null
  fetchImpl?: typeof fetch
  openFallback?: (uri: string) => void
}

export async function openInIde(
  loc: EditorLocation,
  options: OpenInIdeOptions = {},
): Promise<'bridge' | 'uri'> {
  const bridgeUrl =
    options.bridgeUrl !== undefined ? normalizeBridgeUrl(options.bridgeUrl) : resolveIdeBridgeUrl()
  if (bridgeUrl) {
    const fetchImpl = options.fetchImpl ?? fetch
    try {
      const body = loc.line !== undefined ? { path: loc.path, line: loc.line } : { path: loc.path }
      const response = await fetchImpl(`${bridgeUrl}/open`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      })
      if (response.ok) return 'bridge'
    } catch {
      /* fall back cleanly to OS URI launch */
    }
  }
  const uri = vscodeUriFor(loc)
  if (options.openFallback) {
    options.openFallback(uri)
  } else if (typeof window !== 'undefined') {
    window.open(uri, '_blank')
  }
  return 'uri'
}
