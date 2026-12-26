# Neo4j Adapter & Logical Snapshot Design

**Date:** 2026-12-25  
**Status:** Revised per Project Owner (Sol) review of ADR 0011  
**Scope:** `bench/cerberus_bench/reflex/adapters/neo4j/`, `bench/cerberus_bench/reflex/_neo4j.py`, and contract/seam/acceptance tests under `bench/tests/`.  
**Governing ADR:** [ADR 0011: Reflex Neo4j Cypher adapter and logical snapshot export](../../ADR/0011-reflex-neo4j-cypher-adapter.myst.md)

## Intent and Why

RelateDB (`adapters/relate/`) is Reflex's primary graph driver and durable `.rl` snapshot store, built behind `ports/cypher/` and `ports/graph/` using Ports & Adapters and GoF patterns. Neo4j is a secondary target, yet live Neo4j servers (such as a local Neo4j console running a restored AuraDB snapshot with rich annotations and GDS metrics) remain valuable both for running saved Cypher analytics and for exporting materialized graphs into Reflex for inspection.

Today, `_neo4j.py` and 16 standalone scripts call `neo4j.GraphDatabase.driver(...)` directly instead of going through an adapter. This design wraps the locked first-party `neo4j==6.4.1` PyPI package into `adapters/neo4j/`—mirroring `adapters/relate/`—and adds a consistent, streaming logical snapshot exporter over Bolt (`read_snapshot`) without building `neo4j-admin` wrappers or publishing directly to Neo4j via `reflex.build`.

## Goals, Non-Goals, and Anti-Goals

### Goals
- **Phase 1 — Driver, Facade & Bridge:**
  - Implement `ports/cypher/` contracts in `adapters/neo4j/`: `Neo4jRecord(CypherRecord)`, `Neo4jResult(CypherResult)`, `Neo4jTx(CypherTx)`, `Neo4jDriver(CypherDriver)`, and `Neo4jSession` / `Neo4jGraphDriver` / `connect_neo4j` (`GraphDriver` / `GraphSession`).
  - Enforce an opaque port value boundary rejecting native `neo4j` cell values (`Node`, `Relationship`, `Path`, `neo4j.time.*`, `neo4j.spatial.*`, `neo4j.vector.Vector`) at adapter materialization.
  - Define explicit Bolt session/cursor ownership, post-close result/consume behavior, original-exception preservation across cleanup failures, session-local `database` precedence, `CYPHER5` compatibility semantics, and `CypherDriverError` failure mapping.
  - Route `_neo4j.open_driver()` through `connect_neo4j()`.
  - Keep CI 100% serverless with full unit, contract, export, and static-seam tests.
- **Phase 2 — Logical Snapshot Export & Opt-In Live Acceptance:**
  - Implement `adapters/neo4j/snapshot.py` (`read_snapshot`, `snapshot_reader`) running both node and relationship scans inside **one explicit `READ_ACCESS` transaction** with a streaming transaction-scoped cursor (no second full `CypherResult._rows` cache).
  - Enforce Reflex's schema and `PropertyValue` contract explicitly, treating `ReflexRevision` as an imported stamp (0 stamps -> unstamped `GraphReader`, 1 stamp -> stamped `GraphSnapshot` publishable via `RelateStore`, >1 stamps -> explicit ambiguity diagnostic).
  - Add one opt-in live acceptance check against a restored Neo4j/Aura database verifying `CYPHER5` server configuration, saved analytics queries (using explicit portable projections instead of `RETURN p`), full node/edge canonical multiset fidelity, and `.rl` round-trip when single-stamped.

### Non-Goals
- Enabling `reflex.build` to publish directly into Neo4j or implementing a `CYPHER5` emitter in `cypher/compiler.py`.
- Returning portable `Path` objects across `ports/cypher/` in v1.
- Wrapping `neo4j-admin` backup/dump/restore CLI tools or implementing `Neo4jStore(GraphStore)` for `.backup`/`.dump` files.
- Rewriting the standalone legacy scripts (`annotate.py`, `arityaudit.py`, `audit.py`, `build.py`, `context.py`, `cpg.py`, `enrich.py`, `external.py`, `external_norm.py`, `external_scip.py`, `nodes.py`, `references.py`, `runtime_sig.py`, `structure.py`, `stubresolve.py`, `trace.py`) that still import `neo4j` directly outside `_neo4j.py`.
- Adding GDS, Aura Data API, or GraphQL features.

### Anti-Goals
- Letting native `neo4j.graph.Node`, `Relationship`, `Path`, `neo4j.time.*`, or `Vector` objects cross `Neo4jRecord` / `Neo4jResult` (even nested inside lists or maps).
- Running `read_snapshot` node and relationship scans in separate auto-commit transactions (`elementId()` is only guaranteed stable within one transaction).
- Using `session.execute_write(...)` / `execute_read(...)` inside `CypherDriver.transact()` (silent retries break `RelateDriver.transact()` single-attempt parity).
- Masking a primary query or callback exception with a secondary `rollback()` or `close()` failure.
- Importing `neo4j` outside `adapters/neo4j/` (except grandfathered legacy scripts explicitly accounted for in boundary checks until migrated).
- Validating snapshot export by node/edge counts alone instead of canonical node/edge multisets, properties, and parallel edge multiplicity.

## Constraints

- Locked `neo4j==6.4.1` PyPI dependency only (`bench/pyproject.toml`); add no new packages.
- `DESIGN.md` layer rules: `model/`, `ports/`, `cypher/`, `helpers/`, `app/`, and public facades never import `adapters/` or `neo4j`; every `__init__.py` declares `__all__`.
- Export streams Bolt rows without a second full `CypherResult._rows` cache; the materialized `GraphSnapshot` itself holds memory proportional to nodes, edges, and properties.
- Quiescent source precondition for v1 `read_snapshot`: Neo4j's read-committed isolation permits concurrent writers to become visible between scans, so v1 requires writers to be stopped (e.g., a restored benchmark/Aura database).

## Detailed Design

### Phase 1: Bolt Lifecycle & GoF Adapter (`adapters/neo4j/`)

- **`__init__.py`**: Declares `__all__` exporting `Neo4jDriver`, `Neo4jRecord`, `Neo4jResult`, `Neo4jTx`. (`session` and `snapshot` remain explicit submodule imports, mirroring `adapters/relate/`.)
- **`record.py` — `Neo4jRecord(CypherRecord)` & Portable Value Boundary**:
  - Defines `type PortableValue = None | bool | int | float | str | bytes | bytearray | list[PortableValue] | dict[str, PortableValue]`.
  - Validates every top-level and nested cell value recursively; native `neo4j.graph.Node`, `Relationship`, `Path`, `neo4j.time.*`, `neo4j.spatial.*`, `neo4j.vector.Vector`, and unknown types raise `CypherDriverError` with a message directing callers to project explicit fields.
  - Read-only `Mapping[str, Any]` wrapper over validated mapping rows (`__slots__ = ("_record",)`).
- **`result.py` — `Neo4jResult(CypherResult)`**:
  - Wraps a `neo4j.Result` cursor protocol (`__iter__`, `consume`), `is_owner_open: Callable[[], bool]`, and an optional `on_close: Callable[[], None]` callback.
  - Preserves pinned `CypherResult` semantics:
    - Lazy until `__iter__()` or `single()`.
    - `_materialized()` checks `is_owner_open()` before reading an unread cursor (raising `CypherDriverError` if the owning driver or tx already closed), converts rows through `Neo4jRecord` (enforcing the portable-value boundary), caches `_rows`, and runs `on_close()` in `finally` without masking any primary query/validation exception.
    - `single()` returns `None` immediately when already drained, or calls `_materialized()` and returns `rows[0] if rows else None` (never `neo4j.Result.single()`, which exhausts rows and warns on >1 record).
    - `consume()` is a safe no-op returning `None` when `_rows is not None` or already drained (`_consumed is True`)—so both cached and already-drained results remain safe after session/driver close (with drained results continuing to yield empty on `__iter__()` and `None` on `single()`). Only an unread cursor checks `is_owner_open()`, drains `self._cursor.consume()`, closes via `on_close()`, and marks `_consumed = True`.
  - Wraps `neo4j.exceptions.Neo4jError` and `DriverError` raised during iteration, `single()`, or `consume()` into `CypherDriverError`.
- **`tx.py` — `Neo4jTx(CypherTx)`**:
  - Wraps an open `neo4j.Transaction` with `active` and `invalidate()` guards.
  - `execute(query, params)` raises `CypherDriverError("transaction is no longer active")` once invalidated, and otherwise runs `self._tx.run(query, dict(params or {}))` wrapped in `Neo4jResult(cursor, is_owner_open=lambda: self._active, on_close=None)`.
- **`driver.py` — `Neo4jDriver(CypherDriver)`**:
  - `dialect = CYPHER5` (declaring the portable Cypher 5 subset targeted by Reflex callers, not asserting server default grammar).
  - `capabilities = CypherCapabilities(rollback=True, unwind_batching=True, call_subquery=True)`
  - `__init__(driver, *, database="neo4j", owns_driver=True)`, `connect(uri, auth=None, *, database="neo4j")`, and `from_env(*, database=None)`.
  - **Auto-commit execution (`execute(query, params, *, database=None)`):**
    - Raises `CypherDriverError` if closed.
    - Opens one short-lived `neo4j.Session` (`database=database or self._database`), tracks it in `_open_sessions`, and calls `session.run(query, dict(params or {}))` directly (no `execute_query` wrapper; `neo4j==6.4.1` `Session.run()`'s built-in one-shot driver retry for transient pre-stream failures applies to auto-commit only).
    - Attaches an `on_close` hook to `Neo4jResult` that removes and closes that `neo4j.Session` once materialized or consumed. Closing `Neo4jDriver` closes any remaining open sessions, abandoning unconsumed streams without guaranteeing server-side completion—callers requiring confirmation must materialize or `consume()` before close.
  - **Explicit transactions (`transact(fn)` and `read_transact(fn)`):**
    - Raises `CypherDriverError` if closed.
    - Opens a `neo4j.Session` (`WRITE_ACCESS` / `READ_ACCESS`, optional `database` override), opens `tx = session.begin_transaction()`, wraps in `Neo4jTx(tx)`, commits on normal return, rolls back on `BaseException` (preserving the original callback/query exception even if rollback or close also fails), and in `finally` calls `neo4j_tx.invalidate()` and closes `tx` / `session`.
    - Any `Neo4jError` / `DriverError` at session open, statement submission, row fetch, or commit raises `CypherDriverError` (`from exc`).
  - **Streaming helper for bounded-memory export:** `_run_read_stream(fn, *, database=None)` opens one `READ_ACCESS` session + `begin_transaction()` and passes the transaction cursor runner directly to `fn`, preserving original errors across rollback/close and avoiding `Neo4jResult._rows` caching.
  - **`close()` / `closed`**: Idempotently closes tracked open sessions (suppressing per-session cleanup errors on abandoned streams so remaining sessions and the driver always release) and (when `owns_driver=True`) calls `self._driver.close()`.
- **`session.py` — `Neo4jSession`, `Neo4jGraphDriver`, `connect_neo4j`**:
  - Mirrors `adapters/relate/session.py` with **session-local `database` precedence** and single-session causal ordering:
    - `Neo4jGraphDriver.session(*, database: str = "")` creates a `Neo4jSession(self._driver, database=database or None)`, never mutating `Neo4jDriver._database` or redirecting sibling callers.
    - `Neo4jSession` lazily opens and reuses one native `neo4j.Session` across `run()` (`close_on_read=False`) and `execute_write(fn, *args, **kwargs)` so Neo4j drains pending auto-commit cursors at `begin_transaction()`, closing that session on `close()` / `__exit__()` (suppressing cleanup errors when exiting on an exception).
    - `connect_neo4j(...)` constructs `Neo4jGraphDriver(Neo4jDriver.from_env(...))` (or accepts `uri` / `auth` / `database`).
- **Legacy Bridge (`_neo4j.py`) & Boundary Rule:**
  - `open_driver(graph_driver=None)` opens `connect_neo4j()` when `graph_driver is None` instead of importing `neo4j.GraphDatabase`.
  - Boundary tests verify `neo4j` is imported only inside `adapters/neo4j/` plus the 16 explicitly enumerated legacy modules (`annotate.py`, `arityaudit.py`, `audit.py`, `build.py`, `context.py`, `cpg.py`, `enrich.py`, `external.py`, `external_norm.py`, `external_scip.py`, `nodes.py`, `references.py`, `runtime_sig.py`, `structure.py`, `stubresolve.py`, `trace.py`) until retired or migrated.

### Phase 2: Consistent Logical Export (`adapters/neo4j/snapshot.py`)

- **Quiescent Single-Transaction Streaming Export (`read_snapshot(driver, *, database=None) -> GraphSnapshot`):**
  - Requires a `Neo4jDriver` (or compatible single-transaction streaming source) rather than an auto-commit `Executor`.
  - Executes both scans inside **one explicit `READ_ACCESS` transaction** (`begin_transaction()`):
    1. `MATCH (n) RETURN elementId(n) AS id, labels(n) AS labels, properties(n) AS props`
    2. `MATCH (a)-[r]->(b) RETURN elementId(a) AS a, elementId(b) AS b, type(r) AS kind, properties(r) AS props`
  - Streams each record directly into `nodes` and `edges` dicts without caching a duplicate `Neo4jResult._rows` list.
  - **Quiescent source requirement:** Explicitly documented as a v1 precondition under Neo4j read-committed isolation.
  - **Parallel-edge ordinals:** `EdgeKey` sequence indices assigned per `(kind, start, end)` are snapshot-local; cross-export equality compares canonical node and edge multisets.
- **Schema, Property Validation & Diagnostics:**
  - **Supported labels:** `node_key_of` labels (`Function`, `Class`, `Variable`, `File`, `Repository`, `Module`, `Chunk`, `ExternalFunction`, `ExternalClass`, `ReflexRevision`, `ReflexEvidence`). Unknown/unkeyable nodes raise `ValueError`.
  - **Supported properties (`PropertyValue`):** `None` values are omitted; non-null values must pass `is_property_value` (`bool`, int64 `int`, finite `float`, `str`, and homogeneous `list` thereof). Unsupported values raise `ValueError` naming the entity and property key.
  - **Integrity checks:** Fails loudly on duplicate `NodeKey`s and unresolved `elementId` endpoints.
- **Imported Revision Provenance & Reader Support:**
  - `ReflexRevision` is treated as an imported provenance stamp (not re-verified against local workspace files).
  - **0 stamps:** `base_revision = None` (valid for `snapshot_reader()` inspection via shared `SnapshotReader` in `adapters/snapshot_reader.py`; rejected by `RelateStore.publish()` with `UnstampedSnapshotError`).
  - **1 stamp:** `base_revision = revision_from_nodes(nodes)` (valid for inspection and `.rl` publication).
  - **>1 stamps:** Rejected immediately by `read_snapshot` with a `ValueError` ambiguity diagnostic.

## Testing & Acceptance Plan

1. **Phase 1 Serverless Tests (`bench/tests/test_reflex_neo4j_driver.py`, `test_reflex_static_seams.py`, `test_reflex_public_exports.py`, `test_reflex_object_boundaries.py`):**
   - Portable cell validation (rejecting native `Node`, `Relationship`, `Path`, temporal, spatial, and `Vector` values at top level and inside lists/dicts).
   - `CypherDriver` contract tests with fake `neo4j` objects: parameter forwarding, lazy/idempotent `Neo4jResult`, non-raising multi-row `single()`, `consume()` before/after materialization (including post-close `consume()` no-op on cached rows and drained-result empty state), error on unread result after owner close, mid-cursor failure latching, `Neo4jTx` commit/rollback/escape guard, original-exception preservation when rollback or close fails, abandoned auto-commit stream cleanup on `driver.close()`, session-local `database` override isolation, `Neo4jSession` sharing one native session across `run()` and `execute_write()`, `Neo4jError`/`DriverError` -> `CypherDriverError` across session-open/submit/fetch/commit, and `_neo4j.open_driver()` bridge.
   - Static seam + object-boundary Pyrefly probes and facade/legacy-allowlist export checks.
2. **Phase 2 Serverless Export Tests (`bench/tests/test_reflex_neo4j_snapshot.py`):**
   - Single-transaction enforcement, streaming cursor verification (no `Neo4jResult._rows` cache), canonical node/edge multiset parity (ignoring snapshot-local edge ordinals while preserving multiplicity and properties like `node2vec`, `graphEmbedding`, `louvain`, `reflex_purpose`), 0-stamp `GraphReader` vs. `RelateStore.publish()` `UnstampedSnapshotError`, 1-stamp `.rl` round-trip, >1-stamp ambiguity `ValueError`, and error diagnostics for duplicate `NodeKey`, unresolved `elementId` endpoint, unsupported property value, and unkeyable label.
3. **Opt-In Live Acceptance Test (skipped by default in CI; enabled via explicit env flag against a restored Neo4j copy):**
   - Verifies server Cypher language configuration (`CYPHER5` compatibility), runs the saved annotation inventory query and the cross-community dependency query (rewritten to project explicit portable fields rather than `RETURN p`), exports via `read_snapshot()`, verifies canonical multiset/multiplicity, provenance, and representative `reflex_purpose`, `louvain`, `node2vec`, and `graphEmbedding` values, and—when a single `ReflexRevision` exists—publishes/reopens `.rl` via `RelateStore` and compares canonical graphs.
