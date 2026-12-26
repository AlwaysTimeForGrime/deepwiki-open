# gpu-graph

[![npm](https://img.shields.io/npm/v/@lodge-labs/gpu-graph)](https://www.npmjs.com/package/@lodge-labs/gpu-graph)
[![ci](https://github.com/lodge-data/gpu-graph/actions/workflows/ci.yml/badge.svg)](https://github.com/lodge-data/gpu-graph/actions/workflows/ci.yml)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

Draw and explore million-node graphs in the browser at full frame rate.

[![The quantum exposure map: 915,530 npm and PyPI packages drawn with gpu-graph, zoomed and searched](docs/quantum-map.webp)](https://quantum.lodgelabs.ai)

**See it live:** the [quantum exposure map](https://quantum.lodgelabs.ai) draws
915,530 npm and PyPI packages and the dependency paths from each one to RSA or
elliptic-curve code. Search a package such as
[`request`](https://quantum.lodgelabs.ai/npm/request) and it streams in only the
part of the graph you are looking at. It runs on a phone. Its source is in
[`examples/quantum-exposure`](examples/quantum-exposure).

gpu-graph is a WebGL graph visualization library for large networks, built on
deck.gl. It does three things:

1. **Typed-array rendering.** Nodes, edges and labels go to the GPU as flat
   `Float32Array` and `Uint8Array` columns. There is no object per node, so a
   frame costs the same whether the arrays came from a file, a worker or a
   server.
2. **Viewport streaming.** The browser never has to hold the whole graph. As
   the camera moves, the renderer asks a data source for the most important
   nodes inside the visible area, up to a budget, and the edges among them.
   Importance is one global rank computed with the layout, so a hub that is
   visible in one window stays visible in the next one.
3. **Layout precompute.** A multilevel force layout runs once, ahead of time,
   in Node. It writes positions and ranks to a compact binary file (`.ggraph`)
   that the browser loads without parsing.

It is used in production by [Lodge](https://lodgelabs.ai), where it draws
operational knowledge graphs of hundreds of thousands of records streamed from
Postgres.

## Why

Most graph libraries keep every node as an object in the browser and lay the
graph out there. That is the right design up to tens of thousands of nodes.
Past that, the browser runs out of time on layout and out of memory on
objects, long before the GPU runs out of room to draw.

gpu-graph splits the work the other way. Layout happens once, ahead of time.
The browser draws only the part of the graph that fits on screen, picked by a
rank that is the same everywhere, so zooming feels continuous and a graph of
any size costs about the same per frame. The source of that window can be a
file in memory or a query against your own database.

![A close view of the quantum exposure map: package hubs such as ethers, zod and @noble/curves with the lines to their dependents](docs/screenshot.png)

*The packages around `ethers`, `zod` and `@noble/curves` in the quantum exposure map, drawn with `glow: true`.*

## Install

```bash
npm install @lodge-labs/gpu-graph @deck.gl/core @deck.gl/layers
```

`@deck.gl/core` and `@deck.gl/layers` 9.3 or newer are peer dependencies, and
so is `@luma.gl/engine`, which `@deck.gl/core` already brings in. The package
ships ES modules with TypeScript types. The layout command needs
Node 22.6 or newer.

## Quickstart

Make a Vite app, add the package and lay out a 200,000-node test graph into
its `public/` folder:

```bash
npm create vite@9.4.0 my-graph -- --template vanilla-ts --no-interactive
cd my-graph
npm install @lodge-labs/gpu-graph @deck.gl/core @deck.gl/layers
npx gpu-graph-layout --synthetic 200000 -o public/graph.ggraph
```

Replace `src/main.ts` with:

```ts
import { createInMemoryWindowSource, decodeGraph, GpuGraph } from "@lodge-labs/gpu-graph";

const container = document.createElement("div");
container.style.cssText = "position: fixed; inset: 0; background: #0b0e17";
document.body.replaceChildren(container);

const bytes = await (await fetch("/graph.ggraph")).arrayBuffer();

new GpuGraph({
  container,
  source: createInMemoryWindowSource(decodeGraph(bytes)),
  onNodeClick: (node) => console.log(node),
});
```

Then run `npm run dev` and open the address it prints. Drag to pan, scroll to
zoom and click a node to log it. To lay out your own graph instead, see
[Precomputing a layout](#precomputing-a-layout).

## API

### `new GpuGraph(options)`

Creates the renderer inside `options.container` and fits the view to the
source's extent.

| Option | Default | |
| --- | --- | --- |
| `container` | required | An `HTMLDivElement` with a size. The canvas fills it and follows its resizes. |
| `source` | required | A `GraphWindowSource`, see below. |
| `maxNodes` | 100,000 | Most nodes drawn at once. |
| `maxEdges` | 200,000 | Most edges drawn at once. |
| `labels` | `true` | Draw decluttered labels for the most important nodes. |
| `directed` | `false` | Draw arrowheads, on small windows only. |
| `edgeInk` | 0.22 | Share of the canvas the edge lines may cover. Only edges with an end on screen are drawn, lowest tier and shortest first, until they reach it, so every zoom carries about the same amount of line. Lines longer than 240 px fade with their length, but only as far as the share needs: a sparse view, such as a close zoom where every line runs off screen, draws them unfaded. `null` draws every edge in the window. |
| `glow` | `false` | Draw nodes and edges as light that adds up, for a dark page. See [Glow](#glow). |
| `edgeStyle` | none | `(window, a, b) => { tier, color } \| null`. Lower tiers are drawn first and kept when a view is busy. Default: one tier, tinted by the source node. |
| `edgeLimitForZoom` | no cap | `(zoom) => number \| null`. Most edges drawn at a zoom level. |
| `onNodeClick`, `onNodeHover` | none | Receive a `GpuGraphNodeEvent` (`id`, `index`, `label`, `x`, `y`) or `null`. |
| `onWindow` | none | Called with each drawn `GraphWindow` and the current stats. |
| `onError` | `console.error` | Called when the WebGL device or a window request fails. |

Methods:

| Method | |
| --- | --- |
| `fit()` | Fit the view to the whole graph, now or as soon as the extent and the canvas size are known. |
| `fitBounds(bounds, { padding?, insets? })` | Frame a box in layout coordinates. `insets` (`{ left?, right?, top?, bottom? }`, screen pixels) is the part of the canvas covered by your UI, and the box is centered in the rest. `padding` is screen pixels kept clear around the box, by default 9% of the uncovered width and height. |
| `setView({ x, y, zoom })` | Move the camera. It cancels any fit still waiting, the automatic first fit included. |
| `setBudget(maxNodes, maxEdges)` | Change the budget and re-request the window. |
| `setEdgeLimitForZoom(policy)` | Replace the edge thinning policy, `null` to draw every edge. |
| `stats()` | Nodes loaded, edges drawn, fps, p50 and p95 frame time, last window time and zoom. |
| `isSettled()` | True when no window request is waiting or in flight. |
| `redraw()` | Force a redraw. |
| `destroy()` | Release the canvas, the WebGL context and pending requests. |

### Glow

Drawn the ordinary way, nodes cover each other, so past a few hundred thousand
a dense region is a flat carpet. With `glow: true` every node and edge adds
light to a floating-point buffer and one tone curve maps the sum to the
screen, so density shows as brightness.

```ts
new GpuGraph({ container, source, glow: true, maxNodes: 1_000_000, maxEdges: 4_000_000 });
```

- Color sets hue only. Every color is scaled to the same total light, so a
  vivid category cannot look more common than it is. Alpha still dims.
- All of the window's edges are drawn, 150,000 a frame. A moving camera shows
  an even sample scaled up to the light of the whole set, and a resting one
  fills in the rest over the next frames. `isSettled()` is true once every
  edge is in.
- Long edges thin out where lines crowd the view, and stay plain to see in a
  close view, where few lines cross and nearly all of them are long.
- `edgeInk`, `edgeLimitForZoom` and `directed` do not apply.
- The canvas stays transparent where nothing shines. Give the container a dark
  background.
- A browser without floating-point render targets draws the graph the ordinary
  way. `isGlowAvailable()` reports which it will be.

### `GraphWindowSource`

```ts
interface GraphWindowSource {
  extent(): Promise<ViewportBounds | null>;
  fetchWindow(request: {
    bounds: ViewportBounds;
    maxNodes: number;
    maxEdges: number;
    signal?: AbortSignal;
  }): Promise<GraphWindow>;
}
```

A `GraphWindow` holds `nodeCount`, `ids` (`Uint32Array`), `positions`
(`Float32Array`, x and y per node), `edgeCount`, `edges` (`Uint32Array`, two
window-local indices per edge) and `hasMore`. Optional columns are `radii`,
`colors` (RGBA bytes), `categories` (palette indices) and `labelAt(index)`.
Set `isComplete: true` on a window that holds every node in its box and every
edge between them, and the renderer keeps it while the camera stays inside,
up to one zoom level closer.

`createInMemoryWindowSource(graph)` answers windows from a graph held in
memory, such as the result of `decodeGraph`. It ranks once, then each window
costs a scan of the visible nodes in rank order.

### Files and layout

- `decodeGraph(bytes)` and `encodeGraph(graph)` read and write `.ggraph`.
- `syntheticGraph({ nodeCount, seed })` makes a clustered test graph.
- `layoutGraph(nodeCount, edges, { onProgress })` from
  `@lodge-labs/gpu-graph/layout` returns `positions` and `lodRank`.

The package also exports the parts `GpuGraph` is built from (deck.gl layer
builders, label declutter, camera fitting, lasso selection, tile math), for
callers that build their own canvas, such as a React component, on the same
pieces. Their types are in the shipped `.d.ts` files.

## Streaming from your own backend

A data source answers one question: which nodes matter most inside this box,
up to this many, and which edges join them.

```ts
import type { GraphWindowSource } from "@lodge-labs/gpu-graph";

const source: GraphWindowSource = {
  extent: async () => ({ minX: -5000, minY: -5000, maxX: 5000, maxY: 5000 }),
  fetchWindow: async ({ bounds, maxNodes, maxEdges, signal }) => {
    const response = await fetch(`/api/window?${new URLSearchParams({
      minX: String(bounds.minX),
      minY: String(bounds.minY),
      maxX: String(bounds.maxX),
      maxY: String(bounds.maxY),
      maxNodes: String(maxNodes),
      maxEdges: String(maxEdges),
    })}`, { signal });
    // Your format: typed arrays for ids, positions and edges (see GraphWindow).
    return parseWindow(await response.arrayBuffer());
  },
};
```

With positions and ranks stored next to the graph, the server side of that
request is one indexed query:

```sql
SELECT id, x, y FROM nodes
WHERE x BETWEEN $1 AND $3 AND y BETWEEN $2 AND $4
ORDER BY lod_rank
LIMIT $5;
```

The renderer quantizes camera bounds to tiles larger than the screen, debounces
requests by 80 ms, aborts superseded ones, tolerates responses that arrive out
of order and keeps a small tile cache, so a source only has to answer the query.

## Static tile pyramids

A graph too large to send to the browser in one file can be cut into a tile
pyramid and served from any static host or CDN, with no server code.

```bash
npx gpu-graph-tiles graph.ggraph -o public/tiles --gzip
```

```ts
import { GpuGraph, loadTiledWindowSource } from "@lodge-labs/gpu-graph";

const source = await loadTiledWindowSource("/tiles/manifest.json");
new GpuGraph({ container, source });
```

The command writes `manifest.json`, one `level/x/y.ggtile` file per occupied
tile and, for tiles with more than `--inline-edges` edges, a
`level/x/y.edges.ggtile` file that is loaded only once the view is well inside
the tile. Other flags: `--capacity` (most nodes per tile, default 4096),
`--max-level` (default 14) and `--clean` (empty the folder first).

With `--gzip` every tile file is gzipped and named with a `.gz` suffix, and the
manifest records `"encoding": "gzip"`. Most hosts compress only the content
types they know, and binary tiles are not one of them. The loader inflates
these files itself with `DecompressionStream`, so serve them as plain bytes
with no `Content-Encoding`. A host that does add `Content-Encoding: gzip` also
works, because bytes that arrive already inflated are used as they are.

From code:

- `buildTilePyramid(graph, { tileCapacity?, maxLevel?, inlineEdges?, home? })`
  returns `{ manifest, tiles }`. Without `graph.ids`, each node's id is its
  index. `home` is recorded as the manifest's `home` box.
- `writeTilePyramid(pyramid, dir, { gzip? })` from
  `@lodge-labs/gpu-graph/node` (Node only) writes the folder and resolves to
  per-level stats: `{ levels: [{ level, tiles, edgeFiles, rawBytes,
  writtenBytes, largestFile }], files, writtenBytes }`.
- `loadTiledWindowSource(manifestUrl, { fetch?, detail?, cacheTiles?,
  edgeFileLevels?, anchorLevels?, refineLevels? })` fetches the manifest and
  loads tiles relative to it. Levels 0 through `anchorLevels` (default 2, `-1`
  for none) are loaded whole, and an edge from the box to one of their nodes
  brings that node into the window, so a close view shows where its edges
  lead. Each window is cut at one rank: the box's nodes down to the deepest
  rank every tile in it holds in full. A tile that filled up would otherwise
  show its most important nodes next to a sparse tile showing all of its own,
  with a hard line between them. Where a dense tile keeps that cut shallow,
  its children inside the box are loaded too, up to `refineLevels` (default 3,
  `Infinity` for no limit) deeper, as far as `maxNodes` allows and while the
  window's tiles fit in `cacheTiles`. A manifest is checked before its tile
  lists are used: `maxLevel` from 0 to 24, and per level only distinct tile
  codes that level can hold.
  `createTiledWindowSource({ manifest, loadTile, ... })` takes your own
  `loadTile(path, signal)`, which returns a file's bytes as stored. Paths
  carry the `.gz` suffix for a gzip pyramid, and the source inflates them.
- The source's `extent()` returns the manifest's `home` box when there is one,
  so the first fit opens on it, and the whole `extent` otherwise.

Manifest fields beyond the tile lists: `extent` (every node's bounding box),
`home` (optional, the box a viewer opens on) and `encoding` (optional,
`"gzip"` or absent for plain files).

## Precomputing a layout

```bash
npx gpu-graph-layout edges.csv -o graph.ggraph --nodes nodes.csv
```

`edges.csv` is `source,target` per line with any string ids. `nodes.csv` is
optional and holds `id,label[,category]`. The same layout is available as a
library from `@lodge-labs/gpu-graph/layout`:

```ts
import { layoutGraph } from "@lodge-labs/gpu-graph/layout";

const { positions, lodRank } = layoutGraph(nodeCount, edgePairs);
```

The layout splits the graph into connected components, contracts each large
one by repeatedly merging mutually heaviest neighbours, runs d3-force on the
coarsest level and refines back down level by level. Components are packed
on a sunflower spiral, largest in the middle. The rank it writes is degree
order, which is what decides who survives a budget.

## Browser support

gpu-graph needs WebGL 2, which deck.gl 9 requires. That covers current Chrome,
Edge, Firefox and Safari (15 and newer) on desktop, and recent mobile Safari
and Chrome. `isWebglAvailable()` reports whether a browser can create a
context, so you can show a fallback instead of a blank canvas.

This release was tested in Google Chrome and in WebKit, Safari's engine, on
macOS (Apple GPU), and in headless Chromium in CI. Firefox uses the same
deck.gl WebGL 2 path but was not tested for this release. The benchmark numbers below come from Chrome.

## Performance

Measured on 2026-11-28 with `npm run bench`, three runs per graph. All three
runs agreed to within 1 fps.

- Machine: MacBook with Apple M5 (10-core GPU, 16 GB), 120 Hz display
- Browser: Google Chrome, WebGL 2 through ANGLE on Metal
- Canvas: 1440 x 900 CSS pixels at device pixel ratio 2 (2880 x 1800 drawn)
- Camera path: 8 seconds, zooming in five levels on a drifting point and back
  out, so every frame moves the camera and every frame is a real draw

| Graph | Mode | Drawn every frame | Frame rate | p50 | p95 | p99 |
| --- | --- | --- | --- | --- | --- | --- |
| 100K nodes, 208K edges | stream | 100,000 nodes, 3,000 edges | 120 fps | 8.3 ms | 9.8 ms | 10.3 ms |
| 100K nodes, 208K edges | everything | 100,000 nodes, 207,292 edges | 109 fps | 8.3 ms | 16.7 ms | 25.0 ms |
| 1M nodes, 2.08M edges | stream | 100,000 nodes, 3,000 edges | 120 fps | 8.3 ms | 9.8 ms | 10.3 ms |
| 1M nodes, 2.08M edges | everything | 1,000,000 nodes, 2,077,576 edges | 35 fps | 16.7 ms | 83 to 92 ms | 195 to 209 ms |

**Stream** is the default: a budget of 100,000 nodes and 200,000 edges, with
edge drawing thinned at low zoom where edges would only be a grey haze.
**Everything** draws the whole graph on every frame. The demo hands the
renderer one whole-graph window and turns edge thinning off, so this row is
the raw cost of the draw with no streaming in it.

120 fps is the display's refresh rate, so the streamed rows are capped by the
screen, not by the renderer. Drawing all 3 million primitives of the 1M graph
on every frame works, but at 35 fps with a long tail it is not smooth on this
laptop. That is why streaming is the default.

Other numbers from the same runs:

| | 100K graph | 1M graph |
| --- | --- | --- |
| `.ggraph` file size | 4.7 MB | 48.1 MB |
| Decode (zero-copy) | 1 ms | 3 to 4 ms |
| Build the in-memory index | 11 to 14 ms | 111 to 125 ms |
| First window drawn after load | 99 to 102 ms | 120 to 121 ms |
| Streamed window after zooming five levels in | 84 to 85 ms | 89 to 94 ms |

The streamed-window time includes the renderer's 80 ms debounce, which waits
for the camera to stop before asking for a window.

The 1M layout precompute took 308 seconds and the 100K layout 20 seconds, in
one Node process (11 and 8 coarsening levels, measured 2026-12-10). The graph
is synthetic: about 500 communities with Zipf-distributed sizes, preferential
attachment inside each one, and 4% of edges bridging nearby communities. `npm
run layout -- --synthetic 1000000` regenerates it from a seed.

### Reproduce the benchmark

```bash
npm install
npm run layout -- --synthetic 100000 -o demo/data/g100k.ggraph
npm run layout -- --synthetic 1000000 -o demo/data/g1m.ggraph
npm run demo
```

Open `http://127.0.0.1:21168/?graph=g1m` and press **Run benchmark**, or run
`npm run bench -- --graph g1m --runs 3` in a second terminal to drive a real
Chrome and write `bench/results/g1m.json`. The bench launches a visible window
on purpose: a background tab has its frames throttled, which would measure the
throttle instead of the renderer.

## Limitations

- **Positions are fixed.** Layout runs ahead of time. There is no live
  simulation, dragging nodes or editing in the browser. Relayout means
  rerunning the precompute.
- **2D only.** There is no 3D view.
- **One importance rank.** The rank is node degree from the layout step. A
  window shows the highest-ranked nodes in view, so a low-degree node you care
  about can be hidden at low zoom until you zoom in. Supply your own `lodRank`
  through `encodeGraph` to change what wins.
- **No graph algorithms.** Search, paths, communities and metrics belong in
  your own code or your backend.
- **Layout cost.** The precompute is single-threaded Node. The 1M-node,
  2M-edge test graph takes about five minutes and peaks at 1.9 GB of memory.
- **Labels are plain text** drawn by deck.gl's text layer, with no rich
  formatting.

## How it compares

All four draw large graphs on the GPU. They make different trade-offs, and
for many projects one of the others is the better choice.

| | gpu-graph | sigma.js | cosmos.gl | Graphistry |
| --- | --- | --- | --- | --- |
| Where layout runs | Ahead of time, in Node | Your code, usually graphology on the CPU | Live, on the GPU in the browser | On a GPU server |
| Graph held in the browser | A budgeted window | Whole graph | Whole graph, in GPU textures | Streamed from the server |
| Data model | Typed arrays, a window source interface | graphology objects | Typed arrays | Dataframes through the Python client and REST API |
| Interactivity on the layout | Fixed positions | Full, with plugins for drag and editing | Live simulation you can watch and steer | Full, server driven |
| Deployment | npm package | npm package | npm package | Hosted or self-managed GPU server |
| License | MIT | MIT | MIT | Commercial server, BSD Python client |

**sigma.js** is the most mature of these for interactive exploration of graphs
up to the tens of thousands of nodes. It has a rich plugin ecosystem,
node and edge programs you can customize, and graphology underneath, which
brings a large set of graph algorithms. It keeps every node as an object in
the browser, so it is not built for millions.

**cosmos.gl** runs the force simulation itself on the GPU, which nothing else
here does. If you want to watch a large graph settle, or re-run layout in the
browser as data changes, it is the right tool. The whole graph lives on the
GPU, so its ceiling is GPU memory rather than a streaming budget. It is an
OpenJS Foundation project. Cosmograph, the product built on it, has a separate
non-commercial license.

**Graphistry** moves the heavy work to a GPU server and streams the result. It
handles very large graphs and comes with an analyst workflow, Python notebooks
and investigation tooling. It is a commercial product with a hosted service,
and running it yourself means running a GPU server.

**gpu-graph** fits when the graph is too big to hold in the browser and the
layout can be computed ahead of time: a graph that lives in a database, laid
out once and explored by many people. The browser holds only what is on
screen, which is why the 1M graph draws as fast as the 100K one. What it does
not do: live layout in the browser, graph algorithms, or editing. Positions
are fixed by the precompute.

## The .ggraph format

Little-endian, every column 4-byte aligned so the browser views it in place
without copying.

| Offset | Field |
| --- | --- |
| 0 | Magic `GGRF` |
| 4 | Version (u32, currently 1) |
| 8 | Node count n (u32) |
| 12 | Edge count m (u32) |
| 16 | Flags (u32): radii 1, colors 2, categories 4, labels 8 |
| 20 | ids u32[n], positions f32[2n] as x, y, lodRank u32[n] (0 is the most important node) |
| | then, by flag: radii f32[n], colors u8[4n] as RGBA, categories u16[n] |
| | edges u32[2m] as source, target node indices |
| | if labeled: label offsets u32[n+1] and UTF-8 label bytes |

`encodeGraph` and `decodeGraph` read and write it. The decoder checks the
magic, version, every column length and every edge endpoint.

## Contributing

[Issues](https://github.com/lodge-data/gpu-graph/issues) and pull requests
are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md)
for setup, tests and what a change needs. Release notes are in
[CHANGELOG.md](CHANGELOG.md).

```bash
npm ci
npm run typecheck
npm test
npm run build
```

## From Lodge

gpu-graph is maintained by [Lodge](https://lodgelabs.ai/open-source), which
runs it in production. Lodge's other open-source pieces are Python packages:

- [`lodge-egress`](https://github.com/lodge-data/lodge-egress): SSRF-safe outbound HTTP
- [`lodge-verbatim`](https://github.com/lodge-data/lodge-verbatim): prove a quoted passage is really in its source
- [`lodge-mutation-gate`](https://github.com/lodge-data/lodge-mutation-gate): fail a PR whose new guard lines no test covers
- [`lodge-linkage`](https://github.com/lodge-data/lodge-linkage): Fellegi-Sunter record linkage with an undecided band

## License

[MIT](LICENSE), copyright Lodge Labs, Inc.
