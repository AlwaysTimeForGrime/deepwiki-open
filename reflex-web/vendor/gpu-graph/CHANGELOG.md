# Changelog

All notable changes to this package are listed here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/). Until 1.0, a minor version may
change the API.

## Unreleased

### Changed

- `GpuGraph` chooses the edges it draws for the view on screen. Only edges
  with an end on screen (or just off it) are drawn, so lines between two
  off-screen nodes no longer cross the view. They are taken lowest
  `edgeStyle` tier first and shortest first, and stop once the lines would
  cover the `edgeInk` share of the canvas (default 0.22), dimming a little
  before any are cut. Lines longer than 240 px fade with their length. An
  overview and a close view now carry about the same amount of line, where
  before a zoom band could be nearly empty or a solid wash.
- `edgeLimitForZoom` is a plain cap and defaults to none. The ink share
  replaces the zoom bands it used to apply.
- `createEdgeLayer(scene, opacity)` takes an opacity in place of the two
  position arrays, which no caller passed.
- The tiled source loads its top levels whole (`anchorLevels`, default 2)
  and brings an anchor into the window when an edge from the box leads to
  it, while the window has room under `maxNodes`. A close view now shows its
  nodes' edges to the important nodes they depend on, which a layout puts
  far away.
- Long edge lines fade only as far as the `edgeInk` share needs. A close
  view, where every line runs to a node far off screen, draws them at full
  color instead of nearly invisible.
- The tiled source cuts each window at one rank, the deepest every tile in
  the box holds in full, and loads a dense tile's children (up to three
  levels deeper, within `maxNodes` and `cacheTiles`) where it would keep that
  cut shallow.
  Before, a full tile showed only its most important nodes next to a sparse
  tile that showed all of its own, so tile borders showed as hard lines with
  dense nodes on one side and none on the other.

### Added

- `edgeStyle(window, a, b)` on `GpuGraph` and `buildWindowScene` gives each
  edge a tier and a color. `WindowScene.edgeTiers` holds the tiers.
- `selectViewEdges` and `clippedLength`, the edge choice on its own.
- The `glow` option on `GpuGraph` draws nodes and edges as light that adds up
  in a floating-point buffer, so density shows as brightness. `Glow` is the
  same thing for callers composing their own canvas, and `isGlowAvailable()`
  reports whether the browser supports it. `@luma.gl/engine`, which
  `@deck.gl/core` already depends on, is now a peer dependency.
- The tiled source's `refineLevels` option: how many levels deeper than the
  view a dense tile may be refined. Default 3, `Infinity` for no limit.
- `GraphWindow.isComplete`: a source sets it when a window holds every node
  in its box and every edge between them. The renderer then keeps the window
  while the camera stays inside it, up to one zoom level closer, instead of
  rebuilding the same one. The in-memory source sets it, and the tiled source
  does with `edgeFileLevels: 0`, which now loads overflow edges for every
  tile.

### Fixed

- Labels keep their thin strokes on displays with a pixel ratio of 1. Hyphens
  vanished there ("prop-types" read "prop types") and letters broke up,
  because the glyph atlas was far larger than the text drawn from it. Graph
  and overlay labels are also slightly firmer at ratio 2.
- The layout no longer draws rings. Refinement cut off repulsion at a fixed
  distance, which piled nodes up on circles that no edge explained. Repulsion
  now acts at any distance, with d3-force's default accuracy. Layouts come out
  different from 0.2.0's, so recompute any you keep.
- Cached windows are bounded by their total size, not only their number, so a
  budget of a million nodes no longer keeps hundreds of megabytes for views
  already left.
- The tiled source loads a tile's overflow edges at the deepest level too.
  They were left out there, so a fully zoomed view missed edges.
- The tiled source refuses a manifest whose tile lists name more tiles than
  a level holds, codes outside the level, or repeated codes, before any of
  them becomes a tile URL.
- Tile pyramids no longer store self-loops, and the tiled source skips the
  ones older pyramids hold, matching the in-memory source. They drew nothing
  and spent the edge budget.

## 0.2.0

### Added

- Static tile pyramids: `buildTilePyramid`, the `.ggtile` format, and
  `loadTiledWindowSource` and `createTiledWindowSource`, which stream a
  pyramid from any static host. Without `ids`, `buildTilePyramid` numbers
  nodes by index.
- The `gpu-graph-tiles` command, which cuts a `.ggraph` into a pyramid. Its
  `--gzip` flag writes gzipped `.gz` tile files and records
  `"encoding": "gzip"` in the manifest. The tiled loader inflates them in the
  browser.
- `writeTilePyramid(pyramid, dir, { gzip })` from the new Node-only entry
  point `@lodge-labs/gpu-graph/node`, returning per-level stats.
- An optional `home` box in the tile manifest, set with `buildTilePyramid`'s
  `home` option. The tiled source's `extent()` returns it, so a viewer opens
  on it.
- `GpuGraph.fitBounds(bounds, { padding, insets })` frames a box in the part
  of the canvas that UI does not cover. `fitViewState` takes the same
  `padding` and `insets` options.
- Overlays with `GpuGraph.setOverlay`: paths, points and labeled points drawn
  in layout coordinates over whatever window is loaded.
- `LABEL_TEXT_PROPS`, the text settings shared by every label layer.

### Fixed

- A `setView` call is no longer undone by the automatic first fit, whether it
  came before the graph's extent arrived or while the canvas had no size yet.
  `fit()`, `fitBounds()` and `setView()` now share one pending fit, applied
  once at the canvas's real size.
- `.ggtile` decoding now refuses edges whose owners are out of order, which
  would otherwise drop edges silently.

### Changed

- The npm description and keywords, and the README's opening line, now name
  the category (graph visualization, network visualization) that people search
  for.

## 0.1.0

First public release.

### Added

- `GpuGraph`, a WebGL renderer on deck.gl that draws nodes, edges, arrowheads
  and decluttered labels from typed-array columns, with pan, zoom, hover and
  click.
- Viewport streaming through the `GraphWindowSource` interface: requests the
  most important nodes inside the visible area up to a node and edge budget,
  with tile quantization, an 80 ms debounce, abort of superseded requests and
  a tile cache.
- `createInMemoryWindowSource` for graphs held in the browser.
- The `.ggraph` binary format with `encodeGraph` and a zero-copy,
  bounds-checked `decodeGraph`.
- A multilevel force layout, `layoutGraph` from `@lodge-labs/gpu-graph/layout`,
  and the `gpu-graph-layout` command that turns CSV edge lists into `.ggraph`
  files.
- `syntheticGraph` for clustered test graphs of any size.
- A demo page and a browser benchmark for 100K and 1M node graphs.
