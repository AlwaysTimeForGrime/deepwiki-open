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
}
