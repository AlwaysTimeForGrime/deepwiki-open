/* Membership predicates — GoF Specification pattern.
 * nodeVisible/edgeVisible decide which graph elements enter the view
 * graph; rebuildAdj maintains the filtered adjacency used by BFS/path
 * searches. Reads shared state + graph data; owns `adj` as a live binding. */

import { filters, hubEdgesOnly, isolateScene, scene, showShelf } from '../core/state'
import { byIndex, deg, HUB_DEG, islandX, meta } from './graph'
import type { MetaEdge } from '../core/types'

export function metricValue(i: number, key: string): number | null {
  const v = byIndex.get(i)?.[key]
  return typeof v === 'number' ? v : null
}

export function nodeVisible(i: number): boolean {
  if (scene.hidden.has(i)) return false
  if (isolateScene && scene.scene.size > 0 && !scene.scene.has(i) && !scene.pinned.has(i))
    return false
  const n = byIndex.get(i)
  if (!n || !filters.groups.has(n.group)) return false
  if (!showShelf && n.x >= islandX) return false
  if (filters.metric && filters.range) {
    const v = metricValue(i, filters.metric)
    if (v === null || v < filters.range[0] || v > filters.range[1]) return false
  }
  return true
}

export function edgeVisible(e: MetaEdge): boolean {
  if (!filters.relTypes.has(e.relType)) return false
  const s = Number(e.source)
  const t = Number(e.target)
  if (!nodeVisible(s) || !nodeVisible(t)) return false
  // hub-skeleton mode: keep only edges touching a top-15% degree node —
  // the hairball is mostly leaf-to-leaf noise anyway
  if (hubEdgesOnly && deg[s] < HUB_DEG && deg[t] < HUB_DEG) return false
  return true
}

/* ---- adjacency (respects filters) ---- */

export let adj = new Map<number, number[]>()

export function rebuildAdj() {
  const next = new Map<number, number[]>()
  const add = (a: number, b: number) => {
    next.getOrInsertComputed(a, () => []).push(b)
  }
  for (const e of meta.edges) {
    if (!edgeVisible(e)) continue
    const s = Number(e.source)
    const t = Number(e.target)
    add(s, t)
    add(t, s)
  }
  adj = next
}

/** Degree within the filtered adjacency — what the canvas actually
 *  shows, vs graph.deg which counts every edge regardless of filters. */
export function filteredDegree(i: number): number {
  return adj.get(i)?.length ?? 0
}

/** BFS over the filtered adjacency — returns node → depth map. */
export function bfs(start: number, maxDepth: number): Map<number, number> {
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
