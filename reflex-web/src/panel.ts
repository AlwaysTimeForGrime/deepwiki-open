/* Panel view — GoF View for the left control panel.
 * Owns renderPanel (perspective presets, group/relType filters, style +
 * slicer, scene actions, search phrases, perspectives), the svc status
 * row, scene-UI sync, and localStorage persistence for phrases and
 * perspectives (query intent + style presets only — no node ids). */

import {
  cohort,
  DEFAULT_HIDDEN_GROUPS,
  DEFAULT_HIDDEN_RELS,
  filters,
  hubEdgesOnly,
  isolateScene,
  pathEnd,
  scene,
  sceneStatus,
  selected,
  setDisplay,
  setFilterState,
  setRange,
  showHulls,
  showShelf,
  toggleGroup,
  toggleRelType,
} from './state'
import {
  artifactId,
  GROUP_COLOR,
  GROUP_COUNT,
  GROUPS,
  METRICS,
  N,
  RELTYPES,
} from './graph'
import { metricValue, nodeVisible } from './filters'
import { metricStats } from './viewGraph'
import { rebuild } from './renderer'
import { expandNeighbors, sceneAction } from './explore'
import { lsGet, lsSet } from './ls'
import {
  describeErr,
  svcState,
  svcText,
  type QueryServiceClient,
} from './service'
import type { CypherDrawerApi } from './cypherDrawer'

const panel = document.getElementById('panel') as HTMLDivElement
const cyNote = document.getElementById('cy-note') as HTMLSpanElement
const cyStat = document.getElementById('cy-stat') as HTMLSpanElement
const sceneBadge = document.getElementById('scene-badge') as HTMLDivElement

export interface PanelDeps {
  /** Lazy — the drawer is initialized after the panel (it needs
   * panelApi.syncSceneUI), so resolve it at call time. */
  drawerApi(): CypherDrawerApi
  svc: QueryServiceClient
}

export interface PanelApi {
  renderPanel(): void
  syncPanel(): void
  syncSceneUI(): void
  updateExpandButton(): void
  renderSvcPill(): void
}

let deps: PanelDeps

export function initPanel(d: PanelDeps): PanelApi {
  deps = d
  // Delegated retry: the svc row is recreated by renderPanel, so listen on
  // the panel itself.
  panel?.addEventListener('click', (e) => {
    if (svcState === 'down' && (e.target as HTMLElement).id === 'svcrow') {
      void deps.svc.probe()
    }
  })
  return {
    renderPanel,
    syncPanel,
    syncSceneUI,
    updateExpandButton,
    renderSvcPill,
  }
}

export function renderSvcPill() {
  const row = document.getElementById('svcrow')
  if (!row) return
  row.className = `svcrow ${svcState}`
  row.textContent = svcText()
  updateExpandButton()
}

export function updateExpandButton() {
  const button = document.querySelector<HTMLButtonElement>('#expand-neighbors')
  if (button)
    button.disabled =
      svcState !== 'ok' ||
      (selected === null && cohort.size === 0) ||
      pathEnd !== null
}

export function syncSceneUI() {
  cyStat.textContent = sceneStatus()
  const active =
    scene.scene.size > 0 ||
    scene.highlighted.size > 0 ||
    scene.pinned.size > 0 ||
    scene.hidden.size > 0
  sceneBadge.textContent = sceneStatus()
  sceneBadge.style.display = active ? 'block' : 'none'
  const enable = (id: string, on: boolean) => {
    const b = document.getElementById(id) as HTMLButtonElement | null
    if (b) b.disabled = !on
  }
  enable('sc-pin', selected !== null)
  enable('sc-hide', selected !== null)
  enable('sc-clear', scene.scene.size > 0 || scene.highlighted.size > 0)
  enable('sc-undo', scene.canUndo)
  enable('sc-unhide', scene.hidden.size > 0)
  enable('sc-frame', scene.scene.size > 0)
}

/* ---- phrases / perspectives ---- */

const LS = {
  perspectives: 'reflex.spike.perspectives.v1',
  phrases: 'reflex.spike.phrases.v1',
} as const

interface Phrase {
  id: string
  label: string
  query: string
  params?: Record<string, string>
}
interface Perspective {
  name: string
  artifactId?: string
  state: {
    groups: string[]
    relTypes: string[]
    colorBy: string | null
    sizeBy: string | null
    metric: string | null
    range: [number, number] | null
    showHulls: boolean
    hubEdgesOnly: boolean
    showShelf: boolean
  }
  phrases?: Phrase[]
}

const DEFAULT_PHRASES: Phrase[] = [
  {
    id: 'callers',
    label: 'Callers of $fn',
    query:
      'MATCH (c)-[:CALLS]->(f:Function) WHERE f.name CONTAINS $fn ' +
      'OR f.qualified_name CONTAINS $fn RETURN c, f LIMIT 100',
  },
  {
    id: 'callees',
    label: 'Callees of $fn',
    query:
      'MATCH (f:Function)-[:CALLS]->(c) WHERE f.name CONTAINS $fn ' +
      'OR f.qualified_name CONTAINS $fn RETURN f, c LIMIT 100',
  },
  {
    id: 'path',
    label: 'Path $a to $b',
    query:
      'MATCH p = shortestPath((a)-[*..6]-(b)) WHERE a.name = $a ' +
      'AND b.name = $b RETURN p LIMIT 1',
  },
  {
    id: 'census',
    label: 'Label census',
    query:
      'MATCH (n) UNWIND labels(n) AS l RETURN l, count(*) AS nodes ' +
      'ORDER BY nodes DESC',
  },
  {
    id: 'importers',
    label: 'Importers of $path',
    query:
      'MATCH (a)-[:IMPORTS]->(b) WHERE b.path CONTAINS $path ' +
      'RETURN a.path AS importer, b.path AS module LIMIT 50',
  },
]

let phrases = lsGet<Phrase[] | null>(LS.phrases, null) ?? DEFAULT_PHRASES
let perspectives = lsGet<Perspective[]>(LS.perspectives, [])

function loadPhrase(p: Phrase) {
  const api = deps.drawerApi()
  api.applyEntry({ query: p.query, params: { ...(p.params ?? {}) } })
  void api.run()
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
    relTypes: new Set(
      p.state.relTypes.filter((r) => RELTYPES.includes(r)),
    ),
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
    phrases = p.phrases.map((x) => ({ ...x }))
    lsSet(LS.phrases, phrases)
  }
  scene.clear() // transient scene state resets on perspective switch
  syncPanel()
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
      if (!Array.isArray(incoming)) throw new Error('not a perspective list')
      const byName = new Map(perspectives.map((p) => [p.name, p]))
      for (const p of incoming) if (p?.name) byName.set(p.name, p)
      perspectives = [...byName.values()]
      lsSet(LS.perspectives, perspectives)
      syncPanel()
    } catch (e) {
      cyNote.textContent = `import failed: ${describeErr(e)}`
    }
  })
}

/* ---- widget helpers ---- */

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  attrs: Record<string, string> = {},
  text?: string,
): HTMLElementTagNameMap[K] {
  const e = document.createElement(tag)
  for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v)
  if (text !== undefined) e.textContent = text
  return e
}

function checkbox(
  label: string,
  checked: boolean,
  onChange: (v: boolean) => void,
): HTMLLabelElement {
  const l = el('label', { class: 'chk' })
  const c = el('input', { type: 'checkbox' }) as HTMLInputElement
  c.checked = checked
  c.addEventListener('change', () => onChange(c.checked))
  l.append(c, document.createTextNode(label))
  return l
}

function section(title: string): HTMLElement {
  const d = el('details') as HTMLDetailsElement
  d.open = true
  d.append(el('summary', {}, title))
  return d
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
      relTypes: new Set([
        'CALLS',
        'CALLS_EXTERNAL',
        'INHERITS',
        'INSTANTIATES',
        'OVERRIDES',
      ]),
    })
  },
  Symbols: () => {
    setFilterState({
      groups: new Set(['Function', 'Class', 'ExternalFunction', 'ExternalClass']),
      relTypes: new Set(RELTYPES),
    })
  },
}

export function renderPanel() {
  if (!panel) return
  panel.innerHTML = ''

  const pages = el('div', { class: 'pages' })
  for (const [href, label, active] of [
    ['/', 'sigma', false],
    ['/spike.html', 'deckgl', true],
  ] as const) {
    const a = el('a', {
      class: `page${active ? ' active' : ''}`,
      href,
    })
    a.textContent = label
    pages.append(a)
  }
  panel.append(pages)

  const svcRow = el('div', { class: `svcrow ${svcState}`, id: 'svcrow' })
  svcRow.textContent = svcText()
  panel.append(svcRow)
  const expand = document.createElement('button')
  expand.id = 'expand-neighbors'
  expand.type = 'button'
  expand.textContent = 'Expand neighbors'
  expand.addEventListener('click', () => void expandNeighbors())
  panel.append(expand)
  updateExpandButton()

  const p = section('Perspective')
  const presetRow = el('div')
  for (const name of Object.keys(PRESETS)) {
    const b = el('button', {}, name)
    b.style.cssText =
      'margin:2px;padding:2px 8px;font:11px monospace;cursor:pointer'
    b.addEventListener('click', () => {
      PRESETS[name]()
      syncPanel()
      rebuild()
    })
    presetRow.append(b)
  }
  p.append(presetRow)

  const gWrap = el('div')
  gWrap.style.cssText = 'font:11px monospace'
  for (const g of GROUPS) {
    // legend row: swatch + name + count, doubles as the group filter
    const l = el('label', { class: 'lg' })
    const c = el('input', { type: 'checkbox' }) as HTMLInputElement
    c.checked = filters.groups.has(g)
    c.addEventListener('change', () => {
      toggleGroup(g, c.checked)
      rebuild()
    })
    const d = el('span', { class: 'dot' })
    d.style.background = GROUP_COLOR.get(g) ?? '#888'
    const nm = el('span', {}, g)
    const cnt = el('span', { class: 'cnt' }, ` ${GROUP_COUNT.get(g) ?? 0}`)
    l.append(c, d, nm, cnt)
    gWrap.append(l)
  }
  p.append(el('div', { style: 'margin-top:4px;color:#8a93a3' }, 'node groups'))
  p.append(gWrap)

  const rWrap = el('div')
  rWrap.style.cssText = 'columns:2;font:11px monospace;max-height:140px;overflow:auto'
  for (const r of RELTYPES) {
    rWrap.append(
      checkbox(r, filters.relTypes.has(r), (v) => {
        toggleRelType(r, v)
        rebuild()
      }),
    )
  }
  p.append(el('div', { style: 'margin-top:4px;color:#8a93a3' }, 'edge types'))
  p.append(rWrap)

  p.append(
    checkbox('community hulls', showHulls, (v) => {
      setDisplay({ showHulls: v })
      rebuild()
    }),
  )
  p.append(
    checkbox('hub edges only', hubEdgesOnly, (v) => {
      setDisplay({ hubEdgesOnly: v })
      rebuild()
    }),
  )
  p.append(
    checkbox('external shelf', showShelf, (v) => {
      setDisplay({ showShelf: v })
      rebuild()
    }),
  )
  panel.append(p)

  const s = section('Style')
  const mkSelect = (
    label: string,
    value: string | null,
    options: (string | null)[],
    onPick: (v: string | null) => void,
  ) => {
    const row = el('label', { style: 'display:block;font:11px monospace;margin:3px 0' })
    row.append(document.createTextNode(label + ' '))
    const sel = el('select') as HTMLSelectElement
    for (const o of options) {
      const opt = el('option', {}, o ?? '(authored)') as HTMLOptionElement
      opt.value = o ?? ''
      sel.append(opt)
    }
    sel.value = value ?? ''
    sel.addEventListener('change', () => onPick(sel.value || null))
    row.append(sel)
    return row
  }
  s.append(
    mkSelect('color by', filters.colorBy, [null, ...METRICS], (v) => {
      setFilterState({ colorBy: v })
      rebuild()
    }),
  )
  s.append(
    mkSelect('size by', filters.sizeBy, [null, ...METRICS], (v) => {
      setFilterState({ sizeBy: v })
      rebuild()
    }),
  )
  panel.append(s)

  const sl = section('Slicer')
  const mrow = el('label', { style: 'display:block;font:11px monospace;margin:3px 0' })
  mrow.append(document.createTextNode('metric '))
  const msel = el('select') as HTMLSelectElement
  const none = el('option', {}, '(off)') as HTMLOptionElement
  none.value = ''
  msel.append(none)
  for (const m of METRICS) {
    const o = el('option', {}, m) as HTMLOptionElement
    o.value = m
    msel.append(o)
  }
  msel.value = filters.metric ?? ''
  msel.addEventListener('change', () => {
    const metric = msel.value || null
    const st = metric ? metricStats(metric) : null
    setFilterState({ metric, range: st ? [st.min, st.max] : null })
    syncPanel()
    rebuild()
  })
  mrow.append(msel)
  sl.append(mrow)

  if (filters.metric && filters.range) {
    const st = metricStats(filters.metric)
    const lo = el('input', {
      type: 'range',
      min: String(st.min),
      max: String(st.max),
      step: 'any',
      value: String(filters.range[0]),
      style: 'width:100%',
    }) as HTMLInputElement
    const hi = el('input', {
      type: 'range',
      min: String(st.min),
      max: String(st.max),
      step: 'any',
      value: String(filters.range[1]),
      style: 'width:100%',
    }) as HTMLInputElement
    const lbl = el('div', { style: 'font:10px monospace;color:#8a93a3' })
    const upd = () => {
      setRange([
        Math.min(Number(lo.value), Number(hi.value)),
        Math.max(Number(lo.value), Number(hi.value)),
      ])
      lbl.textContent = `${filters.range![0].toPrecision(3)} … ${filters.range![1].toPrecision(3)}`
      rebuild()
    }
    lo.addEventListener('input', upd)
    hi.addEventListener('input', upd)
    lbl.textContent = `${filters.range[0].toPrecision(3)} … ${filters.range[1].toPrecision(3)}`
    sl.append(lbl, lo, hi)

    // Bloom-style histogram: distribution of the metric over visible nodes,
    // with in-range bins highlighted.
    const BINS = 28
    const counts = new Array<number>(BINS).fill(0)
    for (let i = 0; i < N; i++) {
      if (!nodeVisible(i)) continue
      const v = metricValue(i, filters.metric)
      if (v === null) continue
      const b = Math.min(
        BINS - 1,
        Math.floor(((v - st.min) / (st.max - st.min)) * BINS),
      )
      counts[b]++
    }
    const maxc = Math.max(...counts, 1)
    const hist = el('div', { class: 'hist' })
    const [r0, r1] = filters.range
    for (let b = 0; b < BINS; b++) {
      const loV = st.min + ((st.max - st.min) * b) / BINS
      const hiV = st.min + ((st.max - st.min) * (b + 1)) / BINS
      const bar = el('i') as HTMLElement
      bar.style.height = `${Math.max(4, (counts[b] / maxc) * 100)}%`
      if (hiV >= r0 && loV <= r1) bar.className = 'in'
      hist.append(bar)
    }
    sl.append(hist)
  }
  panel.append(sl)

  const sc = section('Scene')
  sc.append(
    el('div', {
      id: 'sc-status',
      style: 'color:#8a93a3;font:10px monospace;margin-bottom:3px',
    }, sceneStatus()),
  )
  const scRow = el('div', { style: 'display:flex;flex-wrap:wrap;gap:3px' })
  const mkSceneBtn = (id: string, label: string, title: string) => {
    const b = el('button', { id, type: 'button', title }, label)
    b.style.cssText = 'padding:2px 7px;font:10px monospace;cursor:pointer'
    b.addEventListener('click', () => sceneAction(id.slice(3)))
    scRow.append(b)
  }
  mkSceneBtn('sc-pin', 'pin', 'pin selected (survives Replace)')
  mkSceneBtn('sc-hide', 'hide', 'hide selected from view + scene')
  mkSceneBtn('sc-clear', 'clear', 'clear scene + highlight')
  mkSceneBtn('sc-undo', 'undo', 'undo last scene change')
  mkSceneBtn('sc-unhide', 'unhide', 'unhide all hidden nodes')
  mkSceneBtn('sc-frame', 'frame', 'frame camera on scene')
  sc.append(scRow)
  const iso = checkbox(' isolate scene', isolateScene, (v) => {
    setDisplay({ isolateScene: v })
    rebuild()
    syncSceneUI()
  })
  iso.style.cssText = 'margin-top:4px;color:#8a93a3;cursor:pointer'
  sc.append(iso)
  panel.append(sc)

  const ph = section('Search phrases')
  ph.append(
    el('div', { style: 'color:#6d7889;font:10px monospace;margin-bottom:3px' },
      'parameterized cypher templates — click to run'),
  )
  for (const p of phrases) {
    const b = el('button', { type: 'button' }, p.label)
    b.style.cssText =
      'display:block;width:100%;text-align:left;margin:2px 0;padding:3px 7px;' +
      'font:10px monospace;cursor:pointer;background:#1a2230;color:#cfd8e3;' +
      'border:1px solid #3a4356;border-radius:4px'
    b.addEventListener('click', () => loadPhrase(p))
    ph.append(b)
  }
  panel.append(ph)

  const pv = section('Perspectives')
  const pvRow = el('div', { style: 'display:flex;gap:3px;margin-bottom:4px' })
  const pvName = el('input', {
    id: 'pv-name',
    placeholder: 'name',
    style: 'flex:1;min-width:0;background:#14181f;color:#e6ebf2;' +
      'border:1px solid #3a4356;border-radius:4px;font:10px monospace;padding:2px 5px',
  }) as HTMLInputElement
  const pvSave = el('button', { type: 'button' }, 'save')
  pvSave.style.cssText = 'padding:2px 8px;font:10px monospace;cursor:pointer'
  pvSave.addEventListener('click', () => {
    const name = pvName.value.trim()
    if (!name) return
    perspectives = perspectives.filter((p) => p.name !== name)
    perspectives.push(capturePerspective(name))
    lsSet(LS.perspectives, perspectives)
    pvName.value = ''
    syncPanel()
  })
  pvRow.append(pvName, pvSave)
  pv.append(pvRow)
  for (const p of perspectives) {
    const row = el('div', { style: 'display:flex;gap:3px;align-items:center;margin:2px 0' })
    const apply = el('button', { type: 'button' }, p.name)
    apply.style.cssText =
      'flex:1;text-align:left;padding:2px 7px;font:10px monospace;cursor:pointer;' +
      'background:#1a2230;color:#cfd8e3;border:1px solid #3a4356;border-radius:4px'
    apply.title = `artifact ${p.artifactId?.slice(0, 12) ?? '?'} — applies style + phrases, resets scene`
    apply.addEventListener('click', () => applyPerspective(p))
    const del = el('button', { type: 'button' }, '×')
    del.style.cssText = 'padding:0 6px;font:10px monospace;cursor:pointer'
    del.addEventListener('click', () => {
      perspectives = perspectives.filter((x) => x.name !== p.name)
      lsSet(LS.perspectives, perspectives)
      syncPanel()
    })
    row.append(apply, del)
    pv.append(row)
  }
  const pvIo = el('div', { style: 'display:flex;gap:4px;margin-top:4px' })
  const exp = el('button', { type: 'button' }, 'export')
  exp.style.cssText = 'padding:2px 8px;font:10px monospace;cursor:pointer'
  exp.addEventListener('click', exportPerspectives)
  const imp = el('button', { type: 'button' }, 'import')
  imp.style.cssText = 'padding:2px 8px;font:10px monospace;cursor:pointer'
  imp.addEventListener('click', () => {
    const inp = document.createElement('input')
    inp.type = 'file'
    inp.accept = '.json,application/json'
    inp.addEventListener('change', () => {
      const f = inp.files?.[0]
      if (f) importPerspectives(f)
    })
    inp.click()
  })
  pvIo.append(exp, imp)
  pv.append(pvIo)
  panel.append(pv)

  syncSceneUI()
}

// re-render panel checkboxes without rebuilding graph
export function syncPanel() {
  renderPanel()
}
