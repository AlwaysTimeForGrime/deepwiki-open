/* NodeInfo — the #info inspector panel, derived entirely from store
 * state (cohort wins over selection, matching the old last-writer
 * order since selectNode clears the cohort). The selected-node view is
 * a mini IDE inspector: quick actions, directional neighbor jump list,
 * and the active path breadcrumb. */

import { useMemo, useState, type ReactNode } from 'react'
import { useStore } from 'zustand'

import { byIndex, deg } from '../data/graph'
import { openInIde, resolveIdeBridgeUrl, vscodeUriFor } from '../data/ideBridge'
import { scene, uiStore } from '../core/state'
import {
  inOutNeighbors,
  nodeInfo,
  nodeLocation,
  neighborText,
  type NeighborRef,
} from '../data/nodeInfo'
import {
  currentPathIds,
  expandNeighbors,
  focusNode,
  frameSelection,
  sceneAction,
} from '../render/explore'

const NB_CAP = 15

function copyText(text: string, flash: () => void) {
  void navigator.clipboard
    .writeText(text)
    .catch(() => {})
    .finally(flash)
}

function nodeJson(id: number): string {
  const n = byIndex.get(id)
  if (!n) return '{}'
  const { x: _x, y: _y, size: _s, color: _c, ...props } = n
  return JSON.stringify(props, null, 2)
}

function nodeCypher(id: number): string {
  const n = byIndex.get(id)
  const key = n?.nodeKey
  if (!key) return `MATCH (n) RETURN n LIMIT 1`
  try {
    const parts = JSON.parse(key) as unknown[]
    const labels = Array.isArray(parts[0]) ? (parts[0] as string[]) : []
    const name = typeof parts[1] === 'string' ? parts[1] : null
    const path = typeof parts[2] === 'string' ? parts[2] : null
    const label = labels[0] ? `:${labels[0]}` : ''
    const esc = (s: string) => s.replace(/\\/g, '\\\\').replace(/"/g, '\\"')
    const conds = [
      name !== null ? `n.name = "${esc(name)}"` : null,
      path !== null ? `n.path = "${esc(path)}"` : null,
    ].filter(Boolean)
    return conds.length
      ? `MATCH (n${label}) WHERE ${conds.join(' AND ')} RETURN n`
      : `MATCH (n${label}) RETURN n LIMIT 1`
  } catch {
    return `MATCH (n) RETURN n LIMIT 1`
  }
}

function NeighborGroup(props: { title: string; items: NeighborRef[] }) {
  const [open, setOpen] = useState(false)
  const { items } = props
  if (!items.length) return null
  const shown = open ? items : items.slice(0, NB_CAP)
  return (
    <div className="ni-grp mt-1.5">
      <div className="ni-grp-title mb-0.5 text-[10px] font-bold tracking-[0.06em] text-muted uppercase">
        {props.title} ({items.length})
        {items.length > NB_CAP && (
          <button
            type="button"
            className="ni-more ml-1.5 cursor-pointer border-0 bg-transparent p-0 text-[10px] leading-[normal] text-brand"
            onClick={() => setOpen((o) => !o)}
          >
            {open ? 'less' : `+${items.length - NB_CAP} more`}
          </button>
        )}
      </div>
      {shown.map((nb) => (
        <button
          key={nb.id}
          type="button"
          className="ni-nb flex w-full cursor-pointer justify-between gap-2 rounded border-0 bg-transparent px-[5px] py-0.5 text-left text-[11px] leading-[normal] text-ink hover:bg-control-hover"
          title={`${nb.rel} · #${nb.id} — click to focus`}
          onClick={() => focusNode(nb.id)}
        >
          <span className="ni-nb-label min-w-0 flex-1 overflow-hidden text-ellipsis whitespace-nowrap">
            {nb.label}
          </span>
          <span className="ni-nb-rel max-w-[55%] min-w-0 flex-[0_1_auto] text-right text-[9px] leading-[normal] text-body [overflow-wrap:anywhere] [font-family:monospace]">
            {nb.rel}
          </span>
        </button>
      ))}
    </div>
  )
}

export function NodeInfo() {
  const snap = useStore(uiStore)
  const [copied, setCopied] = useState('')
  const flash = (what: string) => {
    setCopied(what)
    window.setTimeout(() => setCopied(''), 1200)
  }

  const id = snap.selected
  const n = id !== null ? byIndex.get(id) : undefined
  const loc = n ? nodeLocation(n) : null
  const neighbors = useMemo(
    () => (id !== null ? inOutNeighbors(id) : { into: [], out: [] }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [id, snap],
  )
  const pathIds = id !== null ? currentPathIds() : null

  const btn = (label: string, title: string, run: () => void, disabled = false) => (
    <button
      key={label}
      type="button"
      className="ni-btn inline-block w-full cursor-pointer rounded-[5px] border border-line bg-control px-2 py-[3px] text-center text-[10px] leading-[normal] text-body no-underline hover:bg-control-hover hover:text-ink disabled:cursor-default disabled:opacity-40 disabled:hover:bg-control disabled:hover:text-body"
      title={title}
      disabled={disabled}
      onClick={run}
    >
      {copied === label ? 'Copied ✓' : label}
    </button>
  )

  let body: ReactNode = null
  if (snap.cohort.size > 0) {
    body = (
      <>
        <div className="ni-head sticky top-[-8px] z-[1] -mx-2.5 flex items-baseline gap-2 bg-glass-opaque px-2.5 pb-1">
          {snap.cohort.size} nodes in cohort
        </div>
        <div className="ni-meta mb-1">{[...snap.cohort].map((cid) => `#${cid}`).join(' ')}</div>
      </>
    )
  } else if (id !== null && n) {
    const degN = deg[id] ?? 0
    // nodeInfo returns "head\nk=v k=v …" — split into a head line plus
    // key/value metric chips so values don't read as one raw blob
    const infoLines = nodeInfo(id, true).split('\n')
    const infoHead = infoLines[0] ?? ''
    const infoMetrics = infoLines
      .slice(1)
      .flatMap((l) => [...l.matchAll(/([A-Za-z_]\w*)=([^\s]+)/g)].map((m) => [m[1], m[2]] as const))
    body = (
      <>
        <div className="ni-head sticky top-[-8px] z-[1] -mx-2.5 flex items-baseline gap-2 bg-glass-opaque px-2.5 pb-1">
          <span className="ni-title break-all font-semibold text-ink" title={n.nodeKey ?? ''}>
            {n.label}
          </span>
          <span className="ni-id flex-none text-[10px] leading-[normal] text-muted [font-family:monospace]">
            #{id}
          </span>
        </div>
        <div className="ni-meta mb-1">
          <div className="ni-mhead mb-[3px] break-all text-[11px] leading-normal text-body [font-family:monospace]">
            {infoHead}
          </div>
          {infoMetrics.length > 0 && (
            <div className="ni-metrics grid grid-cols-2 gap-y-1 gap-x-3">
              {infoMetrics.map(([k, v]) => (
                <span
                  key={k}
                  className="ni-m flex justify-between gap-2 text-[11px] leading-[normal] text-ink [font-family:monospace]"
                >
                  <span className="text-muted">{k}</span>
                  <span className="tabular-nums">{v}</span>
                </span>
              ))}
            </div>
          )}
        </div>
        {loc?.path && (
          <div
            className="ni-loc mb-1.5 text-[10px] leading-[normal] text-muted [overflow-wrap:break-word] [font-family:monospace]"
            title={loc.path}
          >
            {loc.path}
            {loc.line !== undefined && (
              <span className="ni-loc-suf whitespace-nowrap">
                {'\u2060'}:{loc.line}
              </span>
            )}
          </div>
        )}
        <div className="ni-actions my-1.5 grid grid-cols-[repeat(auto-fill,minmax(80px,1fr))] gap-1">
          {btn(
            '1-hop',
            `expand neighbors (${degN})`,
            () => void expandNeighbors(1),
            neighbors.into.length + neighbors.out.length === 0,
          )}
          {btn(
            '2-hop',
            'expand neighbors, depth 2',
            () => void expandNeighbors(2),
            neighbors.into.length + neighbors.out.length === 0,
          )}
          {btn('Frame', 'frame selected + neighbors', () => frameSelection())}
          {btn('Isolate', 'highlight node + 1-hop', () => sceneAction('isolate'))}
          {btn('Hide', 'hide node from view + scene', () => sceneAction('hide'))}
          {(scene.scene.size > 0 || scene.highlighted.size > 0) &&
            btn('Reset scene', 'clear scene + highlight', () => sceneAction('clear'))}
          {btn('Copy ID', 'copy node id + key', () =>
            copyText(`#${id}${n.nodeKey ? ` ${n.nodeKey}` : ''}`, () => flash('Copy ID')),
          )}
          {btn('Copy JSON', 'copy node properties', () =>
            copyText(nodeJson(id), () => flash('Copy JSON')),
          )}
          {btn('Copy Cypher', 'copy MATCH query for this node', () =>
            copyText(nodeCypher(id), () => flash('Copy Cypher')),
          )}
          {loc?.path && (
            <a
              className="ni-btn ni-link inline-block w-full cursor-pointer rounded-[5px] border border-line bg-control px-2 py-[3px] text-center text-[10px] leading-[normal] text-brand no-underline hover:bg-control-hover hover:text-ink"
              title={`open ${loc.path}${loc.line ? `:${loc.line}` : ''}`}
              href={vscodeUriFor({ path: loc.path, line: loc.line })}
              onClick={(e) => {
                if (resolveIdeBridgeUrl() && loc.path) {
                  e.preventDefault()
                  void openInIde({ path: loc.path, line: loc.line })
                }
              }}
            >
              Editor
            </a>
          )}
        </div>
        <NeighborGroup title="In" items={neighbors.into} />
        <NeighborGroup title="Out" items={neighbors.out} />
        {pathIds && pathIds.length > 1 && (
          <div className="ni-path mt-1.5 border-t border-line pt-1.5 text-[11px] text-gold">
            Path · {pathIds.length - 1} hops
            <div className="ni-path-chain mt-0.5 break-all text-[10px] leading-[1.4] text-body [font-family:monospace]">
              {pathIds.map((pid) => byIndex.get(pid)?.label ?? `#${pid}`).join(' → ')}
            </div>
          </div>
        )}
        <div className="ni-hint mt-1.5 text-[10px] text-muted">{neighborText(id)}</div>
      </>
    )
  }

  return (
    /* .on lets CSS dock #workspace left of the inspector via :has() —
       display stays inline so nothing else has to know about it */
    <div id="info" className={body ? 'on' : undefined} style={{ display: body ? 'block' : 'none' }}>
      {body}
    </div>
  )
}
