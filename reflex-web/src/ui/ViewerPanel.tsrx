/* ViewerPanel — the gpu-graph viewer's control panel as a .tsrx component.
 * Subscribes to the shared store (state.ts) via zustand's useStore;
 * every control reads the snapshot and calls a store action, then
 * props.rebuild() where the change affects graph membership. */

import { useEffect, useMemo, useRef, useState } from 'react'
import { useStore } from 'zustand'
import { debounce } from 'es-toolkit'
import { format } from 'date-fns'
import { Bug, Filter, Layers, Palette } from 'lucide-react'

import {
  cohort,
  expansion,
  DEFAULT_HIDDEN_GROUPS,
  DEFAULT_HIDDEN_RELS,
  filters,
  scene,
  sceneStatus,
  selected,
  svcPath,
  setDisplay,
  setFilterState,
  setRangeLive,
  showHulls,
  showShelf,
  hubEdgesOnly,
  toggleGroup,
  toggleRelType,
  uiStore,
} from '../core/state'
import { debugInfo } from '../core/debugInfo'
import { clearSnapshotCache, snapshotInfo } from '../data/snapshotCache'
import { artifactId, GROUP_COLOR, GROUP_COUNT, GROUPS, METRICS, RELTYPES } from '../data/graph'
import { inOutNeighbors, neighborText } from '../data/nodeInfo'
import { metricExtent, metricHistogram, viewportNodeCount } from '../render/viewGraph'
import { viewerLabelStats, viewerSettled, viewerStats, type ViewerStats } from '../render/renderer'
import {
  loadPhrases,
  loadPerspectives,
  savePhrases,
  savePerspectives,
  type Perspective,
  type Phrase,
} from '../data/library'
import { svcText } from '../data/service'
import { schemaSnapshot } from '../data/schemaSnapshot'
import { loadPrefs, savePrefs } from '../core/prefs'
import { snapshotPng } from '../data/exporters'
import type { CypherDrawerApi } from '../data/cypher'

export interface ViewerPanelApi {
  /** Apply a saved perspective (filters/style/phrases + scene reset). */
  applyPerspective(p: Perspective): void
  /** Run a named preset (Structural/All/Code only/…). */
  applyPreset(name: string): void
}

export interface ViewerPanelProps {
  rebuild: () => void
  expandNeighbors: () => Promise<void> | void
  sceneAction: (kind: string) => void
  drawerApi: CypherDrawerApi
  probeService: () => void
  apiRef: { current: ViewerPanelApi | null }
}

const PRESETS: Record<string, () => void> = {
  Structural: () => {
    setFilterState({
      groups: new Set(GROUPS.filter((g) => !DEFAULT_HIDDEN_GROUPS.has(g))),
      relTypes: new Set(RELTYPES.filter((r) => !DEFAULT_HIDDEN_RELS.has(r))),
    })
    setDisplay({ showShelf: false, hubEdgesOnly: true })
  },
  All: () => {
    setFilterState({ groups: new Set(GROUPS), relTypes: new Set(RELTYPES) })
    setDisplay({ showShelf: true, hubEdgesOnly: false })
  },
  'Code only': () => {
    setFilterState({
      groups: new Set(['Function', 'Class', 'Module', 'Variable']),
      relTypes: new Set(RELTYPES),
    })
  },
  'Calls only': () => {
    setFilterState({
      groups: new Set(GROUPS),
      relTypes: new Set(['CALLS', 'CALLS_EXTERNAL', 'INHERITS', 'INSTANTIATES', 'OVERRIDES']),
    })
  },
  Symbols: () => {
    setFilterState({
      groups: new Set(['Function', 'Class', 'ExternalFunction', 'ExternalClass']),
      relTypes: new Set(RELTYPES),
    })
  },
}

/* Shared utility strings for the Phase-3c migration. The #panel
 * element themes (button/select/input/checkbox) intentionally stay
 * in legacy.css — same pattern as #cypher button. Class hooks
 * (.sect/.chk/.phrase-btn/.btn-…/.tab/.svcrow) are kept for tests
 * and debugging. */
const SECT = 'sect mb-4'
const SECT_TITLE = 'sect-title mb-2 text-[10px] font-bold tracking-[0.08em] text-body uppercase'
const CHK = 'chk my-1 flex items-center gap-2'
const FLD = 'fld my-1 block'
const FLD_SPAN = 'mb-0.5 block text-[11px] text-body'
const PHRASE_BTN =
  'group phrase-btn my-px flex w-full cursor-pointer items-center justify-between rounded-md border border-transparent bg-[rgba(255,255,255,0.03)] px-2 py-1.5 text-left text-xs leading-[normal] text-ink hover:border-line hover:bg-[rgba(255,255,255,0.07)]'
const BTN_GHOST =
  'btn-ghost cursor-pointer rounded-md border border-line bg-transparent px-2.5 py-[5px] text-[12px] text-body hover:border-[rgba(255,255,255,0.2)] hover:bg-control hover:text-ink'
const BTN_SOFT =
  'btn-soft cursor-pointer rounded-md border border-line bg-control px-2.5 py-[5px] text-[12px] text-ink hover:border-[rgba(255,255,255,0.2)] hover:bg-[rgba(255,255,255,0.08)]'
const BTN_DANGER =
  'btn-danger text-danger hover:border-[color-mix(in_srgb,var(--color-danger)_45%,transparent)] hover:bg-[color-mix(in_srgb,var(--color-danger)_14%,transparent)]'
/* metrics every .sc-grid button shared via `#panel .sc-grid button` —
 * text-[12px] not text-xs: the legacy rule was a font-size longhand,
 * so line-height stayed inherited (1.5); text-xs would force 1.333 */
const GRID_BTN = 'px-2.5 py-[5px] text-[12px] rounded-md'

/* cls is a visual-hierarchy hint mapped to utility strings —
 * '' secondary, BTN_GHOST quiet utility, BTN_DANGER destructive —
 * see DESIGN.md */
export const SCENE_BTNS: [string, string, string, string][] = [
  ['sc-pin', 'Pin', 'pin selected (survives Replace)', ''],
  ['sc-hide', 'Hide', 'hide selected from view + scene', ''],
  ['sc-unhide', 'Unhide', 'unhide all hidden nodes', ''],
  ['sc-undo', 'Undo', 'undo last scene change', BTN_GHOST],
  ['sc-frame', 'Frame', 'frame camera on scene', ''],
  ['sc-clear', 'Clear', 'clear scene + highlight', `${GRID_BTN} ${BTN_DANGER} col-span-full`],
]

export const PRESET_NAMES = Object.keys(PRESETS)

/* DebugStats — polls the live GpuGraph stats at 4Hz for the Debug tab.
 * Kept out of the store snapshot: high-frequency render telemetry isn't
 * UI state and would thrash store subscribers. */
function DebugStats() {
  const snap = useStore(uiStore)
  const [s, setS] = useState<ViewerStats | null>(null)
  useEffect(() => {
    const tick = () => setS(viewerStats())
    tick()
    const id = window.setInterval(tick, 250)
    return () => window.clearInterval(id)
  }, [])
  const row = (k: string, v: string) => (
    <div className="dbg flex justify-between gap-2.5 px-0.5 text-[11px] leading-[1.7] [font-family:monospace] text-body">
      <span>{k.charAt(0).toUpperCase() + k.slice(1)}</span>
      <span className="v text-ink tabular-nums">{v}</span>
    </div>
  )
  const ci = snapshotInfo
  const fmtBytes = (b: number) =>
    b >= 1048576 ? `${(b / 1048576).toFixed(1)}MB` : `${(b / 1024).toFixed(0)}KB`
  // label-layer internals via the renderer's query — not on the public API
  const vl = viewerLabelStats()
  let lsBytes = 0
  try {
    for (let i = 0; i < localStorage.length; i++) {
      const k = localStorage.key(i)
      if (k?.startsWith('reflex.')) lsBytes += k.length + (localStorage.getItem(k)?.length ?? 0)
    }
  } catch {
    /* storage disabled */
  }
  const stateLabel =
    ci.state === 'hit'
      ? 'hit'
      : ci.state === 'miss'
        ? 'miss'
        : ci.state === 'cleared'
          ? 'cleared'
          : ci.state === 'error'
            ? 'error'
            : '…'
  return (
    <>
      {/* Scene state first — it's the live diagnostic users actually
          check; Load/Cache/Render telemetry sinks below the fold */}
      <div className={SECT}>
        <div className={SECT_TITLE}>Scene</div>
        {row('status', sceneStatus())}
        {row('selected', snap.selected !== null ? `#${snap.selected}` : '—')}
        {row('path end', snap.pathEnd !== null ? `#${snap.pathEnd}` : '—')}
        {row('cohort', `${snap.cohort.size}`)}
        {row('svc path', svcPath?.length ? `${svcPath.length} hops` : '—')}
        {row(
          'expansion',
          expansion ? `${expansion.points.length} pts · ${expansion.paths.length} paths` : '—',
        )}
      </div>
      <div className={SECT}>
        <div className={SECT_TITLE}>Load</div>
        {row('artifact', artifactId?.slice(0, 12) ?? '—')}
        {row('load', `${debugInfo.loadMs.toFixed(0)}ms`)}
        {row('loaded', `${debugInfo.loadedNodes}n · ${debugInfo.loadedEdges}e`)}
        {row('rendered', `${debugInfo.renderedNodes}n · ${debugInfo.renderedEdges}e`)}
        {row('storage', `${(lsBytes / 1024).toFixed(1)}KB ls`)}
      </div>
      <div className={SECT}>
        <div className={SECT_TITLE}>Cache</div>
        {row('snapshot', `${stateLabel}${ci.source ? ` (${ci.source})` : ''}`)}
        {row('size', ci.bytes ? fmtBytes(ci.bytes) : '—')}
        {row('saved', ci.savedAt ? format(ci.savedAt, 'HH:mm:ss') : '—')}
        <button
          type="button"
          className="dbg-clear mt-1.5 w-full cursor-pointer rounded-[5px] border border-line bg-control px-2 py-1 text-[11px] leading-[normal] text-body hover:bg-control-hover hover:text-ink"
          onClick={() => void clearSnapshotCache()}
        >
          Clear cache
        </button>
      </div>
      <div className={SECT}>
        <div className={SECT_TITLE}>Render</div>
        {s ? (
          <>
            {row('fps', debugInfo.fps > 0.5 ? debugInfo.fps.toFixed(0) : 'idle')}
            {row('frame p50', debugInfo.fps > 0.5 ? `${s.frameMsP50.toFixed(1)}ms` : '—')}
            {row('frame p95', debugInfo.fps > 0.5 ? `${s.frameMsP95.toFixed(1)}ms` : '—')}
            {row('drawn', `${s.loadedNodes}n · ${s.drawnEdges}e`)}
            {row('viewport', `${viewportNodeCount()}n`)}
            {row('labels', `${vl.labels}`)}
            {row('hover', vl.hovered != null ? `#${vl.hovered}` : '—')}
            {row('zoom', s.zoom.toFixed(2))}
            {row('window', debugInfo.fps > 0.5 ? `${s.lastWindowMs.toFixed(0)}ms` : '—')}
            {row('settled', viewerSettled() ? 'yes' : 'no')}
          </>
        ) : (
          <div className="dbg flex justify-between gap-2.5 px-0.5 text-[11px] leading-[1.7] [font-family:monospace] text-body">
            <span>Viewer</span>
            <span className="v text-ink tabular-nums">Not ready</span>
          </div>
        )}
        <div className="sect-title-sub mt-3 mb-1 text-[10px] font-semibold tracking-[0.08em] text-body uppercase opacity-75">
          View
        </div>
        <label className={CHK}>
          <input
            type="checkbox"
            checked={snap.display.showMinimap}
            onChange={(e) => setDisplay({ showMinimap: e.target.checked })}
          />
          Minimap
        </label>
      </div>
    </>
  )
}

export function ViewerPanel(props: ViewerPanelProps) {
  const snap = useStore(uiStore)
  const [phrases, setPhrases] = useState<Phrase[]>(() => loadPhrases())
  const [perspectives, setPerspectives] = useState<Perspective[]>(() => loadPerspectives())
  const [pvName, setPvName] = useState('')
  const [schemaOpen, setSchemaOpen] = useState(false)
  const [tab, setTab] = useState<'filter' | 'style' | 'scenes' | 'debug'>(() => {
    const t = loadPrefs().panelTab
    return t === 'style' || t === 'scenes' || t === 'debug' ? t : 'filter'
  })
  useEffect(() => {
    savePrefs({ panelTab: tab })
  }, [tab])

  const { rebuild } = props

  // Slider drags fire onChange per pixel; rebuild once the drag settles.
  const rebuildRef = useRef(rebuild)
  rebuildRef.current = rebuild
  const queueRebuild = useMemo(() => debounce(() => rebuildRef.current(), 60), [])
  useEffect(() => () => queueRebuild.cancel(), [queueRebuild])

  function loadPhrase(p: Phrase) {
    props.drawerApi.applyEntry({
      query: p.query,
      params: { ...(p.params ?? {}) },
    })
    void props.drawerApi.run()
  }

  function capturePerspective(name: string): Perspective {
    return {
      name,
      artifactId,
      state: {
        groups: [...filters.groups],
        relTypes: [...filters.relTypes],
        colorBy: filters.colorBy,
        sizeBy: filters.sizeBy,
        metric: filters.metric,
        range: filters.range ? ([...filters.range] as [number, number]) : null,
        showHulls,
        hubEdgesOnly,
        showShelf,
      },
      phrases: phrases.map((p) => ({ ...p })),
    }
  }

  function applyPerspective(p: Perspective) {
    setFilterState({
      groups: new Set(p.state.groups.filter((g) => GROUPS.includes(g))),
      relTypes: new Set(p.state.relTypes.filter((r) => RELTYPES.includes(r))),
      colorBy: p.state.colorBy,
      sizeBy: p.state.sizeBy,
      metric: p.state.metric,
      range: p.state.metric && p.state.range ? p.state.range : null,
    })
    setDisplay({
      showHulls: p.state.showHulls,
      hubEdgesOnly: p.state.hubEdgesOnly,
      showShelf: p.state.showShelf,
    })
    if (p.phrases) {
      const next = p.phrases.map((x) => ({ ...x }))
      setPhrases(next)
      savePhrases(next)
    }
    scene.clear() // transient scene state resets on perspective switch
    rebuild()
  }

  function exportPerspectives() {
    const blob = new Blob([JSON.stringify(perspectives, null, 2)], {
      type: 'application/json',
    })
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob)
    a.download = 'reflex-perspectives.json'
    a.click()
    URL.revokeObjectURL(a.href)
  }

  function importPerspectives(file: File) {
    void file.text().then((text) => {
      try {
        const incoming = JSON.parse(text) as Perspective[]
        if (!Array.isArray(incoming)) throw new Error('Not a perspective list')
        const byName = new Map(perspectives.map((p) => [p.name, p]))
        for (const p of incoming) if (p?.name) byName.set(p.name, p)
        const next = [...byName.values()]
        setPerspectives(next)
        savePerspectives(next)
      } catch {
        // import failure surfaces via the cy-note line in the drawer
      }
    })
  }

  // slicer histogram — distribution of the metric over visible nodes,
  // with in-range bins highlighted (Bloom-style)
  const metric = snap.filters.metric
  const range = snap.filters.range
  const hh = metric && range ? metricHistogram(metric, range) : null
  const hist = hh?.bins ?? []

  const sceneDisabled = (kind: string) => {
    if (kind === 'pin' || kind === 'hide') return selected === null
    if (kind === 'clear') return scene.scene.size === 0 && scene.highlighted.size === 0
    if (kind === 'undo') return !scene.canUndo
    if (kind === 'unhide') return scene.hidden.size === 0
    if (kind === 'frame') return scene.scene.size === 0
    return false
  }

  // render one SCENE_BTNS entry — grid order is explicit in JSX so
  // related actions stay adjacent
  const sbtn = (id: string) => {
    const [, label, title, cls] = SCENE_BTNS.find((b) => b[0] === id)!
    return (
      <button
        id={id}
        type="button"
        className={cls || GRID_BTN}
        title={title}
        disabled={sceneDisabled(id.slice(3))}
        style={{ cursor: 'pointer' }}
        onClick={() => props.sceneAction(id.slice(3))}
      >
        {id === 'sc-unhide' && scene.hidden.size > 0 ? `Unhide (${scene.hidden.size})` : label}
      </button>
    )
  }

  const apiRefInner = useRef<ViewerPanelApi>({
    applyPerspective: (p) => applyPerspective(p),
    applyPreset: (name) => {
      PRESETS[name]?.()
      rebuild()
    },
  })
  apiRefInner.current.applyPerspective = applyPerspective
  apiRefInner.current.applyPreset = (name) => {
    PRESETS[name]?.()
    rebuild()
  }
  useEffect(() => {
    props.apiRef.current = apiRefInner.current
    return () => {
      props.apiRef.current = null
    }
  }, [props.apiRef])

  const svcDown = snap.svcState === 'down'
  const selNeighbors = selected !== null && cohort.size === 0 ? inOutNeighbors(selected) : null
  const selVisible = selNeighbors ? selNeighbors.into.length + selNeighbors.out.length : 0
  const expandDisabled =
    snap.svcState !== 'ok' ||
    (selected === null && cohort.size === 0) ||
    snap.pathEnd !== null ||
    (selNeighbors !== null && selVisible === 0)

  return (
    <>
      <div
        id="svcrow"
        className={`svcrow mt-2 mx-2.5 flex w-fit flex-none items-center gap-1.5 p-0 text-[12px] leading-[normal] [font-family:system-ui,sans-serif] text-body before:size-[7px] before:flex-none before:rounded-full before:bg-muted before:content-[''] ${
          snap.svcState === 'ok'
            ? 'before:bg-ok'
            : snap.svcState === 'down'
              ? 'cursor-pointer text-warn before:bg-warn'
              : snap.svcState === 'checking'
                ? 'before:bg-body'
                : ''
        }`}
        onClick={() => {
          if (svcDown) props.probeService()
        }}
      >
        {svcText()}
      </div>
      <button
        id="expand-neighbors"
        className="expand-btn mx-2.5 mt-1.5 w-[calc(100%-20px)] flex-none"
        type="button"
        disabled={expandDisabled}
        title={
          selNeighbors !== null
            ? `visible neighbors — ${neighborText(selected!)}`
            : cohort.size > 0
              ? `expand ${cohort.size} cohort members`
              : 'Select a node first'
        }
        onClick={() => void props.expandNeighbors()}
      >
        Expand neighbors
        {selNeighbors !== null ? ` (${selVisible})` : ''}
      </button>

      <div className="tabbar flex flex-none gap-0.5 border-b border-line px-2 pt-1.5">
        {(
          [
            ['filter', 'Filter', Filter],
            ['style', 'Style', Palette],
            ['scenes', 'Scenes', Layers],
            ['debug', 'Debug', Bug],
          ] as const
        ).map(([t, label, Icon]) => (
          <button
            key={t}
            type="button"
            className={`tab flex flex-1 cursor-pointer items-center justify-center gap-1 rounded-t-md border-x border-t border-b-0 px-1 py-[5px] text-center text-[11px] font-semibold tracking-[0.02em] ${
              tab === t
                ? 'active border-line bg-control-hover text-ink shadow-[inset_0_-2px_0_var(--color-brand)]'
                : 'border-transparent bg-transparent text-body hover:text-ink'
            }`}
            onClick={() => setTab(t)}
          >
            <Icon size={11} aria-hidden="true" /> {label}
          </button>
        ))}
      </div>

      {tab === 'filter' && (
        <div className="tabbody flex-1 overflow-y-auto overflow-x-hidden p-3 scrollbar-app">
          <div className={SECT}>
            <div className={SECT_TITLE}>Presets</div>
            <div>
              @for (const name of PRESET_NAMES; key name) {
                <button
                  style={{
                    margin: '2px',
                    padding: '3px 10px',
                    cursor: 'pointer',
                  }}
                  onClick={() => {
                    PRESETS[name]()
                    rebuild()
                  }}
                >
                  {name}
                </button>
              }
            </div>
          </div>
          <div className={SECT}>
            <div className={SECT_TITLE}>Node groups</div>
            <div>
              @for (const g of GROUPS; key g) {
                <label className="lg my-px flex items-center gap-[5px] overflow-hidden">
                  <input
                    type="checkbox"
                    checked={snap.filters.groups.has(g)}
                    onChange={(e) => {
                      toggleGroup(g, e.target.checked)
                      rebuild()
                    }}
                  />
                  <span
                    className="dot size-2 flex-none rounded-full"
                    style={{ background: GROUP_COLOR.get(g) ?? '#888' }}
                  />
                  <span className="min-w-0 overflow-hidden text-ellipsis whitespace-nowrap">
                    {g}
                  </span>
                  <span className="cnt flex-none text-muted"> {GROUP_COUNT.get(g) ?? 0}</span>
                </label>
              }
            </div>
          </div>
          <div className={SECT}>
            <div className={SECT_TITLE}>Edge types</div>
            <div className="reltable columns-1">
              @for (const r of RELTYPES; key r) {
                <label className={`${CHK} break-inside-avoid`}>
                  <input
                    type="checkbox"
                    checked={snap.filters.relTypes.has(r)}
                    onChange={(e) => {
                      toggleRelType(r, e.target.checked)
                      rebuild()
                    }}
                  />
                  {r}
                </label>
              }
            </div>
          </div>
          <div className={SECT}>
            <div className={SECT_TITLE}>Slicer</div>
            <label className={FLD}>
              <span className={FLD_SPAN}>Metric</span>
              <select
                value={snap.filters.metric ?? ''}
                onChange={(e) => {
                  const m = e.target.value || null
                  const s = m ? metricExtent(m) : null
                  setFilterState({ metric: m, range: s ? [s.min, s.max] : null })
                  rebuild()
                }}
              >
                <option value="">(Off)</option>
                @for (const m of METRICS; key m) {
                  <option value={m}>{m}</option>
                }
              </select>
            </label>
            @if (metric && range && hh) {
              <>
                <div style={{ color: 'var(--text-secondary)' }}>
                  {range[0].toPrecision(3)} … {range[1].toPrecision(3)}
                </div>
                <input
                  type="range"
                  min={String(hh.min)}
                  max={String(hh.max)}
                  step="any"
                  value={range[0]}
                  style={{ width: '100%' }}
                  onChange={(e) => {
                    const v = Number(e.target.value)
                    setRangeLive([Math.min(v, range[1]), Math.max(v, range[1])])
                    queueRebuild()
                  }}
                />
                <input
                  type="range"
                  min={String(hh.min)}
                  max={String(hh.max)}
                  step="any"
                  value={range[1]}
                  style={{ width: '100%' }}
                  onChange={(e) => {
                    const v = Number(e.target.value)
                    setRangeLive([Math.min(range[0], v), Math.max(range[0], v)])
                    queueRebuild()
                  }}
                />
                <div className="hist mb-0.5 mt-1 flex h-[34px] items-end gap-px">
                  @for (const b of hist; key b.i) {
                    <i
                      style={{ height: `${b.height}%` }}
                      className={`min-h-px flex-1 rounded-t-[1px] ${b.inRange ? 'in bg-brand' : 'bg-line-strong'}`}
                    />
                  }
                </div>
              </>
            }
          </div>

          <div className={SECT}>
            <div
              className={SECT_TITLE}
              style={{ cursor: 'pointer', userSelect: 'none' }}
              onClick={() => setSchemaOpen((o) => !o)}
            >
              Schema {schemaOpen ? '▾' : '▸'}
            </div>
            {schemaOpen && (
              <>
                <div className="sch-sub mt-1.5 mb-0.5 text-[10px] font-bold tracking-[0.06em] text-muted uppercase">
                  Node labels
                </div>
                <div className="sch-list">
                  {schemaSnapshot().labels.map((l) => (
                    <button
                      key={l.name}
                      type="button"
                      className="sch-item my-0.5 block w-full cursor-pointer rounded border border-line bg-control px-[7px] py-[3px] text-left text-ink hover:bg-control-hover"
                      title={`insert :${l.name} — props: ${l.props.join(', ')}`}
                      onClick={() => props.drawerApi.insertCypher(`:${l.name}`)}
                    >
                      <span className="sch-name font-semibold">{l.name}</span>
                      <span className="sch-cnt float-right text-[10px] text-muted">{l.count}</span>
                      {l.props.length > 0 && (
                        <span className="sch-props mt-px block overflow-hidden text-ellipsis whitespace-nowrap text-[10px] [font-family:monospace] text-muted">
                          {l.props.slice(0, 5).join(' · ')}
                        </span>
                      )}
                    </button>
                  ))}
                </div>
                <div className="sch-sub mt-1.5 mb-0.5 text-[10px] font-bold tracking-[0.06em] text-muted uppercase">
                  Edge types
                </div>
                <div className="sch-list">
                  {schemaSnapshot().rels.map((r) => (
                    <button
                      key={r.name}
                      type="button"
                      className="sch-item my-0.5 block w-full cursor-pointer rounded border border-line bg-control px-[7px] py-[3px] text-left text-ink hover:bg-control-hover"
                      title={`insert [:${r.name}]`}
                      onClick={() => props.drawerApi.insertCypher(`[:${r.name}]`)}
                    >
                      <span className="sch-name font-semibold">{r.name}</span>
                      <span className="sch-cnt float-right text-[10px] text-muted">{r.count}</span>
                    </button>
                  ))}
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {tab === 'style' && (
        <div className="tabbody flex-1 overflow-y-auto overflow-x-hidden p-3 scrollbar-app">
          <div className={SECT}>
            <div className={SECT_TITLE}>Color &amp; size</div>
            <label className={FLD}>
              <span className={FLD_SPAN}>Color by</span>
              <select
                value={snap.filters.colorBy ?? ''}
                onChange={(e) => {
                  setFilterState({ colorBy: e.target.value || null })
                  rebuild()
                }}
              >
                <option value="">(Authored)</option>
                @for (const m of METRICS; key m) {
                  <option value={m}>{m}</option>
                }
              </select>
            </label>
            <label className={FLD}>
              <span className={FLD_SPAN}>Size by</span>
              <select
                value={snap.filters.sizeBy ?? ''}
                onChange={(e) => {
                  setFilterState({ sizeBy: e.target.value || null })
                  rebuild()
                }}
              >
                <option value="">(Authored)</option>
                @for (const m of METRICS; key m) {
                  <option value={m}>{m}</option>
                }
              </select>
            </label>
          </div>
          <div className={SECT}>
            <div className={SECT_TITLE}>Display</div>
            <label className={CHK}>
              <input
                type="checkbox"
                checked={snap.display.showHulls}
                onChange={(e) => {
                  setDisplay({ showHulls: e.target.checked })
                  rebuild()
                }}
              />
              Community hulls
            </label>
            <label className={CHK}>
              <input
                type="checkbox"
                checked={snap.display.hubEdgesOnly}
                onChange={(e) => {
                  setDisplay({ hubEdgesOnly: e.target.checked })
                  rebuild()
                }}
              />
              Hub edges only
            </label>
            <label className={CHK}>
              <input
                type="checkbox"
                checked={snap.display.showShelf}
                onChange={(e) => {
                  setDisplay({ showShelf: e.target.checked })
                  rebuild()
                }}
              />
              External shelf
            </label>
          </div>
        </div>
      )}

      {tab === 'scenes' && (
        <div className="tabbody flex-1 overflow-y-auto overflow-x-hidden p-3 scrollbar-app">
          <div className={SECT}>
            <div className="sc-head mb-2 flex items-center justify-between">
              <div className="sect-title text-[10px] font-bold tracking-[0.08em] text-body uppercase">
                Scene
              </div>
              <span className="sc-count flex-none rounded-full border border-line bg-control px-[7px] py-px text-[11px] tabular-nums text-body">
                {scene.scene.size} {scene.scene.size === 1 ? 'node' : 'nodes'}
                {snap.expansionCount > 0 && ` · +${snap.expansionCount} expanded`}
              </span>
            </div>
            {sceneStatus(false) && (
              <div id="sc-status" style={{ color: 'var(--text-secondary)', marginBottom: '8px' }}>
                {sceneStatus(false)}
              </div>
            )}
            <div
              className="sc-grid"
              style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '4px' }}
            >
              {sbtn('sc-pin')}
              <button
                id="sc-isolate"
                type="button"
                className={`${GRID_BTN} btn-toggle${snap.display.isolateScene ? ' on bg-[color-mix(in_srgb,var(--color-brand)_14%,transparent)] border-brand-line text-ink' : ''}`}
                title="isolate scene view"
                style={{ cursor: 'pointer' }}
                onClick={() => {
                  setDisplay({ isolateScene: !snap.display.isolateScene })
                  rebuild()
                }}
              >
                Isolate scene
              </button>
              {sbtn('sc-hide')}
              {sbtn('sc-unhide')}
              {sbtn('sc-undo')}
              <button
                type="button"
                className={`${GRID_BTN} ${BTN_GHOST}`}
                title="Reset camera to the full graph"
                onClick={() => props.sceneAction('resetview')}
              >
                Reset view
              </button>
              {sbtn('sc-frame')}
              <button
                type="button"
                className={`${GRID_BTN} ${BTN_GHOST}`}
                title="Download the canvas as PNG"
                onClick={() => void snapshotPng()}
              >
                Snapshot PNG
              </button>
              {sbtn('sc-clear')}
            </div>
          </div>

          <div className={SECT}>
            <div className={SECT_TITLE}>Search phrases</div>
            <div style={{ color: 'var(--text-muted)', marginBottom: '4px', whiteSpace: 'nowrap' }}>
              Templates — click to run
            </div>
            @for (const p of phrases; key p.id) {
              <button type="button" className={PHRASE_BTN} onClick={() => loadPhrase(p)}>
                <span className="ph-label min-w-0 flex-1 overflow-hidden text-ellipsis whitespace-nowrap">
                  {p.label.split(/(\$[\w.]+)/).map((seg, i) =>
                    seg.startsWith('$') ? (
                      <span
                        key={i}
                        className="ph-param text-[11px] [font-family:monospace] text-brand"
                      >
                        {seg}
                      </span>
                    ) : (
                      seg
                    ),
                  )}
                </span>
                <span
                  className="ph-chev flex-none text-[13px] text-body opacity-70 group-hover:text-ink group-hover:opacity-100"
                  aria-hidden="true"
                >
                  ›
                </span>
              </button>
            }
          </div>

          <div className={SECT}>
            <div className={SECT_TITLE}>Perspectives</div>
            <div style={{ display: 'flex', gap: '3px', marginBottom: '4px' }}>
              <input
                id="pv-name"
                placeholder="Name"
                value={pvName}
                onChange={(e) => setPvName(e.target.value)}
                style={{
                  flex: '1',
                  minWidth: '0',
                  background: 'var(--bg-control)',
                  color: 'var(--text-primary)',
                  border: '1px solid var(--line-strong)',
                  borderRadius: '4px',
                  padding: '2px 5px',
                }}
              />
              <button
                type="button"
                className={BTN_SOFT}
                title="Save perspective"
                onClick={() => {
                  const name = pvName.trim()
                  if (!name) return
                  const next = [
                    ...perspectives.filter((p) => p.name !== name),
                    capturePerspective(name),
                  ]
                  setPerspectives(next)
                  savePerspectives(next)
                  setPvName('')
                }}
              >
                Save view
              </button>
            </div>
            @for (const p of perspectives; key p.name) {
              <div style={{ display: 'flex', gap: '4px', alignItems: 'center', margin: '4px 0' }}>
                <button
                  type="button"
                  className={`${PHRASE_BTN} flex-1 min-w-0`}
                  title={`artifact ${p.artifactId?.slice(0, 12) ?? '?'} — applies style + phrases, resets scene`}
                  onClick={() => applyPerspective(p)}
                >
                  <span className="ph-label min-w-0 flex-1 overflow-hidden text-ellipsis whitespace-nowrap">
                    {p.name}
                  </span>
                  <span
                    className="ph-chev flex-none text-[13px] text-body opacity-70 group-hover:text-ink group-hover:opacity-100"
                    aria-hidden="true"
                  >
                    ›
                  </span>
                </button>
                <button
                  type="button"
                  className={`${BTN_DANGER} cursor-pointer px-1.5 py-0`}
                  title="Delete perspective"
                  onClick={() => {
                    const next = perspectives.filter((x) => x.name !== p.name)
                    setPerspectives(next)
                    savePerspectives(next)
                  }}
                >
                  ×
                </button>
              </div>
            }
            <div
              style={{
                display: 'grid',
                gridTemplateColumns: '1fr 1fr',
                gap: '6px',
                marginTop: '6px',
              }}
            >
              <button
                type="button"
                className={BTN_SOFT}
                title="Export perspectives as JSON"
                onClick={exportPerspectives}
              >
                Export
              </button>
              <button
                type="button"
                className={BTN_SOFT}
                title="Import perspectives from JSON"
                onClick={() => {
                  const inp = document.createElement('input')
                  inp.type = 'file'
                  inp.accept = '.json,application/json'
                  inp.addEventListener('change', () => {
                    const f = inp.files?.[0]
                    if (f) importPerspectives(f)
                  })
                  inp.click()
                }}
              >
                Import
              </button>
            </div>
          </div>
        </div>
      )}

      {tab === 'debug' && (
        <div className="tabbody flex-1 overflow-y-auto overflow-x-hidden p-3 scrollbar-app">
          <DebugStats />
        </div>
      )}
    </>
  )
}
