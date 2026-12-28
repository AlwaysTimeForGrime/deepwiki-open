/* index.html entry — composition root only.
 * Loads the graph, wires the modules (service client, explore controller,
 * renderer, React panel, search, minimap, cypher drawer), and runs the
 * boot sequence. All behavior lives in the sibling modules. */

import '@astryxdesign/core/astryx.css'
// import '@astryxdesign/theme-neutral/theme.css'
// import '@astryxdesign/theme-neutral/fonts.css'
import './styles/app.css'
import './styles/legacy.css'
import {
  artifactId,
  base,
  byIndex,
  loadGraph,
  matchesBinaryGraph,
  N,
  nodeKeyToIndex,
} from './data/graph'
import { createQueryService, describeErr, ServiceQueryError, svcState } from './data/service'
import {
  clearAllTransient,
  expandNeighbors,
  handleNodeClick,
  handleNodeHover,
  initExplore,
  onServiceDown,
  pathBetween,
  resetTransient,
  sceneAction,
  spotlightIds,
  toggleCohortMany,
} from './render/explore'
import { applyView, initRenderer, pushOverlay, rebuild, sceneEdgesFrom } from './render/renderer'
import { initMinimap } from './render/minimap'
import {
  mountCmdPalette,
  mountContextMenu,
  mountCypherDrawer,
  mountHelpModal,
  mountLayout,
  mountNodeInfo,
  mountPanel,
  mountSearchBar,
  mountToaster,
} from './ui/mounts'
import { initContextMenu } from './render/contextMenu'
import { loadPrefs, savePrefs } from './core/prefs'
import type { CypherDrawerApi } from './data/cypher'
import { applyLink, decodeLink, scheduleWrite } from './data/deepLink'
import type { ViewerPanelApi } from './ui/ViewerPanel.tsrx'
import { debugInfo } from './core/debugInfo'
import { scene, setSelected, subscribe, viewer } from './core/state'
import { installUndoKeys } from './core/undoKeys'
import { lsReady } from './core/ls'

const t0 = performance.now()
await Promise.all([loadGraph(), lsReady()]).catch((err: unknown) => {
  // fatal boot failure (missing/mismatched snapshot) — show it; nothing
  // else mounts, so an unhandled rejection would just be a blank page
  const d = document.createElement('div')
  d.style.cssText =
    'position:fixed;inset:0;display:flex;align-items:center;justify-content:center;' +
    'background:#0a0c10;color:#e5e7eb;font:13px/1.6 system-ui,sans-serif;white-space:pre-wrap;padding:2rem;z-index:9999'
  d.textContent = `Failed to load graph snapshot:\n\n${err instanceof Error ? err.message : String(err)}`
  document.body.appendChild(d)
  throw err
})
debugInfo.loadMs = performance.now() - t0
debugInfo.loadedNodes = base.nodeCount
debugInfo.loadedEdges = base.edgeCount

const svc = createQueryService({
  artifactId: () => artifactId,
  graphReady: () => {
    if (!artifactId || nodeKeyToIndex.size !== N) return 're-export this graph for the service'
    if (!matchesBinaryGraph()) return 'regenerate graph.ggraph from graph.json'
    return null
  },
  onFail: () => onServiceDown(),
})

initExplore({ svc })

initRenderer({
  onNodeHover: handleNodeHover,
  onNodeClick: handleNodeClick,
  resetTransient,
  clearAllTransient,
  spotlightIds,
  pathBetween,
})

// PanelGroup island — owns #panel/#cypher/#workspace/#info-mount; must
// flush before the mounts below query those ids
mountLayout(document.getElementById('layout-mount') as HTMLElement)

const { apiRef: drawerApiRef } = mountCypherDrawer(
  document.getElementById('cypher') as HTMLElement,
  {
    scene,
    nodeKeyToIndex,
    byIndex,
    svcPost: svc.post,
    getSvcState: () => svcState,
    svcFail: svc.fail,
    isQueryError: (e): e is ServiceQueryError => e instanceof ServiceQueryError,
    describeErr,
    onSceneEdges: sceneEdgesFrom,
    pushOverlay,
    spotlightIds,
    toggleCohortMany,
  },
)

// phrases/perspectives call the drawer before React's effect has
// necessarily populated apiRef — delegate through a stable facade
const drawerApi: CypherDrawerApi = {
  applyEntry: (entry) => drawerApiRef.current?.applyEntry(entry),
  run: () => drawerApiRef.current?.run() ?? Promise.resolve(),
  getLinkState: () => drawerApiRef.current?.getLinkState() ?? { query: '', view: 'graph' },
  setResultView: (v) => drawerApiRef.current?.setResultView(v),
  insertCypher: (t) => drawerApiRef.current?.insertCypher(t),
}

initMinimap()
initContextMenu()

// the floating cypher console overlaps the workspace pane when open —
// track its real height so Table/JSON rows scroll fully into view
const wsEl = document.getElementById('workspace')
const cyEl = document.getElementById('cypher')
if (wsEl && cyEl) {
  const fitWorkspace = () => {
    const bottom = `${cyEl.getBoundingClientRect().height + 12}px`
    wsEl.style.bottom = bottom
    // the inspector is a right rail in every view: top clears the
    // floating search pill (54px, same as #workspace), bottom rides
    // just above the cypher drawer. #info is rendered by React into
    // #info-mount, so resolve lazily.
    const infoEl = document.getElementById('info')
    if (infoEl) {
      // #info lives inside .main-ctx — offsets are container-relative
      infoEl.style.top = '46px'
      infoEl.style.bottom = bottom
    }
  }
  new ResizeObserver(fitWorkspace).observe(cyEl)
  // view toggles flip body.ws-data without resizing the drawer
  new MutationObserver(fitWorkspace).observe(document.body, {
    attributes: true,
    attributeFilter: ['class'],
  })
  // #info mounts into #info-mount and toggles .on on selection —
  // re-dock whenever the inspector appears or its visibility flips
  const infoMount = document.getElementById('info-mount')
  if (infoMount) {
    new MutationObserver(fitWorkspace).observe(infoMount, {
      childList: true,
      subtree: true,
      attributes: true,
      attributeFilter: ['class'],
    })
  }
  fitWorkspace()
}

mountNodeInfo(document.getElementById('info-mount') as HTMLElement)
mountSearchBar(document.getElementById('search-mount') as HTMLElement, {
  svc,
  drawerApi,
})

const panelEl = document.getElementById('panel') as HTMLDivElement
const { apiRef: panelApiRef } = mountPanel(panelEl, {
  rebuild,
  expandNeighbors,
  sceneAction,
  drawerApi,
  probeService: () => void svc.probe(),
})

const panelApi: { current: ViewerPanelApi | null } = panelApiRef

mountCmdPalette(document.getElementById('palette-mount') as HTMLElement, {
  drawerApi,
  panelApi,
  sceneAction,
  expandNeighbors,
})

mountHelpModal(document.getElementById('help-mount') as HTMLElement)
mountContextMenu(document.getElementById('ctxmenu-mount') as HTMLElement)
mountToaster(document.getElementById('toast-mount') as HTMLElement)

// deep link: #v1={...} restores filters/display/scene + seeds the drawer
const link = decodeLink(location.hash)
if (link && (!link.a || link.a === artifactId)) {
  const { query, view } = applyLink(link)
  void (async () => {
    // apiRef populates in a React effect — wait for it before delegating
    for (let i = 0; i < 80 && !drawerApiRef.current; i++)
      await new Promise((r) => setTimeout(r, 25))
    if (view) drawerApi.setResultView(view)
    if (!query) return
    drawerApi.applyEntry({ query, params: {} })
    // auto-run once the service is reachable (probe is async)
    for (let i = 0; i < 40 && svcState !== 'ok'; i++) await new Promise((r) => setTimeout(r, 250))
    if (svcState === 'ok') await drawerApi.run()
  })()
}

void svc.probe()
subscribe(() => scheduleWrite())
rebuild()
applyView()

// session prefs: restore last camera once at boot, then keep it fresh —
// camera moves don't touch the store, so poll on a slow interval and
// flush on pagehide
const savedCam = loadPrefs().camera
if (savedCam && viewer) viewer.setView(savedCam)
let lastCam = ''
window.setInterval(() => {
  const v = viewer?.getView()
  if (!v) return
  const k = `${v.x},${v.y},${v.zoom}`
  if (k !== lastCam) {
    lastCam = k
    savePrefs({ camera: v })
  }
}, 2000)
window.addEventListener('pagehide', () => {
  const v = viewer?.getView()
  if (v) savePrefs({ camera: v })
})

// store-level undo/redo (filters, display, selection, cohort)
installUndoKeys()

// debug/e2e hook — programmatic selection so expansion flows can be
// driven without canvas hit-testing (mirrors __viewer/__expansion)
;(window as unknown as { __setSelected?: typeof setSelected }).__setSelected = setSelected

// fps over a trailing wall-clock window: deck.gl renders on demand, so
// idle time must not dilute the rate — 0 frames in the window reads as
// idle, not a bogus average
const fpsSamples: { t: number; fc: number }[] = []
window.setInterval(() => {
  const fc = viewer?.frameCount()
  if (fc === undefined) return
  const now = performance.now()
  fpsSamples.push({ t: now, fc })
  while (fpsSamples.length > 2 && now - fpsSamples[0].t > 1500) fpsSamples.shift()
  const a = fpsSamples[0]
  const b = fpsSamples[fpsSamples.length - 1]
  debugInfo.fps = b.t > a.t ? ((b.fc - a.fc) / (b.t - a.t)) * 1000 : 0
}, 250)
