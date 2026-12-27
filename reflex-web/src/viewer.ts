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
import {
  applyLink,
  decodeLink,
  scheduleWrite,
} from './deepLink'
import type { ViewerPanelApi } from './ViewerPanel.tsrx'
import { debugInfo } from './debugInfo'
import { scene, subscribe, viewer } from './state'

const t0 = performance.now()
await loadGraph()
debugInfo.loadMs = performance.now() - t0
debugInfo.totalNodes = base.nodeCount
debugInfo.totalEdges = base.edgeCount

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
  getLinkState: () =>
    drawerApiRef.current?.getLinkState() ?? { query: '', view: 'graph' },
  setResultView: (v) => drawerApiRef.current?.setResultView(v),
  insertCypher: (t) => drawerApiRef.current?.insertCypher(t),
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
    for (let i = 0; i < 40 && svcState !== 'ok'; i++)
      await new Promise((r) => setTimeout(r, 250))
    if (svcState === 'ok') await drawerApi.run()
  })()
}

void svc.probe()
subscribe(() => scheduleWrite())
rebuild()
applyView()
