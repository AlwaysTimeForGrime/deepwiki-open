# Cypher Query Service Plan

Add `POST /cypher` and `POST /expand` to the Reflex query service so
`reflex-web` can reach Bloom-grade parity: parameterized Cypher with a
dual topology+table projection, and multi-source neighborhood expansion for
scene building.

Scope: `bench/cerberus_bench/reflex/` only. All `reflex-web` work (scene
state, Cypher drawer, results table, search phrases, perspectives) is owned
elsewhere; this document defines the wire contract that client consumes.

This revision incorporates review feedback: native Relate read-only mode,
execution-bounded queries, a pinned table/topology contract, a single global
expansion budget, POST-only `/expand`, plan-derived read-only
classification, and an explicit peak-memory decision.

## Decisions already locked

- `artifact=<64-hex>` remains a hard consistency boundary on every route,
  including POST. It travels in the **query string** (not the JSON body) so
  `QueryService.handle()` stays uniform across GET and POST. `400` on
  malformed/missing, `409` on mismatch — unchanged semantics.
- `cli/service.py` stays a dumb transport shim: Host check, body size cap,
  JSON parse, POST framing. All validation, read-only enforcement, bounds,
  and dispatch live in `app/exploration/service.py` so tests and future
  callers inherit the same guardrails.
- `/expand` is **POST-only**. Repeated `nodes` params would conflict with
  the existing single-value-per-param validator; a JSON body carries the
  list cleanly.
- Edge identity in responses is the `{s, t, type}` triple (same shape as
  `/neighbors` edges) — no parallel-edge occurrence numbers, matching the
  client's scene identity contract.
- `:5300` stays strictly read-only and stateless over the immutable `.rl`
  snapshot. No write endpoints, no mutable server state. Saved queries and
  perspectives are client-side (`localStorage`) concerns.
- The baked weighted-FR layout remains the canonical spatial substrate; the
  client layers scene state on top rather than running live layout.

## Phase 1 — Transport: `cli/service.py`

Add `do_POST` beside the existing `do_GET`:

- Same loopback `Host` allowlist check (`127.0.0.1:{port}` /
  `localhost:{port}`) → `403` otherwise.
- `urlsplit`/`parse_qs` on the query string (`max_num_fields=16`,
  `keep_blank_values=True`) → `400` on `ValueError`.
- Read `Content-Length`; reject missing/invalid, `> 65536` bytes with
  `400`. Read exactly `Content-Length` bytes, `json.loads` → `400` on
  failure. Body must decode to a JSON object; reject duplicate object keys
  (detect via `object_pairs_hook` that raises on dupes) → `400`.
- Forward `(path, params, body)` to `service.handle(path, params, body)`.
  `do_GET` calls `handle(path, params)` — keep `body` optional
  (`Mapping[str, object] | None = None`) so existing callers/tests are
  unaffected.
- `main()`: after `store.open(reference)`, construct the Cypher backend
  (below) and pass it into `QueryService`. When absent, `/expand` still
  works (it needs no engine); `/cypher` returns
  `503 {"error": "cypher unavailable"}`.

POST framing (body cap, duplicate-key rejection, non-object body) is part of
required acceptance coverage exercised **through HTTP** — use
`http.client` against a server bound to port 0, or an equivalent in-process
request path. Do not leave it as untested transport code.

## Phase 2 — Cypher backend: `app/exploration/cypher.py` (new)

`SnapshotCypher` wraps relate primitives bound to the exact artifact bytes
the service validated:

- Copy the `.rl` bytes to a `tempfile.mkdtemp()` file (verify sha256 ==
  `artifact_id` while copying, mirroring `RelateStore.open`), then connect
  with **`relate.connect(str(tmp), read_only=True)`** — native read-only
  mode refuses writes and checkpoints at the engine level (verified:
  `connect(..., read_only=True)` exists in relate 1.7.0 and arms read access
  for every statement on the connection).
- Set `connection.statement_timeout` to a bounded value (e.g. `10.0`s;
  make it a constructor constant) so a pathological query cannot occupy the
  single-threaded server indefinitely. A cancelled statement must surface
  as a bounded error (`400`/`503` per classification below), not a hang.
- Expose a small internal execute path, not `RelateDriver.execute`:
  - `connection.execute(query, params, read_only=True)` per-statement mode
    as defense in depth, or `begin(read_only=True)` + `rollback()` in
    `finally` for explicit transactions. Either way **every** transaction
    ends in rollback — never commit.
  - Do not route through `RelateDriver.transact` (it commits on success).
- **Peak-memory decision (explicit): peak query memory is UNBOUNDED and
  that is ACCEPTED for this service.** Artifact size does not bound query
  memory — cartesian products and path enumeration can produce results
  much larger than the snapshot itself. Verified on relate 1.7.0: the
  native engine materializes the full result into the cursor's backing
  Python list at `execute` time — `fetchmany(limit+1)` bounds record
  *wrapping/conversion* and the response, but not peak memory. The actual
  mitigations are: loopback-only single-user dev service;
  `statement_timeout` bounds wall-clock; the JSON byte budget bounds what
  crosses HTTP. `fetchmany` is still used to avoid double conversion cost.
  A hard memory bound would require engine-level result streaming that
  relate 1.7.0 does not expose — out of scope for a dev service.
- Startup maps (one-time, two queries — measure; expected ~1–3 s on the
  8.7k-node / 50k-edge artifact):
  - `MATCH (n) RETURN elementId(n) AS id, labels(n) AS labels, properties(n) AS props`
    → `element_id → NodeKey` via `node_key_of` (same as `read_snapshot`).
  - `MATCH (a)-[r]->(b) RETURN elementId(r) AS id, type(r) AS kind, elementId(a) AS s, elementId(b) AS t`
    → `element_id → (kind, start_key, end_key)` for topology extraction.
    Parallel-edge occurrence numbers are **not** needed — edge identity on
    the wire is the `{s,t,type}` triple.
  - Eager at startup preferred (simpler); lazy-on-first-`/cypher` is
    acceptable if startup cost proves annoying.
- `execute(query, params, limit) -> dict`:
  - Pre-flight via `connection.classify(query, params)` (see Guardrails),
    then run the statement.
  - **Bound Python-side conversion**: use the relate `Cursor`
    (`fetchmany(limit + 1)`), NOT `RelateResult` iteration —
    `RelateResult` wraps every native row before yielding the first.
    Convert at most `limit + 1` rows to Python dicts; `truncated` when the
    extra row exists. (Peak memory note: see the accepted-risk decision
    above — the native side has already materialized.)
  - **Response-size budget**: cap total serialized payload (e.g. 1–4 MB);
    large cells (long strings, big property maps, path expansions) get
    truncated with a marker rather than allowed to blow up the response.
    Define the budget as a constant and enforce during serialization.
    `truncated` is `true` when **either** rows were omitted by the row cap
    **or** content was omitted by the byte budget; add
    `truncatedBy: "rows" | "bytes" | "both" | null` so the client can tell
    which bound fired.
  - **Topology reflects survivors**: `nodeKeys`/`edgeKeys` are collected
    during serialization of the rows actually emitted — after row cap AND
    byte-budget truncation — so topology can never reference entities the
    client never received.
  - `columns`: column names in cursor order from cursor metadata
    (`cursor.columns`/`description`), preserved even on empty results.
  - `rows`: **positional arrays aligned to `columns`** (not dicts) — pins
    the contract and halves payload size.
  - `nodeKeys` / `edgeKeys`: deduplicated, sorted. Any elementId absent
    from the maps is dropped.
  - `elapsedMs`: wall time of execute + materialization.

## Phase 3 — Routes: `app/exploration/service.py`

`handle(path, query, body=None)`:

- Existing artifact enforcement runs first for every route including POST
  (query string params, `parse_qs` shape `dict[str, list[str]]`).
- `POST /cypher`:
  - Body contract: `{"query": str, "params": {...}?, "limit": int?}`.
    `query` required non-empty string (cap length, e.g. ≤ 16 KB);
    `params` optional object of JSON scalars/lists; `limit` optional,
    validated `1..2000` — out-of-range → `400`.
  - Read-only guard → `400 {"error": ..., "code": "readonly"}`.
  - Query-shape errors (parse/plan) → `400 {"error": str, "code":
    "syntax"}`; statement-timeout cancellations → `400` with
    `{"code": "timeout"}` (deterministic, client-actionable — not 503,
    since retrying the same query will just time out again); genuine
    engine faults → `500`. Map relate exception types conservatively;
    classify timeout separately from syntax.
  - Backend absent → `503 {"error": "cypher unavailable"}`.
  - Success → `200 {columns, rows, nodeKeys, edgeKeys, elapsedMs,
    truncated, truncatedBy}` — `truncatedBy` is present on **every**
    successful response (`"rows" | "bytes" | "both" | null`).
- `POST /expand` (POST-only):
  - Body: `{"nodes": [nodeKey, ...]}` (1..50), optional `"types"` — a JSON
    **list of rel-type name strings** (e.g. `["CALLS", "IMPORTS"]`), not a
    comma string; `"depth"` (1..3, default 1); `"limit"` (1..2000, default
    200).
  - **One global expansion budget**: seed a single BFS queue with the
    deduplicated source set; sources count toward `limit`. Deterministic
    discovery order (sorted by encoded nodeKey, matching `_ordered`).
    Reject `limit < len(unique_sources)` → `400`. Shared visited set across
    all sources — no per-source `_walk` calls (they'd diverge under the cap).
  - Induced edges: deduplicate `{s,t,type}` triples before applying
    `_EDGE_LIMIT` (2000); sort like `_neighbors`.
  - Return `{"nodeKeys": [...encoded...], "edges": [{"s","t","type"}, ...]}`.
  - Unknown nodeKey → `404`; bad params → `400`.
- `/health` unchanged — retains existing artifact-discovery behavior and
  does not require the Cypher backend.

## Topology contract (pinned)

`nodeKeys`/`edgeKeys` are populated **only from graph entities returned in
the rows actually produced** — never from intermediate matches the query
computed internally. Concretely:

- Walk each returned row's positional values recursively:
  - `relate.Node` → look up `element_id` in the node map → encoded
    `nodeKey`.
  - `relate.Relationship` → `{s, t, type}` triple via endpoint elementIds.
  - `Path` values (relate returns a distinct path type — confirmed in
    review) → walk its node and relationship elements explicitly; do not
    rely on `str(path)`.
  - `list` → recurse; property `dict`/map values → recurse into values.
- Scalars contribute nothing — a scalar-only result legitimately returns
  **empty** `nodeKeys`/`edgeKeys`.
- Acceptance coverage **must** pin both directions: a scalar/property-map
  query asserts `nodeKeys == []` and `edgeKeys == []`, and a path/entity
  query (`MATCH p = (a)-[:CALLS*1..2]->(b) RETURN p LIMIT 5`) asserts the
  **exact** expected nodeKeys/edgeKeys for the fixture — not merely
  "populated".
- `nodeKeys`/`edgeKeys` use `encode_node_key` JSON-tuple strings identical
  to `/search`, `/neighbors`, `/path` — the client resolves them against
  `graph.json` `nodeKey` fields.

## Wire format details

- `columns`: `list[str]` in cursor order.
- `rows`: `list[list[cell]]`, positional, aligned to `columns`.
- Cell serialization:
  - `relate.Node` → `{"node": "<encoded nodeKey>", "label": "<name|qualified_name|path>", "labels": [...]}`
  - `relate.Relationship` → `{"edge": "<type>", "s": "<nodeKey>", "t": "<nodeKey>"}`
  - `Path` → `{"path": {"nodes": [<node cell>, ...], "relationships": [<rel cell>, ...]}}`
    — pinned shape; the table renders a compact `a → b (n hops)` summary
    derived from `nodes[0]`/`nodes[-1]` labels.
  - `list` → recurse element-wise; `dict` → recurse; scalars
    (`str/int/float/bool/None`) → as-is; anything else → `str(value)`.
  - `label` picks `name`, then `qualified_name`, then `path` prop — same
    precedence as `_brief`.
- All output JSON-safe; non-finite floats → `null`.

## Guardrails (read-only enforcement — layered)

1. **Native read-only connection**: `relate.connect(..., read_only=True)`
   on the verified temp copy — the engine itself refuses writes. This is
   the enforcement boundary.
2. **Plan-derived pre-flight**: `connection.classify(query, params)`
   (relate 1.7.0, ADR-0773 — classifies the statement *as sent* with bound
   parameters, executes nothing, never opens a transaction) returns a
   `ResultSummary` whose `query_type` is `r`/`w`/`rw`/`s`. Verified on the
   installed build: `MATCH`, `RETURN`, `PROFILE`, `EXPLAIN`, and
   `CALL db.labels()` all classify `r`. Allow only `query_type == "r"`;
   `w`/`rw`/`s` → `400 code=readonly`. `classify` raises the same parse
   errors `execute` would — map those to `code=syntax`.
3. **Transaction hygiene**: any explicit transaction rolls back in
   `finally`; autocommit read statements cannot mutate under
   `read_only=True` anyway.

Test that proves the native guard (not just the regex): attempt a write
that bypasses pre-flight (e.g. via a code path that skips classification,
or an exotic write form), observe rejection, then run a read on the same
connection and verify it succeeds and data is unchanged.

## Testing (`bench/tests/test_reflex_service.py` style)

- `QueryService` contract tests: backend absent → `/cypher` `503` while
  `/expand` and `/health` still succeed; artifact missing/malformed/
  mismatch → `400`/`409` on both POST routes.
- POST framing **through HTTP** (required): oversize `Content-Length` →
  `400`; malformed JSON → `400`; duplicate object keys → `400`; non-object
  body → `400`.
- `SnapshotCypher` tests over a small published `.rl`:
  - Scalar projection: columns/rows positional alignment, **`nodeKeys` and
    `edgeKeys` empty**, `truncated` false.
  - Over-limit → `truncated: true`, `truncatedBy: "rows"`, rows capped at
    `limit`.
  - **Path/entity query** populates `nodeKeys`/`edgeKeys` with the **exact**
    expected keys for the fixture.
  - Byte budget: oversized cells truncated, `truncatedBy` reflects
    `"bytes"`/`"both"`; assert the **encoded byte count of the complete
    response — rows plus topology** — stays within budget.
  - `$param` substitution works.
  - Write attempts (`CREATE`, `MERGE`, `SET`, `DELETE`, obfuscated via
    comments/strings) → `400 code=readonly` via `classify`; verify counts
    unchanged.
  - Native-guard test per Guardrails §3.
  - Statement timeout: a deliberately slow query → `400 code=timeout`,
    server still answers `/health` afterward (single-threaded-server
    regression).
- `/expand`: multi-source dedupe under one budget, `limit < sources` →
  `400`, `types` filter, depth/limit clamps, deterministic order, unknown
  key → `404`, induced-edge dedupe + cap.

## Verification

- `uv run --project bench -m pytest bench/tests/test_reflex_service.py`
  (plus new tests as fits conventions).
- Live check:
  `python -m cerberus_bench.reflex.service --snapshot
  bench/data/relate/reflex-self-layout-hier.rl` then
  `POST /cypher?artifact=<id>` with
  `{"query": "MATCH (f:Function) RETURN f.name, f.pagerank ORDER BY f.pagerank DESC LIMIT 5"}`
  — expect 5 positional rows and **empty** `nodeKeys`/`edgeKeys` (scalar
  projection), `elapsedMs` reasonable. Then
  `{"query": "MATCH (f:Function) RETURN f LIMIT 5"}` — expect populated
  nodeKeys — and `MATCH p = (a)-[:CALLS*1..2]->(b) RETURN p LIMIT 5` for
  path topology. Plus an `/expand` call on a hub nodeKey.

## Explicit non-goals

- No writes of any kind; no server-side saved queries/perspectives/history.
- No live force layout or subgraph re-layout — client uses baked coords.
- No changes to `GraphStore`/`GraphReader` ports; `SnapshotCypher` is a
  service-local adapter, not a new port.
- No authentication (loopback-only Host check stays the boundary).
- `/expand` stays POST-only; no GET variant.
