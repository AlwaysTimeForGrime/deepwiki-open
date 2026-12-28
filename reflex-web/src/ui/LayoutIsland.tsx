/* App chrome layout — react-resizable-panels owns the rail|main split.
 * The rail Panel's div carries id="panel" so the existing ViewerPanel
 * island mounts straight into it; the main Panel wraps the floating
 * workspace/cypher/inspector cards, which stay absolutely positioned
 * inside .main-ctx (pointer-events pass through the gaps to the canvas).
 *
 * PanelGroup sizes are percentages, but the rail is a fixed-px
 * element in practice: we re-anchor it to railPx on mount and on every
 * window resize via setLayout, and track the user's drag back into px
 * through onLayout. No autoSaveId — a persisted % would silently
 * re-scale the rail on different window sizes. */

import { useCallback, useEffect, useRef } from 'react'
import {
  Panel,
  PanelGroup,
  PanelResizeHandle,
  type ImperativePanelGroupHandle,
} from 'react-resizable-panels'

const RAIL_DEFAULT_PX = 280
const RAIL_MIN_PX = 200
const RAIL_MAX_PX = 560
const GROUP_INSET_PX = 16 // #layout-mount left+right = 8px each

const clampRail = (px: number) => Math.min(RAIL_MAX_PX, Math.max(RAIL_MIN_PX, px))
const groupWidth = () => window.innerWidth - GROUP_INSET_PX
const railPct = (px: number) => (px / groupWidth()) * 100

export function LayoutIsland() {
  const groupRef = useRef<ImperativePanelGroupHandle>(null)
  const railPx = useRef(RAIL_DEFAULT_PX)

  const applyRailPx = useCallback(() => {
    const pct = railPct(clampRail(railPx.current))
    groupRef.current?.setLayout([pct, 100 - pct])
  }, [])

  useEffect(() => {
    // resize-only: defaultSize already lands the rail at ~280px on
    // mount, and setLayout throws if panel constraints aren't
    // registered yet — by resize time they always are
    window.addEventListener('resize', applyRailPx)
    return () => window.removeEventListener('resize', applyRailPx)
  }, [applyRailPx])

  return (
    <PanelGroup
      ref={groupRef}
      direction="horizontal"
      className="layout-group"
      onLayout={(sizes) => {
        railPx.current = clampRail((sizes[0] / 100) * groupWidth())
      }}
    >
      <Panel
        id="panel"
        defaultSize={railPct(RAIL_DEFAULT_PX)}
        minSize={railPct(RAIL_MIN_PX)}
        maxSize={railPct(RAIL_MAX_PX)}
      >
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
