/* Browser -> VSCodium loopback jump helper (`POST /open` with `vscode://` fallback). */

import { type LoopbackStorage, normalizeLoopbackUrl, resolveLoopbackUrl } from './loopbackUrl'

export interface EditorLocation {
  path: string
  line?: number | undefined
}

const BRIDGE_STORAGE_KEY = 'cerberus:ideBridge'

export type BridgeStorage = LoopbackStorage

export function normalizeBridgeUrl(raw: string | null | undefined): string | null {
  return normalizeLoopbackUrl(raw)
}

export function resolveIdeBridgeUrl(
  search?: string,
  storage?: BridgeStorage | null,
): string | null {
  return resolveLoopbackUrl({
    paramName: 'ideBridge',
    storageKey: BRIDGE_STORAGE_KEY,
    search,
    storage,
  })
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
