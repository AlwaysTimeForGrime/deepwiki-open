/* View-graph construction — GoF Builder/Mapper.
 * buildViewGraph() projects the full graph through the membership
 * predicates into a StaticGraph; rebuildHulls() derives community hull
 * overlays. Edge styling and ramp coloring live here too. */

import type {
  OverlayColor,
  OverlayFill,
  OverlayPath,
  OverlayPoint,
  StaticGraph,
} from '@lodge-labs/gpu-graph'

import { base, byIndex, deg, degK, islandX, meta, N, nodesInBounds, PAIR_REL } from '../data/graph'
import { adj, edgeVisible, metricValue, nodeVisible } from '../data/filters'
import { filters, showHulls, viewer } from '../core/state'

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

export function edgeStyle(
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
  if (sn && tn && sn.x >= islandX !== tn.x >= islandX) {
    return { tier: 2, color: [115, 125, 145, 15] }
  }
  const rt = PAIR_REL.get(`${s},${t}`) ?? PAIR_REL.get(`${t},${s}`)
  const color = rt ? REL_COLORS[rt] : undefined
  if (!rt || !color) return null
  return { tier: STRUCTURAL_RELS.has(rt) ? 0 : 1, color }
}

/* ---------------- metric ramp ---------------- */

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

/* Nodes inside the current camera viewport — a flatbush bbox query,
 * the CPU-side complement to gpu-graph's GPU picking. */
export function viewportNodeCount(): number {
  const v = viewer?.getView()
  const el = document.getElementById('graph')
  if (!v || !el) return 0
  const pxPerUnit = Math.pow(2, v.zoom)
  const hw = el.clientWidth / 2 / pxPerUnit
  const hh = el.clientHeight / 2 / pxPerUnit
  return nodesInBounds(v.x - hw, v.y - hh, v.x + hw, v.y + hh).length
}

export function metricExtent(key: string): { min: number; max: number } {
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

export interface MetricHistogram {
  min: number
  max: number
  bins: { i: number; height: number; inRange: boolean }[]
}

/** Slicer histogram — metric distribution over visible nodes, bins
 *  flagged in/out of the active range. Owns the N-node scan so UI never
 *  touches nodeVisible/metricValue directly. */
export function metricHistogram(metric: string, range: [number, number]): MetricHistogram {
  const st = metricExtent(metric)
  const BINS = 28
  const counts = new Array<number>(BINS).fill(0)
  for (let i = 0; i < N; i++) {
    if (!nodeVisible(i)) continue
    const v = metricValue(i, metric)
    if (v === null) continue
    const b = Math.min(BINS - 1, Math.floor(((v - st.min) / (st.max - st.min)) * BINS))
    counts[b]++
  }
  const maxc = Math.max(...counts, 1)
  const [r0, r1] = range
  return {
    min: st.min,
    max: st.max,
    bins: counts.map((c, b) => {
      const loV = st.min + ((st.max - st.min) * b) / BINS
      const hiV = st.min + ((st.max - st.min) * (b + 1)) / BINS
      return {
        i: b,
        height: Math.max(4, (c / maxc) * 100),
        inRange: hiV >= r0 && loV <= r1,
      }
    }),
  }
}

export function buildViewGraph(): {
  graph: StaticGraph
  keptOld: number[]
} {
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

  const colorStats = filters.colorBy ? metricExtent(filters.colorBy) : null
  const sizeStats = filters.sizeBy ? metricExtent(filters.sizeBy) : null

  for (let j = 0; j < n; j++) {
    const old = keptOld[j]
    ids[j] = old
    positions[2 * j] = base.positions[2 * old]
    positions[2 * j + 1] = base.positions[2 * old + 1]
    lodRank[j] = base.lodRank[old]
    // authored radii get a degree modulation (0.65x leaf .. ~1.4x hub) unless
    // the user picked an explicit 'size by' metric — Bloom-style hierarchy
    radii[j] = sizeStats ? 4 : (base.radii?.[old] ?? 4) * (0.6 + 0.6 * Math.sqrt(deg[old]) * degK)
    colors[4 * j] = base.colors?.[4 * old] ?? 140
    colors[4 * j + 1] = base.colors?.[4 * old + 1] ?? 140
    colors[4 * j + 2] = base.colors?.[4 * old + 2] ?? 160
    // slightly translucent fill — dense clusters overlap into a muddy
    // ring at high zoom; the spotlight dim pass still reads clearly
    // against this baseline. Authored alpha is respected as a ceiling.
    colors[4 * j + 3] = Math.min(base.colors?.[4 * old + 3] ?? 255, 225)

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
        colors[4 * j + 3] = 225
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
          ? (base.radii?.[old] ?? 4) * (0.6 + 0.6 * Math.sqrt(deg[old]) * degK)
          : 3 + 24 * ((v - sizeStats.min) / (sizeStats.max - sizeStats.min))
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
  // Ambient labels: admit only the top-K nodes by the same score the
  // renderer ranks candidates with (pagerank dominates, degree breaks
  // ties). gpu-graph's declutter prevents overlap but not stacking, so
  // in dense clusters hundreds of mid-ranked pills crowd the view;
  // capping candidates keeps only the genuinely important labels.
  let labelSet: Set<number> | null = null
  if (baseLabelAt) {
    const LABEL_TOP_K = 220
    labelSet = new Set(
      keptOld
        .map((old) => {
          const pr = metricValue(old, 'pagerank')
          const d = adj.get(old)?.length ?? 0
          return { old, score: pr !== null ? pr * 1e12 + d : d }
        })
        .sort((a, b) => b.score - a.score)
        .slice(0, LABEL_TOP_K)
        .map((e) => e.old),
    )
  }
  const graph: StaticGraph = {
    nodeCount: n,
    ids,
    positions,
    lodRank,
    radii,
    colors,
    edgeCount: edgePairs.length / 2,
    edges: new Uint32Array(edgePairs),
    labelAt:
      baseLabelAt && labelSet
        ? (i: number) => (labelSet.has(keptOld[i]) ? baseLabelAt(keptOld[i]) : null)
        : undefined,
  }
  return { graph, keptOld }
}

/* ---------------- community hulls ---------------- */

// Andrew monotone chain — returns hull vertices CCW without repeating start
function convexHull(pts: { x: number; y: number }[]): { x: number; y: number }[] {
  const p = [...pts].sort((a, b) => a.x - b.x || a.y - b.y)
  if (p.length < 3) return p
  const cross = (o: (typeof p)[0], a: (typeof p)[0], b: (typeof p)[0]) =>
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
  let r = 0,
    g = 0,
    b = 0
  if (h < 60) {
    r = c
    g = x
  } else if (h < 120) {
    r = x
    g = c
  } else if (h < 180) {
    g = c
    b = x
  } else if (h < 240) {
    g = x
    b = c
  } else if (h < 300) {
    r = x
    b = c
  } else {
    r = c
    b = x
  }
  return `rgb(${Math.round((r + m) * 255)},${Math.round((g + m) * 255)},${Math.round((b + m) * 255)})`
}

function hexToRgb(hex: string): [number, number, number] {
  const v = parseInt(hex.replace('#', ''), 16)
  return [(v >> 16) & 255, (v >> 8) & 255, v & 255]
}

// louvain community -> translucent hull boundary, top communities by size.
// Recomputed on every rebuild (filters change membership); capped so a
// mega-community can't flood the overlay.
export let hullFills: OverlayFill[] = []
export let hullBorders: OverlayPath[] = []
export let hullPoints: OverlayPoint[] = []

export function rebuildHulls() {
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
