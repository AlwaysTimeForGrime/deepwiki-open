import { useEffect, useRef, useState } from 'react'
import Graph from 'graphology'
import { DEFAULT_STYLES, Sigma } from 'sigma'
import { DEFAULT_PRIMITIVES } from 'sigma/types'
import { pathLine } from 'sigma/rendering'
import type {
  FullEdgeState,
  FullGraphState,
  FullNodeState,
  StylesDeclaration,
} from 'sigma/types'
import type {
  EdgeAttrs,
  EdgeState,
  GraphAttrs,
  GraphFile,
  GraphState,
  NodeAttrs,
  NodeState,
  ViewerGraph,
  ViewerSigma,
} from '../graph/types'

interface Tooltip {
  x: number
  y: number
  text: string
}

interface FlyTo {
  key: string
  n: number
}

const NODE_STATE_CLEAR: NodeState = {
  isFocused: false,
  isNeighbor: false,
  isSelected: false,
  isOnPath: false,
  focusDist: 99,
}
const EDGE_STATE_CLEAR: EdgeState = {
  isFocused: false,
  isOnPath: false,
  focusDist: 99,
}
const GRAPH_STATE_CLEAR: GraphState = { zoomTier: 0, pathActive: false }

/* Groups treated as visual noise at overview zoom (semantic zoom tier 0). */
const SMALL_GROUPS = new Set([
  'Chunk',
  'Variable',
  'ExternalFunction',
  'ExternalClass',
])

/* Metrics carried on node attrs for color-by-mode. */
const METRIC_KEYS = [
  'pagerank',
  'dagLevel',
  'louvain',
  'leiden',
  'inCycle',
  'betweenness',
  'harmonicCentrality',
  'katzCentrality',
  'callSites',
  'inDegree',
  'outDegree',
  'core',
  'eccentricity',
] as const

/* Edge types usable for path queries (semantic layer, no syntax skeleton). */
const PATH_EDGE_TYPES = new Set([
  'CALLS',
  'CALLS_EXTERNAL',
  'REFERENCES',
  'REFERENCES_EXTERNAL',
  'IMPORTS',
  'INSTANTIATES',
  'INHERITS',
  'OVERRIDES',
  'RAISES',
  'EVAL_TYPE',
])

const COLOR_STOPS = ['#1b2a4a', '#4e79a7', '#76b7b2', '#edc948', '#e15759']

function lerpColor(t: number): string {
  const stops = COLOR_STOPS.length - 1
  const x = Math.min(1, Math.max(0, t)) * stops
  const i = Math.min(stops - 1, Math.floor(x))
  const f = x - i
  const a = parseInt(COLOR_STOPS[i].slice(1), 16)
  const b = parseInt(COLOR_STOPS[i + 1].slice(1), 16)
  const ch = (s: number) =>
    Math.round(((a >> s) & 255) * (1 - f) + ((b >> s) & 255) * f)
  return `#${((ch(16) << 16) | (ch(8) << 8) | ch(0)).toString(16).padStart(6, '0')}`
}

type Ranges = Record<string, [number, number]>

function computeRanges(nodes: GraphFile['nodes']): Ranges {
  const ranges: Ranges = {}
  for (const m of METRIC_KEYS) {
    let lo = Infinity
    let hi = -Infinity
    for (const n of nodes) {
      const v = n[m]
      if (typeof v === 'number' && Number.isFinite(v)) {
        if (v < lo) lo = v
        if (v > hi) hi = v
      }
    }
    if (lo !== Infinity) ranges[m] = [lo, hi]
  }
  return ranges
}

function metricColor(
  attrs: NodeAttrs,
  mode: string,
  ranges: Ranges,
): string {
  const fallback = String(attrs.color ?? '#999')
  if (mode === 'group') return fallback
  if (mode === 'louvain' || mode === 'leiden') {
    const v = attrs[mode]
    if (typeof v === 'number') {
      return `hsl(${Math.round((v * 137.508) % 360)} 65% 55%)`
    }
    return fallback
  }
  if (mode === 'inCycle') {
    return attrs.inCycle ? '#ff5252' : fallback
  }
  const r = ranges[mode]
  const v = attrs[mode]
  if (!r || typeof v !== 'number') return fallback
  const t = r[1] === r[0] ? 0.5 : (v - r[0]) / (r[1] - r[0])
  return lerpColor(t)
}

type ViewerStyles = StylesDeclaration<
  NodeAttrs,
  EdgeAttrs,
  NodeState,
  EdgeState,
  GraphState
>

function buildStyles(mode: string, ranges: Ranges): ViewerStyles {
  return {
    nodes: {
      ...DEFAULT_STYLES.nodes,
      x: { attribute: 'x' },
      y: { attribute: 'y' },
      size: (
        attrs: NodeAttrs,
        state: FullNodeState<NodeState>,
        gs: FullGraphState<GraphState>,
      ) => {
        const base = typeof attrs.size === 'number' ? attrs.size : 4
        let s = base
        if (state.isSelected) s *= 1.8
        else if (state.isHovered) s *= 1.3
        if (gs.zoomTier === 0 && SMALL_GROUPS.has(String(attrs.group))) s *= 0.55
        if (state.isOnPath) s *= 1.4
        return s
      },
      color: (attrs: NodeAttrs) => metricColor(attrs, mode, ranges),
      labelColor: {
        whenState: 'isHovered' as const,
        then: '#000000',
        else: '#ffffff',
      },
      opacity: (
        attrs: NodeAttrs,
        state: FullNodeState<NodeState>,
        gs: FullGraphState<GraphState>,
      ) => {
        if (gs.pathActive) return state.isOnPath ? 1 : 0.03
        if (state.isSelected) return 1
        const size = typeof attrs.size === 'number' ? attrs.size : 4
        const d = state.focusDist
        if (d === 1) return 1
        if (d < 98) return Math.max(0.03, 0.6 * Math.pow(0.4, d))
        if (d === 98) {
          return gs.zoomTier === 0 ? 0.04 : Math.min(0.3, 0.05 * size)
        }
        if (gs.zoomTier === 0) return 0.07
        return Math.min(0.85, 0.12 * size)
      },
      labelVisibility: (
        attrs: NodeAttrs,
        state: FullNodeState<NodeState>,
        gs: FullGraphState<GraphState>,
      ) => {
        if (gs.pathActive) return state.isOnPath ? 'visible' : 'hidden'
        if (!state.isFocused) return 'hidden'
        if (gs.zoomTier === 0 && SMALL_GROUPS.has(String(attrs.group))) {
          return 'hidden'
        }
        return state.isHovered ? 'visible' : 'auto'
      },
    },
    edges: {
      ...DEFAULT_STYLES.edges,
      size: {
        whenState: 'isOnPath' as const,
        then: 2.5,
        else: { attribute: 'size', defaultValue: 0.5 },
      },
      visibility: (
        _attrs: EdgeAttrs,
        state: FullEdgeState<EdgeState>,
        gs: FullGraphState<GraphState>,
      ) => (gs.zoomTier === 0 && !state.isOnPath ? 'hidden' : 'visible'),
      opacity: (
        _attrs: EdgeAttrs,
        state: FullEdgeState<EdgeState>,
        gs: FullGraphState<GraphState>,
      ) => {
        if (gs.pathActive) return state.isOnPath ? 0.95 : 0.02
        const d = state.focusDist
        if (d === 0) return 0.95
        if (d === 98) return 0.015
        if (d < 99) return Math.max(0.015, 0.9 * Math.pow(0.3, d))
        return 0.04
      },
    },
  }
}

interface PathResult {
  nodes: Set<string>
  edges: Set<string>
}

function bfsPath(
  adj: Map<string, { to: string; edge: string }[]>,
  from: string,
  to: string,
): PathResult | null {
  if (from === to) return { nodes: new Set([from]), edges: new Set() }
  const prev = new Map<string, { node: string; edge: string }>()
  const queue = [from]
  const seen = new Set([from])
  while (queue.length > 0) {
    const cur = queue.shift()!
    for (const { to: nxt, edge } of adj.get(cur) ?? []) {
      if (seen.has(nxt)) continue
      seen.add(nxt)
      prev.set(nxt, { node: cur, edge })
      if (nxt === to) {
        const nodes = new Set<string>([to])
        const edges = new Set<string>()
        let walk = to
        while (walk !== from) {
          const p = prev.get(walk)!
          nodes.add(p.node)
          edges.add(p.edge)
          walk = p.node
        }
        return { nodes, edges }
      }
      queue.push(nxt)
    }
  }
  return null
}

export function GraphCanvas({
  data,
  hiddenGroups,
  hiddenEdgeTypes,
  selectedKey,
  onSelect,
  onPathRequest,
  flyTo,
  colorMode,
  pathEndpoints,
}: {
  data: GraphFile
  hiddenGroups: ReadonlySet<string>
  hiddenEdgeTypes: ReadonlySet<string>
  selectedKey: string | null
  onSelect: (key: string | null) => void
  onPathRequest: (from: string, to: string) => void
  flyTo: FlyTo | null
  colorMode: string
  pathEndpoints: [string, string] | null
}) @{
  const containerRef = useRef<HTMLDivElement | null>(null)
  const miniBoxRef = useRef<HTMLDivElement | null>(null)
  const miniRectRef = useRef<HTMLDivElement | null>(null)
  const sigmaRef = useRef<ViewerSigma | null>(null)
  const miniSigmaRef = useRef<ViewerSigma | null>(null)
  const graphRef = useRef<ViewerGraph | null>(null)
  const adjRef = useRef<Map<string, { to: string; edge: string }[]> | null>(null)
  const adjAllRef = useRef<Map<
    string,
    { to: string; edge: string }[]
  > | null>(null)
  const adjEveryRef = useRef<Map<
    string,
    { to: string }[]
  > | null>(null)
  const rangesRef = useRef<Ranges>({})
  const baseRatioRef = useRef<number | null>(null)
  const zoomTierRef = useRef(0)
  const pngWantedRef = useRef(false)
  const onSelectRef = useRef(onSelect)
  const onPathRef = useRef(onPathRequest)
  const selectedRef = useRef(selectedKey)
  const [tooltip, setTooltip] = useState<Tooltip | null>(null)

  useEffect(() => {
    onSelectRef.current = onSelect
    onPathRef.current = onPathRequest
    selectedRef.current = selectedKey
  }, [onSelect, onPathRequest, selectedKey])

  useEffect(() => {
    const container = containerRef.current
    const miniBox = miniBoxRef.current
    if (!container || !miniBox) return

    performance.mark('reflex:build-start')
    rangesRef.current = computeRanges(data.nodes)

    const graph = new Graph<NodeAttrs, EdgeAttrs, GraphAttrs>({
      type: 'directed',
      multi: true,
      allowSelfLoops: true,
    })
    for (const n of data.nodes) {
      const attrs: NodeAttrs = {
        x: n.x,
        y: n.y,
        size: n.size,
        color: n.color,
        label: n.label,
        rawLabel: n.rawLabel,
        group: n.group,
      }
      for (const k of METRIC_KEYS) {
        const v = n[k]
        if (v !== undefined) (attrs as Record<string, unknown>)[k] = v
      }
      graph.addNode(n.key, attrs)
    }
    for (const e of data.edges) {
      graph.addEdgeWithKey(e.key, e.source, e.target, {
        size: e.size,
        color: e.color,
        relType: e.relType,
      })
    }
    graphRef.current = graph

    // Path adjacency (semantic edges only), directed + undirected variants.
    const adj = new Map<string, { to: string; edge: string }[]>()
    const adjAll = new Map<string, { to: string; edge: string }[]>()
    const adjEvery = new Map<string, { to: string }[]>()
    const push = (
      m: Map<string, { to: string; edge: string }[]>,
      a: string,
      b: string,
      e: string,
    ) => {
      const l = m.get(a)
      if (l) l.push({ to: b, edge: e })
      else m.set(a, [{ to: b, edge: e }])
    }
    const pushEvery = (m: Map<string, { to: string }[]>, a: string, b: string) => {
      const l = m.get(a)
      if (l) l.push({ to: b })
      else m.set(a, [{ to: b }])
    }
    for (const e of data.edges) {
      pushEvery(adjEvery, e.source, e.target)
      pushEvery(adjEvery, e.target, e.source)
      if (!PATH_EDGE_TYPES.has(e.relType)) continue
      push(adj, e.source, e.target, e.key)
      push(adjAll, e.source, e.target, e.key)
      push(adjAll, e.target, e.source, e.key)
    }
    adjRef.current = adj
    adjAllRef.current = adjAll
    adjEveryRef.current = adjEvery
    performance.mark('reflex:graph-ready')

    const sigma = new Sigma<
      NodeAttrs,
      EdgeAttrs,
      GraphAttrs,
      NodeState,
      EdgeState,
      GraphState
    >(graph, container, {
      customNodeState: { ...NODE_STATE_CLEAR },
      customEdgeState: { ...EDGE_STATE_CLEAR },
      customGraphState: { ...GRAPH_STATE_CLEAR },
      primitives: {
        ...DEFAULT_PRIMITIVES,
        edges: {
          ...DEFAULT_PRIMITIVES.edges,
          paths: [pathLine()],
        },
      },
      settings: {
        renderEdgeLabels: false,
        hideEdgesOnMove: true,
        hideLabelsOnMove: true,
        enableEdgeEvents: false,
        labelDensity: 0.02,
        labelGridCellSize: 120,
        labelRenderedSizeThreshold: 12,
        stagePadding: 30,
        autoRescale: true,
        itemSizesReference: 'screen',
      },
      styles: buildStyles('group', rangesRef.current),
    })
    sigmaRef.current = sigma
    ;(window as unknown as Record<string, unknown>).viewerSigma = sigma
    performance.mark('reflex:sigma-ready')
    performance.measure(
      'reflex:graph-build',
      'reflex:build-start',
      'reflex:graph-ready',
    )
    performance.measure(
      'reflex:sigma-init',
      'reflex:graph-ready',
      'reflex:sigma-ready',
    )
    console.table(
      performance
        .getEntriesByType('measure')
        .filter((e) => e.name.startsWith('reflex:'))
        .map((e) => ({ stage: e.name, ms: Math.round(e.duration * 10) / 10 })),
    )

    /* ---- minimap: nodes-only twin graph ---- */
    const miniGraph = new Graph<NodeAttrs, EdgeAttrs, GraphAttrs>({
      type: 'undirected',
    })
    for (const n of data.nodes) {
      miniGraph.addNode(n.key, {
        x: n.x,
        y: n.y,
        size: 1.1,
        color: n.color,
        label: '',
        rawLabel: '',
        group: n.group,
      })
    }
    const miniSigma = new Sigma<
      NodeAttrs,
      EdgeAttrs,
      GraphAttrs,
      NodeState,
      EdgeState,
      GraphState
    >(miniGraph, miniBox, {
      customNodeState: { ...NODE_STATE_CLEAR },
      customEdgeState: { ...EDGE_STATE_CLEAR },
      customGraphState: { ...GRAPH_STATE_CLEAR },
      settings: {
        renderLabels: false,
        renderEdgeLabels: false,
        labelDensity: 0,
        stagePadding: 0,
        autoRescale: true,
        itemSizesReference: 'screen',
      },
      styles: {
        nodes: {
          x: { attribute: 'x' },
          y: { attribute: 'y' },
          size: { attribute: 'size', defaultValue: 1 },
          color: { attribute: 'color', defaultValue: '#666' },
          visibility: {
            whenState: 'isHidden',
            then: 'hidden',
            else: 'visible',
          },
        },
        edges: {
          size: { attribute: 'size', defaultValue: 0.5 },
          color: { attribute: 'color', defaultValue: '#ccc' },
          visibility: {
            whenState: 'isHidden',
            then: 'hidden',
            else: 'visible',
          },
        },
      },
    })
    miniSigmaRef.current = miniSigma

    /* ---- camera: zoom tier + minimap viewport sync ---- */
    const syncMinimap = () => {
      const rect = miniRectRef.current
      const dims = sigma.getDimensions()
      if (!rect || dims.width === 0) return
      const tl = sigma.viewportToGraph({ x: 0, y: 0 })
      const br = sigma.viewportToGraph({ x: dims.width, y: dims.height })
      const a = miniSigma.graphToViewport(tl)
      const b = miniSigma.graphToViewport(br)
      const x = Math.min(a.x, b.x)
      const y = Math.min(a.y, b.y)
      rect.style.left = `${x}px`
      rect.style.top = `${y}px`
      rect.style.width = `${Math.abs(b.x - a.x)}px`
      rect.style.height = `${Math.abs(b.y - a.y)}px`
    }
    const onCamUpdate = (state: { ratio: number }) => {
      if (baseRatioRef.current === null) baseRatioRef.current = state.ratio
      const zf = baseRatioRef.current / state.ratio
      const tier = zf > 4 ? 2 : zf > 1.8 ? 1 : 0
      if (tier !== zoomTierRef.current) {
        zoomTierRef.current = tier
        const pathActive = sigma.getGraphState().pathActive
        sigma.setSettings({ enableEdgeEvents: tier > 0 })
        sigma.setGraphState({ zoomTier: tier, pathActive })
      }
      syncMinimap()
    }
    sigma.getCamera().on('updated', onCamUpdate)
    sigma.on('resize', syncMinimap)

    /* ---- PNG export: capture on next rendered frame ---- */
    const onAfterRender = () => {
      if (!pngWantedRef.current) return
      pngWantedRef.current = false
      const src = sigma.getStageCanvas()
      const c = document.createElement('canvas')
      c.width = src.width
      c.height = src.height + 36
      const ctx = c.getContext('2d')
      if (!ctx) return
      ctx.drawImage(src, 0, 36)
      ctx.fillStyle = '#0d1117'
      ctx.fillRect(0, 0, c.width, 36)
      ctx.fillStyle = '#9aa4b2'
      ctx.font = '12px monospace'
      const m = data.meta
      ctx.fillText(
        `${m.snapshot} · ${m.nodeCount}n ${m.edgeCount}e · sha:${m.hash ?? '?'} · ${m.generated}`,
        10,
        23,
      )
      const a = document.createElement('a')
      a.href = c.toDataURL('image/png')
      a.download = `${m.snapshot}-graph.png`
      a.click()
    }
    sigma.on('afterRender', onAfterRender)

    /* ---- node/edge interaction ---- */
    const tipAt = (x: number, y: number, text: string) =>
      setTooltip({ x: x + 14, y: y + 14, text })
    const onEnterNode = (p: { node: string; event: { x: number; y: number } }) => {
      if (sigma.getNodeDisplayData(p.node)?.visibility === 'hidden') return
      const attrs = graph.getNodeAttributes(p.node)
      tipAt(p.event.x, p.event.y, attrs.rawLabel || attrs.label || p.node)
    }
    const onLeaveNode = () => setTooltip(null)
    const onEnterEdge = (p: { edge: string; event: { x: number; y: number } }) => {
      const ed = sigma.getEdgeDisplayData(p.edge)
      if (ed?.visibility === 'hidden') return
      const ea = graph.getEdgeAttributes(p.edge)
      const [s, t] = graph.extremities(p.edge)
      const sn = graph.getNodeAttributes(s).label
      const tn = graph.getNodeAttributes(t).label
      tipAt(p.event.x, p.event.y, `${ea.relType}\n${sn} → ${tn}`)
    }
    const onLeaveEdge = () => setTooltip(null)
    const onMouseMove = (coords: { x: number; y: number }) => {
      setTooltip((t) => (t ? { ...t, x: coords.x + 14, y: coords.y + 14 } : t))
    }
    const onClickNode = (p: {
      node: string
      event: { original: Event }
    }) => {
      if (sigma.getNodeDisplayData(p.node)?.visibility === 'hidden') return
      const orig = p.event.original as MouseEvent
      if (orig.shiftKey && selectedRef.current !== null) {
        onPathRef.current(selectedRef.current, p.node)
      } else {
        onSelectRef.current(p.node)
      }
    }
    const onClickStage = () => {
      onSelectRef.current(null)
    }

    sigma.on('enterNode', onEnterNode)
    sigma.on('leaveNode', onLeaveNode)
    sigma.on('enterEdge', onEnterEdge)
    sigma.on('leaveEdge', onLeaveEdge)
    sigma.on('clickNode', onClickNode)
    sigma.on('clickStage', onClickStage)
    const captor = sigma.getMouseCaptor()
    captor.on('mousemove', onMouseMove)

    return () => {
      sigma.getCamera().off('updated', onCamUpdate)
      sigma.off('resize', syncMinimap)
      sigma.off('afterRender', onAfterRender)
      sigma.off('enterNode', onEnterNode)
      sigma.off('leaveNode', onLeaveNode)
      sigma.off('enterEdge', onEnterEdge)
      sigma.off('leaveEdge', onLeaveEdge)
      sigma.off('clickNode', onClickNode)
      sigma.off('clickStage', onClickStage)
      captor.off('mousemove', onMouseMove)
      miniSigma.kill()
      miniSigmaRef.current = null
      sigma.kill()
      sigmaRef.current = null
      delete (window as unknown as Record<string, unknown>).viewerSigma
      graphRef.current = null
    }
  }, [data])

  // Fly-to from search.
  useEffect(() => {
    if (!flyTo) return
    const sigma = sigmaRef.current
    const graph = graphRef.current
    if (!sigma || !graph) return
    const attrs = graph.getNodeAttributes(flyTo.key)
    const fg = sigma.graphToFramedGraph({ x: attrs.x, y: attrs.y })
    const cur = sigma.getCamera().getState().ratio
    sigma.getCamera().animate(
      { x: fg.x, y: fg.y, ratio: cur * 0.3 },
      { duration: 600 },
    )
  }, [flyTo])

  // Color-by-metric mode.
  useEffect(() => {
    const sigma = sigmaRef.current
    if (!sigma) return
    sigma.setStyles(buildStyles(colorMode, rangesRef.current))
    sigma.refresh()
  }, [colorMode])

  // Path highlight.
  useEffect(() => {
    const sigma = sigmaRef.current
    const graph = graphRef.current
    if (!sigma || !graph) return

    const clearPath = () => {
      const ns: string[] = []
      graph.forEachNode((k) => ns.push(k))
      sigma.setNodesState(ns, { isOnPath: false })
      const es: string[] = []
      graph.forEachEdge((k) => es.push(k))
      sigma.setEdgesState(es, { isOnPath: false })
      sigma.setGraphState({
        zoomTier: zoomTierRef.current,
        pathActive: false,
      })
      sigma.refresh()
    }

    if (!pathEndpoints) {
      clearPath()
      return
    }
    const [from, to] = pathEndpoints
    const directed = bfsPath(adjRef.current!, from, to)
    const path = directed ?? bfsPath(adjAllRef.current!, from, to)
    if (!path) {
      clearPath()
      return
    }

    const onN: string[] = []
    const offN: string[] = []
    graph.forEachNode((k) => (path.nodes.has(k) ? onN : offN).push(k))
    sigma.setNodesState(onN, { isOnPath: true })
    sigma.setNodesState(offN, { isOnPath: false })
    const onE: string[] = []
    const offE: string[] = []
    graph.forEachEdge((k) => (path.edges.has(k) ? onE : offE).push(k))
    sigma.setEdgesState(onE, { isOnPath: true })
    sigma.setEdgesState(offE, { isOnPath: false })
    sigma.setGraphState({
      zoomTier: zoomTierRef.current,
      pathActive: true,
    })
    sigma.refresh()
  }, [pathEndpoints, data])

  // Neighborhood ghost-focus.
  useEffect(() => {
    const sigma = sigmaRef.current
    if (!sigma) return
    const graph = sigma.getGraph()

    if (selectedKey === null) {
      const allNodes: string[] = []
      graph.forEachNode((key) => allNodes.push(key))
      sigma.setNodesState(allNodes, {
        isFocused: false,
        isNeighbor: false,
        isSelected: false,
        focusDist: 99,
      })
      const allEdges: string[] = []
      graph.forEachEdge((key) => allEdges.push(key))
      sigma.setEdgesState(allEdges, {
        isFocused: false,
        focusDist: 99,
      })
      sigma.refresh()
      return
    }

    /* BFS hop distance from the selected node (all edge types, undirected),
       capped — edge opacity decays with min(endpoint distances). */
    const MAX_HOPS = 4
    const dist = new Map<string, number>([[selectedKey, 0]])
    let frontier = [selectedKey]
    const adjEvery = adjEveryRef.current
    for (let d = 1; d <= MAX_HOPS && frontier.length > 0; d++) {
      const next: string[] = []
      for (const n of frontier) {
        for (const { to } of adjEvery?.get(n) ?? []) {
          if (!dist.has(to)) {
            dist.set(to, d)
            next.push(to)
          }
        }
      }
      frontier = next
    }
    const nodesByDist = new Map<number, string[]>()
    graph.forEachNode((key) => {
      const d = dist.get(key) ?? 98
      const l = nodesByDist.get(d)
      if (l) l.push(key)
      else nodesByDist.set(d, [key])
    })
    for (const [d, keys] of nodesByDist) {
      sigma.setNodesState(keys, {
        isFocused: d <= 1,
        isNeighbor: d === 1,
        isSelected: d === 0,
        isOnPath: false,
        focusDist: d,
      })
    }

    const byDist = new Map<number, string[]>()
    graph.forEachEdge((key, _attrs, source, target) => {
      const d = Math.min(dist.get(source) ?? 98, dist.get(target) ?? 98)
      const l = byDist.get(d)
      if (l) l.push(key)
      else byDist.set(d, [key])
    })
    for (const [d, keys] of byDist) {
      sigma.setEdgesState(keys, {
        isFocused: d === 0,
        focusDist: d,
        isOnPath: false,
      })
    }
    sigma.refresh()
  }, [selectedKey, data])

  // Group/type filter: isHidden state.
  useEffect(() => {
    const sigma = sigmaRef.current
    if (!sigma) return
    const graph = sigma.getGraph()

    const hideNodes: string[] = []
    const showNodes: string[] = []
    graph.forEachNode((key, attrs) => {
      ;(hiddenGroups.has(String(attrs.group)) ? hideNodes : showNodes).push(key)
    })
    if (hideNodes.length > 0) sigma.setNodesState(hideNodes, { isHidden: true })
    if (showNodes.length > 0) sigma.setNodesState(showNodes, { isHidden: false })

    const hideEdges: string[] = []
    const showEdges: string[] = []
    graph.forEachEdge((key, attrs) => {
      ;(hiddenEdgeTypes.has(String(attrs.relType)) ? hideEdges : showEdges).push(
        key,
      )
    })
    if (hideEdges.length > 0) sigma.setEdgesState(hideEdges, { isHidden: true })
    if (showEdges.length > 0) sigma.setEdgesState(showEdges, { isHidden: false })

    sigma.refresh()
  }, [hiddenGroups, hiddenEdgeTypes])

  <>
    <style>
      .canvas-wrap {
        position: relative;
        flex: 1;
        min-height: 0;
      }
      .canvas {
        position: absolute;
        inset: 0;
        background: #111;
      }
      .minimap {
        position: absolute;
        right: 8px;
        bottom: 8px;
        width: 190px;
        height: 140px;
        background: #0a0a0acc;
        border: 1px solid #333;
        border-radius: 6px;
        overflow: hidden;
        z-index: 6;
      }
      .minimap-canvas {
        position: absolute;
        inset: 0;
      }
      .mini-rect {
        position: absolute;
        border: 1px solid #7aa2f7;
        background: #7aa2f722;
        border-radius: 2px;
        pointer-events: none;
      }
      .tooltip {
        position: absolute;
        pointer-events: none;
        background: #222;
        color: #eee;
        padding: 6px 9px;
        font: 11px monospace;
        border-radius: 4px;
        white-space: pre;
        z-index: 5;
      }
      .png-btn {
        position: absolute;
        right: 8px;
        top: 8px;
        background: #2a2a2a;
        color: #bbb;
        border: 1px solid #444;
        border-radius: 4px;
        font: 10px monospace;
        padding: 3px 8px;
        cursor: pointer;
        z-index: 10;
      }
      .png-btn:hover {
        background: #3a3a3a;
        color: #eee;
      }
    </style>
    <div className="canvas-wrap">
      <div ref={containerRef} className="canvas" />
      <div className="minimap">
        <div ref={miniBoxRef} className="minimap-canvas" />
        <div ref={miniRectRef} className="mini-rect" />
      </div>
      <button
        className="png-btn"
        aria-label="export PNG"
        onClick={() => {
          pngWantedRef.current = true
        }}
      >
        PNG
      </button>
      @if (tooltip) {
        <div
          className="tooltip"
          style={{ left: tooltip.x, top: tooltip.y }}
        >
          {tooltip.text}
        </div>
      }
    </div>
  </>
}
