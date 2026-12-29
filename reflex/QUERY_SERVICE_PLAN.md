# Plan: productize the graph query service — `cerberus_bench.reflex.service`

**Status:** implemented.
Revisions applied from review: NodeKey across the service boundary with
renderer indices kept separate, artifact check pinned to every request,
prototype handler rejected in favor of GraphReader traversal, explicit
Expand-neighbors panel action, loopback bind + same-origin Vite proxy,
layout-valid snapshot required.
**Author:** Devin (session handoff to Sol)
**Scope:** `bench/cerberus_bench/reflex/` (new service module + tests) +
`reflex-web/` (exporter NodeKey emission, `spike.ts` expansion wiring, npm script,
dev-proxy or origin allowlist)
**Companion to:** `VIZ_LAYOUT_PLAN.md` (implemented — service consumes the
layout-enriched `.rl` it produces)

## Problem

A working query service exists only as a **reflex-web spike script** —
`reflex-web/scripts/graph_service.py` on `:5300`. `spike.ts` calls it for
`/search` and `/path` with client-side fallback. But:

- **It's untested and unpackaged** — lives outside `cerberus_bench`, can't run
  through the locked bench env, no test coverage.
- **The handler is a prototype with reproduced bugs** — `/neighbors?types=CALLS`
  has a syntax error (the type clause references `r` inside a lambda over `x`),
  depth-2 expansion returns duplicate nodes, an unknown center returns `200`
  with an empty result instead of `404`, and invalid numeric arguments fall
  through to the generic `500` handler.
- **`/neighbors` and `/node` are dead endpoints** — implemented, never called.
  The Bloom-style "expand a node" loop doesn't exist in the UI.
- **Identity is conflated across the service boundary (live bug).** The
  prototype returns relate `id(n)` integers; the client treats them as dense
  ggraph indices (`byIndex.get(svcHit)`). Reproduced mismatch: in a two-node
  fixture, relate gave `z.py` id `0` while the exporter placed it at index `1`.
- **Wildcard CORS** — `Access-Control-Allow-Origin: *` exposes graph responses
  to any browser origin that can reach the listener.
- **No snapshot-artifact agreement** — two `.rl` snapshots can share a base
  revision with different coordinates; nothing stops the client from mixing
  service results from snapshot A with a graph exported from snapshot B, and a
  service restart can swap snapshots after any one-time check.

## Goal

Promote the spike to a first-class, tested bench module built on the existing
model traversal code, and wire the missing half of the explorer loop: an
explicit, bounded **Expand neighbors** action. The service answers what the
client-side `.ggraph` spatial index cannot (properties, search, ego networks,
paths); the client keeps owning viewport rendering.

## Design

### 1. Package the service — rebuilt, not ported

- New module under `cerberus_bench/reflex/` (match `inspect`/`retrieval`
  entry-point conventions — flat module vs. `app/` package decided by existing
  layout).
- CLI: `python -m cerberus_bench.reflex.service --snapshot <layout.rl>
  --port 5300`.
- Invocation from reflex-web mirrors the exporter:
  `uv run --project ../bench --locked --extra test python -m
  cerberus_bench.reflex.service --snapshot <snapshot> --port 5300`, plus an
  npm script alongside `export:graph`.
- **Do not port the prototype handler.** Build endpoints on the existing
  `GraphReader` traversal code over a validated snapshot (see
  `app/exploration/traversal.py` and the `normalize_view` records contract).
  Requirements:
  - Explicit edge endpoints in responses (`{s, t, type}` pairs, keyed by
    NodeKey) — not the prototype's per-node rel-type strings.
  - Unique node sets in expansion results (dedup across paths/depths).
  - Stable, documented limits with deterministic ordering.
  - `400` for malformed params — bad `nodeKey` shape, non-numeric or
    out-of-range numeric params (`depth`, `limit`, `maxDepth`), bad enums —
    `404` for unknown node/path-not-found, `500` reserved for engine faults.
    Out-of-range values are **rejected**, not clamped.
- Bind to `127.0.0.1`. Open the Relate artifact once at startup and serve
  requests from the materialized reader. Search accepts `limit` 1–200.
  Neighbor expansion accepts `depth` 1–3 and `limit` 1–2,000 additional
  nodes, plus the center. It returns up to 2,000 induced relationships in
  stable endpoint order, preserving direction and parallel edges. Path
  search accepts `maxDepth` 1–20. Traversal is undirected and filters by
  relationship type when `types` is supplied.
- **Startup validation:** require a stamped snapshot with a unique
  `ReflexRevision` node AND a valid `viz_layout` fingerprint (reuse the
  fingerprint implementation from `VIZ_LAYOUT_PLAN.md`). Refuse unstamped or
  layout-stale snapshots — non-negotiable; the service only ever describes a
  layout-valid artifact.
- **Artifact agreement on every request:** the client sends its expected full
  artifact ID (embedded in `graph.json` at export) as a parameter on every
  graph endpoint; the service compares it against the loaded snapshot's
  artifact ID and returns `409` on mismatch. `/health` reports the artifact ID
  and may gate initial use, but it is NOT sufficient alone — a service restart
  can load a different snapshot after the health check passed. Test the
  restart case with two artifacts sharing a base revision.

### 2. NodeKey across the service boundary — renderer indices stay numeric

Renderer identity and service identity are **separate contracts**:

- **Renderer (unchanged):** `.ggraph`, deck.gl, and `graph.json` keep dense
  numeric indices — `nodes[].key` and edge `source`/`target` remain numeric
  strings (`"0".."n-1"`). `export_ggraph.mjs` and the gpu-graph view depend on
  `ids == node indices`; do not touch this.
- **Exporter addition:** each `graph.json` node record gains an opaque
  `nodeKey` field carrying the canonical `NodeKey` string from the logical
  records (already available via `RelateStore` — no engine-specific `id(n)`
  query). Edge records are unchanged (they reference dense keys).
- **Service:** accept and return `NodeKey` strings on all endpoints
  (`/node`, `/search`, `/neighbors`, `/path`). Internally translate
  NodeKey → graph node via a key→node map built once at startup from the
  validated snapshot. Validation rules: **`400`** for malformed opaque keys
  (wrong shape/charset) or out-of-range/unparseable numbers; **`404`** for a
  well-formed key that is absent from the snapshot. Never a silent miss.
- **Client:** `spike.ts` builds `nodeKeyToIndex: Map<string, number>` (and the
  reverse) from `meta.nodes` at load. All service calls send `nodeKey`; all
  service responses are translated back to dense indices before hitting
  `byIndex`, overlay code, or path state. Delete the implicit
  relate-id-as-index assumption entirely.
- **Path atomicity:** if any hop in a returned path fails NodeKey mapping or
  validation, reject the **entire** path (`{path: null, reason}` or `404`) —
  never drop a hop, which would draw a relationship that may not exist.

### 3. Explicit Expand-neighbors action

- Add an **Expand neighbors** action on the selected node (inspector/panel
  button — NOT click; ordinary click already selects a node or completes a
  path).
- Calls `/neighbors?nodeKey=<NodeKey>&depth=1&limit=200` (plus the artifact
  ID param from §1); renders returned
  nodes/edges via the existing `OverlayPoint`/`OverlayPath` mechanism —
  same path cohort-mode and path highlighting already use.
- Expansion payloads include `viz_x`/`viz_y` so service results plot without
  assuming ggraph membership.
- **Stale-response discard:** generation-counter guard (same pattern as
  `pathGen`) — responses arriving after selection or filters change are
  dropped. Filters changing should also clear the expansion overlay.
- Client fallback when service is down: current client-side 1-hop neighbor
  display for selection stays; expansion action is disabled/hidden with the
  svc pill showing offline.

### 4. Local-only transport

- Keep the 127.0.0.1 bind.
- **Same-origin Vite proxy for v1:** add `server.proxy` `/svc` →
  `http://127.0.0.1:5300` in `vite.config.ts` so the browser only ever talks
  to its own origin — no CORS headers at all. `spike.ts` switches `SVC` to the
  relative `/svc` path. The service drops `Access-Control-Allow-Origin`
  entirely; an explicit frontend-origin allowlist is the documented fallback
  if the proxy proves unworkable with the MPA setup.
- No credentials, no auth — localhost tooling.

### 5. Explicitly NO `/viewport` endpoint

`.ggraph` is the spatial index — gpu-graph windows tiles client-side and
`edgeLimitForZoom` thins edges per frame. Duplicating bbox queries adds a
sync surface for zero gain at current scale. Revisit only if graphs outgrow
resident typed arrays (~10× current). Document in the module docstring.

## Tests (required by `bench/AGENTS.md`)

- **Unit:** each endpoint's happy path + param validation (`400` branches) +
  `404` branches, against a tiny fixture snapshot. No sockets — test
  `handle()` directly.
- **Expansion semantics:** depth-2 results contain no duplicate nodes;
  unknown center → `404`; `/neighbors?types=CALLS` parses and filters
  correctly (regression for the prototype's lambda-variable bug).
- **Identity:** nodeKey round-trip — service responses carry nodeKeys that the
  client's `nodeKeyToIndex` map resolves to the correct dense index; a fixture
  whose relate ids do NOT match array order still resolves correctly (the
  relate id is never exposed across the boundary).
- **Validation:** malformed nodeKey → `400`; well-formed but absent nodeKey →
  `404`; out-of-range `depth`/`limit`/`maxDepth` → `400`.
- **Path atomicity:** a path containing an unmappable hop is rejected whole.
- **Artifact agreement:** every graph endpoint returns `409` when the client's
  artifact param doesn't match the loaded snapshot — including after a service
  restart onto a different artifact sharing the same base revision;
  `/health` exposes the ID for the initial gate.
- **Startup validation:** unstamped snapshot and layout-stale snapshot both
  rejected before serving.

## Verification

1. From `bench/`: `uv run --extra test python -m
   cerberus_bench.reflex.service --snapshot <layout.rl> --port 5300` —
   `/health` returns ok, counts, and artifact ID.
2. `curl "localhost:5300/neighbors?nodeKey=<NodeKey>&depth=1&limit=50&artifact=<id>"`
   returns unique nodes with `viz_x`/`viz_y` and explicit edge endpoints;
   same request with a wrong `artifact` → `409`.
3. From `reflex-web/`: re-export `graph.json` (with NodeKeys + artifact ID)
   and run `node scripts/export_ggraph.mjs` to regenerate the paired
   `.ggraph`. Start the service, load `spike.html` — search hits center correctly,
   **Expand neighbors** draws the ego overlay, stale responses discarded on
   re-selection.
4. `curl -H "Origin: http://evil.example"` → response carries no
   `Access-Control-Allow-Origin` (or the request is refused).
5. `spike-shot.cjs`/`spike-zoom.cjs` still pass; service-down fallback
   verified by stopping the service.

Implementation verification used a matched JSON and binary export in
headless Chrome. Search and paths resolved logical keys to dense indices,
explicit expansion drew its overlay, and a delayed response was discarded
after reselection. A service restarted on a different artifact at the same
base revision returned `409`. Stopping it preserved client-side search.
A request with an untrusted Origin received no CORS header. The scoped
Reflex and SCIP suite passed 540 tests with one expected Neo4j opt-in skip.

## Decisions locked at review

- Module home: match entry-point conventions (`inspect`/`retrieval` style).
- Expand-neighbors: panel/inspector button on the selected node — never on
  plain click (click selects or completes a path).
- Snapshot strictness: layout-valid stamp **required**; unstamped or
  layout-stale snapshots are refused at startup.
- Transport: same-origin Vite proxy (`/svc` → `127.0.0.1:5300`) for v1; the
  service sends no CORS headers. Origin allowlist is the documented fallback.
- Validation: `400` malformed/out-of-range, `404` well-formed-but-absent.

## Non-goals

- No viewport/bbox endpoint (see §5).
- No force layout, no client-side physics — coords come from the snapshot.
- No auth/TLS — localhost tooling.
- No websocket/push — request/response suffices for the explorer loop.
