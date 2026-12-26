# Local patches to @lodge-labs/gpu-graph

Five changes, all exercised by the reflex-web spike (`reflex-web/spike.html`).
`npm test` passes (201 tests, including two new `dimWindowScene` cases in
`tests/scene.test.ts`). Candidate upstream PRs, roughly in order of
independence:

## 1. Pixel-space hover ring — `src/layers.ts`

`createHighlightNodeLayer` took world-space radii, so the hover ring stayed
world-sized while nodes are clamped to 2.5–34 screen px — at low zoom the ring
loomed over a speck. Now takes `pixelsPerUnit` (the renderer passes
`2 ** viewState.zoom`) and emits a pixel-space ring matching the node's
*drawn* radius plus `HIGHLIGHT_RING_GAP_PX`, stroked at
`HIGHLIGHT_RING_WIDTH_PX`. Backward compatible (`pixelsPerUnit` defaults to 1).

## 2. Labels only on readable nodes — `src/renderer.ts`

Label candidates were ranked by degree alone, so a floor-sized 2.5 px dot
could carry a label that visually belonged to a neighboring node.
`refreshLabels` now drops kept labels whose unclamped drawn radius is below
`LABEL_MIN_RADIUS_PX` (5) at the current zoom; the set grows as you zoom in.

## 3. Glow + crisp node cores — `src/glow.ts`, `src/renderer.ts`

Glow mode drew nodes *only* as soft additive light discs — pretty, but every
node read as an unselectable ghost. The glow node layer now has its own id
(`network-binary-gpu-glow-nodes`) and `renderLayers` adds the regular
pickable `createNodeLayer` on top of the tone map: ambient light stays,
interaction targets are solid. Also softened the tone curve
(`asinh(4.0 → 3.0)`) — upstream may prefer this as an option rather than a
new default.

## 4. `setSpotlight(ids)` — `src/scene.ts`, `src/renderer.ts`

New API: pass stable node ids to keep lit; everything else (nodes, edges
with a dimmed endpoint, labels) fades via `dimWindowScene`, which clones only
the color buffers — positions/radii/order are shared. Works in both ink and
glow paths since both read scene colors. Their `DIM_*` constants in
`colors.ts` were clearly scaffolding for this. Cached per (scene, keep-set);
`chooseEdges` and label filtering both respect the dimmed scene.

## 5. Brighter edges — `src/colors.ts`

`EDGE_TINT_ALPHA` 64 → 110. Glow edges were nearly invisible on dark
backgrounds; the length-based crowding fade still applies on top. Note this
also brightens ink-mode edges — split per-mode if upstream wants the old
ink look.

## 6. Label pills — `src/labels.ts`

`LABEL_TEXT_PROPS` gains deck.gl TextLayer `background` props: a translucent
dark rounded rect (`[11,14,23,150]`, radius 4, padding `[5,2]`) behind every
label so names stay readable over bright edge bundles. Applies to graph and
overlay label layers (both spread `LABEL_TEXT_PROPS`). The declutter module
still measures text-only boxes, so `backgroundPadding` can add a couple of
pixels of unmeasured overlap — kept small on purpose.

## 7. Underlay layer + label scoring — `src/overlay.ts`, `src/renderer.ts`

`GpuGraphOverlay` gains `underlay: { fills, paths }`: `SolidPolygonLayer`
fills and thin `PathLayer` strokes inserted *below* every graph layer, for
landmarks like community hulls that must not cover edges. `GpuGraphOptions`
gains `labelScore(nodeId)` which replaces the degree+radius score in the
top-N ambient-label candidate budget (per-window; declutter and the zoom
radius gate unchanged). `dist/` mirrors both.

## Not patched (considered, rejected)

- Per-edge attribute columns in `.ggraph`: the `GraphWindow` contract carries
  edges as node-index pairs with no edge identity, so edge attributes would
  need a streaming-format change across every backend. `edgeStyle` + a
  sidecar lookup covers the spike case.
- Live force layout / client-side graph algorithms: fixed positions are the
  library's core trade-off; our exporter owns layout.
