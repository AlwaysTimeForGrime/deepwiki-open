/* App chrome layout — react-resizable-panels owns the rail|main split.
 * The rail Panel's div carries id="panel" so the existing ViewerPanel
 * island mounts straight into it; the main Panel wraps the floating
 * workspace/cypher/inspector cards, which stay absolutely positioned
 * inside .main-ctx (pointer-events pass through the gaps to the canvas). */

import { Panel, PanelGroup, PanelResizeHandle } from 'react-resizable-panels'

/* PanelGroup sizes are percentages of the group, not pixels — anchor
 * the rail to its old fixed-px footprint (~280px) by converting at
 * mount, or it balloons on wide viewports. */
const railPct = (px: number) => (px / window.innerWidth) * 100

export function LayoutIsland() {
  // autoSaveId v2: earlier builds saved %-of-viewport layouts that read
  // ~2x too wide — bump the key so stale persisted sizes don't carry over
  return (
    <PanelGroup direction="horizontal" autoSaveId="reflex.chrome.v2" className="layout-group">
      <Panel id="panel" defaultSize={railPct(280)} minSize={railPct(200)} maxSize={railPct(560)}>
        {/* ViewerPanel island mounts into #panel */}
      </Panel>
      <PanelResizeHandle className="rail-handle" />
      <Panel minSize={20} className="main-panel">
        <div className="main-ctx">
          <div id="workspace" />
          <div id="cypher">
            <div className="cy-shell" />
          </div>
          <div id="info-mount" />
        </div>
      </Panel>
    </PanelGroup>
  )
}
