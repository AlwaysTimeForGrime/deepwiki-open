import { useEffect, useState } from 'react'
import type { Dispatch, SetStateAction } from 'react'
import { FilterPanel } from './components/FilterPanel.tsrx'
import { GraphCanvas } from './components/GraphCanvas.tsrx'
import { NodeInspector } from './components/NodeInspector.tsrx'
import { SearchBox } from './components/SearchBox.tsrx'
import type {
  GraphFile,
  SnapshotEntry,
  SnapshotManifest,
} from './graph/types'

/* Presets define which groups/types are *visible*; null = all of that kind. */
const PRESETS: Record<
  string,
  { nodes: string[] | null; edges: string[] | null }
> = {
  all: { nodes: null, edges: null },
  calls: {
    nodes: ['Function', 'Class', 'ExternalFunction', 'ExternalClass'],
    edges: ['CALLS', 'CALLS_EXTERNAL'],
  },
  semantic: {
    nodes: null,
    edges: [
      'CALLS',
      'CALLS_EXTERNAL',
      'REFERENCES',
      'REFERENCES_EXTERNAL',
      'IMPORTS',
      'INSTANTIATES',
      'INHERITS',
      'OVERRIDES',
      'RAISES',
      'EVAL_TYPE',
    ],
  },
  structure: {
    nodes: null,
    edges: ['CONTAINS', 'CHUNK_OF', 'DECLARES', 'DECORATED_BY'],
  },
  entities: {
    nodes: [
      'Function',
      'Class',
      'Variable',
      'Module',
      'File',
      'ExternalFunction',
      'ExternalClass',
    ],
    edges: null,
  },
}

const PRESET_LIST = [
  { id: 'all', label: 'all' },
  { id: 'calls', label: 'calls' },
  { id: 'semantic', label: 'semantic' },
  { id: 'structure', label: 'structure' },
  { id: 'entities', label: 'entities' },
]

const COLOR_MODES = [
  { id: 'group', label: 'group' },
  { id: 'pagerank', label: 'pagerank' },
  { id: 'dagLevel', label: 'dag level' },
  { id: 'betweenness', label: 'betweenness' },
  { id: 'louvain', label: 'louvain' },
  { id: 'leiden', label: 'leiden' },
  { id: 'inCycle', label: 'in cycle' },
  { id: 'callSites', label: 'call sites' },
  { id: 'inDegree', label: 'in degree' },
  { id: 'outDegree', label: 'out degree' },
  { id: 'core', label: 'core' },
  { id: 'harmonicCentrality', label: 'harmonic' },
]

export function App() @{
  const [snapshots, setSnapshots] = useState<SnapshotEntry[]>([])
  const [activeSnapshot, setActiveSnapshot] = useState<string | null>(null)
  const [data, setData] = useState<GraphFile | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [hiddenNodes, setHiddenNodes] = useState<ReadonlySet<string>>(new Set())
  const [hiddenEdges, setHiddenEdges] = useState<ReadonlySet<string>>(new Set())
  const [activePreset, setActivePreset] = useState<string | null>('all')
  const [selectedKey, setSelectedKey] = useState<string | null>(null)
  const [flyTo, setFlyTo] = useState<{ key: string; n: number } | null>(null)
  const [colorMode, setColorMode] = useState('group')
  const [pathEndpoints, setPathEndpoints] = useState<
    [string, string] | null
  >(null)

  /* Load the snapshot manifest, then the first snapshot's graph. */
  useEffect(() => {
    let cancelled = false
    const loadGraph = (file: string) => {
      performance.clearMarks()
      performance.clearMeasures()
      performance.mark('reflex:json-start')
      fetch(file)
        .then((r) => {
          if (!r.ok) throw new Error(`${file}: HTTP ${r.status}`)
          return r.json() as Promise<GraphFile>
        })
        .then((d) => {
          performance.mark('reflex:json-end')
          performance.measure(
            'reflex:fetch-json',
            'reflex:json-start',
            'reflex:json-end',
          )
          if (!cancelled) setData(d)
        })
        .catch((e) => {
          if (!cancelled) setError(String(e))
        })
    }

    fetch('snapshots.json')
      .then((r) => {
        if (!r.ok) throw new Error('no snapshots.json')
        return r.json() as Promise<SnapshotManifest>
      })
      .then((m) => {
        if (cancelled) return
        setSnapshots(m.snapshots)
        if (m.snapshots.length > 0) {
          setActiveSnapshot(m.snapshots[0].id)
          loadGraph(m.snapshots[0].file)
        }
      })
      .catch(() => {
        /* no manifest — fall back to a single graph.json export */
        loadGraph('graph.json')
      })
    return () => {
      cancelled = true
    }
  }, [])

  const switchSnapshot = (id: string) => {
    const entry = snapshots.find((s) => s.id === id)
    if (!entry || id === activeSnapshot) return
    setActiveSnapshot(id)
    setData(null)
    setSelectedKey(null)
    setPathEndpoints(null)
    performance.clearMarks()
    performance.clearMeasures()
    performance.mark('reflex:json-start')
    fetch(entry.file)
      .then((r) => {
        if (!r.ok) throw new Error(`${entry.file}: HTTP ${r.status}`)
        return r.json() as Promise<GraphFile>
      })
      .then((d) => {
        performance.mark('reflex:json-end')
        performance.measure(
          'reflex:fetch-json',
          'reflex:json-start',
          'reflex:json-end',
        )
        setData(d)
      })
      .catch((e) => setError(String(e)))
  }

  const nodeGroups = data
    ? [...new Set(data.nodes.map((n) => n.group))].sort()
    : []
  const edgeTypes = data
    ? [...new Set(data.edges.map((e) => e.relType))].sort()
    : []
  const nodeColors = data
    ? Object.fromEntries(
        data.nodes.map((n) => [n.group, n.color] as const),
      )
    : {}
  const edgeColors = data
    ? Object.fromEntries(
        data.edges.map((e) => [e.relType, e.color] as const),
      )
    : {}

  const nodeLabel = (key: string | null) => {
    if (!data || key === null) return ''
    return data.nodes.find((n) => n.key === key)?.label ?? key
  }

  const selectedNode =
    data && selectedKey !== null
      ? (data.nodes.find((n) => n.key === selectedKey) ?? null)
      : null

  const toggle = (
    setter: Dispatch<SetStateAction<ReadonlySet<string>>>,
    value: string,
  ) => {
    setActivePreset(null)
    setter((prev) => {
      const next = new Set(prev)
      if (next.has(value)) next.delete(value)
      else next.add(value)
      return next
    })
  }

  const handleSelect = (key: string | null) => {
    setPathEndpoints(null)
    setSelectedKey((prev) => (prev === key ? null : key))
  }

  const handlePick = (key: string) => {
    setPathEndpoints(null)
    setSelectedKey(key)
    setFlyTo({ key, n: Date.now() })
  }

  const handlePathRequest = (from: string, to: string) => {
    setSelectedKey(to)
    setPathEndpoints([from, to])
  }

  const applyPreset = (id: string) => {
    const p = PRESETS[id]
    if (!p) return
    const { nodes: visNodes, edges: visEdges } = p
    setHiddenNodes(
      visNodes === null
        ? new Set()
        : new Set(nodeGroups.filter((g) => !visNodes.includes(g))),
    )
    setHiddenEdges(
      visEdges === null
        ? new Set()
        : new Set(edgeTypes.filter((t) => !visEdges.includes(t))),
    )
    setActivePreset(id)
  }

  const showAll = () => {
    setHiddenNodes(new Set())
    setHiddenEdges(new Set())
    setActivePreset('all')
  }
  const showNone = () => {
    setHiddenNodes(new Set(nodeGroups))
    setHiddenEdges(new Set(edgeTypes))
    setActivePreset(null)
  }

  <>
    <style>
      .app {
        display: flex;
        flex-direction: column;
        height: 100vh;
        background: #111;
        color: #ddd;
        font-family: monospace;
      }
      .status {
        margin: auto;
        color: #999;
        padding: 2em;
        text-align: center;
        white-space: pre-wrap;
      }
      .path-chip {
        position: absolute;
        top: 44px;
        left: 50%;
        transform: translateX(-50%);
        display: flex;
        align-items: center;
        gap: 6px;
        background: #1c1c1cd9;
        border: 1px solid #4a6fa5;
        border-radius: 10px;
        color: #ddd;
        font: 10px monospace;
        padding: 3px 10px;
        z-index: 20;
        max-width: 70vw;
        overflow: hidden;
        white-space: nowrap;
        text-overflow: ellipsis;
      }
      .path-chip button {
        background: none;
        border: none;
        color: #888;
        cursor: pointer;
        font-size: 12px;
        padding: 0 2px;
      }
      .path-chip button:hover {
        color: #fff;
      }
    </style>
    <div className="app">
      @if (error) {
        <div className="status">error: {error}</div>
      } @else {
        @if (data === null) {
          <div className="status">loading graph…</div>
        } @else {
          <>
            <GraphCanvas
              data={data}
              hiddenGroups={hiddenNodes}
              hiddenEdgeTypes={hiddenEdges}
              selectedKey={selectedKey}
              onSelect={handleSelect}
              onPathRequest={handlePathRequest}
              flyTo={flyTo}
              colorMode={colorMode}
              pathEndpoints={pathEndpoints}
            />
            <SearchBox nodes={data.nodes} onPick={handlePick} />
            <FilterPanel
              nodeGroups={nodeGroups}
              edgeTypes={edgeTypes}
              nodeColors={nodeColors}
              edgeColors={edgeColors}
              hiddenNodes={hiddenNodes}
              hiddenEdges={hiddenEdges}
              presets={PRESET_LIST}
              activePreset={activePreset}
              onPreset={applyPreset}
              onToggleNode={(g) => toggle(setHiddenNodes, g)}
              onToggleEdge={(t) => toggle(setHiddenEdges, t)}
              onAll={showAll}
              onNone={showNone}
              colorModes={COLOR_MODES}
              colorMode={colorMode}
              onColorMode={setColorMode}
              snapshots={snapshots.map((s) => ({
                id: s.id,
                label: `${s.id} (${s.meta.nodeCount}n)`,
              }))}
              activeSnapshot={activeSnapshot}
              onSnapshot={switchSnapshot}
            />
            @if (pathEndpoints) {
              <div className="path-chip">
                path: {nodeLabel(pathEndpoints[0])} →{' '}
                {nodeLabel(pathEndpoints[1])}
                <button
                  aria-label="clear path highlight"
                  onClick={() => setPathEndpoints(null)}
                >
                  ×
                </button>
              </div>
            }
            <NodeInspector
              node={selectedNode}
              onClose={() => setSelectedKey(null)}
            />
          </>
        }
      }
    </div>
  </>
}
