/* Cypher drawer + results table — the query workbench half of the
 * Bloom-parity UI, as a React component. Owns query state, $param
 * inputs, apply-mode, history/saved queries, the results table, and
 * POST /cypher execution. Canvas-side behavior is injected through
 * CypherDrawerDeps; the imperative api (applyEntry/run) is exposed via
 * apiRef for phrase/perspective callers. */

import { Activity, useEffect, useMemo, useRef, useState, ViewTransition } from 'react'
import { useStore } from 'zustand'
import { useVirtualizer } from '@tanstack/react-virtual'
import {
  createSortedRowModel,
  rowSortingFeature,
  sortFns,
  tableFeatures,
  useTable,
} from '@tanstack/react-table'
import type { ColumnDef, Row, SortingState, SortFn } from '@tanstack/react-table'
import { useQueryState } from 'nuqs'
import { ArrowDown, ArrowUp, ArrowUpDown } from 'lucide-react'
import { format } from 'date-fns'
import { createPortal } from 'react-dom'

import { lsGetMigratedSchema, lsSet } from '../core/ls'
import { cypherResponseSchema, historyListSchema, savedQueryListSchema } from '../data/schemas'
import type { SceneStore, SceneMode } from '../core/scene'
import { sceneStatus, setActiveView, setDrawerNote, uiStore } from '../core/state'
import {
  cellInfo,
  cellNodeKeys,
  cypherContext,
  deepParseJson,
  LS,
  LS_LEGACY,
  nodeIdsForKeys,
  SCENE_MODE_LABELS,
  type CypherDrawerApi,
  type CypherResponse,
  type EdgeWire,
  type HistoryEntry,
  type AcContext,
  type AcItem,
  type QueryErrorLike,
  type ResultView,
  type SavedQuery,
} from '../data/cypher'
import { scheduleWrite, setLinkQueryView } from '../data/deepLink'
import { openInIde } from '../data/ideBridge'
import { focusNode, landOnNode, sceneAction, visibleIndexForKey } from '../render/explore'
import { suspendViewer, spotlightViewer } from '../render/renderer'
import { filteredDegree } from '../data/filters'
import { artifactId } from '../data/graph'
import { queryClient } from '../data/queryClient'
import { nodeLocation } from '../data/nodeInfo'
import { exportResultsCsv, exportResultsJson } from '../data/exporters'
import { loadPrefs, savePrefs } from '../core/prefs'
import type { QueryServiceClient } from '../data/service'
import { schemaSnapshot } from '../data/schemaSnapshot'
import type { MetaNode } from '../core/types'

type TableColKind = 'raw' | 'type' | 'file' | 'line' | 'degree'
interface TableCol {
  label: string
  src: number
  kind: TableColKind
}
interface RowMeta {
  i: number
  keys: string[]
  ids: number[]
  /** lowercase join of every rendered cell — the filter haystack,
   *  built once per result set instead of per keystroke */
  search: string
  cells: {
    j: number
    text: string
    nodeKey?: string
    num?: number
    dim?: boolean
    clip?: boolean
  }[]
}

export interface CypherDrawerDeps {
  scene: SceneStore
  nodeKeyToIndex: Map<string, number>
  byIndex: Map<number, MetaNode>
  svcPost: QueryServiceClient['post']
  getSvcState: () => 'checking' | 'ok' | 'down'
  svcFail: (e: unknown) => void
  isQueryError: (e: unknown) => e is QueryErrorLike
  describeErr: (e: unknown) => string
  onSceneEdges: (keys: EdgeWire[]) => void
  pushOverlay: () => void
  spotlightIds: () => number[] | null
  toggleCohortMany: (ids: number[]) => void
}

export interface CypherDrawerProps {
  deps: CypherDrawerDeps
  apiRef: { current: CypherDrawerApi | null }
}

const PARAM_RE = /\$([A-Za-z_]\w*)/g

/* table sorting runs through @tanstack/react-table (v9 features API);
 * the sorting slice itself is URL state via nuqs (?s=col:dir) so a
 * sorted view survives reload/share. Column ids are positional indexes
 * into tableMeta.cols. */
const sortFeatures = tableFeatures({
  rowSortingFeature,
  sortedRowModel: createSortedRowModel(),
  sortFns,
})
type SortFeatures = typeof sortFeatures

const sortCompare: SortFn<SortFeatures, RowMeta> = (
  a: Row<SortFeatures, RowMeta>,
  b: Row<SortFeatures, RowMeta>,
  colId: string,
) => {
  const va = a.getValue<unknown>(colId)
  const vb = b.getValue<unknown>(colId)
  return typeof va === 'number' && typeof vb === 'number'
    ? va - vb
    : String(va).localeCompare(String(vb))
}

function parseSortParam(s: string | null): SortingState {
  const m = s?.match(/^(\d+):(-?1)$/)
  return m ? [{ id: m[1], desc: m[2] === '-1' }] : []
}

function serializeSort(s: SortingState): string | null {
  const f = s[0]
  return f ? `${Number(f.id)}:${f.desc ? -1 : 1}` : null
}

export function CypherDrawer(props: CypherDrawerProps) {
  const snap = useStore(uiStore)
  const { deps } = props

  const [query, setQuery] = useState('')
  const [params, setParams] = useState<Record<string, string>>({})
  const [mode, setMode] = useState<SceneMode>('replace')
  const [running, setRunning] = useState(false)
  const [results, setResults] = useState<CypherResponse | null>(null)
  const [history, setHistory] = useState<HistoryEntry[]>(() =>
    lsGetMigratedSchema(LS.history, LS_LEGACY.history, historyListSchema, []),
  )
  const [saved, setSaved] = useState<SavedQuery[]>(() =>
    lsGetMigratedSchema(LS.saved, LS_LEGACY.saved, savedQueryListSchema, []),
  )
  const [saveName, setSaveName] = useState('')
  const [histSel, setHistSel] = useState('')
  const [savedSel, setSavedSel] = useState('')
  const [open, setOpen] = useState(() => loadPrefs().drawerOpen ?? false)
  const [view, setView] = useState<ResultView>(() => {
    const v = loadPrefs().resultView
    return v === 'table' || v === 'json' ? v : 'graph'
  })
  const [sortParam, setSortParam] = useQueryState('s')
  const sorting = useMemo(() => parseSortParam(sortParam), [sortParam])
  const [wsFilter, setWsFilter] = useState('')
  const [rowSel, setRowSel] = useState(-1)
  const [copied, setCopied] = useState(false)
  const [saveOpen, setSaveOpen] = useState(false)
  const [ac, setAc] = useState<(AcContext & { sel: number }) | null>(null)
  const taRef = useRef<HTMLTextAreaElement>(null)

  // applyEntry+run can fire in the same tick (phrases, palette, deep
  // links) — runCypher must read the just-applied values, not the
  // pre-render state closure. Refs are synced on every render AND
  // written synchronously by applyEntry/setParam/onChange.
  const queryRef = useRef('')
  const paramsRef = useRef<Record<string, string>>({})
  queryRef.current = query
  paramsRef.current = params

  const paramNames = useMemo(() => {
    const names = new Set<string>()
    for (const m of query.matchAll(PARAM_RE)) names.add(m[1])
    return [...names]
  }, [query])

  // table columns: raw result columns plus derived type/file/line/
  // degree columns after each node-valued column, so `RETURN f`
  // stops being a wall of identical names. File paths render relative
  // to the common directory prefix of the result set.
  const tableMeta = useMemo(() => {
    if (!results) return { cols: [] as TableCol[], rows: [] as RowMeta[], pathPrefix: '' }
    const ncols = results.columns.length
    const isNodeCol = (j: number) => {
      let hits = 0
      let total = 0
      for (const row of results.rows) {
        const c = row[j]
        if (c === null || c === undefined) continue
        total++
        if (cellNodeKeys(c).length > 0) hits++
      }
      return total > 0 && hits / total > 0.5
    }
    const nodeColSet = new Set<number>()
    for (let j = 0; j < ncols; j++) if (isNodeCol(j)) nodeColSet.add(j)
    // a single returned node variable gets clean TYPE/FILE/… headers;
    // multiple variables keep the `a·type` disambiguation
    const singleVar = nodeColSet.size === 1
    const locCache = new Map<number, { path?: string; line?: number }>()
    const locForId = (id: number) => {
      let l = locCache.get(id)
      if (!l) {
        const n = deps.byIndex.get(id)
        l = n ? nodeLocation(n) : {}
        locCache.set(id, l)
      }
      return l
    }
    const nodeFor = (cell: unknown) => {
      const k = cellNodeKeys(cell)[0]
      if (!k) return undefined
      const idx = deps.nodeKeyToIndex.get(k)
      return idx === undefined ? undefined : { id: idx, n: deps.byIndex.get(idx) }
    }
    // longest common directory prefix across all node file paths;
    // also collect per-column type values to suppress a uniform
    // TYPE column (every row "Function" is pure noise)
    const paths: string[] = []
    const typeSets = new Map<number, Set<string>>()
    for (const j of nodeColSet) typeSets.set(j, new Set())
    for (const row of results.rows) {
      for (const j of nodeColSet) {
        const hit = nodeFor(row[j])
        if (hit?.n) typeSets.get(j)!.add(hit.n.group || '')
        const p = hit ? locForId(hit.id).path : undefined
        if (p) paths.push(p)
      }
    }
    let pathPrefix = ''
    if (paths.length) {
      let p = paths[0]
      for (const q of paths.slice(1)) {
        let i = 0
        while (i < p.length && i < q.length && p[i] === q[i]) i++
        p = p.slice(0, i)
      }
      const cut = p.lastIndexOf('/')
      pathPrefix = cut >= 0 ? p.slice(0, cut + 1) : ''
    }
    const cols: TableCol[] = []
    for (let j = 0; j < ncols; j++) {
      const name = results.columns[j]
      cols.push({ label: name, src: j, kind: 'raw' })
      if (!nodeColSet.has(j)) continue
      for (const kind of ['type', 'file', 'line', 'degree'] as const) {
        if (kind === 'type' && (typeSets.get(j)?.size ?? 0) <= 1) continue
        cols.push({
          label: singleVar ? kind.toUpperCase() : `${name}·${kind}`,
          src: j,
          kind,
        })
      }
    }
    const rows: RowMeta[] = results.rows.map((row, i) => {
      const keys = [...new Set(row.flatMap((cell) => cellNodeKeys(cell)))]
      const cells = cols.map((c, ci) => {
        const raw = row[c.src]
        if (c.kind === 'raw') {
          return {
            j: ci,
            ...cellInfo(raw, deps.nodeKeyToIndex, deps.byIndex),
          }
        }
        const hit = nodeFor(raw)
        if (!hit?.n) return { j: ci, text: '∅', dim: true }
        const loc = locForId(hit.id)
        if (c.kind === 'type') return { j: ci, text: hit.n.group || '—', dim: true }
        if (c.kind === 'file') {
          const p = loc.path
          const rel = p && pathPrefix && p.startsWith(pathPrefix) ? p.slice(pathPrefix.length) : p
          return { j: ci, text: rel ?? '—', dim: true, clip: true }
        }
        if (c.kind === 'line')
          return {
            j: ci,
            text: loc.line !== undefined ? String(loc.line) : '—',
            num: loc.line,
            dim: true,
          }
        const deg = filteredDegree(hit.id)
        return { j: ci, text: String(deg), num: deg, dim: true }
      })
      return {
        i,
        keys,
        ids: nodeIdsForKeys(keys, deps.nodeKeyToIndex),
        cells,
        search: cells
          .map((c) => c.text)
          .join('\n')
          .toLowerCase(),
      }
    })
    return { cols, rows, pathPrefix }
  }, [results, deps])

  const rowMeta = tableMeta.rows

  // new result set → drop the column sort (positional column ids are
  // meaningless across different queries)
  useEffect(() => {
    void setSortParam(null)
  }, [results])

  // JSON view shows the payload with stringified-JSON cell values parsed
  const displayResults = useMemo(() => (results ? deepParseJson(results) : null), [results])
  const jsonText = useMemo(
    () => (displayResults ? JSON.stringify(displayResults, null, 2) : ''),
    [displayResults],
  )
  const jsonLines = useMemo(() => jsonText.split('\n'), [jsonText])
  // selected node's key canonicalized for deep-equality against the
  // parsed cell.node arrays in the payload — matching ROWS get their
  // line ranges highlighted so Table and JSON read as two views of
  // the same selection
  const selNodeCanon = useMemo(() => {
    const k = snap.selected !== null ? deps.byIndex.get(snap.selected)?.nodeKey : null
    if (!k) return null
    try {
      return JSON.stringify(JSON.parse(k))
    } catch {
      return null
    }
  }, [snap.selected])
  // line indices of every result row containing the selected node —
  // "rows" elements are the only 4-space-indented `[`/`]` pairs, so
  // scanning that section maps row index → line range unambiguously
  const jsonHits = useMemo(() => {
    const hits = new Set<number>()
    if (!selNodeCanon || !displayResults) return hits
    const rows = (displayResults as { rows?: unknown }).rows
    if (!Array.isArray(rows)) return hits
    const matchRows = new Set<number>()
    rows.forEach((row, ri) => {
      if (!Array.isArray(row)) return
      for (const cell of row) {
        const node = (cell as { node?: unknown } | null)?.node
        if (node !== undefined && JSON.stringify(node) === selNodeCanon) {
          matchRows.add(ri)
          break
        }
      }
    })
    if (!matchRows.size) return hits
    const rs = jsonLines.findIndex((l) => l.includes('"rows"'))
    if (rs < 0) return hits
    let re = rs + 1
    while (re < jsonLines.length && !/^  \]/.test(jsonLines[re])) re++
    let ri = -1,
      start = -1
    for (let i = rs + 1; i < re; i++) {
      const l = jsonLines[i]
      if (/^    \[$/.test(l)) {
        ri++
        start = i
      } else if (/^    \],?$/.test(l) && start >= 0) {
        if (matchRows.has(ri)) for (let k = start; k <= i; k++) hits.add(k)
        start = -1
      }
    }
    return hits
  }, [jsonLines, selNodeCanon, displayResults])

  // quick filter: substring match against the precomputed per-row
  // haystack — wsQuery is the immediate input state, wsFilter the
  // debounced commit so typing never stalls on the filter pass
  const [wsQuery, setWsQuery] = useState('')
  useEffect(() => {
    const t = window.setTimeout(() => setWsFilter(wsQuery), 100)
    return () => window.clearTimeout(t)
  }, [wsQuery])
  const filteredMeta = useMemo(() => {
    const needle = wsFilter.trim().toLowerCase()
    if (!needle) return rowMeta
    return rowMeta.filter((r) => r.search.includes(needle))
  }, [rowMeta, wsFilter])

  // sorting runs through the table's sorted row model; the comparator
  // sees accessor values (raw cells coerced numeric, derived cells num
  // first) — identical semantics to the old hand-rolled sort
  const tableColumns = useMemo<ColumnDef<SortFeatures, RowMeta>[]>(
    () =>
      tableMeta.cols.map((c, ci) => ({
        id: String(ci),
        sortFn: sortCompare,
        accessorFn: (row: RowMeta): string | number => {
          if (c.kind === 'raw') {
            const cell = results?.rows[row.i]?.[c.src]
            if (typeof cell === 'number') return cell
            if (typeof cell === 'string') {
              const t = cell.trim()
              const n = Number(t)
              return t !== '' && !Number.isNaN(n) ? n : cell
            }
            return cellInfo(cell, deps.nodeKeyToIndex, deps.byIndex).text
          }
          const cell = row.cells[ci]
          return cell?.num ?? cell?.text ?? ''
        },
      })),
    [tableMeta, results, deps],
  )
  const table = useTable({
    features: sortFeatures,
    columns: tableColumns,
    data: filteredMeta,
    state: { sorting },
    onSortingChange: (updater) => {
      const next = typeof updater === 'function' ? updater(sorting) : updater
      void setSortParam(serializeSort(next))
    },
    getRowId: (row) => String(row.i),
  })
  const sortedMeta = useMemo(
    () => table.getRowModel().rows.map((r) => r.original),
    [table, filteredMeta, sorting],
  )

  // new result set / sort / filter → anchor the keyboard cursor on
  // row 0 so j/k/Enter/o always have a visible target
  useEffect(() => setRowSel(sortedMeta.length ? 0 : -1), [sortedMeta])

  // dim FILE cells identical to the row above — precomputed per row
  // because the virtualized tbody only mounts visible rows
  const rowFileDups = useMemo(() => {
    const prev = new Map<number, string>()
    return sortedMeta.map((r) => {
      const dups = new Set<number>()
      for (const cell of r.cells) {
        if (tableMeta.cols[cell.j]?.kind !== 'file') continue
        if (prev.get(cell.j) === cell.text) dups.add(cell.j)
        else prev.set(cell.j, cell.text)
      }
      return dups
    })
  }, [sortedMeta, tableMeta])

  const wsBodyRef = useRef<HTMLDivElement>(null)
  const rowVirtualizer = useVirtualizer({
    count: sortedMeta.length,
    getScrollElement: () => wsBodyRef.current,
    estimateSize: () => 30,
    overscan: 8,
    getItemKey: (i) => sortedMeta[i]?.i ?? i,
  })
  const virtRows = rowVirtualizer.getVirtualItems()
  const virtPadTop = virtRows.length ? virtRows[0].start : 0
  const virtPadBottom = virtRows.length
    ? rowVirtualizer.getTotalSize() - virtRows[virtRows.length - 1].end
    : 0

  // keyboard/click selection → keep the .sel row mounted and visible
  useEffect(() => {
    if (view !== 'table' || rowSel < 0) return
    rowVirtualizer.scrollToIndex(rowSel, { align: 'auto' })
  }, [rowSel, view, rowVirtualizer])
  // JSON view: scroll the selected node's highlighted record into view —
  // same selection context the table's .sel row provides
  useEffect(() => {
    if (view !== 'json' || !jsonHits.size) return
    document.querySelector('#ws-json .jkh')?.scrollIntoView({ block: 'center' })
  }, [view, jsonHits, results])

  // 3-state column sort: none → asc → desc → none (single column)
  function toggleSort(col: number) {
    const id = String(col)
    const cur = sorting[0]
    const next: SortingState =
      !cur || cur.id !== id ? [{ id, desc: false }] : cur.desc ? [] : [{ id, desc: true }]
    void setSortParam(serializeSort(next))
  }

  async function copyJson() {
    if (!displayResults) return
    try {
      await navigator.clipboard.writeText(jsonText)
    } catch {
      // clipboard unavailable (insecure context) — still flash feedback
    }
    setCopied(true)
    window.setTimeout(() => setCopied(false), 1200)
  }

  function setParam(name: string, value: string) {
    setParams((p) => {
      const next = { ...p, [name]: value }
      paramsRef.current = next
      return next
    })
  }

  function collectParams(): Record<string, unknown> {
    const out: Record<string, unknown> = {}
    for (const [name, raw0] of Object.entries(paramsRef.current)) {
      const raw = raw0.trim()
      if (!raw) continue
      try {
        out[name] = JSON.parse(raw)
      } catch {
        out[name] = raw
      }
    }
    return out
  }

  // every view change funnels here so the shared activeView binding
  // (renderer suspend, deep link) stays in sync with local state
  function changeView(v: ResultView) {
    setView(v)
    setActiveView(v)
  }

  // `o` in table mode — jump to the row's file:line in the editor,
  // same vscode:// link NodeInfo renders
  function openRowInEditor(r: RowMeta) {
    const k = r.keys[0]
    if (!k) return
    const idx = deps.nodeKeyToIndex.get(k)
    const n = idx === undefined ? undefined : deps.byIndex.get(idx)
    if (!n) return
    const loc = nodeLocation(n)
    if (!loc.path) return
    void openInIde({ path: loc.path, line: loc.line })
  }

  function focusNodeByKey(nodeKey: string) {
    const id = visibleIndexForKey(nodeKey)
    if (id === null) return
    changeView('graph')
    landOnNode(id)
  }

  function applyEntry(entry: { query: string; params: Record<string, unknown> }) {
    setOpen(true)
    const paramStrs = Object.fromEntries(
      Object.entries(entry.params).map(([k, v]) => [k, String(v)]),
    )
    queryRef.current = entry.query
    paramsRef.current = paramStrs
    setQuery(entry.query)
    setParams(paramStrs)
  }

  function pushHistory(queryText: string, p: Record<string, unknown>) {
    setHistory((h) => {
      const next = h.filter((e) => e.query !== queryText)
      next.unshift({ query: queryText, params: p, ts: Date.now() })
      const trimmed = next.slice(0, 50)
      lsSet(LS.history, trimmed)
      return trimmed
    })
  }

  async function runCypher() {
    const queryText = queryRef.current.trim()
    if (!queryText || deps.getSvcState() !== 'ok') return
    setOpen(true)
    setRunning(true)
    setDrawerNote('running…')
    const p = collectParams()
    try {
      // react-query caches by (artifact, query, params) — re-running an
      // identical query is instant; errors propagate uncached as before
      const j = await queryClient.fetchQuery({
        queryKey: ['cypher', artifactId, queryText, p],
        queryFn: () =>
          deps.svcPost(cypherResponseSchema, '/cypher', {
            query: queryText,
            params: p,
            limit: 500,
          }),
      })
      // replacing the table can drop a hovered row without mouseleave —
      // restore the scene/selection spotlight before repainting
      spotlightViewer(deps.spotlightIds())
      setResults(j)
      deps.onSceneEdges(j.edgeKeys)
      deps.scene.mode = mode
      deps.scene.apply(nodeIdsForKeys(j.nodeKeys, deps.nodeKeyToIndex))
      pushHistory(queryText, p)
      deps.pushOverlay()
      spotlightViewer(deps.spotlightIds())
      const trunc = j.truncatedBy ? ` · truncated (${j.truncatedBy})` : ''
      setDrawerNote(
        `${j.nodeKeys.length} nodes · ${j.edgeKeys.length} edges · ` +
          `${j.elapsedMs.toFixed(0)}ms${trunc}`,
      )
    } catch (e) {
      if (deps.isQueryError(e) && e.status === 503) {
        setDrawerNote('Cypher unavailable on service')
      } else {
        // 4xx query errors don't mark the service down; 409 mismatch and
        // transport/5xx failures do (svcFail filters the rest)
        if (!(deps.isQueryError(e) && e.status < 500 && e.status !== 409)) deps.svcFail(e)
        setDrawerNote(
          deps.isQueryError(e) ? `${e.code ?? 'error'}: ${e.message}` : deps.describeErr(e),
        )
      }
    } finally {
      setRunning(false)
    }
  }

  /* ---- inline cypher autocomplete (:label, [:rel, .prop) ---- */

  function updateAc() {
    const el = taRef.current
    if (!el) {
      setAc(null)
      return
    }
    const pos = el.selectionStart ?? queryRef.current.length
    const ctx = cypherContext(queryRef.current, pos, schemaSnapshot())
    setAc(ctx && ctx.items.length ? { ...ctx, sel: 0 } : null)
  }

  function acceptAc(it: AcItem) {
    if (!ac) return
    const el = taRef.current
    const cur = queryRef.current
    const next = cur.slice(0, ac.start) + it.insert + cur.slice(ac.end)
    const caret = ac.start + it.insert.length
    queryRef.current = next
    setQuery(next)
    setAc(null)
    requestAnimationFrame(() => {
      el?.focus()
      el?.setSelectionRange(caret, caret)
    })
  }

  function insertCypherText(text: string) {
    setOpen(true)
    const el = taRef.current
    const cur = queryRef.current
    const pos = el?.selectionStart ?? cur.length
    const next = cur.slice(0, pos) + text + cur.slice(pos)
    const caret = pos + text.length
    queryRef.current = next
    setQuery(next)
    setAc(null)
    // drawer may have just opened — focus after the render settles
    setTimeout(() => {
      el?.focus()
      el?.setSelectionRange(caret, caret)
    }, 0)
  }

  const runRef = useRef(runCypher)
  runRef.current = runCypher
  const applyRef = useRef(applyEntry)
  applyRef.current = applyEntry
  const insertRef = useRef(insertCypherText)
  insertRef.current = insertCypherText

  // query/view feed the deep-link hash — report changes to deepLink.ts
  const linkRef = useRef({ query: '', view: 'graph' as ResultView })
  linkRef.current = { query, view }
  useEffect(() => {
    setLinkQueryView(query, view)
    scheduleWrite()
  }, [query, view])

  // chrome prefs persist across reloads (hash deep-link still wins for
  // shareable state — these are just last-used defaults)
  useEffect(() => {
    savePrefs({ drawerOpen: open, resultView: view })
  }, [open, view])

  // workspace mode: hide the WebGL canvas + suspend its draws while a
  // data view owns the screen; resume is one repaint on switch back
  useEffect(() => {
    setActiveView(view)
    document.body.classList.toggle('ws-data', view !== 'graph')
    suspendViewer(view !== 'graph')
  }, [view, deps])

  useEffect(() => {
    props.apiRef.current = {
      applyEntry: (entry) => applyRef.current(entry),
      run: () => runRef.current(),
      getLinkState: () => linkRef.current,
      setResultView: (v) => changeView(v),
      insertCypher: (t) => insertRef.current(t),
    }
    return () => {
      props.apiRef.current = null
    }
  }, [props.apiRef])

  function saveQuery() {
    const name = saveName.trim() || query.trim().slice(0, 40)
    if (!name || !query.trim()) return
    setSaved((s) => {
      const next = s.filter((q) => q.name !== name)
      next.unshift({ name, query, params: collectParams() })
      const trimmed = next.slice(0, 50)
      lsSet(LS.saved, trimmed)
      return trimmed
    })
    setSaveName('')
  }

  function deleteSaved() {
    const i = Number(savedSel)
    setSaved((s) => {
      if (!Number.isInteger(i) || !s[i]) return s
      const next = [...s]
      next.splice(i, 1)
      lsSet(LS.saved, next)
      return next
    })
    setSavedSel('')
  }

  const telText = results
    ? `${results.nodeKeys.length} nodes · ${results.edgeKeys.length} edges · ` +
      `${results.elapsedMs.toFixed(0)}ms`
    : ''
  // runCypher writes the same string to drawerNote — don't render it twice
  const noteText = snap.drawerNote === telText ? '' : snap.drawerNote
  const wsMount = document.getElementById('workspace')

  return (
    <div className={`cy-wrap${open ? ' open' : ''} view-${view} flex min-h-0 flex-1 flex-col`}>
      <div
        className="cy-head flex flex-none cursor-pointer select-none items-center gap-2.5 px-3 py-[7px] text-[12px] font-semibold text-body"
        onClick={() => setOpen((o) => !o)}
      >
        CYPHER
        <span
          className="cy-stat font-normal text-muted"
          title="Scene membership · highlight spotlight · pins · hidden · isolation"
        >
          {sceneStatus(
            // drop "scene N" when it just repeats the result count
            // shown in cy-tel (e.g. Replace scene → 30 nodes · scene 30)
            !(
              results &&
              deps.scene.scene.size === results.nodeKeys.length &&
              results.nodeKeys.length > 0
            ),
          )}
        </span>
        {results && (
          <span className="cy-tel font-normal whitespace-nowrap tabular-nums text-body">
            {telText}
          </span>
        )}
        {deps.scene.hidden.size > 0 && (
          <button
            id="cy-unhide"
            type="button"
            title="Unhide all hidden nodes"
            onClick={(e) => {
              e.stopPropagation()
              sceneAction('unhide')
            }}
          >
            Unhide {deps.scene.hidden.size}
          </button>
        )}
        <span className="cy-note-line min-w-0 flex-1 overflow-hidden text-ellipsis font-normal whitespace-nowrap text-muted">
          {noteText}
        </span>
        <div id="cy-views" onClick={(e) => e.stopPropagation()}>
          {(['graph', 'table', 'json'] as const).map((v) => (
            <button
              key={v}
              type="button"
              className={view === v ? 'on' : ''}
              onClick={() => changeView(v)}
            >
              {v === 'graph' ? 'Graph' : v === 'table' ? 'Table' : 'JSON'}
            </button>
          ))}
          {view === 'graph' && results && (
            <>
              <button
                id="cy-exp-csv"
                type="button"
                title="Download results as CSV"
                onClick={() => exportResultsCsv(results)}
              >
                ⤓ CSV
              </button>
              <button
                id="cy-exp-json"
                type="button"
                title="Download results as JSON"
                onClick={() => exportResultsJson(results)}
              >
                ⤓ JSON
              </button>
            </>
          )}
        </div>
        <span
          className={`cy-chevron ml-auto inline-block flex-none text-muted transition-transform duration-150${open ? ' rotate-90' : ''}`}
        >
          ▸
        </span>
      </div>
      <div
        className={`cy-body flex-col min-h-0 flex-1 overflow-hidden${open ? ' flex' : ' hidden'}`}
      >
        <div id="cy-params" className="flex flex-col gap-[3px] px-3 pt-1">
          {paramNames.map((name) => (
            <label key={name} className="flex items-center gap-1.5 text-body">
              {'$' + name + ' '}
              <input
                className="min-w-0 flex-1 rounded-[5px] border border-line bg-control px-[7px] py-[3px] text-[12px] leading-[normal] text-ink [font-family:monospace]"
                data-param={name}
                placeholder={name}
                value={params[name] ?? ''}
                onChange={(e) => setParam(name, e.target.value)}
              />
            </label>
          ))}
        </div>
        <div className="cy-qwrap relative mt-1.5 mx-3 mb-2 flex-none">
          <textarea
            id="cy-query"
            ref={taRef}
            className="block h-11 min-h-11 max-h-[180px] w-full min-w-0 resize-y rounded-md border border-line bg-control px-3 py-2.5 text-[12px] leading-normal text-ink [font-family:monospace] [tab-size:2] scrollbar-app focus:border-brand-line focus:outline-none"
            rows={1}
            spellCheck={false}
            placeholder="MATCH (n) RETURN n LIMIT 25"
            value={query}
            onChange={(e) => {
              queryRef.current = e.target.value
              setQuery(e.target.value)
              updateAc()
              // auto-grow with content up to the CSS max-height
              const el = e.target
              el.style.height = 'auto'
              el.style.height = `${Math.min(el.scrollHeight, 160)}px`
            }}
            onSelect={updateAc}
            onClick={updateAc}
            onBlur={() => setAc(null)}
            onKeyDown={(e) => {
              if (ac?.items.length) {
                if (e.key === 'ArrowDown') {
                  e.preventDefault()
                  setAc((a) => (a ? { ...a, sel: (a.sel + 1) % a.items.length } : a))
                  return
                }
                if (e.key === 'ArrowUp') {
                  e.preventDefault()
                  setAc((a) =>
                    a ? { ...a, sel: (a.sel - 1 + a.items.length) % a.items.length } : a,
                  )
                  return
                }
                if (e.key === 'Tab' || e.key === 'Enter') {
                  e.preventDefault()
                  acceptAc(ac.items[ac.sel])
                  return
                }
                if (e.key === 'Escape') {
                  e.preventDefault()
                  setAc(null)
                  return
                }
              }
              if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) void runCypher()
            }}
          />
          {ac && ac.items.length > 0 && (
            <div
              id="cy-ac"
              className="absolute top-[calc(100%+4px)] right-0 left-0 z-[6] max-h-[220px] overflow-y-auto rounded-lg border border-line-strong bg-glass-opaque p-[3px] shadow-[0_8px_24px_#000a] scrollbar-app"
            >
              {ac.items.map((it, i) => (
                <div
                  key={it.insert}
                  className={`ac-item flex cursor-pointer items-baseline gap-2 rounded-[5px] px-[9px] py-[5px] text-[12px] leading-[normal] text-ink [font-family:monospace]${i === ac.sel ? ' bg-control-hover' : ''}`}
                  onMouseDown={(e) => {
                    e.preventDefault()
                    acceptAc(it)
                  }}
                >
                  <span
                    className={`ac-kind w-11 flex-none text-[9px] font-bold tracking-[0.06em] uppercase [font-family:system-ui,sans-serif] ${
                      it.kind === 'rel'
                        ? 'text-brand'
                        : it.kind === 'prop'
                          ? 'text-prop'
                          : 'text-muted'
                    }`}
                  >
                    {it.kind}
                  </span>
                  {it.insert}
                  {it.detail && (
                    <span className="ac-detail ml-auto text-[10px] text-muted">{it.detail}</span>
                  )}
                </div>
              ))}
            </div>
          )}
        </div>
        <div className="cy-row flex flex-wrap items-center gap-1.5 px-3 pt-0.5 pb-2.5">
          <select
            id="cy-mode"
            className="rounded-[5px] border border-line bg-control px-1.5 py-1 text-[12px] leading-[normal] text-ink"
            title="What Run does to the scene"
            value={mode}
            onChange={(e) => {
              const m = e.target.value as SceneMode
              setMode(m)
              deps.scene.mode = m
            }}
          >
            {SCENE_MODE_LABELS.map((m) => (
              <option key={m.value} value={m.value}>
                {m.label}
              </option>
            ))}
          </select>
          <button
            id="cy-run"
            type="button"
            title={snap.svcState === 'ok' ? 'run query (Ctrl+Enter)' : 'Query service not ready'}
            disabled={running}
            onClick={() => void runCypher()}
          >
            Run
          </button>
          <select
            id="cy-history"
            className="rounded-[5px] border border-line bg-control px-1.5 py-1 text-[12px] leading-[normal] text-ink"
            title="Query history"
            value={histSel}
            onChange={(e) => {
              const v = e.target.value
              setHistSel(v)
              const entry = history[Number(v)]
              if (entry) applyEntry(entry)
            }}
          >
            <option value="">History…</option>
            {history.map((h, i) => (
              <option key={h.ts} value={String(i)}>
                {format(h.ts, 'HH:mm:ss') + ' ' + h.query.slice(0, 42)}
              </option>
            ))}
          </select>
          <select
            id="cy-saved"
            className="rounded-[5px] border border-line bg-control px-1.5 py-1 text-[12px] leading-[normal] text-ink"
            title="Saved queries"
            value={savedSel}
            onChange={(e) => {
              const v = e.target.value
              setSavedSel(v)
              const q = saved[Number(v)]
              if (q) applyEntry(q)
            }}
          >
            <option value="">Saved…</option>
            {saved.map((q, i) => (
              <option key={q.name} value={String(i)}>
                {q.name}
              </option>
            ))}
          </select>
          <button
            id="cy-save-toggle"
            type="button"
            title="Save / delete queries"
            className={saveOpen ? 'on' : ''}
            onClick={() => setSaveOpen((o) => !o)}
          >
            Save query
          </button>
        </div>
        {saveOpen && (
          <div id="cy-row2" className="flex flex-wrap items-center gap-1.5 px-3 pb-2">
            <input
              id="cy-savename"
              className="rounded-[5px] border border-line bg-control px-1.5 py-1 text-[12px] leading-[normal] text-ink"
              placeholder="Save as"
              value={saveName}
              onChange={(e) => setSaveName(e.target.value)}
            />
            <button id="cy-save" type="button" onClick={saveQuery}>
              Save
            </button>
            <button id="cy-delete" type="button" onClick={deleteSaved}>
              Delete
            </button>
          </div>
        )}
        {!results && (
          <div
            id="cy-results"
            className="min-h-0 flex-1 overflow-auto border-t border-line px-3 pt-1 pb-2.5 scrollbar-app"
          >
            <div className="cy-empty px-1 py-3.5 text-center text-[12px] text-muted">
              Run a query to see results
            </div>
          </div>
        )}
      </div>
      {view !== 'graph' &&
        wsMount &&
        createPortal(
          <ViewTransition>
            <div
              id="ws-bar"
              className="flex flex-none items-center gap-2 border-b border-line px-3 py-1.5"
            >
              <span className="ws-title flex-none text-[10px] font-bold tracking-[0.08em] text-body uppercase">
                {view === 'table' ? 'Table' : 'JSON'}
              </span>
              {snap.selected !== null && (
                <button
                  type="button"
                  className="ws-sel inline-flex max-w-[220px] flex-none cursor-pointer items-center gap-[5px] rounded-full border border-brand-line bg-[rgba(59,130,246,0.14)] px-2 py-px text-[11px] leading-[normal] text-ink hover:bg-[rgba(59,130,246,0.22)]"
                  title={`Selected node #${snap.selected} — shared with the graph view; click to focus`}
                  onClick={() => focusNode(snap.selected!)}
                >
                  <span className="ws-sel-label overflow-hidden text-ellipsis whitespace-nowrap">
                    ● #{snap.selected}
                    {deps.byIndex.get(snap.selected)?.label
                      ? ` ${deps.byIndex.get(snap.selected)!.label}`
                      : ''}
                  </span>
                </button>
              )}
              {view === 'table' && results && (
                <input
                  id="ws-filter"
                  className="min-w-[120px] max-w-[260px] flex-[0_1_260px] rounded-[5px] border border-line bg-control px-2 py-1 text-[12px] leading-[normal] text-ink outline-none focus:border-brand-line"
                  placeholder="Filter rows…"
                  value={wsQuery}
                  autoComplete="off"
                  spellCheck={false}
                  onChange={(e) => setWsQuery(e.target.value)}
                />
              )}
              <span className="ws-count ml-auto whitespace-nowrap text-[11px] text-muted tabular-nums">
                {results
                  ? view === 'table'
                    ? `${filteredMeta.length}/${rowMeta.length} rows · ${tableMeta.cols.length} cols`
                    : `${results.rows.length} rows · ${((JSON.stringify(displayResults)?.length ?? 0) / 1024).toFixed(1)} KB`
                  : 'No results'}
              </span>
              {view === 'json' && results && (
                <button type="button" onClick={() => void copyJson()}>
                  {copied ? 'Copied ✓' : 'Copy JSON'}
                </button>
              )}
              {results && (
                <>
                  <button
                    type="button"
                    title="Download results as CSV"
                    onClick={() => exportResultsCsv(results)}
                  >
                    ⤓ CSV
                  </button>
                  <button
                    type="button"
                    title="Download results as JSON"
                    onClick={() => exportResultsJson(results)}
                  >
                    ⤓ JSON
                  </button>
                </>
              )}
              {view === 'table' && results && (
                <span
                  className="ws-keys flex-none whitespace-nowrap text-[10px] text-muted tabular-nums"
                  title="Click the table body first to focus it"
                >
                  j/k Move · Enter Focus · o Open
                </span>
              )}
            </div>
            <div
              id="ws-body"
              ref={wsBodyRef}
              tabIndex={0}
              onKeyDown={(e) => {
                const down = e.key === 'ArrowDown' || e.key === 'j'
                const up = e.key === 'ArrowUp' || e.key === 'k'
                if (down || up) {
                  e.preventDefault()
                  const d = down ? 1 : -1
                  setRowSel((s) => {
                    const next = s < 0 ? (d > 0 ? 0 : sortedMeta.length - 1) : s + d
                    return Math.max(0, Math.min(sortedMeta.length - 1, next))
                  })
                } else if (e.key === 'Enter' && rowSel >= 0) {
                  const r = sortedMeta[rowSel]
                  if (r?.ids.length) focusNodeByKey(r.keys[0])
                } else if (e.key === 'o' && rowSel >= 0) {
                  const r = sortedMeta[rowSel]
                  if (r) openRowInEditor(r)
                } else if (e.key === 'Escape') {
                  setRowSel(-1)
                }
              }}
            >
              {!results && (
                <div className="ws-empty px-1 py-3.5 text-center text-[12px] text-muted">
                  Run a query to see results
                </div>
              )}
              <Activity mode={view === 'json' ? 'visible' : 'hidden'}>
                {displayResults && (
                  <pre
                    id="ws-json"
                    className="m-0 text-[11px] leading-normal break-words whitespace-pre-wrap text-ink [font-family:monospace] [word-break:break-word]"
                  >
                    {jsonLines.map((l, i) => (
                      <span
                        key={i}
                        className={
                          jsonHits.has(i) ? 'jkh block bg-[rgba(59,130,246,0.16)]' : 'jline block'
                        }
                      >
                        {l}
                      </span>
                    ))}
                  </pre>
                )}
              </Activity>
              <Activity mode={view === 'table' ? 'visible' : 'hidden'}>
                {results && tableMeta.cols.length > 0 && (
                  <table>
                    <thead>
                      <tr>
                        {tableMeta.cols.map((c, ci) => (
                          <th
                            key={c.label}
                            className={
                              [
                                c.kind !== 'raw' && 'derived',
                                (c.kind === 'line' || c.kind === 'degree') && 'num',
                              ]
                                .filter(Boolean)
                                .join(' ') || undefined
                            }
                            onClick={() => toggleSort(ci)}
                            title={
                              c.kind === 'raw'
                                ? 'Click to sort'
                                : `Derived from ${results.columns[c.src]} — click to sort`
                            }
                          >
                            {c.label}
                            {sorting[0]?.id === String(ci) ? (
                              sorting[0].desc ? (
                                <ArrowDown size={11} aria-label="sorted descending" />
                              ) : (
                                <ArrowUp size={11} aria-label="sorted ascending" />
                              )
                            ) : (
                              <ArrowUpDown size={11} className="th-hint" aria-hidden="true" />
                            )}
                          </th>
                        ))}
                        <th className="ws-act-col" />
                      </tr>
                    </thead>
                    <tbody>
                      {virtPadTop > 0 && (
                        <tr className="ws-vspace" aria-hidden="true">
                          <td colSpan={tableMeta.cols.length + 1} style={{ height: virtPadTop }} />
                        </tr>
                      )}
                      {virtRows.map((vi) => {
                        const ri = vi.index
                        const r = sortedMeta[ri]
                        // dim FILE cells identical to the row above —
                        // repeated module paths are visual noise
                        const dups = rowFileDups[ri]
                        return (
                          <tr
                            key={r.i}
                            ref={rowVirtualizer.measureElement}
                            data-index={ri}
                            className={ri === rowSel ? 'sel' : undefined}
                            style={r.ids.length ? { cursor: 'pointer' } : undefined}
                            title={
                              r.ids.length
                                ? 'click to focus in graph · shift+click cohort'
                                : undefined
                            }
                            onMouseEnter={() => {
                              if (r.ids.length) spotlightViewer(r.ids)
                            }}
                            onMouseLeave={() => {
                              if (r.ids.length) spotlightViewer(deps.spotlightIds())
                            }}
                            onClick={(e) => {
                              setRowSel(ri)
                              if (!r.ids.length) return
                              if (e.shiftKey) {
                                deps.toggleCohortMany(r.ids)
                                return
                              }
                              focusNodeByKey(r.keys[0])
                            }}
                          >
                            {r.cells.map((cell) => (
                              <td
                                key={cell.j}
                                className={
                                  [
                                    cell.dim && 'dim',
                                    cell.clip && 'file',
                                    cell.num !== undefined && 'num',
                                    cell.nodeKey && 'wide',
                                    dups.has(cell.j) && 'dup',
                                  ]
                                    .filter(Boolean)
                                    .join(' ') || undefined
                                }
                                title={cell.text}
                              >
                                {cell.nodeKey ? (
                                  <span
                                    className="nk"
                                    title={cell.nodeKey}
                                    onClick={(e) => {
                                      e.stopPropagation()
                                      const idx = deps.nodeKeyToIndex.get(cell.nodeKey!)
                                      if (e.shiftKey && idx !== undefined) {
                                        deps.toggleCohortMany([idx])
                                        return
                                      }
                                      focusNodeByKey(cell.nodeKey!)
                                    }}
                                  >
                                    {cell.text}
                                  </span>
                                ) : (
                                  cell.text
                                )}
                              </td>
                            ))}
                            <td className="ws-act-col">
                              {r.ids.length > 0 && (
                                <button
                                  type="button"
                                  className="ws-focus"
                                  title="Switch to Graph and focus this node"
                                  onClick={(e) => {
                                    e.stopPropagation()
                                    focusNodeByKey(r.keys[0])
                                  }}
                                >
                                  Focus
                                </button>
                              )}
                            </td>
                          </tr>
                        )
                      })}
                      {virtPadBottom > 0 && (
                        <tr className="ws-vspace" aria-hidden="true">
                          <td
                            colSpan={tableMeta.cols.length + 1}
                            style={{ height: virtPadBottom }}
                          />
                        </tr>
                      )}
                      {sortedMeta.length === 0 && (
                        <tr>
                          <td colSpan={tableMeta.cols.length + 1}>
                            <div className="ws-empty px-1 py-3.5 text-center text-[12px] text-muted">
                              No rows match filter
                            </div>
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                )}
              </Activity>
            </div>
          </ViewTransition>,
          wsMount,
        )}
    </div>
  )
}
