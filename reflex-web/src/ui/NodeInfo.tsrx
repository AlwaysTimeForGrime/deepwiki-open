/* NodeInfo — the #info inspector panel, derived entirely from store
 * state (cohort wins over selection, matching the old last-writer
 * order since selectNode clears the cohort). The selected-node view is
 * a mini IDE inspector: quick actions, directional neighbor jump list,
 * and the active path breadcrumb. */

import { useMemo, useState, useSyncExternalStore, type ReactNode } from 'react'

import { byIndex, deg } from '../data/graph'
import { getSnapshot, subscribe } from '../core/state'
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

function NeighborGroup(props: {
  title: string
  items: NeighborRef[]
}) {
  const [open, setOpen] = useState(false)
  const { items } = props
  if (!items.length) return null
  const shown = open ? items : items.slice(0, NB_CAP)
  return (
    <div className="ni-grp">
      <div className="ni-grp-title">
        {props.title} ({items.length})
        {items.length > NB_CAP && (
          <button
            type="button"
            className="ni-more"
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
          className="ni-nb"
          title={`${nb.rel} · #${nb.id} — click to focus`}
          onClick={() => focusNode(nb.id)}
        >
          <span className="ni-nb-label">{nb.label}</span>
          <span className="ni-nb-rel">{nb.rel}</span>
        </button>
      ))}
    </div>
  )
}

export function NodeInfo() {
  const snap = useSyncExternalStore(subscribe, getSnapshot)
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
    [id, snap.version],
  )
  const pathIds = id !== null ? currentPathIds() : null

  const btn = (
    label: string,
    title: string,
    run: () => void,
    disabled = false,
  ) => (
    <button
      key={label}
      type="button"
      className="ni-btn"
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
        <div className="ni-head">
          {snap.cohort.size} nodes in cohort
        </div>
        <div className="ni-meta">
          {[...snap.cohort].map((cid) => `#${cid}`).join(' ')}
        </div>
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
      .flatMap((l) =>
        [...l.matchAll(/([A-Za-z_]\w*)=([^\s]+)/g)].map(
          (m) => [m[1], m[2]] as const,
        ),
      )
    body = (
      <>
        <div className="ni-head">
          <span className="ni-title" title={n.nodeKey ?? ''}>
            {n.label}
          </span>
          <span className="ni-id">#{id}</span>
        </div>
        <div className="ni-meta">
          <div className="ni-mhead">{infoHead}</div>
          {infoMetrics.length > 0 && (
            <div className="ni-metrics">
              {infoMetrics.map(([k, v]) => (
                <span key={k} className="ni-m">
                  <span className="k">{k}</span>
                  <span className="v">{v}</span>
                </span>
              ))}
            </div>
          )}
        </div>
        {loc?.path && (
          <div className="ni-loc" title={loc.path}>
            {loc.path}
            {loc.line !== undefined && (
              <span className="ni-loc-suf">{'\u2060'}:{loc.line}</span>
            )}
          </div>
        )}
        <div className="ni-actions">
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
          {btn('Frame', 'frame selected + neighbors', () =>
            frameSelection(),
          )}
          {btn('Isolate', 'highlight node + 1-hop', () =>
            sceneAction('isolate'),
          )}
          {btn('Hide', 'hide node from view + scene', () =>
            sceneAction('hide'),
          )}
          {(snap.scene.scene.size > 0 ||
            snap.scene.highlighted.size > 0) &&
            btn('Reset scene', 'clear scene + highlight', () =>
              sceneAction('clear'),
            )}
          {btn('Copy ID', 'copy node id + key', () =>
            copyText(`#${id}${n.nodeKey ? ` ${n.nodeKey}` : ''}`, () =>
              flash('Copy ID'),
            ),
          )}
          {btn('Copy JSON', 'copy node properties', () =>
            copyText(nodeJson(id), () => flash('Copy JSON')),
          )}
          {btn('Copy Cypher', 'copy MATCH query for this node', () =>
            copyText(nodeCypher(id), () => flash('Copy Cypher')),
          )}
          {loc?.path && (
            <a
              className="ni-btn ni-link"
              title={`open ${loc.path}${loc.line ? `:${loc.line}` : ''}`}
              href={`vscode://file/${loc.path}${loc.line ? `:${loc.line}` : ''}`}
            >
              Editor
            </a>
          )}
        </div>
        <NeighborGroup title="In" items={neighbors.into} />
        <NeighborGroup title="Out" items={neighbors.out} />
        {pathIds && pathIds.length > 1 && (
          <div className="ni-path">
            Path · {pathIds.length - 1} hops
            <div className="ni-path-chain">
              {pathIds
                .map((pid) => byIndex.get(pid)?.label ?? `#${pid}`)
                .join(' → ')}
            </div>
          </div>
        )}
        <div className="ni-hint">{neighborText(id)}</div>
      </>
    )
  }

  return (
    /* .on lets CSS dock #workspace left of the inspector via :has() —
       display stays inline so nothing else has to know about it */
    <div
      id="info"
      className={body ? 'on' : undefined}
      style={{ display: body ? 'block' : 'none' }}
    >
      {body}
    </div>
  )
}
