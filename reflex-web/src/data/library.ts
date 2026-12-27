/* Saved library — phrases (parameterized cypher templates) and
 * perspectives (named filter/style snapshots), persisted to
 * localStorage. Shared by ViewerPanel, the Ctrl+K palette, and the
 * search chips so all three see the same data. */

import { lsGetMigrated, lsSet } from '../core/ls'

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

/* Built-in one-click queries for the Ctrl+K palette — no $params, run
 * immediately. Unlike DEFAULT_PHRASES (user-editable templates) these
 * are fixed presets; every query below was verified against the live
 * service (prop names: name/path/line_number/pagerank; IMPORTS is
 * File->File, DECLARES is Class->member). */
export interface PresetQuery {
  id: string
  label: string
  query: string
}

export const PRESET_QUERIES: PresetQuery[] = [
  {
    id: 'top-functions',
    label: 'Top functions by pagerank',
    query:
      'MATCH (f:Function) RETURN f ORDER BY f.pagerank DESC LIMIT 50',
  },
  {
    id: 'top-classes',
    label: 'Top classes by pagerank',
    query:
      'MATCH (c:Class) RETURN c ORDER BY c.pagerank DESC LIMIT 50',
  },
  {
    id: 'call-graph',
    label: 'Call graph (Function CALLS)',
    query: 'MATCH (a:Function)-[:CALLS]->(b) RETURN a, b LIMIT 200',
  },
  {
    id: 'file-imports',
    label: 'File import graph',
    query: 'MATCH (a:File)-[:IMPORTS]->(b:File) RETURN a, b LIMIT 200',
  },
  {
    id: 'class-members',
    label: 'Class members (DECLARES)',
    query: 'MATCH (c:Class)-[:DECLARES]->(m) RETURN c, m LIMIT 200',
  },
  {
    id: 'inheritance',
    label: 'Class inheritance',
    query: 'MATCH (c:Class)-[:INHERITS]->(b) RETURN c, b LIMIT 100',
  },
  {
    id: 'external-calls',
    label: 'External calls',
    query:
      'MATCH (f)-[:CALLS_EXTERNAL]->(e:ExternalFunction) RETURN f, e LIMIT 100',
  },
  {
    id: 'exceptions',
    label: 'Exceptions raised',
    query: 'MATCH (f:Function)-[:RAISES]->(e) RETURN f, e LIMIT 100',
  },
  {
    id: 'repo-files',
    label: 'Repository file tree',
    query:
      'MATCH (r:Repository)-[:CONTAINS]->(f:File) RETURN r, f LIMIT 100',
  },
  {
    id: 'files',
    label: 'All files (A–Z)',
    query: 'MATCH (f:File) RETURN f ORDER BY f.path LIMIT 100',
  },
  {
    id: 'variables',
    label: 'Variables',
    query: 'MATCH (v:Variable) RETURN v LIMIT 100',
  },
  {
    id: 'repositories',
    label: 'Repositories',
    query: 'MATCH (r:Repository) RETURN r',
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
