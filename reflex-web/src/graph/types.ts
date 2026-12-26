import type Graph from 'graphology'
import type { Sigma } from 'sigma'

export interface GraphNodeData {
  key: string
  x: number
  y: number
  size: number
  color: string
  label: string
  rawLabel: string
  group: string
  path: string
  pagerank?: number
  dagLevel?: number
  core?: number
  inCycle?: boolean
  louvain?: number
  leiden?: number
  callSites?: number
  inDegree?: number
  outDegree?: number
  katzCentrality?: number
  harmonicCentrality?: number
  authorityScore?: number
  hubScore?: number
  effectiveSize?: number
  localConstraint?: number
  diversity?: number
  eccentricity?: number
  componentDiameter?: number
  subgraphCentrality?: number
  weightedPagerank?: number
  betweenness?: number
  closeness?: number
  eigenvector?: number
  triangles?: number
  clustering?: number
  sccSize?: number
  componentSize?: number
  [key: string]: unknown
}

export interface GraphEdgeData {
  key: string
  source: string
  target: string
  size: number
  color: string
  relType: string
}

export interface GraphFile {
  meta: {
    snapshot: string
    hash?: string
    generated: string
    nodeCount: number
    edgeCount: number
  }
  nodes: GraphNodeData[]
  edges: GraphEdgeData[]
}

export interface SnapshotEntry {
  id: string
  file: string
  meta: GraphFile['meta']
}

export interface SnapshotManifest {
  snapshots: SnapshotEntry[]
}

/* ---- sigma/graphology attribute & state types ---- */

export interface NodeAttrs {
  x: number
  y: number
  size: number
  color: string
  label: string
  rawLabel: string
  group: string
  pagerank?: number
  dagLevel?: number
  louvain?: number
  leiden?: number
  inCycle?: boolean
  betweenness?: number
  harmonicCentrality?: number
  katzCentrality?: number
  callSites?: number
  inDegree?: number
  outDegree?: number
  core?: number
  [key: string]: unknown
}

export interface EdgeAttrs {
  size: number
  color: string
  relType: string
  [key: string]: unknown
}

export interface NodeState {
  isFocused: boolean
  isNeighbor: boolean
  isSelected: boolean
  isOnPath: boolean
  focusDist: number
}

export interface EdgeState {
  isFocused: boolean
  isOnPath: boolean
  focusDist: number
}

export interface GraphState {
  zoomTier: number
  pathActive: boolean
}

export type GraphAttrs = Record<string, unknown>
export type ViewerGraph = Graph<NodeAttrs, EdgeAttrs, GraphAttrs>
export type ViewerSigma = Sigma<
  NodeAttrs,
  EdgeAttrs,
  GraphAttrs,
  NodeState,
  EdgeState,
  GraphState
>
