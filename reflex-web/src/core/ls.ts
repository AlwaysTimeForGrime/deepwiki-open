/* localStorage helpers — JSON parse/stringify wrappers; storage
 * failures are non-fatal for a dev tool. */

export function lsGet<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key)
    return raw ? (JSON.parse(raw) as T) : fallback
  } catch {
    return fallback
  }
}

export function lsSet(key: string, value: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(value))
  } catch {
    /* storage full or unavailable */
  }
}

/* Read `key`, falling back to a legacy key's value (copied forward on
 * first hit) — used once to migrate reflex.spike.* storage to
 * reflex.viewer.*. */
export function lsGetMigrated<T>(
  key: string,
  legacy: string,
  fallback: T,
): T {
  const v = lsGet<T | null>(key, null)
  if (v !== null) return v
  const old = lsGet<T | null>(legacy, null)
  if (old !== null) {
    lsSet(key, old)
    return old
  }
  return fallback
}
