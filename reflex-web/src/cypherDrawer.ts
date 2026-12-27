/* Cypher drawer + results table — the query workbench half of the
 * Bloom-parity UI. Owns the #cypher DOM, $param inputs, query history,
 * saved queries, the results table, and POST /cypher execution.
 *
 * Everything canvas-side is injected through CypherDrawerDeps so this
 * module never imports spike.ts (no runtime cycle); spike.ts calls
 * initCypherDrawer() once at startup and keeps the returned api for
 * phrase/perspective callbacks. */

import type { GpuGraph } from '@lodge-labs/gpu-graph'

import { lsGet, lsSet } from './ls'
import type { SceneStore, SceneMode } from './scene'
import type { MetaNode } from './types'

export interface QueryErrorLike extends Error {
  status: number
  code?: string
}

export interface EdgeWire {
  s: string
  t: string
  type: string
}

export interface CypherResponse {
  columns: string[]
  rows: unknown[][]
  nodeKeys: string[]
  edgeKeys: EdgeWire[]
  elapsedMs: number
  truncated: boolean
  truncatedBy: 'rows' | 'bytes' | 'both' | null
}

interface HistoryEntry {
  query: string
  params: Record<string, unknown>
  ts: number
}
interface SavedQuery {
  name: string
  query: string
  params: Record<string, unknown>
}

const LS = {
  history: 'reflex.spike.cypherHistory.v1',
  saved: 'reflex.spike.savedQueries.v1',
} as const

export interface CypherDrawerDeps {
  scene: SceneStore
  nodeKeyToIndex: Map<string, number>
  byIndex: Map<number, MetaNode>
  getViewer: () => GpuGraph | null
  isNodeVisible: (id: number) => boolean
  selectNode: (id: number) => void
  svcPost: <T>(path: string, body: object, timeoutMs?: number) => Promise<T>
  getSvcState: () => 'checking' | 'ok' | 'down'
  svcFail: (e: unknown) => void
  isQueryError: (e: unknown) => e is QueryErrorLike
  describeErr: (e: unknown) => string
  onSceneEdges: (keys: EdgeWire[]) => void
  pushOverlay: () => void
  spotlightIds: () => number[] | null
  sceneStatus: () => string
  syncSceneUI: () => void
  toggleCohortMany: (ids: number[]) => void
}

export interface CypherDrawerApi {
  /** Load a query + params into the editor (history/saved/phrase entry). */
  applyEntry(entry: { query: string; params: Record<string, unknown> }): void
  /** Execute the editor's current query against POST /cypher. */
  run(): Promise<void>
}

/** nodeKeys → canvas indices, dropping keys absent from this graph. */
export function nodeIdsForKeys(
  keys: string[],
  nodeKeyToIndex: Map<string, number>,
): number[] {
  return keys
    .map((k) => nodeKeyToIndex.get(k))
    .filter((i): i is number => i !== undefined)
}

// every nodeKey a result cell references — mirrors SnapshotCypher._cell:
// node → its key, edge → both endpoints, path → every hop, and lists/maps
// recurse so RETURN [n1, n2] or RETURN {a: n} light up too
function cellNodeKeys(v: unknown): string[] {
  if (v === null || typeof v !== 'object') return []
  if (Array.isArray(v)) return v.flatMap(cellNodeKeys)
  const o = v as Record<string, unknown>
  if (typeof o.node === 'string') return [o.node]
  if (typeof o.edge === 'string') return [String(o.s), String(o.t)]
  if (o.path && typeof o.path === 'object') {
    const p = o.path as { nodes?: unknown[]; relationships?: unknown[] }
    return [...(p.nodes ?? []), ...(p.relationships ?? [])].flatMap(
      cellNodeKeys,
    )
  }
  return Object.values(o).flatMap(cellNodeKeys)
}

export function initCypherDrawer(deps: CypherDrawerDeps): CypherDrawerApi {
  const {
    scene,
    nodeKeyToIndex,
    byIndex,
    getViewer,
    isNodeVisible,
    selectNode,
    svcPost,
    getSvcState,
    svcFail,
    isQueryError,
    describeErr,
    onSceneEdges,
    pushOverlay,
    spotlightIds,
    sceneStatus,
    syncSceneUI,
    toggleCohortMany,
  } = deps

  const cyQuery = document.getElementById('cy-query') as HTMLTextAreaElement
  const cyParams = document.getElementById('cy-params') as HTMLDivElement
  const cyMode = document.getElementById('cy-mode') as HTMLSelectElement
  const cyRun = document.getElementById('cy-run') as HTMLButtonElement
  const cyHistory = document.getElementById(
    'cy-history',
  ) as HTMLSelectElement
  const cySaveName = document.getElementById(
    'cy-savename',
  ) as HTMLInputElement
  const cySave = document.getElementById('cy-save') as HTMLButtonElement
  const cySaved = document.getElementById('cy-saved') as HTMLSelectElement
  const cyDelete = document.getElementById('cy-delete') as HTMLButtonElement
  const cyNote = document.getElementById('cy-note') as HTMLSpanElement
  const cyResults = document.getElementById('cy-results') as HTMLDivElement
  const cyStat = document.getElementById('cy-stat') as HTMLSpanElement

  const PARAM_RE = /\$([A-Za-z_]\w*)/g
  let pendingParams: Record<string, string> = {}

  function renderParamInputs() {
    cyParams.innerHTML = ''
    const names = new Set<string>()
    for (const m of cyQuery.value.matchAll(PARAM_RE)) names.add(m[1])
    for (const name of names) {
      const l = document.createElement('label')
      l.append(document.createTextNode(`$${name} `))
      const inp = document.createElement('input')
      inp.dataset.param = name
      inp.placeholder = name
      inp.value = pendingParams[name] ?? ''
      l.append(inp)
      cyParams.append(l)
    }
  }

  function collectParams(): Record<string, unknown> {
    const out: Record<string, unknown> = {}
    for (const inp of cyParams.querySelectorAll<HTMLInputElement>(
      'input[data-param]',
    )) {
      const raw = inp.value.trim()
      if (!raw) continue
      const name = inp.dataset.param!
      try {
        out[name] = JSON.parse(raw)
      } catch {
        out[name] = raw
      }
    }
    return out
  }

  function cellInfo(v: unknown): { text: string; nodeKey?: string } {
    if (v === null || v === undefined) return { text: '∅' }
    if (Array.isArray(v)) return { text: JSON.stringify(v).slice(0, 120) }
    if (typeof v === 'object') {
      const o = v as Record<string, unknown>
      if (typeof o.node === 'string') {
        return { text: String(o.label ?? o.node).slice(0, 60), nodeKey: o.node }
      }
      if (typeof o.edge === 'string') {
        const s = nodeKeyToIndex.get(String(o.s))
        const t = nodeKeyToIndex.get(String(o.t))
        const sl = s !== undefined ? byIndex.get(s)?.label : undefined
        const tl = t !== undefined ? byIndex.get(t)?.label : undefined
        return {
          text: `${o.edge} ${sl ?? '…'} → ${tl ?? '…'}`.slice(0, 80),
        }
      }
      if (o.path && typeof o.path === 'object') {
        const p = o.path as { nodes?: { label?: unknown }[] }
        const nodes = p.nodes ?? []
        const first = nodes[0]?.label
        const last = nodes[nodes.length - 1]?.label
        return {
          text: `${first ?? '?'} → ${last ?? '?'} (${Math.max(0, nodes.length - 1)} hops)`,
        }
      }
      if (o.truncated === true) return { text: '…' }
      return { text: JSON.stringify(v).slice(0, 120) }
    }
    return { text: String(v).slice(0, 120) }
  }

  function focusNodeByKey(nodeKey: string) {
    const id = nodeKeyToIndex.get(nodeKey)
    if (id === undefined || !isNodeVisible(id)) return
    const n = byIndex.get(id)
    const viewer = getViewer()
    if (!n || !viewer) return
    viewer.setView({
      x: n.x,
      y: n.y,
      zoom: Math.max(viewer.stats().zoom, 8),
    })
    selectNode(id)
  }

  function renderResults(j: CypherResponse) {
    // replacing the table can drop a hovered row without mouseleave —
    // restore the scene/selection spotlight before repainting
    getViewer()?.setSpotlight(spotlightIds())
    cyResults.innerHTML = ''
    if (!j.columns.length) {
      cyResults.style.display = 'none'
      return
    }
    cyResults.style.display = 'block'
    const table = document.createElement('table')
    const thead = document.createElement('tr')
    for (const c of j.columns) {
      const th = document.createElement('th')
      th.textContent = c
      thead.append(th)
    }
    table.append(thead)
    for (const row of j.rows) {
      const tr = document.createElement('tr')
      const keys = [...new Set(row.flatMap((cell) => cellNodeKeys(cell)))]
      const ids = nodeIdsForKeys(keys, nodeKeyToIndex)
      if (ids.length) {
        tr.style.cursor = 'pointer'
        tr.title = 'hover to spotlight · click to focus · shift+click cohort'
        tr.addEventListener('mouseenter', () =>
          getViewer()?.setSpotlight(ids),
        )
        tr.addEventListener('mouseleave', () =>
          getViewer()?.setSpotlight(spotlightIds()),
        )
        tr.addEventListener('click', (e) => {
          if (e.shiftKey) {
            toggleCohortMany(ids)
            return
          }
          focusNodeByKey(keys[0])
        })
      }
      for (const cell of row) {
        const td = document.createElement('td')
        const info = cellInfo(cell)
        if (info.nodeKey) {
          const s = document.createElement('span')
          s.className = 'nk'
          s.textContent = info.text
          s.title = info.nodeKey
          s.addEventListener('click', (e) => {
            e.stopPropagation()
            const idx = nodeKeyToIndex.get(info.nodeKey!)
            if (e.shiftKey && idx !== undefined) {
              toggleCohortMany([idx])
              return
            }
            focusNodeByKey(info.nodeKey!)
          })
          td.append(s)
        } else {
          td.textContent = info.text
        }
        tr.append(td)
      }
      table.append(tr)
    }
    cyResults.append(table)
  }

  async function runCypher() {
    const query = cyQuery.value.trim()
    if (!query || getSvcState() !== 'ok') return
    cyRun.disabled = true
    cyNote.textContent = 'running…'
    const params = collectParams()
    try {
      const j = await svcPost<CypherResponse>('/cypher', {
        query,
        params,
        limit: 500,
      })
      renderResults(j)
      onSceneEdges(j.edgeKeys)
      scene.mode = cyMode.value as SceneMode
      scene.apply(nodeIdsForKeys(j.nodeKeys, nodeKeyToIndex))
      pushHistory(query, params)
      pushOverlay()
      getViewer()?.setSpotlight(spotlightIds())
      syncSceneUI()
      const trunc = j.truncatedBy ? ` · truncated (${j.truncatedBy})` : ''
      cyNote.textContent =
        `${j.nodeKeys.length} nodes · ${j.edgeKeys.length} edges · ` +
        `${j.elapsedMs.toFixed(0)}ms${trunc}`
      cyStat.textContent = sceneStatus()
    } catch (e) {
      if (isQueryError(e) && e.status === 503) {
        cyNote.textContent = 'cypher unavailable on service'
      } else {
        // 4xx query errors don't mark the service down; 409 mismatch and
        // transport/5xx failures do (svcFail filters the rest)
        if (
          !(
            isQueryError(e) &&
            e.status < 500 &&
            e.status !== 409
          )
        )
          svcFail(e)
        cyNote.textContent = isQueryError(e)
          ? `${e.code ?? 'error'}: ${e.message}`
          : describeErr(e)
      }
    } finally {
      cyRun.disabled = false
    }
  }

  /* ---- history / saved queries ---- */

  function loadHistory(): HistoryEntry[] {
    return lsGet<HistoryEntry[]>(LS.history, [])
  }
  function loadSaved(): SavedQuery[] {
    return lsGet<SavedQuery[]>(LS.saved, [])
  }

  function renderHistorySelect() {
    cyHistory.innerHTML = '<option value="">history…</option>'
    for (const [i, e] of loadHistory().entries()) {
      const o = document.createElement('option')
      o.value = String(i)
      o.textContent = `${new Date(e.ts).toLocaleTimeString()} ${e.query.slice(0, 42)}`
      cyHistory.append(o)
    }
  }

  function renderSavedSelect() {
    cySaved.innerHTML = '<option value="">saved…</option>'
    for (const [i, q] of loadSaved().entries()) {
      const o = document.createElement('option')
      o.value = String(i)
      o.textContent = q.name
      cySaved.append(o)
    }
  }

  function pushHistory(query: string, params: Record<string, unknown>) {
    const h = loadHistory().filter((e) => e.query !== query)
    h.unshift({ query, params, ts: Date.now() })
    lsSet(LS.history, h.slice(0, 50))
    renderHistorySelect()
  }

  function applyEntry(entry: {
    query: string
    params: Record<string, unknown>
  }) {
    cyQuery.value = entry.query
    pendingParams = Object.fromEntries(
      Object.entries(entry.params).map(([k, v]) => [k, String(v)]),
    )
    renderParamInputs()
  }

  cyQuery.addEventListener('input', renderParamInputs)
  cyMode.addEventListener('change', () => {
    scene.mode = cyMode.value as SceneMode
  })
  cyRun.addEventListener('click', () => void runCypher())
  cyQuery.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) void runCypher()
  })
  cyHistory.addEventListener('change', () => {
    const i = Number(cyHistory.value)
    const entry = loadHistory()[i]
    if (entry) applyEntry(entry)
  })
  cySave.addEventListener('click', () => {
    const name = cySaveName.value.trim() || cyQuery.value.trim().slice(0, 40)
    if (!name || !cyQuery.value.trim()) return
    const saved = loadSaved().filter((q) => q.name !== name)
    saved.unshift({
      name,
      query: cyQuery.value,
      params: collectParams(),
    })
    lsSet(LS.saved, saved.slice(0, 50))
    cySaveName.value = ''
    renderSavedSelect()
  })
  cySaved.addEventListener('change', () => {
    const i = Number(cySaved.value)
    const q = loadSaved()[i]
    if (q) applyEntry(q)
  })
  cyDelete.addEventListener('click', () => {
    const i = Number(cySaved.value)
    const saved = loadSaved()
    if (Number.isInteger(i) && saved[i]) {
      saved.splice(i, 1)
      lsSet(LS.saved, saved)
      renderSavedSelect()
    }
  })

  renderHistorySelect()
  renderSavedSelect()

  return { applyEntry, run: runCypher }
}
