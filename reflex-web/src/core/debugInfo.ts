/* Debug info — mutable singleton for values the Debug tab displays but
 * that aren't UI-store state: boot timing, graph totals, and the counts
 * from the last applied (filtered) view. renderer/viewer write, the
 * DebugStats component reads on its poll interval.
 *
 * Count names are explicit about WHICH graph they measure:
 *   loaded*    — the full decoded graph.json (unfiltered)
 *   rendered*  — the last StaticGraph actually handed to gpu-graph
 *                (post-filter remap; differs from scene.scene.size,
 *                which counts user-applied scene/highlight nodes) */

export const debugInfo = {
  loadMs: 0,
  loadedNodes: 0,
  loadedEdges: 0,
  renderedNodes: 0,
  renderedEdges: 0,
  // frames drawn per second over a trailing ~1.5s wall-clock window,
  // sampled by viewer.ts — 0 when the canvas is idle (deck.gl draws
  // on demand, so vendor stats().fps is a stale burst percentile)
  fps: 0,
}
