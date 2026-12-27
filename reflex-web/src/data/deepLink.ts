/* Deep links — the viewer's shareable state lives in location.hash as
 * `#v1={...}` (URI-encoded JSON): filter/style state, display toggles,
 * scene sets (capped), and the last cypher query + result view.
 *
 * Writes are debounced store notifications via scheduleWrite(); the
 * query/view pair is cached by the drawer through setLinkQueryView()
 * since it isn't store state. Reads happen once at boot via applyLink().
 * The hash never reaches the server, so multi-KB payloads are fine. */

import type { ResultView } from './cypher'
import { GROUPS, RELTYPES, artifactId } from './graph'
import {
  getSnapshot,
  scene,
  setDisplay,
  setFilterState,
} from '../core/state'

export interface LinkState {
  v?: 1
  /** artifact the link was captured on — ids are meaningless elsewhere */
  a?: string
  f?: {
    g?: string[]
    r?: string[]
    cb?: string | null
    sb?: string | null
    mt?: string | null
    rg?: [number, number] | null
  }
  d?: {
    h?: boolean
    hub?: boolean
    shelf?: boolean
    iso?: boolean
    mm?: boolean
  }
  q?: string
  vw?: ResultView
  sc?: number[]
  hd?: number[]
  pn?: number[]
}

const PREFIX = '#v1='
const SCENE_CAP = 400

export function encodeLink(s: LinkState): string {
  return PREFIX + encodeURIComponent(JSON.stringify(s))
}

export function decodeLink(hash: string): LinkState | null {
  if (!hash.startsWith(PREFIX)) return null
  try {
    const s = JSON.parse(
      decodeURIComponent(hash.slice(PREFIX.length)),
    ) as LinkState
    return s && typeof s === 'object' ? s : null
  } catch {
    return null
  }
}

/* ---- write side ---- */

// query/view aren't store state — the drawer reports them here
let lastQuery = ''
let lastView: ResultView | null = null
export function setLinkQueryView(query: string, view: ResultView) {
  lastQuery = query
  lastView = view
}

let writeTimer = 0
export function scheduleWrite() {
  window.clearTimeout(writeTimer)
  writeTimer = window.setTimeout(writeNow, 400)
}

export function writeNow() {
  const snap = getSnapshot()
  const fl = snap.filters
  const s: LinkState = {
    v: 1,
    a: artifactId,
    f: {
      g: [...fl.groups].sort(),
      r: [...fl.relTypes].sort(),
      cb: fl.colorBy,
      sb: fl.sizeBy,
      mt: fl.metric,
      rg: fl.range ? ([...fl.range] as [number, number]) : null,
    },
    d: {
      h: snap.display.showHulls,
      hub: snap.display.hubEdgesOnly,
      shelf: snap.display.showShelf,
      iso: snap.display.isolateScene,
      mm: snap.display.showMinimap,
    },
  }
  if (lastQuery) s.q = lastQuery
  if (lastView) s.vw = lastView
  if (scene.scene.size > 0 && scene.scene.size <= SCENE_CAP)
    s.sc = [...scene.scene]
  if (scene.hidden.size > 0 && scene.hidden.size <= SCENE_CAP)
    s.hd = [...scene.hidden]
  if (scene.pinned.size > 0 && scene.pinned.size <= SCENE_CAP)
    s.pn = [...scene.pinned]
  const hash = encodeLink(s)
  if (location.hash !== hash) history.replaceState(null, '', hash)
}

/* ---- read side (boot) ---- */

/** Apply a decoded link to filters/display/scene. Returns the query +
 * result view to hand to the drawer, if present. */
export function applyLink(link: LinkState): {
  query?: string
  view?: ResultView
} {
  const f = link.f
  if (f) {
    // 'in' checks matter: null is a real value (authored colors, no range)
    setFilterState({
      groups: f.g
        ? new Set(f.g.filter((g) => GROUPS.includes(g)))
        : undefined,
      relTypes: f.r
        ? new Set(f.r.filter((r) => RELTYPES.includes(r)))
        : undefined,
      colorBy: 'cb' in f ? f.cb : undefined,
      sizeBy: 'sb' in f ? f.sb : undefined,
      metric: 'mt' in f ? f.mt : undefined,
      range:
        'rg' in f
          ? f.rg &&
            f.rg.length === 2 &&
            f.rg.every((n) => Number.isFinite(n))
            ? ([f.rg[0], f.rg[1]] as [number, number])
            : null
          : undefined,
    })
  }
  const d = link.d
  if (d) {
    setDisplay({
      showHulls: d.h,
      hubEdgesOnly: d.hub,
      showShelf: d.shelf,
      isolateScene: d.iso,
      showMinimap: d.mm,
    })
  }
  if (link.sc || link.hd || link.pn) {
    scene.mode = 'replace'
    if (link.sc?.length) scene.apply(link.sc)
    for (const id of link.hd ?? []) scene.hide(id)
    for (const id of link.pn ?? []) scene.pin(id)
  }
  return { query: link.q, view: link.vw }
}
