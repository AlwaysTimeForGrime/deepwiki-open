/* App chrome layout — react-resizable-panels owns the rail|main split.
 * The rail Panel's div carries id="panel" so the existing ViewerPanel
 * island mounts straight into it; the main Panel wraps the floating
 * workspace/cypher/inspector cards, which stay absolutely positioned
 * inside .main-ctx (pointer-events pass through the gaps to the canvas). */

import { Panel, PanelGroup, PanelResizeHandle } from 'react-resizable-panels'

export function LayoutIsland() {
  return (
    <PanelGroup direction="horizontal" autoSaveId="reflex.chrome" className="layout-group">
      <Panel id="panel" defaultSize={16} minSize={10} maxSize={35}>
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
