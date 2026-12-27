import {
  createInMemoryWindowSource,
  decodeGraph,
  GpuGraph,
  type GpuGraphNodeEvent,
  type OverlayColor,
  type OverlayFill,
  type OverlayPath,
  type OverlayPoint,
  type StaticGraph,
} from '@lodge-labs/gpu-graph'
import { resolveServicePath } from './query-identity'
import { SceneStore, type SceneMode } from './scene'

const hud = document.getElementById('hud') as HTMLDivElement
const tip = document.getElementById('tip') as HTMLDivElement
const info = document.getElementById('info') as HTMLDivElement
const search = document.getElementById('search') as HTMLInputElement
const suggest = document.getElementById('suggest') as HTMLDivElement
const container = document.getElementById('graph') as HTMLDivElement
const panel = document.getElementById('panel') as HTMLDivElement
const cyQuery = document.getElementById('cy-query') as HTMLTextAreaElement
const cyParams = document.getElementById('cy-params') as HTMLDivElement
const cyMode = document.getElementById('cy-mode') as HTMLSelectElement
const cyRun = document.getElementById('cy-run') as HTMLButtonElement
const cyHistory = document.getElementById('cy-history') as HTMLSelectElement
const cySaveName = document.getElementById('cy-savename') as HTMLInputElement
const cySave = document.getElementById('cy-save') as HTMLButtonElement
const cySaved = document.getElementById('cy-saved') as HTMLSelectElement
const cyDelete = document.getElementById('cy-delete') as HTMLButtonElement
const cyNote = document.getElementById('cy-note') as HTMLSpanElement
const cyResults = document.getElementById('cy-results') as HTMLDivElement
const cyStat = document.getElementById('cy-stat') as HTMLSpanElement
const sceneBadge = document.getElementById('scene-badge') as HTMLDivElement
const statsToggle = document.querySelector<HTMLInputElement>('#statstoggle input')
if (statsToggle) {
  hud.style.display = 'none'
  statsToggle.addEventListener('change', () => {
    hud.style.display = statsToggle.checked ? 'block' : 'none'
  })
}

interface MetaNode {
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
interface MetaEdge {
  key: string
  source: string
  target: string
  size: number
  color: string
  relType: string
}
interface GraphFile {
  meta?: { artifactId?: string }
  nodes: MetaNode[]
  edges: MetaEdge[]
}

const t0 = performance.now()
const SVC = '/svc'
const SVC_TIMEOUT_MS = 2500

// Snapshot query service: search, path and expansion go server-side
// when it's up; everything falls back to the client-side sidecar. State is
// surfaced in the #svc pill — 'down' latches on the first transport failure
// and only a manual retry (click the pill) re-probes.
type SvcState = 'checking' | 'ok' | 'down'
let svcState: SvcState = 'checking'
let svcErr = ''

function describeErr(e: unknown): string {
  if (e instanceof DOMException && e.name === 'TimeoutError') return 'timeout'
  if (e instanceof TypeError) return 'unreachable'
  return e instanceof Error ? e.message : 'error'
}

function svcText(): string {
  if (svcState === 'ok') return 'Graph service connected'
  if (svcState === 'checking') return 'svc :5300 probing…'
  return `svc :5300 offline (${svcErr}) — client-side, click to retry`
}

// The status row lives inside #panel, which renderPanel() rebuilds — look
// it up fresh each update rather than caching a reference.
function renderSvcPill() {
  const row = document.getElementById('svcrow')
  if (!row) return
  row.className = `svcrow ${svcState}`
  row.textContent = svcText()
  updateExpandButton()
}

async function probeService() {
  svcState = 'checking'
  svcErr = ''
  renderSvcPill()
  try {
    if (!artifactId || nodeKeyToIndex.size !== N) {
      throw new Error('re-export this graph for the service')
    }
    if (!matchesBinaryGraph()) throw new Error('regenerate graph.ggraph from graph.json')
    const r = await fetch(`${SVC}/health`, {
      signal: AbortSignal.timeout(2000),
    })
    if (!r.ok) throw new Error(`HTTP ${r.status}`)
    const health = (await r.json()) as { artifactId?: string }
    if (health.artifactId !== artifactId) throw new Error('snapshot artifact mismatch')
    svcState = 'ok'
  } catch (e) {
    svcState = 'down'
    svcErr = describeErr(e)
  }
  renderSvcPill()
}

// Every service call is time-boxed; a transport failure/timeout marks the
// service down immediately (fail fast, stop paying the latency). An HTTP
// error means the service answered — that call falls back, state stays.
class ServiceStatusError extends Error {
  readonly status: number
  constructor(status: number) {
    super(`HTTP ${status}`)
    this.status = status
  }
}

async function svcJson<T>(path: string, params: URLSearchParams): Promise<T> {
  if (!artifactId) throw new Error('missing snapshot artifact ID')
  params.set('artifact', artifactId)
  const r = await fetch(`${SVC}${path}?${params}`, {
    signal: AbortSignal.timeout(SVC_TIMEOUT_MS),
  })
  if (!r.ok) throw new ServiceStatusError(r.status)
  return (await r.json()) as T
}

// POST counterpart to svcJson — used by /cypher and /expand. Carries the
// server's error `code` (readonly/syntax/timeout) so the UI can show it.
class ServiceQueryError extends ServiceStatusError {
  readonly code?: string
  constructor(status: number, message: string, code?: string) {
    super(status)
    this.message = message
    this.code = code
  }
}

async function svcPost<T>(
  path: string,
  body: object,
  timeoutMs = 12000,
): Promise<T> {
  if (!artifactId) throw new Error('missing snapshot artifact ID')
  const r = await fetch(`${SVC}${path}?artifact=${encodeURIComponent(artifactId)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(timeoutMs),
  })
  if (!r.ok) {
    const j = (await r.json().catch(() => ({}))) as {
      error?: string
      code?: string
    }
    throw new ServiceQueryError(r.status, j.error ?? `HTTP ${r.status}`, j.code)
  }
  return (await r.json()) as T
}

// Bloom-style working set: scene/highlight/pin/hide state lives here,
// rendered through spotlight + overlay — gpu-graph stays a pure renderer.
const scene = new SceneStore()
let sceneEdgePaths: OverlayPath[] = []

function svcFail(e: unknown) {
  if (e instanceof ServiceStatusError && e.status !== 409 && e.status < 500) return
  if (svcState !== 'ok') return
  svcState = 'down'
  svcErr = e instanceof ServiceStatusError && e.status === 409
    ? 'snapshot artifact mismatch' : describeErr(e)
  clearExpansion()
  svcPath = undefined
  pushOverlay()
  renderSvcPill()
}

// Delegated retry: the svc row is recreated by renderPanel, so listen on
// the panel itself.
panel?.addEventListener('click', (e) => {
  if (svcState === 'down' && (e.target as HTMLElement).id === 'svcrow') {
    void probeService()
  }
})
renderSvcPill()

const [ggraphBytes, graphJson] = await Promise.all([
  fetch('/graph.ggraph').then((r) => r.arrayBuffer()),
  fetch('/graph.json').then((r) => r.json() as Promise<GraphFile>),
])
const base = decodeGraph(ggraphBytes)
const meta = graphJson
const N = base.nodeCount
const artifactId = meta.meta?.artifactId

const byIndex = new Map<number, MetaNode>()
const nodeKeyToIndex = new Map<string, number>()
for (const n of meta.nodes) {
  const index = Number(n.key)
  byIndex.set(index, n)
  if (n.nodeKey) nodeKeyToIndex.set(n.nodeKey, index)
}

// The layout parks externals/stubs in an island right of the code clusters,
// separated by the largest x-gap in the node set. Edges crossing that
// boundary are the "tractor beams" — muted unless a spotlight keeps them.
let islandX = Infinity
{
  const xs = meta.nodes.map((n) => n.x).sort((a, b) => a - b)
  // largest x-gap with a real population on both sides — the residual island
  // sits right of the skeleton; lone pins (e.g. ReflexRevision) are ignored
  let best = 0
  for (let i = 1; i < xs.length; i++) {
    const gap = xs[i] - xs[i - 1]
    if (gap > best && i >= 100 && xs.length - i >= 100) {
      best = gap
      islandX = (xs[i] + xs[i - 1]) / 2
    }
  }
  if (best < 40) islandX = Infinity // no real island separation
}

// Longest common directory prefix across node paths — stripped from path:
// suggestions so completions read repo-relative instead of C:/Projects/...
const PATH_ROOT = (() => {
  const paths = meta.nodes.map((n) => n.path).filter((p): p is string => !!p)
  if (!paths.length) return ''
  let root = paths[0].slice(0, paths[0].lastIndexOf('/') + 1)
  for (const p of paths) {
    while (root && !p.startsWith(root)) {
      root = root.slice(0, root.lastIndexOf('/', root.length - 2) + 1)
    }
  }
  return root
})()

// First paint frames the graph inset ~30% — the full-extent fit reduced the
// weighted continents to an unreadable disc; a slightly closer default reads
// as a neighborhood map while pan/zoom still reaches everything.
const GRAPH_BOUNDS = (() => {
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity
  for (const n of meta.nodes) {
    if (n.x < minX) minX = n.x
    if (n.x > maxX) maxX = n.x
    if (n.y < minY) minY = n.y
    if (n.y > maxY) maxY = n.y
  }
  const mx = (maxX - minX) * 0.3, my = (maxY - minY) * 0.3
  return { minX: minX + mx, minY: minY + my, maxX: maxX - mx, maxY: maxY - my }
})()

function matchesBinaryGraph(): boolean {
  return meta.nodes.length === N && meta.edges.length === base.edgeCount &&
    meta.nodes.every((node, i) => (
      node.key === String(i) && base.ids[i] === i &&
      base.positions[2 * i] === Math.fround(node.x) &&
      base.positions[2 * i + 1] === Math.fround(node.y)
    )) &&
    meta.edges.every((edge, i) => (
      base.edges[2 * i] === Number(edge.source) &&
      base.edges[2 * i + 1] === Number(edge.target)
    ))
}

// undirected degree — drives default radius modulation (hubs vs leaves)
const deg = new Uint32Array(N)
for (const e of meta.edges) {
  const s = Number(e.source)
  const t = Number(e.target)
  if (s < N && t < N) {
    deg[s]++
    deg[t]++
  }
}
let degMax = 0
for (let i = 0; i < N; i++) if (deg[i] > degMax) degMax = deg[i]
const degK = degMax > 0 ? 1 / Math.sqrt(degMax) : 0
// hub threshold: degree at the 85th percentile — 'hub edges' keeps any edge
// touching a hub, which is the skeleton that carries most meaning
const degSorted = Array.from(deg).sort((a, b) => a - b)
const HUB_DEG = degSorted[Math.floor(degSorted.length * 0.85)] || 1

const GROUPS = [...new Set(meta.nodes.map((n) => n.group))].sort()
// legend data: representative authored color + population per group
const GROUP_COLOR = new Map<string, string>()
const GROUP_COUNT = new Map<string, number>()
for (const n of meta.nodes) {
  GROUP_COUNT.set(n.group, (GROUP_COUNT.get(n.group) ?? 0) + 1)
  if (!GROUP_COLOR.has(n.group)) GROUP_COLOR.set(n.group, n.color)
}
const RELTYPES = [...new Set(meta.edges.map((e) => e.relType))].sort()
const METRICS = [
  'pagerank',
  'inDegree',
  'outDegree',
  'callSites',
  'betweenness',
  'closeness',
  'eigenvector',
  'katzCentrality',
  'authorityScore',
  'hubScore',
  'triangles',
  'clustering',
  'louvain',
  'leiden',
  'effectiveSize',
  'localConstraint',
  'diversity',
  'eccentricity',
  'componentSize',
  'sccSize',
  'subgraphCentrality',
  'weightedPagerank',
  'harmonicCentrality',
  'dagLevel',
  'core',
  'inCycle',
].filter((m) => meta.nodes.some((n) => typeof n[m] === 'number'))

/* ---------------- per-relType edge colors ---------------- */

// Categorical palette, one hue per relationship type.
const REL_COLORS: Record<string, [number, number, number, number]> = {
  CALLS: [255, 107, 107, 120],
  CALLS_EXTERNAL: [255, 160, 122, 120],
  CHUNK_OF: [179, 136, 255, 120],
  CONTAINS: [105, 240, 174, 120],
  DECLARES: [64, 196, 255, 120],
  DECORATED_BY: [255, 215, 64, 120],
  EVAL_TYPE: [238, 127, 255, 120],
  IMPORTS: [24, 255, 255, 120],
  INHERITS: [255, 138, 101, 120],
  INSTANTIATES: [167, 255, 235, 120],
  OVERRIDES: [255, 241, 118, 120],
  RAISES: [244, 143, 177, 120],
  REFERENCES: [128, 216, 255, 120],
  REFERENCES_EXTERNAL: [176, 190, 197, 120],
}

// Structural edges are the skeleton: lowest tier, drawn first, cut last.
const STRUCTURAL_RELS = new Set([
  'CONTAINS',
  'CHUNK_OF',
  'DECLARES',
  'IMPORTS',
  'INHERITS',
  'INSTANTIATES',
  'OVERRIDES',
])

// (sourceId,targetId) -> relType. First edge wins on multi-edges; the window
// contract carries no edge identity, so same-pair different-type edges share
// the first type's color — acceptable at this scale, noted for the format
// extension later.
const PAIR_REL = new Map<string, string>()
for (const e of meta.edges) {
  const k = `${e.source},${e.target}`
  if (!PAIR_REL.has(k)) PAIR_REL.set(k, e.relType)
}

function edgeStyle(
  window: { ids: Uint32Array },
  a: number,
  b: number,
): { tier: number; color: readonly [number, number, number, number] } | null {
  const s = window.ids[a]
  const t = window.ids[b]
  // island-crossing edges: desaturated and last in line for the ink budget;
  // a hover/select spotlight still lights them via dimWindowScene
  const sn = byIndex.get(s)
  const tn = byIndex.get(t)
  if (sn && tn && (sn.x >= islandX) !== (tn.x >= islandX)) {
    return { tier: 2, color: [115, 125, 145, 15] }
  }
  const rt = PAIR_REL.get(`${s},${t}`) ?? PAIR_REL.get(`${t},${s}`)
  const color = rt ? REL_COLORS[rt] : undefined
  if (!rt || !color) return null
  return { tier: STRUCTURAL_RELS.has(rt) ? 0 : 1, color }
}

/* ---------------- filter state ---------------- */

interface Filters {
  groups: Set<string>
  relTypes: Set<string>
  colorBy: string | null // metric key, null = authored colors
  sizeBy: string | null // metric key, null = authored radii
  metric: string | null // slicer metric
  range: [number, number] | null
}

// First paint hides the containment tree (Chunk nodes + CONTAINS/DECLARES/
// CHUNK_OF edges) and external calls — together they were ~32k of the 50.6k
// edges, and the external fan was the "tractor beams" pulling toward the
// residual shelf. 'All' restores everything.
const DEFAULT_HIDDEN_GROUPS = new Set(['Chunk'])
const DEFAULT_HIDDEN_RELS = new Set([
  'CHUNK_OF',
  'CONTAINS',
  'DECLARES',
  'CALLS_EXTERNAL',
  'REFERENCES_EXTERNAL',
])

const filters: Filters = {
  groups: new Set(GROUPS.filter((g) => !DEFAULT_HIDDEN_GROUPS.has(g))),
  relTypes: new Set(RELTYPES.filter((r) => !DEFAULT_HIDDEN_RELS.has(r))),
  // first paint is a designed view: size by pagerank (nodes without an
  // analytic value keep their degree-modulated authored radius)
  colorBy: null,
  sizeBy: 'pagerank',
  metric: null,
  range: null,
}
// extra display toggles (not part of Filters — they don't change membership)
// hulls evaluated and rejected visually — off by default, checkbox remains
let showHulls = false
let hubEdgesOnly = true
// the residual shelf (externals + stub leaves, right of islandX) is hidden
// on first paint — 'All' and the checkbox bring it back
let showShelf = false
// Bloom-style isolate: when on, only scene+pinned nodes stay visible
// (no-op while the scene is empty so the canvas can't blank out)
let isolateScene = false

const metricValue = (i: number, key: string): number | null => {
  const v = byIndex.get(i)?.[key]
  return typeof v === 'number' ? v : null
}

function nodeVisible(i: number): boolean {
  if (scene.hidden.has(i)) return false
  if (
    isolateScene &&
    scene.scene.size > 0 &&
    !scene.scene.has(i) &&
    !scene.pinned.has(i)
  )
    return false
  const n = byIndex.get(i)
  if (!n || !filters.groups.has(n.group)) return false
  if (!showShelf && n.x >= islandX) return false
  if (filters.metric && filters.range) {
    const v = metricValue(i, filters.metric)
    if (v === null || v < filters.range[0] || v > filters.range[1])
      return false
  }
  return true
}

function edgeVisible(e: MetaEdge): boolean {
  if (!filters.relTypes.has(e.relType)) return false
  const s = Number(e.source)
  const t = Number(e.target)
  if (!nodeVisible(s) || !nodeVisible(t)) return false
  // hub-skeleton mode: keep only edges touching a top-15% degree node —
  // the hairball is mostly leaf-to-leaf noise anyway
  if (hubEdgesOnly && deg[s] < HUB_DEG && deg[t] < HUB_DEG) return false
  return true
}

/* ---------------- adjacency (respects filters) ---------------- */

let adj = new Map<number, number[]>()

function rebuildAdj() {
  adj = new Map()
  const add = (a: number, b: number) => {
    adj.getOrInsertComputed(a, () => []).push(b)
  }
  for (const e of meta.edges) {
    if (!edgeVisible(e)) continue
    const s = Number(e.source)
    const t = Number(e.target)
    add(s, t)
    add(t, s)
  }
}

/* ---------------- view graph construction ---------------- */

// sequential ramp: deep blue -> cyan -> yellow -> red
const RAMP: [number, number, number][] = [
  [30, 60, 160],
  [40, 180, 220],
  [250, 220, 80],
  [230, 60, 60],
]
function rampColor(t: number): [number, number, number] {
  const x = Math.min(0.999, Math.max(0, t)) * (RAMP.length - 1)
  const i = Math.floor(x)
  const f = x - i
  const a = RAMP[i]
  const b = RAMP[Math.min(i + 1, RAMP.length - 1)]
  return [
    Math.round(a[0] + (b[0] - a[0]) * f),
    Math.round(a[1] + (b[1] - a[1]) * f),
    Math.round(a[2] + (b[2] - a[2]) * f),
  ]
}

function metricStats(key: string): { min: number; max: number } {
  let min = Infinity
  let max = -Infinity
  for (let i = 0; i < N; i++) {
    if (!nodeVisible(i)) continue
    const v = metricValue(i, key)
    if (v === null) continue
    if (v < min) min = v
    if (v > max) max = v
  }
  if (!isFinite(min)) return { min: 0, max: 1 }
  return { min, max: max === min ? min + 1 : max }
}

function buildViewGraph(): { graph: StaticGraph; keptOld: number[] } {
  const keptOld: number[] = []
  const remap = new Int32Array(N).fill(-1)
  for (let i = 0; i < N; i++) {
    if (nodeVisible(i)) {
      remap[i] = keptOld.length
      keptOld.push(i)
    }
  }
  const n = keptOld.length

  const ids = new Uint32Array(n)
  const positions = new Float32Array(2 * n)
  const lodRank = new Uint32Array(n)
  const radii = new Float32Array(n)
  const colors = new Uint8ClampedArray(4 * n)

  const colorStats = filters.colorBy ? metricStats(filters.colorBy) : null
  const sizeStats = filters.sizeBy ? metricStats(filters.sizeBy) : null

  for (let j = 0; j < n; j++) {
    const old = keptOld[j]
    ids[j] = old
    positions[2 * j] = base.positions[2 * old]
    positions[2 * j + 1] = base.positions[2 * old + 1]
    lodRank[j] = base.lodRank[old]
    // authored radii get a degree modulation (0.65x leaf .. ~1.4x hub) unless
    // the user picked an explicit 'size by' metric — Bloom-style hierarchy
    radii[j] = sizeStats
      ? 4
      : (base.radii?.[old] ?? 4) * (0.65 + 0.75 * Math.sqrt(deg[old]) * degK)
    colors[4 * j] = base.colors?.[4 * old] ?? 140
    colors[4 * j + 1] = base.colors?.[4 * old + 1] ?? 140
    colors[4 * j + 2] = base.colors?.[4 * old + 2] ?? 160
    colors[4 * j + 3] = base.colors?.[4 * old + 3] ?? 255

    // externals live in the residual island — desaturate them toward slate
    // so the shelf reads as background context, not a pink wedge
    const grp = byIndex.get(old)?.group
    if (grp === 'ExternalFunction' || grp === 'ExternalClass') {
      colors[4 * j] = colors[4 * j] * 0.35 + 88 * 0.65
      colors[4 * j + 1] = colors[4 * j + 1] * 0.35 + 94 * 0.65
      colors[4 * j + 2] = colors[4 * j + 2] * 0.35 + 108 * 0.65
    }

    if (colorStats) {
      const v = metricValue(old, filters.colorBy!)
      if (v !== null) {
        const t = (v - colorStats.min) / (colorStats.max - colorStats.min)
        const [r, g, b] = rampColor(t)
        colors[4 * j] = r
        colors[4 * j + 1] = g
        colors[4 * j + 2] = b
        colors[4 * j + 3] = 255
      } else {
        colors[4 * j] = 90
        colors[4 * j + 1] = 90
        colors[4 * j + 2] = 100
        colors[4 * j + 3] = 120
      }
    }
    if (sizeStats) {
      const v = metricValue(old, filters.sizeBy!)
      // nodes without the metric keep their degree-modulated authored radius
      // instead of collapsing to a flat default
      radii[j] =
        v === null
          ? (base.radii?.[old] ?? 4) *
            (0.65 + 0.75 * Math.sqrt(deg[old]) * degK)
          : 3 +
            24 *
              ((v - sizeStats.min) / (sizeStats.max - sizeStats.min))
    }
  }

  const edgePairs: number[] = []
  for (const e of meta.edges) {
    if (!edgeVisible(e)) continue
    const s = remap[Number(e.source)]
    const t = remap[Number(e.target)]
    if (s >= 0 && t >= 0) edgePairs.push(s, t)
  }

  const baseLabelAt = base.labelAt
  const graph: StaticGraph = {
    nodeCount: n,
    ids,
    positions,
    lodRank,
    radii,
    colors,
    edgeCount: edgePairs.length / 2,
    edges: new Uint32Array(edgePairs),
    labelAt: baseLabelAt
      ? (i: number) => baseLabelAt(keptOld[i])
      : undefined,
  }
  return { graph, keptOld }
}

/* ---------------- community hulls ---------------- */

// Andrew monotone chain — returns hull vertices CCW without repeating start
function convexHull(pts: { x: number; y: number }[]): { x: number; y: number }[] {
  const p = [...pts].sort((a, b) => a.x - b.x || a.y - b.y)
  if (p.length < 3) return p
  const cross = (o: typeof p[0], a: typeof p[0], b: typeof p[0]) =>
    (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x)
  const lower: typeof p = []
  for (const q of p) {
    while (lower.length >= 2 && cross(lower[lower.length - 2], lower[lower.length - 1], q) <= 0)
      lower.pop()
    lower.push(q)
  }
  const upper: typeof p = []
  for (let i = p.length - 1; i >= 0; i--) {
    const q = p[i]
    while (upper.length >= 2 && cross(upper[upper.length - 2], upper[upper.length - 1], q) <= 0)
      upper.pop()
    upper.push(q)
  }
  lower.pop()
  upper.pop()
  return lower.concat(upper)
}

function hslCss(h: number, s: number, l: number): string {
  const c = (1 - Math.abs(2 * l - 1)) * s
  const x = c * (1 - Math.abs(((h / 60) % 2) - 1))
  const m = l - c / 2
  let r = 0, g = 0, b = 0
  if (h < 60) { r = c; g = x } else if (h < 120) { r = x; g = c }
  else if (h < 180) { g = c; b = x } else if (h < 240) { g = x; b = c }
  else if (h < 300) { r = x; b = c } else { r = c; b = x }
  return `rgb(${Math.round((r + m) * 255)},${Math.round((g + m) * 255)},${Math.round((b + m) * 255)})`
}

function hexToRgb(hex: string): [number, number, number] {
  const v = parseInt(hex.replace('#', ''), 16)
  return [(v >> 16) & 255, (v >> 8) & 255, v & 255]
}

// louvain community -> translucent hull boundary, top communities by size.
// Recomputed on every rebuild (filters change membership); capped so a
// mega-community can't flood the overlay.
let hullFills: OverlayFill[] = []
let hullBorders: OverlayPath[] = []
let hullPoints: OverlayPoint[] = []
function rebuildHulls() {
  hullFills = []
  hullBorders = []
  hullPoints = []
  if (!showHulls) return
  const byComm = new Map<number, { x: number; y: number; g: string }[]>()
  for (let i = 0; i < N; i++) {
    if (!nodeVisible(i)) continue
    const c = metricValue(i, 'louvain')
    const n = byIndex.get(i)
    if (c === null || !n) continue
    const l = byComm.get(c)
    const p = { x: n.x, y: n.y, g: n.group }
    if (l) l.push(p)
    else byComm.set(c, [p])
  }
  const comms = [...byComm.entries()]
    .filter(([, pts]) => pts.length >= 8)
    .sort((a, b) => b[1].length - a[1].length)
    .slice(0, 14)
  for (const [cid, pts] of comms) {
    let hull = convexHull(pts)
    if (hull.length < 3) continue
    // decimate to <=24 vertices so overlay paths stay cheap
    if (hull.length > 24) {
      const step = hull.length / 24
      hull = Array.from({ length: 24 }, (_, i) => hull[Math.floor(i * step)])
    }
    const hue = (cid * 137.5) % 360
    const [r, g, b] = hexToRgb(hslCss(hue, 0.55, 0.62))
    const col: OverlayColor = [r, g, b, 200]
    // close the loop explicitly — the border stroke needs it; the fill
    // layer closes rings itself
    const ring = hull.map((p) => [p.x, p.y] as const)
    hullFills.push({ points: ring, color: [r, g, b, 22] })
    hullBorders.push({
      points: [...ring, ring[0]],
      color: [r, g, b, 110],
      widthPx: 1,
    })
    // community name at the hull centroid — dominant member group + size,
    // so boundaries carry meaning instead of anonymous color
    const gc = new Map<string, number>()
    for (const p of pts) gc.set(p.g, (gc.get(p.g) ?? 0) + 1)
    const dom = [...gc.entries()].sort((a, b) => b[1] - a[1])[0]?.[0] ?? ''
    const cx = hull.reduce((s, p) => s + p.x, 0) / hull.length
    const cy = hull.reduce((s, p) => s + p.y, 0) / hull.length
    hullPoints.push({
      x: cx,
      y: cy,
      radiusPx: 2,
      color: col,
      label: `${dom} · ${pts.length}`,
      labelColor: [230, 236, 245, 255],
    })
  }
}

/* ---------------- viewer lifecycle ---------------- */

let viewer: GpuGraph | null = null
let selected: number | null = null
let pathEnd: number | null = null
// Undefined uses client BFS. Null is a completed query with no usable path.
let svcPath: number[] | null | undefined
let pathGen = 0
let expansionGen = 0
let expansion: { points: OverlayPoint[]; paths: OverlayPath[] } | null = null
interface ExpandedNode { nodeKey: string; viz_x: number; viz_y: number; label: string }
interface ExpansionPayload {
  center: string
  nodes: ExpandedNode[]
  edges: { s: string; t: string; type: string }[]
}

function updateExpandButton() {
  const button = document.querySelector<HTMLButtonElement>('#expand-neighbors')
  if (button) button.disabled = svcState !== 'ok' ||
    (selected === null && cohort.size === 0) ||
    pathEnd !== null
}

function clearExpansion() {
  expansionGen++
  expansion = null
  updateExpandButton()
}
// Bloom-style multi-select: shift+click builds a cohort; edges among the
// cohort are revealed as overlay polylines.
const cohort = new Set<number>()
let shiftClick = false
container.addEventListener(
  'pointerdown',
  (e) => {
    shiftClick = e.shiftKey
  },
  true,
)

let rebuildTimer = 0
let pendingGraph: StaticGraph | null = null

// cheap: adjacency + view graph; expensive viewer swap is debounced
function rebuild() {
  clearExpansion()
  pathGen++
  svcPath = undefined
  pushOverlay()
  rebuildAdj()
  rebuildHulls()
  pendingGraph = buildViewGraph().graph
  window.clearTimeout(rebuildTimer)
  rebuildTimer = window.setTimeout(applyView, 120)
}

function applyView() {
  if (!pendingGraph) return
  const graph = pendingGraph
  pendingGraph = null
  viewer?.destroy()
  viewer = new GpuGraph({
    container,
    source: createInMemoryWindowSource(graph),
    glow: true,
    directed: true, // edge direction matters for CALLS/INHERITS semantics
    edgeInk: 0.35,
    edgeStyle,
    // ambient labels rank by pagerank first (×1e12 dominates any degree
    // tiebreak), degree breaks ties and orders unscored nodes
    labelScore: (id) => {
      const pr = metricValue(id, 'pagerank')
      const deg = adj.get(id)?.length ?? 0
      return pr !== null ? pr * 1e12 + deg : deg
    },
    onNodeHover: (node) => showTip(node),
    onNodeClick: (node) => {
      if (node && shiftClick) {
        toggleCohort(node.id)
      } else if (node) {
        selectNode(node.id)
      } else {
        clearSelection()
      }
    },
  })
  selected = null
  pathEnd = null
  svcPath = undefined
  pathGen++
  cohort.clear()
  clearExpansion()
  ;(window as unknown as { __viewer?: GpuGraph }).__viewer = viewer // debug hook
  info.textContent = ''
  info.style.display = 'none'
  // #panel is a fixed 280px overlay at left:8px — keep fitted bounds clear of it
  viewer.fitBounds(GRAPH_BOUNDS, { insets: { left: 296 } })
  viewer.setSpotlight(spotlightIds()) // restore scene/selection focus
  pushOverlay() // hulls + any restored selection state
  hud.textContent = `${graph.nodeCount} nodes, ${graph.edgeCount} edges (filtered)`
}

/* ---------------- interaction ---------------- */

function nodeInfo(id: number): string {
  const n = byIndex.get(id)
  if (!n) return `#${id}`
  // rawLabel is a 3-line blob: "Label name\nC:/abs/path:line\nmetric=… …" —
  // take the head + location lines only (path root stripped), then append
  // our own rounded metrics so nothing prints twice
  const lines = (n.rawLabel ?? n.label).split('\n')
  const head = shorten(lines[0] ?? n.label)
  const loc = shorten(lines[1] ?? n.path ?? '')
  const METRIC_SET = new Set(METRICS)
  const metrics = Object.entries(n)
    .filter(
      ([k, v]) =>
        typeof v === 'number' &&
        !['x', 'y', 'size'].includes(k) &&
        METRIC_SET.has(k),
    )
    .map(([k, v]) => {
      const num = v as number
      return `${k}=${Number.isInteger(num) ? num : Number(num.toPrecision(4))}`
    })
    .join(' ')
  return [head, loc, metrics].filter(Boolean).join('\n')
}

let hoverTimer = 0
function showTip(node: GpuGraphNodeEvent | null) {
  window.clearTimeout(hoverTimer)
  if (!node) {
    tip.style.display = 'none'
    // hover ended: restore selection spotlight (or clear the hover dim)
    viewer?.setSpotlight(spotlightIds())
    return
  }
  tip.textContent = nodeInfo(node.id)
  tip.style.display = 'block'
  // Bloom-style peek: after a short settle, dim everything outside the
  // hovered node's 1-hop neighborhood. Selection/cohort/path state wins —
  // hover never overrides an explicit focus.
  const id = node.id
  hoverTimer = window.setTimeout(() => {
    if (selected !== null || cohort.size > 0 || pathEnd !== null) return
    if (scene.highlighted.size > 0) return // scene focus wins over hover peek
    const ids = [id]
    for (const [nid, d] of bfs(id, 1)) {
      if (d === 1) ids.push(nid)
    }
    viewer?.setSpotlight(ids)
  }, 120)
}

function bfs(start: number, maxDepth: number): Map<number, number> {
  const dist = new Map<number, number>([[start, 0]])
  let frontier = [start]
  for (let d = 1; d <= maxDepth && frontier.length; d++) {
    const next: number[] = []
    for (const u of frontier) {
      for (const v of adj.get(u) ?? []) {
        if (!dist.has(v)) {
          dist.set(v, d)
          next.push(v)
        }
      }
    }
    frontier = next
  }
  return dist
}

function findPath(a: number, b: number): number[] | null {
  if (a === b) return [a]
  const prev = new Map<number, number>([[a, -1]])
  const queue = [a]
  while (queue.length) {
    const u = queue.shift()!
    for (const v of adj.get(u) ?? []) {
      if (prev.has(v)) continue
      prev.set(v, u)
      if (v === b) {
        const path = [v]
        let cur = u
        while (cur !== -1) {
          path.push(cur)
          cur = prev.get(cur)!
        }
        return path.reverse()
      }
      queue.push(v)
    }
  }
  return null
}

async function fetchPath(a: number, b: number) {
  if (svcState !== 'ok') return
  const aKey = byIndex.get(a)?.nodeKey
  const bKey = byIndex.get(b)?.nodeKey
  if (!aKey || !bKey) return
  const gen = ++pathGen
  // Push the active edge-type filter down; node groups deliberately don't
  // filter paths — hiding a group is display-only, hiding a rel type is a
  // traversal intent.
  const params = new URLSearchParams({ a: aKey, b: bKey })
  if (filters.relTypes.size < RELTYPES.length) {
    params.set('types', [...filters.relTypes].join(','))
  }
  try {
    const j = await svcJson<{ path: string[] | null }>('/path', params)
    if (gen !== pathGen || svcState !== 'ok') return
    svcPath = j.path ? resolveServicePath(j.path, nodeKeyToIndex, a, b) : null
  } catch (e) {
    svcFail(e)
    if (gen === pathGen) {
      svcPath = e instanceof ServiceStatusError && e.status === 404 ? null : undefined
    }
  }
  if (gen === pathGen) {
    pushOverlay()
    viewer?.setSpotlight(spotlightIds())
  }
}

function pathBetween(a: number, b: number): number[] | null {
  return svcPath === undefined ? findPath(a, b) : svcPath
}

async function expandNeighbors() {
  if (svcState !== 'ok' || pathEnd !== null) return
  // cohort expansion: one POST /expand over all member nodeKeys under a
  // single server-side budget; results merge into the scene (add mode)
  if (cohort.size > 0) {
    const keys = [...cohort]
      .map((id) => byIndex.get(id)?.nodeKey)
      .filter((k): k is string => !!k)
    if (!keys.length) return
    const gen = ++expansionGen
    // /expand takes ≤50 sources and requires limit ≥ source count — chunk
    // large cohorts and merge the batches under one expansion generation
    const types =
      filters.relTypes.size < RELTYPES.length
        ? [...filters.relTypes]
        : undefined
    const allNodes = new Set<string>()
    const allEdges: { s: string; t: string; type: string }[] = []
    try {
      for (let i = 0; i < keys.length; i += 50) {
        const chunk = keys.slice(i, i + 50)
        const payload = await svcPost<{
          nodeKeys: string[]
          edges: { s: string; t: string; type: string }[]
        }>(
          '/expand',
          {
            nodes: chunk,
            depth: 1,
            limit: Math.max(500, chunk.length),
            ...(types ? { types } : {}),
          },
          8000,
        )
        if (gen !== expansionGen || svcState !== 'ok') return
        for (const k of payload.nodeKeys) allNodes.add(k)
        allEdges.push(...payload.edges)
      }
      sceneEdgesFrom(allEdges)
      const ids = idsFromNodeKeys([...allNodes])
      const mode = scene.mode
      scene.mode = 'add' // expand always accumulates, never replaces
      scene.apply(ids)
      scene.mode = mode
      pushOverlay()
      viewer?.setSpotlight(spotlightIds())
      syncSceneUI()
      cyStat.textContent = sceneStatus()
      cyNote.textContent =
        `expanded ${allNodes.size} nodes · ${allEdges.length} edges`
    } catch (e) {
      if (gen === expansionGen) {
        if (
          !(
            e instanceof ServiceQueryError &&
            e.status < 500 &&
            e.status !== 409
          )
        )
          svcFail(e)
        cyNote.textContent =
          e instanceof ServiceQueryError
            ? `${e.code ?? 'error'}: ${e.message}`
            : describeErr(e)
      }
    }
    return
  }
  if (selected === null) return
  const center = byIndex.get(selected)?.nodeKey
  if (!center) return
  const gen = ++expansionGen
  const params = new URLSearchParams({ nodeKey: center, depth: '1', limit: '200' })
  if (filters.relTypes.size < RELTYPES.length) {
    params.set('types', [...filters.relTypes].join(','))
  }
  try {
    const payload = await svcJson<ExpansionPayload>('/neighbors', params)
    if (gen !== expansionGen || svcState !== 'ok' || payload.center !== center) return
    const nodes = new Map<string, ExpandedNode>()
    const points: OverlayPoint[] = []
    for (const node of payload.nodes) {
      const id = nodeKeyToIndex.get(node.nodeKey)
      if (id === undefined || !nodeVisible(id)) continue
      if (!Number.isFinite(node.viz_x) || !Number.isFinite(node.viz_y)) continue
      nodes.set(node.nodeKey, node)
      if (node.nodeKey !== center) {
        points.push({
          x: node.viz_x, y: node.viz_y, radiusPx: 5, color: [120, 200, 255, 220],
          label: node.label,
        })
      }
    }
    const paths: OverlayPath[] = []
    for (const edge of payload.edges) {
      const a = nodes.get(edge.s)
      const b = nodes.get(edge.t)
      if (a && b && filters.relTypes.has(edge.type)) {
        paths.push({
          points: [[a.viz_x, a.viz_y], [b.viz_x, b.viz_y]],
          color: [120, 200, 255, 190], widthPx: 1.5,
        })
      }
    }
    expansion = { points, paths }
    pushOverlay()
  } catch (error) {
    if (gen === expansionGen) svcFail(error)
  }
}

function pushOverlay() {
  const paths: OverlayPath[] = [...sceneEdgePaths]
  const points: OverlayPoint[] = []
  // pinned nodes get a persistent gold marker in every overlay state
  for (const id of scene.pinned) {
    const n = byIndex.get(id)
    if (n) {
      points.push({
        x: n.x, y: n.y, radiusPx: 5, color: [255, 210, 80, 255],
        label: n.label.length > 30 ? `${n.label.slice(0, 29)}…` : n.label,
      })
    }
  }
  const underlay =
    hullFills.length || hullBorders.length
      ? { fills: hullFills, paths: hullBorders }
      : undefined

  if (cohort.size > 0) {
    // Reveal relationships: every edge with both ends in the cohort.
    let drawn = 0
    for (const e of meta.edges) {
      if (drawn >= 400) break
      const s = Number(e.source)
      const t = Number(e.target)
      if (!cohort.has(s) || !cohort.has(t)) continue
      const a = byIndex.get(s)!
      const b = byIndex.get(t)!
      paths.push({
        points: [
          [a.x, a.y] as const,
          [b.x, b.y] as const,
        ],
        color: [110, 240, 190, 230],
        widthPx: 1.5,
      })
      drawn++
    }
    for (const id of cohort) {
      const n = byIndex.get(id)
      if (!n) continue
      points.push({
        x: n.x,
        y: n.y,
        radiusPx: 6,
        color: [110, 240, 190, 255],
        label: n.label,
      })
    }
    viewer?.setOverlay({
      paths,
      points: [...hullPoints, ...points],
      underlay,
    })
    return
  }

  if (pathEnd !== null && selected !== null) {
    const path = pathBetween(selected, pathEnd)
    if (path) {
      paths.push({
        points: path.map((id) => {
          const n = byIndex.get(id)!
          return [n.x, n.y] as const
        }),
        color: [255, 200, 60, 255],
        widthPx: 2.5,
      })
      for (const id of [selected, pathEnd]) {
        const n = byIndex.get(id)!
        points.push({
          x: n.x,
          y: n.y,
          radiusPx: 7,
          color: [255, 200, 60, 255],
          label: byIndex.get(id)!.label,
        })
      }
    }
  } else if (selected !== null) {
    const n = byIndex.get(selected)!
    points.push({
      x: n.x,
      y: n.y,
      radiusPx: 7,
      color: [120, 200, 255, 255],
      label: n.label,
    })
    if (expansion) {
      paths.push(...expansion.paths)
      points.push(...expansion.points)
    } else {
      const dist = bfs(selected, 1)
      const ctxIds = new Set<number>([selected])
      for (const [id, d] of dist) {
        if (d !== 1) continue
        const m = byIndex.get(id)
        if (!m) continue
        ctxIds.add(id)
        points.push({ x: m.x, y: m.y, radiusPx: 4, color: [120, 200, 255, 140] })
      }
      // reveal relationships: edges hidden inside the 1-hop neighborhood are
      // drawn as overlay paths (Bloom's reveal-on-select), capped for hubs
      let drawn = 0
      for (const e of meta.edges) {
        if (drawn >= 250) break
        const s = Number(e.source)
        const t = Number(e.target)
        if (!ctxIds.has(s) || !ctxIds.has(t)) continue
        const a = byIndex.get(s)
        const b = byIndex.get(t)
        if (!a || !b) continue
        paths.push({
          points: [
            [a.x, a.y] as const,
            [b.x, b.y] as const,
          ],
          color: [120, 200, 255, 150],
          widthPx: 1,
        })
        drawn++
      }
    }
  }
  viewer?.setOverlay(
    underlay || hullPoints.length || paths.length || points.length
      ? {
          paths,
          points: [...hullPoints, ...points],
          underlay,
        }
      : null,
  )
}

function spotlightIds(): number[] | null {
  if (cohort.size > 0) return [...cohort]
  if (selected === null) {
    // nothing selected: an active scene/highlight set is the focus
    return scene.highlighted.size ? [...scene.highlighted] : null
  }
  if (pathEnd !== null) {
    return pathBetween(selected, pathEnd) ?? [selected, pathEnd]
  }
  const ids = [selected]
  for (const [id, d] of bfs(selected, 1)) {
    if (d === 1) ids.push(id)
  }
  return ids
}

function toggleCohortMany(ids: number[]) {
  for (const id of ids) {
    if (cohort.has(id)) cohort.delete(id)
    else cohort.add(id)
  }
  clearExpansion()
  pathGen++
  svcPath = undefined
  if (cohort.size === 0) {
    viewer?.setSpotlight(null)
  } else {
    viewer?.setSpotlight([...cohort])
  }
  info.textContent =
    cohort.size > 0
      ? `${cohort.size} nodes in cohort\n${[...cohort].map((id) => `#${id}`).join(' ')}`
      : ''
  info.style.display = cohort.size > 0 ? 'block' : 'none'
  updateExpandButton()
  pushOverlay()
}

function toggleCohort(id: number) {
  toggleCohortMany([id])
}

function clearSelection() {
  selected = null
  pathEnd = null
  svcPath = undefined
  pathGen++
  cohort.clear()
  clearExpansion()
  viewer?.setSpotlight(null)
  viewer?.setOverlay(null)
  info.textContent = ''
  info.style.display = 'none'
  updateExpandButton()
}

function selectNode(id: number) {
  cohort.clear()
  svcPath = undefined
  pathGen++
  if (selected !== null && pathEnd === null) {
    pathEnd = id
    void fetchPath(selected, pathEnd)
  } else if (pathEnd !== null) {
    selected = id
    pathEnd = null
  } else {
    selected = id
  }
  clearExpansion()
  viewer?.setSpotlight(spotlightIds())
  // adj lists can hold parallel-edge duplicates — count distinct neighbors
  const nb = new Set(adj.get(selected) ?? []).size
  // adj respects display filters — count unfiltered neighbors too so a
  // filtered-out leaf doesn't read as "0 neighbors"
  const seen = new Set<number>()
  for (const e of meta.edges) {
    const s = Number(e.source)
    const t = Number(e.target)
    if (s === selected) seen.add(t)
    else if (t === selected) seen.add(s)
  }
  const total = seen.size
  const nbText =
    nb === total
      ? `${nb} neighbors`
      : `${nb} visible / ${total} neighbors (${total - nb} hidden by filters)`
  info.textContent =
    `selected #${selected}${pathEnd !== null ? ` → #${pathEnd}` : ''}\n` +
    `${nbText}\n` +
    nodeInfo(selected)
  info.style.display = 'block'
  updateExpandButton()
  pushOverlay()
}

/* ---------------- search ---------------- */

// pattern: "group:Function label:parse path:reflex" — all terms ANDed
function parseQuery(q: string) {
  const pred: {
    group?: string
    label?: string
    path?: string
    raw?: string
    text: string[]
  } = { text: [] }
  for (const tok of q.toLowerCase().split(/\s+/)) {
    const m = /^(group|label|path|raw):(.*)$/.exec(tok)
    if (m)
      pred[m[1] as 'group' | 'label' | 'path' | 'raw'] = m[2]
    else pred.text.push(tok)
  }
  return pred
}

function searchNodes(q: string): MetaNode[] {
  const p = parseQuery(q)
  return meta.nodes.filter((n) => {
    if (!nodeVisible(Number(n.key))) return false
    if (p.group && n.group.toLowerCase() !== p.group) return false
    if (p.label && !n.label.toLowerCase().includes(p.label)) return false
    if (p.path && !(n.path ?? '').toLowerCase().includes(p.path))
      return false
    if (p.raw && !n.rawLabel.toLowerCase().includes(p.raw)) return false
    return p.text.every(
      (t) =>
        n.label.toLowerCase().includes(t) ||
        n.rawLabel.toLowerCase().includes(t) ||
        (n.path ?? '').toLowerCase().includes(t),
    )
  })
}

/* ---------------- search autocomplete ---------------- */

const SEARCH_KEYS = ['group:', 'label:', 'path:', 'raw:'] as const

// Chunk labels are full paths — strip the common root wherever a suggestion
// value would show one, and keep completions substring-searchable.
const shorten = (s: string) =>
  PATH_ROOT ? s.split(PATH_ROOT).join('') : s

function searchSuggestions(q: string): string[] {
  const tokens = q.split(/\s+/)
  const cur = tokens[tokens.length - 1] ?? ''
  const out: string[] = []
  const m = /^(group|label|path|raw):(.*)$/.exec(cur)
  if (m) {
    const key = m[1]
    const val = m[2].toLowerCase()
    const head = cur.slice(0, cur.length - m[2].length)
    if (key === 'group') {
      for (const g of GROUPS)
        if (g.toLowerCase().startsWith(val)) out.push(head + g)
    } else {
      const field = key === 'path' ? 'path' : key === 'raw' ? 'rawLabel' : 'label'
      const seen = new Set<string>()
      for (const n of meta.nodes) {
        const v = shorten(String(n[field] ?? ''))
        if (v && v.toLowerCase().includes(val) && !seen.has(v)) {
          seen.add(v)
          out.push(head + v)
          if (out.length >= 8) break
        }
      }
    }
  } else {
    for (const p of SEARCH_KEYS) if (p.startsWith(cur)) out.push(p)
    const seen = new Set<string>()
    for (const n of meta.nodes) {
      const label = shorten(n.label)
      if (
        (n.label.toLowerCase().includes(cur) ||
          n.rawLabel.toLowerCase().includes(cur)) &&
        !seen.has(label)
      ) {
        seen.add(label)
        out.push(label)
        if (out.length >= 14) break
      }
    }
  }
  return out.slice(0, 10)
}

function renderSuggestions(q: string) {
  if (!suggest) return
  const items = q.trim() ? searchSuggestions(q) : []
  suggest.innerHTML = ''
  if (!items.length) {
    suggest.style.display = 'none'
    return
  }
  for (const s of items) {
    const d = document.createElement('div')
    // path-like completions: muted ellipsized dir + always-visible basename
    const slash = s.lastIndexOf('/')
    if (slash > 0 && s.length - slash > 1) {
      const dir = document.createElement('span')
      dir.className = 'sdir'
      dir.textContent = s.slice(0, slash + 1)
      const base = document.createElement('span')
      base.className = 'sbase'
      base.textContent = s.slice(slash + 1)
      d.append(dir, base)
    } else {
      d.textContent = s
    }
    d.addEventListener('mousedown', (e) => {
      e.preventDefault()
      const tokens = search.value.split(/\s+/)
      tokens[tokens.length - 1] = s
      search.value = tokens.join(' ')
      suggest.style.display = 'none'
      search.dispatchEvent(new Event('input'))
    })
    suggest.append(d)
  }
  suggest.style.display = 'block'
}

search.addEventListener('input', () => {
  renderSuggestions(search.value)
  const q = search.value.trim()
  if (!q) {
    // restore selection overlay if any
    pushOverlay()
    return
  }
  const hits = searchNodes(q).slice(0, 80)
  // Greedy screen-space label placement: hits in the same file disk stack at
  // identical positions, so require ~140px of separation at the current zoom
  // before granting a pill. Layout distance = px / pxPerUnit.
  const pxPerUnit = Math.pow(2, viewer?.stats().zoom ?? 0)
  const minDist = 140 / pxPerUnit
  const labeled: { x: number; y: number }[] = []
  viewer?.setOverlay({
    points: hits.map((n) => {
      let label: string | undefined
      const clear = labeled.every(
        (p) => (p.x - n.x) ** 2 + (p.y - n.y) ** 2 >= minDist * minDist,
      )
      if (clear && labeled.length < 24) {
        labeled.push({ x: n.x, y: n.y })
        label =
          n.label.length > 40 ? `${n.label.slice(0, 39)}…` : n.label
      }
      return {
        x: n.x,
        y: n.y,
        radiusPx: 4,
        color: [140, 255, 140, 220] as const,
        label,
      }
    }),
  })
})
search.addEventListener('keydown', async (e) => {
  if (e.key === 'Escape') {
    if (suggest) suggest.style.display = 'none'
    return
  }
  if (e.key !== 'Enter') return
  if (suggest) suggest.style.display = 'none'
  const q = search.value.trim()

  // Service path: bare terms and group: only — the service searches
  // name/path/signature and filters labels(n); label:/path:/raw: prefixes
  // are client-side fields it doesn't know.
  let svcHit: number | null = null
  if (svcState === 'ok' && q) {
    const p = parseQuery(q)
    const unsupported =
      p.label !== undefined || p.path !== undefined || p.raw !== undefined
    if (!unsupported && (p.text.length > 0 || p.group)) {
      const params = new URLSearchParams({
        q: p.text.join(' '),
        limit: '25',
      })
      if (p.group) params.set('label', p.group)
      try {
        const j = await svcJson<{ results: { nodeKey: string }[] }>('/search', params)
        if (svcState === 'ok') {
          for (const result of j.results) {
            const index = nodeKeyToIndex.get(result.nodeKey)
            if (index !== undefined && nodeVisible(index)) {
              svcHit = index
              break
            }
          }
        }
      } catch (e) {
        svcFail(e)
        svcHit = null
      }
    }
  }

  if (search.value.trim() !== q) return
  const hit =
    svcHit !== null ? byIndex.get(svcHit) : searchNodes(q)[0]
  if (hit && viewer) {
    const id = Number(hit.key)
    const n = byIndex.get(id)!
    viewer.setView({ x: n.x, y: n.y, zoom: Math.max(viewer.stats().zoom, 8) })
    selectNode(id)
  }
})

/* ---------------- scene actions + cypher drawer ---------------- */

function sceneStatus(): string {
  const parts = [`scene ${scene.scene.size}`]
  if (scene.highlighted.size !== scene.scene.size)
    parts.push(`hi ${scene.highlighted.size}`)
  if (scene.pinned.size) parts.push(`pin ${scene.pinned.size}`)
  if (scene.hidden.size) parts.push(`hide ${scene.hidden.size}`)
  if (isolateScene) parts.push('iso')
  return parts.join(' · ')
}

function syncSceneUI() {
  cyStat.textContent = sceneStatus()
  const active =
    scene.scene.size > 0 ||
    scene.highlighted.size > 0 ||
    scene.pinned.size > 0 ||
    scene.hidden.size > 0
  sceneBadge.textContent = sceneStatus()
  sceneBadge.style.display = active ? 'block' : 'none'
  const enable = (id: string, on: boolean) => {
    const b = document.getElementById(id) as HTMLButtonElement | null
    if (b) b.disabled = !on
  }
  enable('sc-pin', selected !== null)
  enable('sc-hide', selected !== null)
  enable('sc-clear', scene.scene.size > 0 || scene.highlighted.size > 0)
  enable('sc-undo', scene.canUndo)
  enable('sc-unhide', scene.hidden.size > 0)
  enable('sc-frame', scene.scene.size > 0)
}

function frameScene() {
  if (!viewer || !scene.scene.size) return
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity
  for (const id of scene.scene) {
    const n = byIndex.get(id)
    if (!n) continue
    if (n.x < minX) minX = n.x
    if (n.x > maxX) maxX = n.x
    if (n.y < minY) minY = n.y
    if (n.y > maxY) maxY = n.y
  }
  if (!isFinite(minX)) return
  const mx = (maxX - minX) * 0.15, my = (maxY - minY) * 0.15
  viewer.fitBounds(
    { minX: minX + mx, minY: minY + my, maxX: maxX - mx, maxY: maxY - my },
    { insets: { left: 296 } },
  )
}

function sceneAction(kind: string) {
  if (kind === 'pin' && selected !== null) {
    scene.pin(selected)
  } else if (kind === 'hide' && selected !== null) {
    scene.hide(selected)
    clearSelection()
    rebuild()
    return
  } else if (kind === 'clear') {
    scene.clear()
  } else if (kind === 'undo') {
    scene.undo()
  } else if (kind === 'unhide') {
    scene.unhideAll()
    rebuild()
    return
  } else if (kind === 'frame') {
    frameScene()
    return
  } else {
    return
  }
  pushOverlay()
  viewer?.setSpotlight(spotlightIds())
  syncSceneUI()
}

/* ---- /cypher + /expand client ---- */

interface CypherResponse {
  columns: string[]
  rows: unknown[][]
  nodeKeys: string[]
  edgeKeys: { s: string; t: string; type: string }[]
  elapsedMs: number
  truncated: boolean
  truncatedBy: 'rows' | 'bytes' | 'both' | null
}

const PARAM_RE = /\$([A-Za-z_]\w*)/g
let pendingParams: Record<string, string> = {}

function renderParamInputs() {
  cyParams.innerHTML = ''
  const names = new Set<string>()
  for (const m of cyQuery.value.matchAll(PARAM_RE)) names.add(m[1])
  for (const name of names) {
    const l = document.createElement('label')
    l.append(document.createTextNode(`$${name} `))
    const inp = document.createElement('input')
    inp.dataset.param = name
    inp.placeholder = name
    inp.value = pendingParams[name] ?? ''
    l.append(inp)
    cyParams.append(l)
  }
}

function collectParams(): Record<string, unknown> {
  const out: Record<string, unknown> = {}
  for (const inp of cyParams.querySelectorAll<HTMLInputElement>(
    'input[data-param]',
  )) {
    const raw = inp.value.trim()
    if (!raw) continue
    const name = inp.dataset.param!
    try {
      out[name] = JSON.parse(raw)
    } catch {
      out[name] = raw
    }
  }
  return out
}

// every nodeKey a result cell references — mirrors SnapshotCypher._cell:
// node → its key, edge → both endpoints, path → every hop, and lists/maps
// recurse so RETURN [n1, n2] or RETURN {a: n} light up too
function cellNodeKeys(v: unknown): string[] {
  if (v === null || typeof v !== 'object') return []
  if (Array.isArray(v)) return v.flatMap(cellNodeKeys)
  const o = v as Record<string, unknown>
  if (typeof o.node === 'string') return [o.node]
  if (typeof o.edge === 'string') return [String(o.s), String(o.t)]
  if (o.path && typeof o.path === 'object') {
    const p = o.path as { nodes?: unknown[]; relationships?: unknown[] }
    return [...(p.nodes ?? []), ...(p.relationships ?? [])].flatMap(
      cellNodeKeys,
    )
  }
  return Object.values(o).flatMap(cellNodeKeys)
}

function cellInfo(v: unknown): { text: string; nodeKey?: string } {
  if (v === null || v === undefined) return { text: '∅' }
  if (Array.isArray(v)) return { text: JSON.stringify(v).slice(0, 120) }
  if (typeof v === 'object') {
    const o = v as Record<string, unknown>
    if (typeof o.node === 'string') {
      return { text: String(o.label ?? o.node).slice(0, 60), nodeKey: o.node }
    }
    if (typeof o.edge === 'string') {
      const s = nodeKeyToIndex.get(String(o.s))
      const t = nodeKeyToIndex.get(String(o.t))
      const sl = s !== undefined ? byIndex.get(s)?.label : undefined
      const tl = t !== undefined ? byIndex.get(t)?.label : undefined
      return {
        text: `${o.edge} ${sl ?? '…'} → ${tl ?? '…'}`.slice(0, 80),
      }
    }
    if (o.path && typeof o.path === 'object') {
      const p = o.path as { nodes?: { label?: unknown }[] }
      const nodes = p.nodes ?? []
      const first = nodes[0]?.label
      const last = nodes[nodes.length - 1]?.label
      return {
        text: `${first ?? '?'} → ${last ?? '?'} (${Math.max(0, nodes.length - 1)} hops)`,
      }
    }
    if (o.truncated === true) return { text: '…' }
    return { text: JSON.stringify(v).slice(0, 120) }
  }
  return { text: String(v).slice(0, 120) }
}

function focusNodeByKey(nodeKey: string) {
  const id = nodeKeyToIndex.get(nodeKey)
  if (id === undefined || !nodeVisible(id)) return
  const n = byIndex.get(id)
  if (!n) return
  viewer?.setView({ x: n.x, y: n.y, zoom: Math.max(viewer.stats().zoom, 8) })
  selectNode(id)
}

function renderResults(j: CypherResponse) {
  // replacing the table can drop a hovered row without mouseleave —
  // restore the scene/selection spotlight before repainting
  viewer?.setSpotlight(spotlightIds())
  cyResults.innerHTML = ''
  if (!j.columns.length) {
    cyResults.style.display = 'none'
    return
  }
  cyResults.style.display = 'block'
  const table = document.createElement('table')
  const thead = document.createElement('tr')
  for (const c of j.columns) {
    const th = document.createElement('th')
    th.textContent = c
    thead.append(th)
  }
  table.append(thead)
  for (const row of j.rows) {
    const tr = document.createElement('tr')
    const keys = [
      ...new Set(row.flatMap((cell) => cellNodeKeys(cell))),
    ]
    const ids = keys
      .map((k) => nodeKeyToIndex.get(k))
      .filter((i): i is number => i !== undefined)
    if (ids.length) {
      tr.style.cursor = 'pointer'
      tr.title = 'hover to spotlight · click to focus · shift+click cohort'
      tr.addEventListener('mouseenter', () =>
        viewer?.setSpotlight(ids),
      )
      tr.addEventListener('mouseleave', () =>
        viewer?.setSpotlight(spotlightIds()),
      )
      tr.addEventListener('click', (e) => {
        if (e.shiftKey) {
          toggleCohortMany(ids)
          return
        }
        focusNodeByKey(keys[0])
      })
    }
    for (const cell of row) {
      const td = document.createElement('td')
      const info = cellInfo(cell)
      if (info.nodeKey) {
        const s = document.createElement('span')
        s.className = 'nk'
        s.textContent = info.text
        s.title = info.nodeKey
        s.addEventListener('click', (e) => {
          e.stopPropagation()
          const idx = nodeKeyToIndex.get(info.nodeKey!)
          if (e.shiftKey && idx !== undefined) {
            toggleCohortMany([idx])
            return
          }
          focusNodeByKey(info.nodeKey!)
        })
        td.append(s)
      } else {
        td.textContent = info.text
      }
      tr.append(td)
    }
    table.append(tr)
  }
  cyResults.append(table)
}

function sceneEdgesFrom(edgeKeys: { s: string; t: string; type: string }[]) {
  sceneEdgePaths = []
  const seen = new Set<string>()
  for (const e of edgeKeys.slice(0, 500)) {
    const a = nodeKeyToIndex.get(e.s)
    const b = nodeKeyToIndex.get(e.t)
    if (a === undefined || b === undefined) continue
    const na = byIndex.get(a)
    const nb = byIndex.get(b)
    if (!na || !nb) continue
    const k = `${a},${b}`
    if (seen.has(k)) continue
    seen.add(k)
    sceneEdgePaths.push({
      points: [
        [na.x, na.y] as const,
        [nb.x, nb.y] as const,
      ],
      color: [120, 200, 255, 170],
      widthPx: 1,
    })
  }
}

function idsFromNodeKeys(keys: string[]): number[] {
  return keys
    .map((k) => nodeKeyToIndex.get(k))
    .filter((i): i is number => i !== undefined)
}

async function runCypher() {
  const query = cyQuery.value.trim()
  if (!query || svcState !== 'ok') return
  cyRun.disabled = true
  cyNote.textContent = 'running…'
  const params = collectParams()
  try {
    const j = await svcPost<CypherResponse>('/cypher', {
      query,
      params,
      limit: 500,
    })
    renderResults(j)
    sceneEdgesFrom(j.edgeKeys)
    scene.mode = cyMode.value as SceneMode
    scene.apply(idsFromNodeKeys(j.nodeKeys))
    pushHistory(query, params)
    pushOverlay()
    viewer?.setSpotlight(spotlightIds())
    syncSceneUI()
    const trunc = j.truncatedBy ? ` · truncated (${j.truncatedBy})` : ''
    cyNote.textContent =
      `${j.nodeKeys.length} nodes · ${j.edgeKeys.length} edges · ` +
      `${j.elapsedMs.toFixed(0)}ms${trunc}`
    cyStat.textContent = sceneStatus()
  } catch (e) {
    if (e instanceof ServiceQueryError && e.status === 503) {
      cyNote.textContent = 'cypher unavailable on service'
    } else {
      // 4xx query errors don't mark the service down; 409 mismatch and
      // transport/5xx failures do (svcFail filters the rest)
      if (
        !(
          e instanceof ServiceQueryError &&
          e.status < 500 &&
          e.status !== 409
        )
      )
        svcFail(e)
      cyNote.textContent =
        e instanceof ServiceQueryError
          ? `${e.code ?? 'error'}: ${e.message}`
          : describeErr(e)
    }
  } finally {
    cyRun.disabled = false
  }
}

/* ---- history / saved queries / phrases / perspectives ---- */

const LS = {
  perspectives: 'reflex.spike.perspectives.v1',
  phrases: 'reflex.spike.phrases.v1',
  history: 'reflex.spike.cypherHistory.v1',
  saved: 'reflex.spike.savedQueries.v1',
} as const

function lsGet<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(key)
    return raw ? (JSON.parse(raw) as T) : fallback
  } catch {
    return fallback
  }
}
function lsSet(key: string, value: unknown) {
  try {
    localStorage.setItem(key, JSON.stringify(value))
  } catch {
    /* storage full or unavailable — non-fatal for a dev tool */
  }
}

interface HistoryEntry {
  query: string
  params: Record<string, unknown>
  ts: number
}
interface SavedQuery {
  name: string
  query: string
  params: Record<string, unknown>
}
interface Phrase {
  id: string
  label: string
  query: string
  params?: Record<string, string>
}
interface Perspective {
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

const DEFAULT_PHRASES: Phrase[] = [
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

let phrases = lsGet<Phrase[] | null>(LS.phrases, null) ?? DEFAULT_PHRASES
let perspectives = lsGet<Perspective[]>(LS.perspectives, [])

function loadHistory(): HistoryEntry[] {
  return lsGet<HistoryEntry[]>(LS.history, [])
}
function loadSaved(): SavedQuery[] {
  return lsGet<SavedQuery[]>(LS.saved, [])
}

function renderHistorySelect() {
  cyHistory.innerHTML = '<option value="">history…</option>'
  for (const [i, e] of loadHistory().entries()) {
    const o = document.createElement('option')
    o.value = String(i)
    o.textContent = `${new Date(e.ts).toLocaleTimeString()} ${e.query.slice(0, 42)}`
    cyHistory.append(o)
  }
}

function renderSavedSelect() {
  cySaved.innerHTML = '<option value="">saved…</option>'
  for (const [i, q] of loadSaved().entries()) {
    const o = document.createElement('option')
    o.value = String(i)
    o.textContent = q.name
    cySaved.append(o)
  }
}

function pushHistory(query: string, params: Record<string, unknown>) {
  const h = loadHistory().filter((e) => e.query !== query)
  h.unshift({ query, params, ts: Date.now() })
  lsSet(LS.history, h.slice(0, 50))
  renderHistorySelect()
}

function applyEntry(entry: { query: string; params: Record<string, unknown> }) {
  cyQuery.value = entry.query
  pendingParams = Object.fromEntries(
    Object.entries(entry.params).map(([k, v]) => [k, String(v)]),
  )
  renderParamInputs()
}

function loadPhrase(p: Phrase) {
  applyEntry({ query: p.query, params: { ...(p.params ?? {}) } })
  void runCypher()
}

function capturePerspective(name: string): Perspective {
  return {
    name,
    artifactId,
    state: {
      groups: [...filters.groups],
      relTypes: [...filters.relTypes],
      colorBy: filters.colorBy,
      sizeBy: filters.sizeBy,
      metric: filters.metric,
      range: filters.range ? ([...filters.range] as [number, number]) : null,
      showHulls,
      hubEdgesOnly,
      showShelf,
    },
    phrases: phrases.map((p) => ({ ...p })),
  }
}

function applyPerspective(p: Perspective) {
  filters.groups = new Set(p.state.groups.filter((g) => GROUPS.includes(g)))
  filters.relTypes = new Set(
    p.state.relTypes.filter((r) => RELTYPES.includes(r)),
  )
  filters.colorBy = p.state.colorBy
  filters.sizeBy = p.state.sizeBy
  filters.metric = p.state.metric
  filters.range =
    p.state.metric && p.state.range ? p.state.range : null
  showHulls = p.state.showHulls
  hubEdgesOnly = p.state.hubEdgesOnly
  showShelf = p.state.showShelf
  if (p.phrases) {
    phrases = p.phrases.map((x) => ({ ...x }))
    lsSet(LS.phrases, phrases)
  }
  scene.clear() // transient scene state resets on perspective switch
  syncPanel()
  rebuild()
}

function exportPerspectives() {
  const blob = new Blob([JSON.stringify(perspectives, null, 2)], {
    type: 'application/json',
  })
  const a = document.createElement('a')
  a.href = URL.createObjectURL(blob)
  a.download = 'reflex-perspectives.json'
  a.click()
  URL.revokeObjectURL(a.href)
}

function importPerspectives(file: File) {
  void file.text().then((text) => {
    try {
      const incoming = JSON.parse(text) as Perspective[]
      if (!Array.isArray(incoming)) throw new Error('not a perspective list')
      const byName = new Map(perspectives.map((p) => [p.name, p]))
      for (const p of incoming) if (p?.name) byName.set(p.name, p)
      perspectives = [...byName.values()]
      lsSet(LS.perspectives, perspectives)
      syncPanel()
    } catch (e) {
      cyNote.textContent = `import failed: ${describeErr(e)}`
    }
  })
}

cyQuery.addEventListener('input', renderParamInputs)
cyMode.addEventListener('change', () => {
  scene.mode = cyMode.value as SceneMode
})
cyRun.addEventListener('click', () => void runCypher())
cyQuery.addEventListener('keydown', (e) => {
  if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) void runCypher()
})
cyHistory.addEventListener('change', () => {
  const i = Number(cyHistory.value)
  const entry = loadHistory()[i]
  if (entry) applyEntry(entry)
})
cySave.addEventListener('click', () => {
  const name = cySaveName.value.trim() || cyQuery.value.trim().slice(0, 40)
  if (!name || !cyQuery.value.trim()) return
  const saved = loadSaved().filter((q) => q.name !== name)
  saved.unshift({
    name,
    query: cyQuery.value,
    params: collectParams(),
  })
  lsSet(LS.saved, saved.slice(0, 50))
  cySaveName.value = ''
  renderSavedSelect()
})
cySaved.addEventListener('change', () => {
  const i = Number(cySaved.value)
  const q = loadSaved()[i]
  if (q) applyEntry(q)
})
cyDelete.addEventListener('click', () => {
  const i = Number(cySaved.value)
  const saved = loadSaved()
  if (Number.isInteger(i) && saved[i]) {
    saved.splice(i, 1)
    lsSet(LS.saved, saved)
    renderSavedSelect()
  }
})

/* ---------------- perspective / styling / slicer UI ---------------- */

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attrs: Record<string, string> = {},
  text?: string,
): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag)
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v)
  if (text !== undefined) e.textContent = text
  return e
}

function checkbox(
  label: string,
  checked: boolean,
  onChange: (v: boolean) => void,
): HTMLLabelElement {
  const l = el('label', { class: 'chk' })
  const c = el('input', { type: 'checkbox' }) as HTMLInputElement
  c.checked = checked
  c.addEventListener('change', () => onChange(c.checked))
  l.append(c, document.createTextNode(label))
  return l
}

function section(title: string): HTMLElement {
  const d = el('details') as HTMLDetailsElement
  d.open = true
  d.append(el('summary', {}, title))
  return d
}

const PRESETS: Record<string, () => void> = {
  Structural: () => {
    filters.groups = new Set(GROUPS.filter((g) => !DEFAULT_HIDDEN_GROUPS.has(g)))
    filters.relTypes = new Set(RELTYPES.filter((r) => !DEFAULT_HIDDEN_RELS.has(r)))
    showShelf = false
    hubEdgesOnly = true
  },
  All: () => {
    filters.groups = new Set(GROUPS)
    filters.relTypes = new Set(RELTYPES)
    showShelf = true
    hubEdgesOnly = false
  },
  'Code only': () => {
    filters.groups = new Set(['Function', 'Class', 'Module', 'Variable'])
    filters.relTypes = new Set(RELTYPES)
  },
  'Calls only': () => {
    filters.groups = new Set(GROUPS)
    filters.relTypes = new Set([
      'CALLS',
      'CALLS_EXTERNAL',
      'INHERITS',
      'INSTANTIATES',
      'OVERRIDES',
    ])
  },
  Symbols: () => {
    filters.groups = new Set(['Function', 'Class', 'ExternalFunction', 'ExternalClass'])
    filters.relTypes = new Set(RELTYPES)
  },
}

function renderPanel() {
  if (!panel) return
  panel.innerHTML = ''

  const pages = el('div', { class: 'pages' })
  for (const [href, label, active] of [
    ['/', 'sigma', false],
    ['/spike.html', 'deckgl', true],
  ] as const) {
    const a = el('a', {
      class: `page${active ? ' active' : ''}`,
      href,
    })
    a.textContent = label
    pages.append(a)
  }
  panel.append(pages)

  const svcRow = el('div', { class: `svcrow ${svcState}`, id: 'svcrow' })
  svcRow.textContent = svcText()
  panel.append(svcRow)
  const expand = document.createElement('button')
  expand.id = 'expand-neighbors'
  expand.type = 'button'
  expand.textContent = 'Expand neighbors'
  expand.addEventListener('click', () => void expandNeighbors())
  panel.append(expand)
  updateExpandButton()

  const p = section('Perspective')
  const presetRow = el('div')
  for (const name of Object.keys(PRESETS)) {
    const b = el('button', {}, name)
    b.style.cssText =
      'margin:2px;padding:2px 8px;font:11px monospace;cursor:pointer'
    b.addEventListener('click', () => {
      PRESETS[name]()
      syncPanel()
      rebuild()
    })
    presetRow.append(b)
  }
  p.append(presetRow)

  const gWrap = el('div')
  gWrap.style.cssText = 'font:11px monospace'
  for (const g of GROUPS) {
    // legend row: swatch + name + count, doubles as the group filter
    const l = el('label', { class: 'lg' })
    const c = el('input', { type: 'checkbox' }) as HTMLInputElement
    c.checked = filters.groups.has(g)
    c.addEventListener('change', () => {
      if (c.checked) filters.groups.add(g)
      else filters.groups.delete(g)
      rebuild()
    })
    const d = el('span', { class: 'dot' })
    d.style.background = GROUP_COLOR.get(g) ?? '#888'
    const nm = el('span', {}, g)
    const cnt = el('span', { class: 'cnt' }, ` ${GROUP_COUNT.get(g) ?? 0}`)
    l.append(c, d, nm, cnt)
    gWrap.append(l)
  }
  p.append(el('div', { style: 'margin-top:4px;color:#8a93a3' }, 'node groups'))
  p.append(gWrap)

  const rWrap = el('div')
  rWrap.style.cssText = 'columns:2;font:11px monospace;max-height:140px;overflow:auto'
  for (const r of RELTYPES) {
    rWrap.append(
      checkbox(r, filters.relTypes.has(r), (v) => {
        if (v) filters.relTypes.add(r)
        else filters.relTypes.delete(r)
        rebuild()
      }),
    )
  }
  p.append(el('div', { style: 'margin-top:4px;color:#8a93a3' }, 'edge types'))
  p.append(rWrap)

  p.append(
    checkbox('community hulls', showHulls, (v) => {
      showHulls = v
      rebuild()
    }),
  )
  p.append(
    checkbox('hub edges only', hubEdgesOnly, (v) => {
      hubEdgesOnly = v
      rebuild()
    }),
  )
  p.append(
    checkbox('external shelf', showShelf, (v) => {
      showShelf = v
      rebuild()
    }),
  )
  panel.append(p)

  const s = section('Style')
  const mkSelect = (
    label: string,
    value: string | null,
    options: (string | null)[],
    onPick: (v: string | null) => void,
  ) => {
    const row = el('label', { style: 'display:block;font:11px monospace;margin:3px 0' })
    row.append(document.createTextNode(label + ' '))
    const sel = el('select') as HTMLSelectElement
    for (const o of options) {
      const opt = el('option', {}, o ?? '(authored)') as HTMLOptionElement
      opt.value = o ?? ''
      sel.append(opt)
    }
    sel.value = value ?? ''
    sel.addEventListener('change', () => onPick(sel.value || null))
    row.append(sel)
    return row
  }
  s.append(
    mkSelect('color by', filters.colorBy, [null, ...METRICS], (v) => {
      filters.colorBy = v
      rebuild()
    }),
  )
  s.append(
    mkSelect('size by', filters.sizeBy, [null, ...METRICS], (v) => {
      filters.sizeBy = v
      rebuild()
    }),
  )
  panel.append(s)

  const sl = section('Slicer')
  const mrow = el('label', { style: 'display:block;font:11px monospace;margin:3px 0' })
  mrow.append(document.createTextNode('metric '))
  const msel = el('select') as HTMLSelectElement
  const none = el('option', {}, '(off)') as HTMLOptionElement
  none.value = ''
  msel.append(none)
  for (const m of METRICS) {
    const o = el('option', {}, m) as HTMLOptionElement
    o.value = m
    msel.append(o)
  }
  msel.value = filters.metric ?? ''
  msel.addEventListener('change', () => {
    filters.metric = msel.value || null
    if (filters.metric) {
      const st = metricStats(filters.metric)
      filters.range = [st.min, st.max]
    } else {
      filters.range = null
    }
    syncPanel()
    rebuild()
  })
  mrow.append(msel)
  sl.append(mrow)

  if (filters.metric && filters.range) {
    const st = metricStats(filters.metric)
    const lo = el('input', {
      type: 'range',
      min: String(st.min),
      max: String(st.max),
      step: 'any',
      value: String(filters.range[0]),
      style: 'width:100%',
    }) as HTMLInputElement
    const hi = el('input', {
      type: 'range',
      min: String(st.min),
      max: String(st.max),
      step: 'any',
      value: String(filters.range[1]),
      style: 'width:100%',
    }) as HTMLInputElement
    const lbl = el('div', { style: 'font:10px monospace;color:#8a93a3' })
    const upd = () => {
      filters.range = [
        Math.min(Number(lo.value), Number(hi.value)),
        Math.max(Number(lo.value), Number(hi.value)),
      ]
      lbl.textContent = `${filters.range[0].toPrecision(3)} … ${filters.range[1].toPrecision(3)}`
      rebuild()
    }
    lo.addEventListener('input', upd)
    hi.addEventListener('input', upd)
    lbl.textContent = `${filters.range[0].toPrecision(3)} … ${filters.range[1].toPrecision(3)}`
    sl.append(lbl, lo, hi)

    // Bloom-style histogram: distribution of the metric over visible nodes,
    // with in-range bins highlighted.
    const BINS = 28
    const counts = new Array<number>(BINS).fill(0)
    for (let i = 0; i < N; i++) {
      if (!nodeVisible(i)) continue
      const v = metricValue(i, filters.metric)
      if (v === null) continue
      const b = Math.min(
        BINS - 1,
        Math.floor(((v - st.min) / (st.max - st.min)) * BINS),
      )
      counts[b]++
    }
    const maxc = Math.max(...counts, 1)
    const hist = el('div', { class: 'hist' })
    const [r0, r1] = filters.range
    for (let b = 0; b < BINS; b++) {
      const loV = st.min + ((st.max - st.min) * b) / BINS
      const hiV = st.min + ((st.max - st.min) * (b + 1)) / BINS
      const bar = el('i') as HTMLElement
      bar.style.height = `${Math.max(4, (counts[b] / maxc) * 100)}%`
      if (hiV >= r0 && loV <= r1) bar.className = 'in'
      hist.append(bar)
    }
    sl.append(hist)
  }
  panel.append(sl)

  const sc = section('Scene')
  sc.append(
    el('div', {
      id: 'sc-status',
      style: 'color:#8a93a3;font:10px monospace;margin-bottom:3px',
    }, sceneStatus()),
  )
  const scRow = el('div', { style: 'display:flex;flex-wrap:wrap;gap:3px' })
  const mkSceneBtn = (id: string, label: string, title: string) => {
    const b = el('button', { id, type: 'button', title }, label)
    b.style.cssText = 'padding:2px 7px;font:10px monospace;cursor:pointer'
    b.addEventListener('click', () => sceneAction(id.slice(3)))
    scRow.append(b)
  }
  mkSceneBtn('sc-pin', 'pin', 'pin selected (survives Replace)')
  mkSceneBtn('sc-hide', 'hide', 'hide selected from view + scene')
  mkSceneBtn('sc-clear', 'clear', 'clear scene + highlight')
  mkSceneBtn('sc-undo', 'undo', 'undo last scene change')
  mkSceneBtn('sc-unhide', 'unhide', 'unhide all hidden nodes')
  mkSceneBtn('sc-frame', 'frame', 'frame camera on scene')
  sc.append(scRow)
  const iso = checkbox(' isolate scene', isolateScene, (v) => {
    isolateScene = v
    rebuild()
    syncSceneUI()
  })
  iso.style.cssText = 'margin-top:4px;color:#8a93a3;cursor:pointer'
  sc.append(iso)
  panel.append(sc)

  const ph = section('Search phrases')
  ph.append(
    el('div', { style: 'color:#6d7889;font:10px monospace;margin-bottom:3px' },
      'parameterized cypher templates — click to run'),
  )
  for (const p of phrases) {
    const b = el('button', { type: 'button' }, p.label)
    b.style.cssText =
      'display:block;width:100%;text-align:left;margin:2px 0;padding:3px 7px;' +
      'font:10px monospace;cursor:pointer;background:#1a2230;color:#cfd8e3;' +
      'border:1px solid #3a4356;border-radius:4px'
    b.addEventListener('click', () => loadPhrase(p))
    ph.append(b)
  }
  panel.append(ph)

  const pv = section('Perspectives')
  const pvRow = el('div', { style: 'display:flex;gap:3px;margin-bottom:4px' })
  const pvName = el('input', {
    id: 'pv-name',
    placeholder: 'name',
    style: 'flex:1;min-width:0;background:#14181f;color:#e6ebf2;' +
      'border:1px solid #3a4356;border-radius:4px;font:10px monospace;padding:2px 5px',
  }) as HTMLInputElement
  const pvSave = el('button', { type: 'button' }, 'save')
  pvSave.style.cssText = 'padding:2px 8px;font:10px monospace;cursor:pointer'
  pvSave.addEventListener('click', () => {
    const name = pvName.value.trim()
    if (!name) return
    perspectives = perspectives.filter((p) => p.name !== name)
    perspectives.push(capturePerspective(name))
    lsSet(LS.perspectives, perspectives)
    pvName.value = ''
    syncPanel()
  })
  pvRow.append(pvName, pvSave)
  pv.append(pvRow)
  for (const p of perspectives) {
    const row = el('div', { style: 'display:flex;gap:3px;align-items:center;margin:2px 0' })
    const apply = el('button', { type: 'button' }, p.name)
    apply.style.cssText =
      'flex:1;text-align:left;padding:2px 7px;font:10px monospace;cursor:pointer;' +
      'background:#1a2230;color:#cfd8e3;border:1px solid #3a4356;border-radius:4px'
    apply.title = `artifact ${p.artifactId?.slice(0, 12) ?? '?'} — applies style + phrases, resets scene`
    apply.addEventListener('click', () => applyPerspective(p))
    const del = el('button', { type: 'button' }, '×')
    del.style.cssText = 'padding:0 6px;font:10px monospace;cursor:pointer'
    del.addEventListener('click', () => {
      perspectives = perspectives.filter((x) => x.name !== p.name)
      lsSet(LS.perspectives, perspectives)
      syncPanel()
    })
    row.append(apply, del)
    pv.append(row)
  }
  const pvIo = el('div', { style: 'display:flex;gap:4px;margin-top:4px' })
  const exp = el('button', { type: 'button' }, 'export')
  exp.style.cssText = 'padding:2px 8px;font:10px monospace;cursor:pointer'
  exp.addEventListener('click', exportPerspectives)
  const imp = el('button', { type: 'button' }, 'import')
  imp.style.cssText = 'padding:2px 8px;font:10px monospace;cursor:pointer'
  imp.addEventListener('click', () => {
    const inp = document.createElement('input')
    inp.type = 'file'
    inp.accept = '.json,application/json'
    inp.addEventListener('change', () => {
      const f = inp.files?.[0]
      if (f) importPerspectives(f)
    })
    inp.click()
  })
  pvIo.append(exp, imp)
  pv.append(pvIo)
  panel.append(pv)

  syncSceneUI()
}

// re-render panel checkboxes without rebuilding graph
function syncPanel() {
  renderPanel()
}

renderHistorySelect()
renderSavedSelect()
renderPanel()
void probeService()
rebuild()
applyView()

hud.textContent =
  `load ${(performance.now() - t0).toFixed(0)}ms | ` +
  `${base.nodeCount} nodes, ${base.edgeCount} edges | ` +
  `filtered view active`

/* ---------------- minimap ---------------- */

const mm = document.getElementById('minimap') as HTMLCanvasElement | null
const mmCtx = mm?.getContext('2d') ?? null
if (mm && mmCtx) {
  const MW = mm.width
  const MH = mm.height
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity
  for (const n of meta.nodes) {
    if (n.x < minX) minX = n.x
    if (n.x > maxX) maxX = n.x
    if (n.y < minY) minY = n.y
    if (n.y > maxY) maxY = n.y
  }
  const worldW = maxX - minX || 1
  const worldH = maxY - minY || 1
  const mmScale = Math.min(MW / worldW, MH / worldH)
  const mmOX = (MW - worldW * mmScale) / 2
  const mmOY = (MH - worldH * mmScale) / 2
  const w2m = (x: number, y: number) => ({
    x: mmOX + (x - minX) * mmScale,
    y: mmOY + (y - minY) * mmScale,
  })
  // bake the node field once — static, colored by authored node color
  const off = document.createElement('canvas')
  off.width = MW
  off.height = MH
  const octx = off.getContext('2d')!
  octx.fillStyle = 'rgba(10,13,20,0.72)'
  octx.fillRect(0, 0, MW, MH)
  for (const n of meta.nodes) {
    const p = w2m(n.x, n.y)
    octx.fillStyle = n.color || '#888'
    const s = Math.max(1, Math.min(3, Math.sqrt(n.size) * mmScale * 0.4))
    octx.fillRect(p.x - s / 2, p.y - s / 2, s, s)
  }
  let lastKey = ''
  const drawMinimap = () => {
    if (!viewer) return
    const v = viewer.getView()
    const key = `${v.x.toFixed(1)},${v.y.toFixed(1)},${v.zoom.toFixed(3)}`
    if (key === lastKey) return
    lastKey = key
    mmCtx.clearRect(0, 0, MW, MH)
    mmCtx.drawImage(off, 0, 0)
    // view.zoom is log2 px per layout unit -> world units per screen px
    const pxPerUnit = Math.pow(2, v.zoom)
    const hw = container.clientWidth / 2 / pxPerUnit
    const hh = container.clientHeight / 2 / pxPerUnit
    const c = w2m(v.x, v.y)
    mmCtx.strokeStyle = 'rgba(140,170,255,0.9)'
    mmCtx.lineWidth = 1
    mmCtx.strokeRect(
      c.x - hw * mmScale,
      c.y - hh * mmScale,
      hw * 2 * mmScale,
      hh * 2 * mmScale,
    )
  }
  const mmLoop = () => {
    drawMinimap()
    requestAnimationFrame(mmLoop)
  }
  requestAnimationFrame(mmLoop)
}

setInterval(() => {
  if (!viewer) return
  const s = viewer.stats()
  hud.textContent =
    `fps=${s.fps.toFixed(0)} p50=${s.frameMsP50.toFixed(1)}ms ` +
    `p95=${s.frameMsP95.toFixed(1)}ms nodes=${s.loadedNodes} ` +
    `edges=${s.drawnEdges} zoom=${s.zoom.toFixed(2)} ` +
    `win=${s.lastWindowMs.toFixed(0)}ms settled=${viewer.isSettled()}`
}, 500)
