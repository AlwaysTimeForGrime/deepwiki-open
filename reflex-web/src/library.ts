/* Saved library — phrases (parameterized cypher templates) and
 * perspectives (named filter/style snapshots), persisted to
 * localStorage. Shared by ViewerPanel, the Ctrl+K palette, and the
 * search chips so all three see the same data. */

import { lsGetMigrated, lsSet } from './ls'

export interface Phrase {
  id: string
  label: string
  query: string
  params?: Record<string, string>
}
export interface Perspective {
  name: string
  artifactId?: string
  state: {
    groups: string[]
    relTypes: string[]
    colorBy: string | null
    sizeBy: string | null
    metric: string | null
    range: [number, number] | null
    showHulls: boolean
    hubEdgesOnly: boolean
    showShelf: boolean
  }
  phrases?: Phrase[]
}

const LS = {
  perspectives: 'reflex.viewer.perspectives.v1',
  phrases: 'reflex.viewer.phrases.v1',
} as const

const LS_LEGACY = {
  perspectives: 'reflex.spike.perspectives.v1',
  phrases: 'reflex.spike.phrases.v1',
} as const

export const DEFAULT_PHRASES: Phrase[] = [
  {
    id: 'callers',
    label: 'Callers of $fn',
    query:
      'MATCH (c)-[:CALLS]->(f:Function) WHERE f.name CONTAINS $fn ' +
      'OR f.qualified_name CONTAINS $fn RETURN c, f LIMIT 100',
  },
  {
    id: 'callees',
    label: 'Callees of $fn',
    query:
      'MATCH (f:Function)-[:CALLS]->(c) WHERE f.name CONTAINS $fn ' +
      'OR f.qualified_name CONTAINS $fn RETURN f, c LIMIT 100',
  },
  {
    id: 'path',
    label: 'Path $a to $b',
    query:
      'MATCH p = shortestPath((a)-[*..6]-(b)) WHERE a.name = $a ' +
      'AND b.name = $b RETURN p LIMIT 1',
  },
  {
    id: 'census',
    label: 'Label census',
    query:
      'MATCH (n) UNWIND labels(n) AS l RETURN l, count(*) AS nodes ' +
      'ORDER BY nodes DESC',
  },
  {
    id: 'importers',
    label: 'Importers of $path',
    query:
      'MATCH (a)-[:IMPORTS]->(b) WHERE b.path CONTAINS $path ' +
      'RETURN a.path AS importer, b.path AS module LIMIT 50',
  },
]

export function loadPhrases(): Phrase[] {
  return (
    lsGetMigrated<Phrase[] | null>(LS.phrases, LS_LEGACY.phrases, null) ??
    DEFAULT_PHRASES
  )
}

export function savePhrases(phrases: Phrase[]) {
  lsSet(LS.phrases, phrases)
}

export function loadPerspectives(): Perspective[] {
  return lsGetMigrated<Perspective[]>(
    LS.perspectives,
    LS_LEGACY.perspectives,
    [],
  )
}

export function savePerspectives(perspectives: Perspective[]) {
  lsSet(LS.perspectives, perspectives)
}
