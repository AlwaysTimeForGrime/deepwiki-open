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

import { useCallback, useEffect, useRef, useState } from 'react'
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
// #layout-mount insets the group 8px per side; track viewport width in
// state so min/max/defaultSize percentages are recomputed on resize —
// stale mount-time percentages become wrong pixel clamps at other sizes
const groupWidth = (vw: number) => vw - GROUP_INSET_PX
const railPct = (px: number, vw: number) => (px / groupWidth(vw)) * 100

export function LayoutIsland() {
  const groupRef = useRef<ImperativePanelGroupHandle>(null)
  const railPx = useRef(RAIL_DEFAULT_PX)
  // onLayout fires for EVERY layout change — window-resize transients,
  // our own setLayout calls, keyboard nudges. Only pointer drags should
  // rewrite railPx, or a resize transient (stale % → wrong px) poisons
  // the value the next resize re-anchors to.
  const dragging = useRef(false)

  const [vw, setVw] = useState(window.innerWidth)

  const applyRailPx = useCallback(() => {
    const pct = railPct(clampRail(railPx.current), window.innerWidth)
    groupRef.current?.setLayout([pct, 100 - pct])
  }, [])

  useEffect(() => {
    const onResize = () => setVw(window.innerWidth)
    window.addEventListener('resize', onResize)
    return () => window.removeEventListener('resize', onResize)
  }, [])

  // Re-anchor after the vw-driven re-render so setLayout validates
  // against fresh min/max percentages; skipped on mount (constraints
  // aren't registered yet — defaultSize covers the initial layout)
  const anchored = useRef(false)
  useEffect(() => {
    if (!anchored.current) {
      anchored.current = true
      return
    }
    applyRailPx()
  }, [vw, applyRailPx])

  return (
    <PanelGroup
      ref={groupRef}
      direction="horizontal"
      className="layout-group h-full w-full pointer-events-none"
      onLayout={(sizes) => {
        if (dragging.current)
          railPx.current = clampRail((sizes[0] / 100) * groupWidth(window.innerWidth))
      }}
    >
      <Panel
        id="panel"
        className="pointer-events-auto"
        defaultSize={railPct(RAIL_DEFAULT_PX, vw)}
        minSize={railPct(RAIL_MIN_PX, vw)}
        maxSize={railPct(RAIL_MAX_PX, vw)}
      >
        {/* ViewerPanel island mounts into #panel */}
      </Panel>
      <PanelResizeHandle
        className="rail-handle pointer-events-auto w-2 flex-none cursor-col-resize rounded hover:bg-control-hover data-[resize-handle-active]:bg-control-hover"
        onDragging={(d) => {
          dragging.current = d
        }}
      />
      <Panel minSize={20} className="main-panel min-w-0 pointer-events-none">
        <div className="main-ctx relative h-full w-full pointer-events-none [&>*]:pointer-events-auto">
          <div id="workspace" />
          <div id="cypher">
            <div className="cy-shell flex min-h-0 flex-1 flex-col" />
          </div>
          <div id="info-mount" />
        </div>
      </Panel>
    </PanelGroup>
  )
}
