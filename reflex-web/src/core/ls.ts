/* localStorage helpers — JSON parse + zod-validated reads; storage
 * failures and schema mismatches are non-fatal for a dev tool (the
 * fallback wins, same as a corrupt entry always has). */

import type { z } from 'zod'

export function lsGetSchema<S extends z.ZodType>(
  key: string,
  schema: S,
  fallback: z.infer<S>,
): z.infer<S> {
  try {
    const raw = localStorage.getItem(key)
    if (!raw) return fallback
    const parsed = schema.safeParse(JSON.parse(raw))
    return parsed.success ? parsed.data : fallback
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
export function lsGetMigratedSchema<S extends z.ZodType>(
  key: string,
  legacy: string,
  schema: S,
  fallback: z.infer<S>,
): z.infer<S> {
  const item = schema.nullable()
  const v = lsGetSchema(key, item, null)
  if (v !== null) return v
  const old = lsGetSchema(legacy, item, null)
  if (old !== null) {
    lsSet(key, old)
    return old
  }
  return fallback
}
