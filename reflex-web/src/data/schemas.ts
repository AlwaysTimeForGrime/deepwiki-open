/* Runtime schemas for every untrusted payload crossing into the app —
 * graph-service wire responses and localStorage/hash-persisted shapes.
 * Types are z.infer of the schemas: one source of truth for both the
 * runtime check and the compile-time contract. */

import { z } from 'zod'

/* ---- service wire ---- */

export const edgeWireSchema = z.object({ s: z.string(), t: z.string(), type: z.string() })
export type EdgeWire = z.infer<typeof edgeWireSchema>

export const cypherResponseSchema = z.object({
  columns: z.array(z.string()),
  rows: z.array(z.array(z.unknown())),
  nodeKeys: z.array(z.string()),
  edgeKeys: z.array(edgeWireSchema),
  elapsedMs: z.number(),
  truncated: z.boolean(),
  truncatedBy: z.enum(['rows', 'bytes', 'both']).nullable(),
})
export type CypherResponse = z.infer<typeof cypherResponseSchema>

export const pathResponseSchema = z.object({ path: z.array(z.string()).nullable() })

export const searchResponseSchema = z.object({
  results: z.array(z.object({ nodeKey: z.string() })),
})

export const expandedNodeSchema = z.object({
  nodeKey: z.string(),
  viz_x: z.number(),
  viz_y: z.number(),
  label: z.string(),
})
export type ExpandedNode = z.infer<typeof expandedNodeSchema>

export const expansionPayloadSchema = z.object({
  center: z.string(),
  nodes: z.array(expandedNodeSchema),
  edges: z.array(edgeWireSchema),
})
export type ExpansionPayload = z.infer<typeof expansionPayloadSchema>

export const expandResponseSchema = z.object({
  nodeKeys: z.array(z.string()),
  edges: z.array(edgeWireSchema),
})

export const healthSchema = z.object({ artifactId: z.string().optional() })

/** Best-effort shape of a service error body ({error, code}). */
export const serviceErrorSchema = z.object({
  error: z.string().optional(),
  code: z.string().optional(),
})

/* ---- persisted state (localStorage / location.hash) ---- */

export const historyEntrySchema = z.object({
  query: z.string(),
  params: z.record(z.string(), z.unknown()),
  ts: z.number(),
})
export type HistoryEntry = z.infer<typeof historyEntrySchema>
export const historyListSchema = z.array(historyEntrySchema)

export const savedQuerySchema = z.object({
  name: z.string(),
  query: z.string(),
  params: z.record(z.string(), z.unknown()),
})
export type SavedQuery = z.infer<typeof savedQuerySchema>
export const savedQueryListSchema = z.array(savedQuerySchema)

export const phraseSchema = z.object({
  id: z.string(),
  label: z.string(),
  query: z.string(),
  params: z.record(z.string(), z.string()).optional(),
})
export type Phrase = z.infer<typeof phraseSchema>
export const phraseListSchema = z.array(phraseSchema)

export const perspectiveSchema = z.object({
  name: z.string(),
  artifactId: z.string().optional(),
  state: z.object({
    groups: z.array(z.string()),
    relTypes: z.array(z.string()),
    colorBy: z.string().nullable(),
    sizeBy: z.string().nullable(),
    metric: z.string().nullable(),
    range: z.tuple([z.number(), z.number()]).nullable(),
    showHulls: z.boolean(),
    hubEdgesOnly: z.boolean(),
    showShelf: z.boolean(),
  }),
  phrases: z.array(phraseSchema).optional(),
})
export type Perspective = z.infer<typeof perspectiveSchema>
export const perspectiveListSchema = z.array(perspectiveSchema)

export const linkStateSchema = z.object({
  v: z.literal(1).optional(),
  a: z.string().optional(),
  f: z
    .object({
      g: z.array(z.string()).optional(),
      r: z.array(z.string()).optional(),
      cb: z.string().nullable().optional(),
      sb: z.string().nullable().optional(),
      mt: z.string().nullable().optional(),
      rg: z.tuple([z.number(), z.number()]).nullable().optional(),
    })
    .optional(),
  d: z
    .object({
      h: z.boolean().optional(),
      hub: z.boolean().optional(),
      shelf: z.boolean().optional(),
      iso: z.boolean().optional(),
      mm: z.boolean().optional(),
    })
    .optional(),
  q: z.string().optional(),
  vw: z.enum(['graph', 'table', 'json']).optional(),
  sc: z.array(z.number()).optional(),
  hd: z.array(z.number()).optional(),
  pn: z.array(z.number()).optional(),
})
export type LinkState = z.infer<typeof linkStateSchema>
