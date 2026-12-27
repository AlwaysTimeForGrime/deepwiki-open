/* Shared graph-metadata shapes — kept dependency-free so both spike.ts
 * (canvas/panel) and cypherDrawer.ts (query workbench) can import them
 * without a runtime cycle. */

export interface MetaNode {
  key: string
  nodeKey?: string
  x: number
  y: number
  size: number
  color: string
  label: string
  rawLabel: string
  group: string
  path?: string
  [k: string]: unknown
}
export interface MetaEdge {
  key: string
  source: string
  target: string
  size: number
  color: string
  relType: string
}
export interface GraphFile {
  meta?: { artifactId?: string }
  nodes: MetaNode[]
  edges: MetaEdge[]
}
