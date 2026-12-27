/* Debug info — mutable singleton for values the Debug tab displays but
 * that aren't UI-store state: boot timing, graph totals, and the counts
 * from the last applied (filtered) view. renderer/viewer write, the
 * DebugStats component reads on its poll interval. */

export const debugInfo = {
  loadMs: 0,
  totalNodes: 0,
  totalEdges: 0,
  viewNodes: 0,
  viewEdges: 0,
  // frames drawn per second over a trailing ~1.5s wall-clock window,
  // sampled by viewer.ts — 0 when the canvas is idle (deck.gl draws
  // on demand, so vendor stats().fps is a stale burst percentile)
  fps: 0,
}
