/* index.html entry — composition root only.
 * Loads the graph, wires the modules (service client, explore controller,
 * renderer, React panel, search, minimap, cypher drawer), and runs the
 * boot sequence. All behavior lives in the sibling modules. */

import {
  artifactId,
  base,
  byIndex,
  loadGraph,
  matchesBinaryGraph,
  N,
  nodeKeyToIndex,
} from './graph'
import { nodeVisible } from './filters'
import {
  createQueryService,
  describeErr,
  ServiceQueryError,
  svcState,
} from './service'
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
  selectNode,
  spotlightIds,
  toggleCohortMany,
} from './explore'
import {
  applyView,
  initRenderer,
  pushOverlay,
  rebuild,
  sceneEdgesFrom,
} from './renderer'
import { initMinimap } from './minimap'
import { mountCypherDrawer } from './cypherDrawerMount'
import {
  mountCmdPalette,
  mountNodeInfo,
  mountSearchBar,
} from './islandMounts'
import { mountPanel } from './panelMount'
import type { CypherDrawerApi } from './cypher'
import type { ViewerPanelApi } from './ViewerPanel.tsrx'
import { scene, viewer } from './state'

const hud = document.getElementById('hud') as HTMLDivElement
const statsToggle = document.querySelector<HTMLInputElement>('#statstoggle input')
if (statsToggle) {
  hud.style.display = 'none'
  statsToggle.addEventListener('change', () => {
    hud.style.display = statsToggle.checked ? 'block' : 'none'
  })
}

const t0 = performance.now()
await loadGraph()

const svc = createQueryService({
  artifactId: () => artifactId,
  graphReady: () => {
    if (!artifactId || nodeKeyToIndex.size !== N)
      return 're-export this graph for the service'
    if (!matchesBinaryGraph())
      return 'regenerate graph.ggraph from graph.json'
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

const { apiRef: drawerApiRef } = mountCypherDrawer(
  document.getElementById('cypher') as HTMLElement,
  {
    scene,
    nodeKeyToIndex,
    byIndex,
    getViewer: () => viewer,
    isNodeVisible: nodeVisible,
    selectNode,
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
}

initMinimap()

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

void svc.probe()
rebuild()
applyView()

hud.textContent =
  `load ${(performance.now() - t0).toFixed(0)}ms | ` +
  `${base.nodeCount} nodes, ${base.edgeCount} edges | ` +
  `filtered view active`

setInterval(() => {
  if (!viewer) return
  const s = viewer.stats()
  hud.textContent =
    `fps=${s.fps.toFixed(0)} p50=${s.frameMsP50.toFixed(1)}ms ` +
    `p95=${s.frameMsP95.toFixed(1)}ms nodes=${s.loadedNodes} ` +
    `edges=${s.drawnEdges} zoom=${s.zoom.toFixed(2)} ` +
    `win=${s.lastWindowMs.toFixed(0)}ms settled=${viewer.isSettled()}`
}, 500)
