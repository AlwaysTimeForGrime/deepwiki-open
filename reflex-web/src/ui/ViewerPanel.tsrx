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
  viewer,
} from '../core/state'
import { debugInfo } from '../core/debugInfo'
import { clearSnapshotCache, snapshotInfo } from '../data/snapshotCache'
import { artifactId, GROUP_COLOR, GROUP_COUNT, GROUPS, METRICS, N, RELTYPES } from '../data/graph'
import { metricValue, nodeVisible } from '../data/filters'
import { inOutNeighbors, neighborText } from '../data/nodeInfo'
import { metricStats, viewportNodeCount } from '../render/viewGraph'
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

/* cls is a visual-hierarchy hint: '' secondary, 'btn-ghost' quiet
 * utility, 'btn-danger' destructive — see DESIGN.md */
export const SCENE_BTNS: [string, string, string, string][] = [
  ['sc-pin', 'Pin', 'pin selected (survives Replace)', ''],
  ['sc-hide', 'Hide', 'hide selected from view + scene', ''],
  ['sc-unhide', 'Unhide', 'unhide all hidden nodes', ''],
  ['sc-undo', 'Undo', 'undo last scene change', 'btn-ghost'],
  ['sc-frame', 'Frame', 'frame camera on scene', ''],
  ['sc-clear', 'Clear', 'clear scene + highlight', 'btn-danger sc-span'],
]

export const PRESET_NAMES = Object.keys(PRESETS)

/* DebugStats — polls the live GpuGraph stats at 4Hz for the Debug tab.
 * Kept out of the store snapshot: high-frequency render telemetry isn't
 * UI state and would thrash store subscribers. */
function DebugStats() {
  const snap = useStore(uiStore)
  const [s, setS] = useState<ReturnType<NonNullable<typeof viewer>['stats']> | null>(null)
  useEffect(() => {
    const tick = () => setS(viewer ? viewer.stats() : null)
    tick()
    const id = window.setInterval(tick, 250)
    return () => window.clearInterval(id)
  }, [])
  const row = (k: string, v: string) => (
    <div className="dbg">
      <span>{k.charAt(0).toUpperCase() + k.slice(1)}</span>
      <span className="v">{v}</span>
    </div>
  )
  const ci = snapshotInfo
  const fmtBytes = (b: number) =>
    b >= 1048576 ? `${(b / 1048576).toFixed(1)}MB` : `${(b / 1024).toFixed(0)}KB`
  // viewer internals not on the public API — labels drawn + hovered id
  const vi = viewer as unknown as {
    labels?: unknown[]
    hovered?: number | null
  } | null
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
      <div className="sect">
        <div className="sect-title">Scene</div>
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
      <div className="sect">
        <div className="sect-title">Load</div>
        {row('artifact', artifactId?.slice(0, 12) ?? '—')}
        {row('load', `${debugInfo.loadMs.toFixed(0)}ms`)}
        {row('loaded', `${debugInfo.loadedNodes}n · ${debugInfo.loadedEdges}e`)}
        {row('rendered', `${debugInfo.renderedNodes}n · ${debugInfo.renderedEdges}e`)}
        {row('storage', `${(lsBytes / 1024).toFixed(1)}KB ls`)}
      </div>
      <div className="sect">
        <div className="sect-title">Cache</div>
        {row('snapshot', `${stateLabel}${ci.source ? ` (${ci.source})` : ''}`)}
        {row('size', ci.bytes ? fmtBytes(ci.bytes) : '—')}
        {row('saved', ci.savedAt ? format(ci.savedAt, 'HH:mm:ss') : '—')}
        <button type="button" className="dbg-clear" onClick={() => void clearSnapshotCache()}>
          Clear cache
        </button>
      </div>
      <div className="sect">
        <div className="sect-title">Render</div>
        {s ? (
          <>
            {row('fps', debugInfo.fps > 0.5 ? debugInfo.fps.toFixed(0) : 'idle')}
            {row('frame p50', debugInfo.fps > 0.5 ? `${s.frameMsP50.toFixed(1)}ms` : '—')}
            {row('frame p95', debugInfo.fps > 0.5 ? `${s.frameMsP95.toFixed(1)}ms` : '—')}
            {row('drawn', `${s.loadedNodes}n · ${s.drawnEdges}e`)}
            {row('viewport', `${viewportNodeCount()}n`)}
            {row('labels', `${vi?.labels?.length ?? 0}`)}
            {row('hover', vi?.hovered != null ? `#${vi.hovered}` : '—')}
            {row('zoom', s.zoom.toFixed(2))}
            {row('window', debugInfo.fps > 0.5 ? `${s.lastWindowMs.toFixed(0)}ms` : '—')}
            {row('settled', viewer?.isSettled() ? 'yes' : 'no')}
          </>
        ) : (
          <div className="dbg">
            <span>Viewer</span>
            <span className="v">Not ready</span>
          </div>
        )}
        <div className="sect-title sub">View</div>
        <label className="chk">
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
  let hist: { i: number; height: number; inRange: boolean }[] = []
  let st: { min: number; max: number } | null = null
  if (metric && range) {
    st = metricStats(metric)
    const BINS = 28
    const counts = new Array<number>(BINS).fill(0)
    for (let i = 0; i < N; i++) {
      if (!nodeVisible(i)) continue
      const v = metricValue(i, metric)
      if (v === null) continue
      const b = Math.min(BINS - 1, Math.floor(((v - st.min) / (st.max - st.min)) * BINS))
      counts[b]++
    }
    const maxc = Math.max(...counts, 1)
    const [r0, r1] = range
    hist = counts.map((c, b) => {
      const loV = st!.min + ((st!.max - st!.min) * b) / BINS
      const hiV = st!.min + ((st!.max - st!.min) * (b + 1)) / BINS
      return {
        i: b,
        height: Math.max(4, (c / maxc) * 100),
        inRange: hiV >= r0 && loV <= r1,
      }
    })
  }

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
        className={cls || undefined}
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
        className={`svcrow ${snap.svcState}`}
        onClick={() => {
          if (svcDown) props.probeService()
        }}
      >
        {svcText()}
      </div>
      <button
        id="expand-neighbors"
        className="expand-btn"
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

      <div className="tabbar">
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
            className={`tab${tab === t ? ' active' : ''}`}
            onClick={() => setTab(t)}
          >
            <Icon size={11} aria-hidden="true" /> {label}
          </button>
        ))}
      </div>

      {tab === 'filter' && (
        <div className="tabbody">
          <div className="sect">
            <div className="sect-title">Presets</div>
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
          <div className="sect">
            <div className="sect-title">Node groups</div>
            <div>
              @for (const g of GROUPS; key g) {
                <label className="lg">
                  <input
                    type="checkbox"
                    checked={snap.filters.groups.has(g)}
                    onChange={(e) => {
                      toggleGroup(g, e.target.checked)
                      rebuild()
                    }}
                  />
                  <span className="dot" style={{ background: GROUP_COLOR.get(g) ?? '#888' }} />
                  <span>{g}</span>
                  <span className="cnt"> {GROUP_COUNT.get(g) ?? 0}</span>
                </label>
              }
            </div>
          </div>
          <div className="sect">
            <div className="sect-title">Edge types</div>
            <div className="reltable">
              @for (const r of RELTYPES; key r) {
                <label className="chk">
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
          <div className="sect">
            <div className="sect-title">Slicer</div>
            <label className="fld">
              <span>Metric</span>
              <select
                value={snap.filters.metric ?? ''}
                onChange={(e) => {
                  const m = e.target.value || null
                  const s = m ? metricStats(m) : null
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
            @if (metric && range && st) {
              <>
                <div style={{ color: 'var(--text-secondary)' }}>
                  {range[0].toPrecision(3)} … {range[1].toPrecision(3)}
                </div>
                <input
                  type="range"
                  min={String(st.min)}
                  max={String(st.max)}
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
                  min={String(st.min)}
                  max={String(st.max)}
                  step="any"
                  value={range[1]}
                  style={{ width: '100%' }}
                  onChange={(e) => {
                    const v = Number(e.target.value)
                    setRangeLive([Math.min(range[0], v), Math.max(range[0], v)])
                    queueRebuild()
                  }}
                />
                <div className="hist">
                  @for (const b of hist; key b.i) {
                    <i style={{ height: `${b.height}%` }} className={b.inRange ? 'in' : ''} />
                  }
                </div>
              </>
            }
          </div>

          <div className="sect">
            <div
              className="sect-title"
              style={{ cursor: 'pointer', userSelect: 'none' }}
              onClick={() => setSchemaOpen((o) => !o)}
            >
              Schema {schemaOpen ? '▾' : '▸'}
            </div>
            {schemaOpen && (
              <>
                <div className="sch-sub">Node labels</div>
                <div className="sch-list">
                  {schemaSnapshot().labels.map((l) => (
                    <button
                      key={l.name}
                      type="button"
                      className="sch-item"
                      title={`insert :${l.name} — props: ${l.props.join(', ')}`}
                      onClick={() => props.drawerApi.insertCypher(`:${l.name}`)}
                    >
                      <span className="sch-name">{l.name}</span>
                      <span className="sch-cnt">{l.count}</span>
                      {l.props.length > 0 && (
                        <span className="sch-props">{l.props.slice(0, 5).join(' · ')}</span>
                      )}
                    </button>
                  ))}
                </div>
                <div className="sch-sub">Edge types</div>
                <div className="sch-list">
                  {schemaSnapshot().rels.map((r) => (
                    <button
                      key={r.name}
                      type="button"
                      className="sch-item"
                      title={`insert [:${r.name}]`}
                      onClick={() => props.drawerApi.insertCypher(`[:${r.name}]`)}
                    >
                      <span className="sch-name">{r.name}</span>
                      <span className="sch-cnt">{r.count}</span>
                    </button>
                  ))}
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {tab === 'style' && (
        <div className="tabbody">
          <div className="sect">
            <div className="sect-title">Color &amp; size</div>
            <label className="fld">
              <span>Color by</span>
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
            <label className="fld">
              <span>Size by</span>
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
          <div className="sect">
            <div className="sect-title">Display</div>
            <label className="chk">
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
            <label className="chk">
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
            <label className="chk">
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
        <div className="tabbody">
          <div className="sect">
            <div className="sc-head">
              <div className="sect-title">Scene</div>
              <span className="sc-count">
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
                className={snap.display.isolateScene ? 'btn-toggle on' : 'btn-toggle'}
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
                className="btn-ghost"
                title="Reset camera to the full graph"
                onClick={() => props.sceneAction('resetview')}
              >
                Reset view
              </button>
              {sbtn('sc-frame')}
              <button
                type="button"
                className="btn-ghost"
                title="Download the canvas as PNG"
                onClick={() => void snapshotPng()}
              >
                Snapshot PNG
              </button>
              {sbtn('sc-clear')}
            </div>
          </div>

          <div className="sect">
            <div className="sect-title">Search phrases</div>
            <div style={{ color: 'var(--text-muted)', marginBottom: '4px', whiteSpace: 'nowrap' }}>
              Templates — click to run
            </div>
            @for (const p of phrases; key p.id) {
              <button type="button" className="phrase-btn" onClick={() => loadPhrase(p)}>
                <span className="ph-label">
                  {p.label.split(/(\$[\w.]+)/).map((seg, i) =>
                    seg.startsWith('$') ? (
                      <span key={i} className="ph-param">
                        {seg}
                      </span>
                    ) : (
                      seg
                    ),
                  )}
                </span>
                <span className="ph-chev" aria-hidden="true">
                  ›
                </span>
              </button>
            }
          </div>

          <div className="sect">
            <div className="sect-title">Perspectives</div>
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
                className="btn-soft"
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
                  className="phrase-btn"
                  style={{ flex: '1', minWidth: '0' }}
                  title={`artifact ${p.artifactId?.slice(0, 12) ?? '?'} — applies style + phrases, resets scene`}
                  onClick={() => applyPerspective(p)}
                >
                  <span className="ph-label">{p.name}</span>
                  <span className="ph-chev" aria-hidden="true">
                    ›
                  </span>
                </button>
                <button
                  type="button"
                  className="btn-danger"
                  title="Delete perspective"
                  style={{ padding: '0 6px', cursor: 'pointer' }}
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
                className="btn-soft"
                title="Export perspectives as JSON"
                onClick={exportPerspectives}
              >
                Export
              </button>
              <button
                type="button"
                className="btn-soft"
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
        <div className="tabbody">
          <DebugStats />
        </div>
      )}
    </>
  )
}
