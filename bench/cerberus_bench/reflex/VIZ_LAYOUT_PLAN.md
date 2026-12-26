# Plan: `layout` pipeline stage — precomputed viz coordinates in `.rl` snapshots

**Status:** implemented.
**Author:** Devin (session handoff to Sol)
**Scope:** `bench/cerberus_bench/reflex/` (new writer/stage) + `reflex-web/scripts/export_graph.py` (simplify to serializer)

## Problem

Node coordinates for graph visualization are currently computed **outside** the
pipeline, ad-hoc, at export time:

- `reflex-web/scripts/export_graph.py` opens the `.rl` snapshot with `relate`,
  runs igraph LGL in-process, and writes the web graph JSON.
- `reflex-web/scripts/probe_layout.py` exists solely to compare igraph layout
  algorithms — evidence this was always meant to be a pipeline concern.
- `reflex-web/scripts/export_ggraph.mjs` then re-encodes `graph.json` for
  `@lodge-labs/gpu-graph`.

Consequences: coords are not part of the artifact, not versioned with the
snapshot, not reproducible across exporters, and every future consumer (query
service, `inspect`, notebooks) must re-implement or re-run layout.

## Goal

Make layout an opt-in enrichment of a stamped Reflex `.rl` snapshot. Publish
the coordinates in a new `.rl` at the same base revision with its own artifact
ID. The web exporter validates and serializes the stored coordinates.

## Design

### 1. Graph-native layout enrichment

- **Placement:** use a separate opt-in `reflex.layout --base <base.rl>
  --target <layout.rl>` command after graph-native verification, base revision
  stamping, and any enrichments intended for display. Require distinct input
  and output paths. The legacy Neo4j `--gds` command does not participate in
  local `.rl` publication.
- **Pattern:** use the graph-native `StageManifest` and `StageResult` contracts.
  The command supplies the materialized, stamped snapshot and wires the igraph
  adapter. The stage declares that input and emits property ops and timing.
- **Input:** the entire graph at layout time. Include every node, including
  isolated nodes, and every relationship, including containment, self-loops,
  and parallel relationships. Use the current exporter's undirected,
  unweighted projection for the first implementation.
- **Algorithm:** start with the current exporter's LGL parameters
  (`maxiter=200`, `coolexp=2.5`). igraph 1.0.0 warns on disconnected graphs.
  Lay out each connected component with LGL and pack components in a stable
  order with non-overlapping bounds. Place singleton components directly.
  This covers every node and can change the geometry of disconnected graphs
  compared with the current exporter.
- **Output:** write finite float properties `viz_x` and `viz_y` on every node.
  Store one `viz_layout` string on the existing, unique `ReflexRevision` node.
  Use versioned canonical JSON with the input fingerprint, algorithm, exact
  parameters, RNG seed, igraph version, and component packing version. Reject
  an input without a unique revision node.
- **Write claims:** use `WriteClaim.for_prop` for the coordinate keys on the
  covered labels and for `viz_layout` on `ReflexRevision`. Emit only
  `SetProp` operations. Keep the graph identities and edges intact.
- **Determinism:** index vertices by sorted logical `NodeKey`, feed relationships
  in canonical order, and pin the RNG seed and exact layout parameters. Use
  the minimum logical node key as the component ordering key. Preserve loops
  and parallel edges in the igraph projection.
- **Validity:** persist a fingerprint of the entire graph used for layout.
  Use logical `NodeKey` values for vertices and endpoints. Sort labels,
  property keys, and canonical rows, preserving relationship multiplicity and
  direction in the fingerprint. Use Reflex's existing type-tagged property
  encoding, which represents floats with `repr` and keeps signed zeros
  distinct. Serialize compact sorted-key JSON with UTF-8 and hash it with
  SHA-256. Exclude only `viz_x`, `viz_y`, and the revision node's `viz_layout`
  marker. Any change to this graph invalidates the entire coordinate set,
  including when a derived
  snapshot retains the same base revision. Historical snapshots keep the
  coordinates for their own graph. Recompute the full layout for a changed
  graph and publish the coordinates and fingerprint together.
- **Re-run behavior:** always recompute and publish to the distinct target,
  even when the input already has valid coordinates. With the same graph,
  layout configuration, and pinned environment, the fingerprint and
  coordinates must match. Publication may produce a new artifact ID.
- **Post-enrichment workflow:** finish evidence and annotation rounds before
  deriving the layout for export. A later annotation-only change invalidates
  the inherited coordinates and requires a new layout run.

### 2. Rewire `reflex-web/scripts/export_graph.py`

- Delete the igraph layout block. Put `layout_input_fingerprint` in
  `cerberus_bench.reflex.model.graph.layout` and type its input with the
  existing model-owned structural records contract used by `normalize_view`.
  The layout command and the exporter import the same function
  from the installed bench package. The exporter opens the snapshot via
  `RelateStore` and uses that reader both to validate the fingerprint and
  serialize the graph. Invoke the exporter through
  `uv run --project ../bench --locked --extra test python scripts/export_graph.py`
  from `reflex-web/`, and update the existing npm script to use that command.
- Read `viz_x`/`viz_y` and the revision node's `viz_layout` stamp from those
  logical records. Emit dense numeric string node keys in node-array order
  and map relationship endpoints to those keys. The binary exporter and
  deck.gl view use them as numeric indices.
- Recompute the input fingerprint from the snapshot before exporting. Reject
  missing or stale layout and incomplete or non-finite coordinates. Report
  that layout must be regenerated and leave existing web artifacts untouched.
- Keep everything else: label colors, analytics prop passthrough, edge colors.
- `export_ggraph.mjs` unchanged (consumes `graph.json`).
- Keep `probe_layout.py` for comparing layout algorithms.

### 3. Tests (required by `bench/AGENTS.md`)

- Unit: use a tiny graph with two connected components, two isolated nodes,
  a self-loop, and parallel relationships. Assert finite coordinate coverage,
  stable placement across fresh processes, preservation of the relationship
  multiset, and equal results with reversed scan order.
- Manifest: needs/produces/writes declared correctly; no write conflicts in
  the batch it joins.
- Integration: run layout on the stamped reflex-self fixture, reopen the
  enriched snapshot, and verify the base revision, complete coordinate
  coverage, layout stamp, and graph equality after removing layout props.
  Check exporter shape and ranges, including a fresh export of the same
  enriched snapshot.
- Re-run layout on that enriched snapshot with the same pinned settings.
  Verify the fingerprint and coordinates match and the source stays intact.
- Guard: reject an unstamped source and reject stale layout before changing
  the output JSON or snapshot manifest.
- Invalidation: a node or relationship change, including a property-only
  change or a change in parallel-edge multiplicity, makes the exporter reject
  the inherited layout even with the same base revision. Reordering equivalent
  records leaves layout valid. Recomputing layout restores exportability.

## Verification

1. From `bench/`, publish a stamped base with
   `uv run --extra test python -m cerberus_bench.reflex.build --root bench
   --target base.rl --write`. Run
   `uv run --extra test python -m cerberus_bench.reflex.layout --base base.rl
   --target layout.rl` and check the layout timing.
2. Inspect a node: `python -m cerberus_bench.reflex.inspect --base layout.rl
   <symbol>` or direct relate query — `viz_x`/`viz_y` present.
3. From `reflex-web/`, run
   `uv run --project ../bench --locked --extra test python scripts/export_graph.py
   --snapshot <layout.rl> --out public/graph.json`. Check that every node has
   `x`/`y` and every relationship endpoint resolves to the expected array index.
4. Load `spike.html` (deckgl) and `/` (sigma). Confirm both render all nodes
   and edges with the stored coordinates. Run `node scripts/export_ggraph.mjs`
   after the JSON export to regenerate the binary graph used by deck.gl.

The pinned build fixture produced a stamped 20-node, 33-relationship graph.
The layout command preserved its base revision. Both Sigma and deck.gl
loaded the exported fixture in headless Chrome. The scoped Reflex and SCIP
suite passed 537 tests with one expected Neo4j opt-in skip.

The stamped `reflex-self-pre-analytics.rl` snapshot also passed layout,
publication, export, and browser smoke checks with 8,691 nodes and 50,569
relationships. Layout computation took 3.83 seconds. Full Relate publication
accounted for most of the roughly ten-minute command run.

## Non-goals

- No renderer changes (deckgl/sigma already consume `x`/`y`).
- No force-layout interactivity — coords are static per snapshot.
- No Neo4j/GDS coupling — igraph in-process, same as today's export script.
