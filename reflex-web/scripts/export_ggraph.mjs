// Export public/graph.json -> public/graph.ggraph for @lodge-labs/gpu-graph.
// Node keys are contiguous "0".."n-1", so ids == node indices.
import { readFileSync, writeFileSync } from 'node:fs'
import { encodeGraph } from '@lodge-labs/gpu-graph'

const input = process.argv[2] ?? 'public/graph.json'
const output = process.argv[3] ?? 'public/graph.ggraph'

const data = JSON.parse(readFileSync(input, 'utf8'))
const nodes = data.nodes
const edges = data.edges
const n = nodes.length

const ids = new Uint32Array(n)
const positions = new Float32Array(2 * n)
const radii = new Float32Array(n)
const colors = new Uint8Array(4 * n)
const labels = new Array(n)

const degree = new Uint32Array(n)
const edgePairs = new Uint32Array(2 * edges.length)

for (let i = 0; i < n; i++) {
  const node = nodes[i]
  ids[i] = i
  positions[2 * i] = node.x
  positions[2 * i + 1] = node.y
  radii[i] = node.size * 4 // world-space radius; sigma 'size' is screen-ish
  const hex = node.color ?? '#888888'
  colors[4 * i] = parseInt(hex.slice(1, 3), 16)
  colors[4 * i + 1] = parseInt(hex.slice(3, 5), 16)
  colors[4 * i + 2] = parseInt(hex.slice(5, 7), 16)
  colors[4 * i + 3] = 255
  labels[i] = node.label ?? null
}

for (let i = 0; i < edges.length; i++) {
  const e = edges[i]
  const s = Number(e.source)
  const t = Number(e.target)
  edgePairs[2 * i] = s
  edgePairs[2 * i + 1] = t
  degree[s]++
  degree[t]++
}

// lodRank: 0 = most important. Rank by descending degree (ties by index).
const order = Array.from({ length: n }, (_, i) => i).sort(
  (a, b) => degree[b] - degree[a] || a - b,
)
const lodRank = new Uint32Array(n)
for (let rank = 0; rank < n; rank++) lodRank[order[rank]] = rank

const bytes = encodeGraph({
  nodeCount: n,
  ids,
  positions,
  lodRank,
  radii,
  colors,
  labels,
  edgeCount: edges.length,
  edges: edgePairs,
})

writeFileSync(output, bytes)
console.log(
  `wrote ${output}: ${n} nodes, ${edges.length} edges, ${(bytes.byteLength / 1e6).toFixed(2)} MB`,
)
