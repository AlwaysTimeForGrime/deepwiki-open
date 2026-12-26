---
title: "Reflex Neo4j Cypher adapter and logical snapshot export"
description: "Adapt the official neo4j==6.4.1 Python driver behind ports/cypher/ as a first-class GraphDriver/CypherDriver citizen alongside RelateDB, with single-transaction streaming snapshot export."
date: 2026-12-25
keywords:
  - reflex
  - neo4j
  - relatedb
  - cypher
  - ports-and-adapters
  - gof
  - typing
label: adr-0011
---

# Reflex Neo4j Cypher adapter and logical snapshot export

- **Status:** Accepted
- **Decision owner:** Reflex / Evaluation Bench (`bench/cerberus_bench/reflex`)
- **Consulted:** Project Owner (Sol)
- **Supersedes:** none
- **Related:** [Neo4j Adapter Design](../superpowers/specs/2026-12-25-neo4j-adapter-design.md), [Reflex Architecture & Migration Plan](../../bench/cerberus_bench/reflex/DESIGN.md), [ADR 0008](0008-apiv2-precomputed-symbol-snapshot.myst.md)

## Context and Problem Statement

RelateDB (`adapters/relate/`) is Reflex's primary graph driver and durable `.rl` snapshot store, cleanly isolated behind `ports/cypher/` (`CypherDriver`, `CypherTx`, `CypherResult`, `CypherRecord`, `Executor`, `TransactionRunner`, `GraphDriver`, `GraphSession`) and `ports/graph/` (`GraphReader`, `GraphStore`). Although Neo4j has moved to a secondary backend, live Neo4j servers—including local Neo4j console instances restored from richly annotated AuraDB snapshots containing LLM annotations (`reflex_purpose`, `reflex_role`) and GDS metrics (`louvain`, `pagerank`, `node2vec`, `graphEmbedding`)—must remain usable as a first-class target for Cypher queries and as a source of materialized Reflex graphs for inspection.

Today, Neo4j is not adapted behind `ports/cypher/`: `_neo4j.py` and 16 standalone legacy modules (`annotate.py`, `arityaudit.py`, `audit.py`, `build.py`, `context.py`, `cpg.py`, `enrich.py`, `external.py`, `external_norm.py`, `external_scip.py`, `nodes.py`, `references.py`, `runtime_sig.py`, `structure.py`, `stubresolve.py`, `trace.py`) import `neo4j.GraphDatabase` directly, bypassing dialect/capability contracts, `CypherResult` invariants, transaction lifecycle guards, and layer boundaries. Meanwhile, `neo4j==6.4.1` has semantics that diverge silently from RelateDB if exposed raw:

- Wrapping `neo4j.Record` alone only hides the outer row type: a returned cell (or nested list/map element) can still carry a native `neo4j.graph.Node`, `Relationship`, `Path` (such as `RETURN p` in `AURA-gds-bench-results.md`), `neo4j.time.*`, `neo4j.spatial.*`, or `neo4j.vector.Vector` across the port boundary unnoticed.
- `neo4j.Result.single(strict=False)` exhausts the cursor, discards rows after the first, and emits a warning on multi-row results—violating `CypherResult.single()`'s pinned contract that materialized rows remain iterable afterward.
- `neo4j.Session.execute_write()` / `execute_read()` automatically retry transient failures—violating `CypherDriver.transact()`'s single-attempt commit/rollback guarantee.
- `neo4j.Driver.execute_query()` eagerly materializes `(records, summary, keys)` and chains a `BookmarkManager`—breaking lazy-until-iterated `CypherResult` semantics and unbuffered `consume()`.
- Neo4j guarantees `elementId()` stability only within a single transaction, and `CypherResult` caches all rows in memory on first iteration—creating consistency and heap hazards on constrained JVMs (e.g., a 256MB Neo4j console) if a naive two-query `Executor` scan exports a snapshot.

How should Reflex integrate the first-party `neo4j==6.4.1` PyPI package as a first-class `CypherDriver` / `GraphDriver` citizen alongside RelateDB so consumers depend strictly on Reflex's domain and port contracts without ever coupling to Neo4j driver internals?

## Decision Drivers

- **Opaque consumer boundary:** Consumers above `adapters/` depend solely on `ports/cypher/`, `ports/graph/`, and `model/graph/`; neither native `neo4j` handles nor native wire/graph cell values (`Path`, `Node`, `Relationship`, temporal/spatial types) may cross the port.
- **First-party package reuse:** Wrap the locked `neo4j==6.4.1` PyPI package (with optional drop-in `neo4j-rust-ext==6.4.1.*` compatibility) rather than reimplementing Bolt or shelling out to `neo4j-admin`.
- **Contract parity with RelateDB:** Preserve every `CypherDriver`, `CypherTx`, `CypherResult`, `CypherRecord`, `GraphDriver`, and `GraphSession` behavioral invariant, with explicit lifecycle, error-preservation, and `CYPHER5` compatibility semantics.
- **Consistent, streaming logical export:** Read `GraphSnapshot`s from a live/restored Neo4j database inside one explicit `READ_ACCESS` transaction using a streaming cursor path (avoiding a second full `CypherResult` row cache), with explicit provenance and schema diagnostics.
- **Modern Python 3.14 typing & GoF discipline:** Satisfy `bench/pyrefly.toml` (`strict`, Python 3.14) using `typing.python.org/en/latest/spec/` constructs (`object` over `Any` at validation boundaries, `TypeGuard`, `@override`, PEP 695 generics, structural `Protocol`s, `assert_never`) and apply GoF patterns only where a real seam demands them.
- **Serverless CI:** Every unit, contract, export, and static-seam check must run offline with no Neo4j JVM required, paired with one opt-in live acceptance verification.

## Considered Options

- **Option 1: Thin Object Adapter + Facade + Streaming Single-Tx Export (`adapters/neo4j/` + `_neo4j.py` bridge) (Selected)**
  - Implement `ports/cypher/` via GoF **Object Adapter** (`Neo4jDriver`, `Neo4jTx`, `Neo4jResult`, `Neo4jRecord`) and **Facade** (`Neo4jGraphDriver`, `Neo4jSession`, `connect_neo4j`) over `neo4j==6.4.1`, rejecting non-portable native cell values at the port boundary.
  - Add a dedicated single-`READ_ACCESS`-transaction streaming exporter (`read_snapshot`, `snapshot_reader`) without forcing Neo4j into `GraphStore` (`neo4j-admin` file artifacts).
  - Bridge `_neo4j.open_driver()` to `connect_neo4j()`.
- **Option 2: Thin Driver Adapter Only (No Logical Snapshot Export)**
  - Same `Neo4jDriver` / `Neo4jGraphDriver` adapter and `_neo4j.py` bridge, but no `read_snapshot` / `snapshot_reader`.
- **Option 3: Inheritance-Based Wrapper (`class Neo4jDriver(neo4j.Driver, CypherDriver)`) or Raw `execute_query` Delegation**
  - Subclass `neo4j` concrete classes or delegate directly to `driver.execute_query()` / `session.execute_write()`.
- **Option 4: Full `GraphStore` via `neo4j-admin` + `CYPHER5` Compiler Emitter + Full 16-Module Rewrite**
  - Wrap `neo4j-admin` backup/dump/restore into `Neo4jStore(GraphStore)`, add a `CYPHER5` emitter in `cypher/compiler.py`, and rewrite all 16 standalone legacy modules immediately.

## Decision Outcome

Chosen option: **Option 1 — Thin Object Adapter + Facade + Single-Transaction Streaming Logical Export (`adapters/neo4j/`)**, because it gives Neo4j first-class status under the exact `ports/cypher/` contracts used by `RelateDriver`, isolates all `neo4j==6.4.1` quirks and native cell types behind `adapters/neo4j/`, supports consistent streaming extraction from live/restored Neo4j databases into `GraphSnapshot` / `GraphReader` (and `.rl` via `RelateStore` when stamped), and avoids the heavy operational coupling of wrapping `neo4j-admin` or rewriting back-burnered legacy scripts.

## Design Invariants

1. **Dependency firewall:** `neo4j` and `neo4j.exceptions` are imported exclusively inside `bench/cerberus_bench/reflex/adapters/neo4j/` (plus the explicitly tracked legacy direct-driver modules until retired/migrated). `model/`, `ports/`, `cypher/`, `helpers/`, `app/`, and package facades never load `neo4j` or `adapters.neo4j`.
2. **Portable Cypher port value boundary (v1):**
   - Only provider-neutral cell values may cross `Neo4jRecord` / `Neo4jResult`: `None`, `bool`, `int`, `float`, `str`, `bytes`, `bytearray`, or recursively `list` / `dict` containing only portable values (with `str` dict keys).
   - Returning native Neo4j objects—including `neo4j.graph.Node`, `neo4j.graph.Relationship`, `neo4j.graph.Path`, `neo4j.time.*`, `neo4j.spatial.*`, `neo4j.vector.Vector`, or any other non-portable object, at top level or nested inside a `list`/`dict`—fails loudly at the adapter boundary (`Neo4jRecord` / `Neo4jResult` materialization) with `CypherDriverError`, instructing callers to return explicit projections (such as `elementId()`, `labels()`, `properties()`).
   - Portable `Path` values across `ports/cypher/` are explicitly out of scope for v1; any benchmark or acceptance query that previously returned `p` must be rewritten to project explicit fields.
3. **`CYPHER5` compatibility contract:**
   - `Neo4jDriver.dialect = CYPHER5` declares the **portable Cypher 5 query subset that Reflex callers target for Neo4j**. It does **not** enforce or guarantee the target Neo4j server's configured default query language for unprefixed statements (a Neo4j 2025.x/2026.x or restored Aura database may default to Cypher 25 independently of `neo4j==6.4.1`).
   - Live acceptance checks against a restored Neo4j database must explicitly state and verify the target database's Cypher language setting (or Cypher 5 compatibility of the executed statements).
4. **Exact `CypherResult` behavioral parity and closed-owner lifecycle:**
   - `Neo4jResult` is lazy until `__iter__()` or `single()`, materializes once into `list[CypherRecord]` via `__iter__()`, returns the first row or `None` on `single()` without raising or discarding remaining rows, drains unmaterialized cursors on `consume()` (so subsequent iteration yields `()`), and preserves already-materialized rows across `consume()`, session close, and `driver.close()`.
   - Calling `consume()` on an **already-materialized** `Neo4jResult` after its underlying `neo4j.Session` / `Driver` has closed is an idempotent no-op that preserves cached rows and does not touch the closed native cursor.
   - An **already-drained** `Neo4jResult` (`consume()` completed while the owner was open) stays empty after its owning `Neo4jDriver` or `Neo4jTx` closes: `__iter__()` yields empty, `single()` returns `None`, and repeated `consume()` is a no-op.
   - Calling `__iter__()`, `single()`, or `consume()` on an **unread** `Neo4jResult` (neither materialized nor drained, so it still needs to read its native cursor) after its owning `Neo4jDriver` or `Neo4jTx` has closed raises `CypherDriverError`.
   - Closing a `Neo4jDriver` (or owning session) while an auto-commit `Neo4jResult` remains unconsumed/unmaterialized finalizes/abandons the open native stream without guaranteeing server-side statement completion; callers requiring confirmation **must** materialize or `consume()` the result before closing.
5. **Bolt session ownership, session-local `database`, and failure/cleanup preservation:**
   - A `neo4j.Session` is never shared across concurrent callers (Neo4j sessions are not thread-safe).
   - `Neo4jDriver.execute()` opens one short-lived `neo4j.Session`, binds it to `Neo4jResult` via an idempotent `on_close` finalizer, closes that session as soon as `Neo4jResult` finishes materializing or `consume()` drains it, and tracks open sessions so `Neo4jDriver.close()` closes any abandoned unconsumed streams.
   - `Neo4jDriver.transact()` and `read_transact()` open one dedicated `neo4j.Session`, execute inside a single-attempt `session.begin_transaction()`, invalidate `Neo4jTx` in `finally`, and close both `Transaction` and `Session` on exit.
   - `Neo4jGraphDriver.session(database="...")` returns a `Neo4jSession` carrying a **session-local** `database` override (never mutating `Neo4jDriver._database` or redirecting sibling sessions) and lazily reuses **one native `neo4j.Session`** across `run()` (`close_on_read=False`) and `execute_write()` so Neo4j drains pending auto-commit cursors at `begin_transaction()`; `Neo4jSession.close()` / `__exit__()` owns closing that session (suppressing cleanup errors when exiting on an exception).
   - `Neo4jError` and `DriverError` raised when opening a session, submitting a statement (`run`), fetching/draining rows (`__iter__`, `single`, `consume`), or committing (`commit`) are mapped to `CypherDriverError` (`from exc`).
   - **Original-exception preservation:** If a user callback or query fails inside `transact()`, `read_transact()`, `_run_read_stream()`, or `Neo4jResult` materialization/drain, the original callback or query exception is preserved and re-raised even if subsequent `rollback()` or `close()` cleanup also raises.
6. **Single-transaction, quiescent, streaming export:**
   - `read_snapshot` executes both `elementId()` scans inside one explicit `READ_ACCESS` transaction (`begin_transaction()`), guaranteeing `elementId()` consistency and streaming Bolt rows without a second full `CypherResult._rows` cache. (The materialized `GraphSnapshot` itself still holds memory proportional to its nodes, relationships, and properties.)
   - Because Neo4j's default isolation is read-committed, `read_snapshot` requires a quiescent source (writers stopped) as its v1 contract.
   - Parallel-edge `EdgeKey` ordinals assigned during `read_snapshot` are **snapshot-local** (scan-order dependent); export comparisons must compare canonical node and edge multisets (preserving edge multiplicity and properties) unless stable `EdgeKey`s are explicitly specified later.
7. **Imported revision provenance & schema fidelity:**
   - `ReflexRevision` extracted by `read_snapshot` is an **imported provenance stamp** (not independently re-verified against local workspace source files).
   - **0 stamps:** Produces an unstamped `GraphSnapshot` (`base_revision=None`), valid for `GraphReader` inspection (`snapshot_reader()`), while `RelateStore.publish()` continues to reject `.rl` publication (`UnstampedSnapshotError`).
   - **1 stamp:** Extracts `GraphRevision` via `revision_from_nodes(nodes)`, supporting both inspection and `.rl` publication.
   - **>1 stamps:** Rejected immediately by `read_snapshot` with an explicit `ValueError` ambiguity diagnostic rather than collapsing silently to `None`.
   - Node identities (`node_key_of`), edge endpoints, parallel edge multiplicity, and `PropertyValue` constraints (`is_property_value`) are enforced strictly; duplicate `NodeKey`s, unresolved `elementId` endpoints, unkeyable labels, or unsupported property values fail loudly with explicit `ValueError` diagnostics.

### Consequences

- **Positive:**
  - Consumers program strictly against `ports/cypher/`, `ports/graph/`, and `model/graph/` with zero exposure to `neo4j.Record`, `Path`/`Node` cell leakage, `Result.single()` exhaustion, or `neo4j.exceptions`.
  - Optional `neo4j-rust-ext==6.4.1.*` accelerates PackStream decoding (especially wide AuraDB property maps and `node2vec`/`graphEmbedding` float lists) with zero adapter code changes.
  - Restored Neo4j/AuraDB backups can be audited directly via `Neo4jDriver` (using portable projections) and exported consistently into `GraphSnapshot` / `GraphReader` (and `.rl` via `RelateStore` when single-stamped) with full property and parallel-edge fidelity.
- **Negative:**
  - Queries returning native `Path` / `Node` / `Relationship` / temporal objects (like unprojected `RETURN p`) are rejected at the port boundary until rewritten to explicit portable fields.
  - `CypherDriver.execute()` auto-commit calls inherit `neo4j==6.4.1` `Session.run()`'s built-in one-shot driver retry on transient pre-stream connection failures; callers needing strict single-attempt guarantees must use `transact()` / `read_transact()`.
  - `reflex.build` cannot write directly to Neo4j until a future `CYPHER5` emitter is registered in `cypher/compiler.py`.
- **Neutral:**
  - The 16 standalone legacy modules that import `neo4j` directly remain explicitly accounted for in boundary tests until retired or migrated onto `_neo4j.open_driver()` / `connect_neo4j()`.

### Confirmation

Compliance with this ADR is verified across four gates (with CI remaining 100% serverless):

1. **Static Typing & Seam Probes (Pyrefly `strict`, Python 3.14):**
   - `bench/tests/test_reflex_static_seams.py` confirms `Neo4jGraphDriver` satisfies `GraphDriver` and `Neo4jDriver` satisfies `CypherDriver`, `Executor`, and `TransactionRunner`.
   - `bench/tests/test_reflex_object_boundaries.py` pairs positive controls and rejected lines proving untrusted row/property maps enter as `Mapping[str, object]` and narrow via `TypeGuard` (`is_property_value` / portable cell guard) before constructing `Node`, `Edge`, or `Neo4jRecord`.
2. **Export & Import-Boundary Tests:**
   - `bench/tests/test_reflex_public_exports.py` verifies `__all__` on `adapters.neo4j` and its submodules, verifies public facades never load `neo4j` or `adapters.neo4j`, and enforces the exact allowlist of grandfathered legacy `neo4j` callers.
3. **Serverless Contract & Export Tests (`test_reflex_neo4j_driver.py`, `test_reflex_neo4j_snapshot.py`):**
   - **Driver/Result/Tx/Session (`neo4j`-shaped fakes):** parameter forwarding, portable cell validation & rejection of native `Node`/`Relationship`/`Path`/temporal/`Vector` (top-level and nested in lists/dicts), lazy/idempotent `Neo4jResult`, non-raising multi-row `single()`, `consume()` before and after materialization (including post-close `consume()` no-op on cached rows), error on unmaterialized result after owner close, `Neo4jTx` commit/rollback/escape guard, original-exception preservation when rollback or close also fails, abandoned auto-commit stream cleanup on `driver.close()`, session-local `database` override isolation, `Neo4jError`/`DriverError` -> `CypherDriverError` across session-open/submit/fetch/commit, and `_neo4j.open_driver()` bridge.
   - **Snapshot export:** single-transaction enforcement (both scans share one `Transaction`), streaming cursor verification (no `Neo4jResult._rows` full-list cache), canonical node/edge multiset parity ignoring snapshot-local edge ordinals while preserving multiplicity and rich properties (`node2vec`, `graphEmbedding`, `louvain`, `reflex_purpose`), 0-stamp `GraphReader` vs. `RelateStore.publish()` `UnstampedSnapshotError`, 1-stamp `.rl` publication, >1-stamp ambiguity `ValueError`, and diagnostics for duplicate `NodeKey`, unresolved `elementId` endpoints, unkeyable labels, and bad property values.
4. **Opt-In Live Acceptance Check:**
   - One opt-in integration check against a restored Neo4j copy (e.g., local `NEO4J_CONF` console) verifies database Cypher language configuration (`CYPHER 5` compatibility), runs the saved annotation inventory query and the cross-community dependency query (rewritten to return explicit portable fields rather than `RETURN p`), exports via `read_snapshot()`, verifies exported endpoints, canonical multiset/multiplicity, provenance, and representative `reflex_purpose`, `louvain`, `node2vec`, and `graphEmbedding` values, and—when a valid single `ReflexRevision` exists—publishes/reopens `.rl` via `RelateStore` and compares canonical graphs.

### Proposed Solution Outline

#### Phase 1 — GoF Driver, Facade, and Legacy Bridge (`adapters/neo4j/` + `_neo4j.py`)

```text
ports/cypher/                            adapters/neo4j/
  CypherRecord (Mapping)       ◄────────   record.py   : Neo4jRecord (+ portable cell boundary check)
  CypherResult (ABC)           ◄────────   result.py   : Neo4jResult (+ on_close session finalizer, closed-owner guard)
  CypherTx (ABC)               ◄────────   tx.py       : Neo4jTx (active / invalidate)
  CypherDriver (ABC)           ◄────────   driver.py   : Neo4jDriver (CYPHER5, Capabilities,
  Executor / TransactionRunner ◄────────                 execute, transact, read_transact, _run_read_stream)
  GraphDriver / GraphSession   ◄────────   session.py  : Neo4jGraphDriver, Neo4jSession, connect_neo4j
                                           __init__.py : __all__
                                           _neo4j.py   : open_driver() -> connect_neo4j()
```

Key typing and interface contracts (conforming to [typing.python.org/en/latest/spec/](https://typing.python.org/en/latest/spec/) under Pyrefly `strict`):

- **`record.py` (`Neo4jRecord(CypherRecord)` & portable value guard):**
  - Defines `type PortableValue = None | bool | int | float | str | bytes | bytearray | list[PortableValue] | dict[str, PortableValue]` and a boundary validator rejecting native `neo4j` graph/temporal/spatial/vector or arbitrary objects (recursing through lists and dicts) with `CypherDriverError`.
  - Wraps validated mapping rows with `__slots__ = ("_record",)` and `@override` on `__getitem__`, `__iter__`, `__len__`.
- **`result.py` (`Neo4jResult(CypherResult)`):**
  - Accepts a cursor protocol (`__iter__() -> Iterator[Mapping[str, object]]`, `consume() -> object`), `is_owner_open: Callable[[], bool]`, and `on_close: Callable[[], None] | None = None`.
  - `_materialized()` validates owner liveness before touching an unmaterialized cursor (raising `CypherDriverError` if closed), converts rows through `Neo4jRecord` (enforcing the portable-value boundary), caches `_rows`, and cleans up via `on_close()` in `finally` while preserving any primary iteration/validation exception.
  - `single()` calls `_materialized()` and returns `rows[0] if rows else None`—never calling `neo4j.Result.single()`.
  - `consume()` is a safe no-op when `_rows is not None` or already consumed; when unmaterialized, checks owner liveness, calls `self._cursor.consume()`, closes via `on_close()`, and marks `_consumed = True`.
  - Translates `Neo4jError` and `DriverError` into `CypherDriverError`.
- **`tx.py` (`Neo4jTx(CypherTx)`):** Wraps `neo4j.Transaction` with `active: bool` and `invalidate()`, raising `CypherDriverError("transaction is no longer active")` once invalidated, and passing `is_owner_open=lambda: self._active` into `Neo4jResult`.
- **`driver.py` (`Neo4jDriver(CypherDriver)`):**
  - `dialect: ClassVar[str] = CYPHER5`
  - `capabilities: ClassVar[CypherCapabilities] = CypherCapabilities(rollback=True, unwind_batching=True, call_subquery=True)`
  - Factories: `connect(cls, uri: str, auth: tuple[str, str] | None = None, *, database: str = "neo4j") -> Neo4jDriver` and `from_env(cls, *, database: str | None = None) -> Neo4jDriver`.
  - `execute(self, query: str, params: Mapping[str, Any] | None = None, *, database: str | None = None) -> CypherResult`: auto-commit via short-lived `Session.run(...)` with session ownership bound to `Neo4jResult`'s `on_close` hook and tracked in `_open_sessions`; `Neo4jDriver.close()` closes all tracked sessions (suppressing cleanup errors on abandoned streams so remaining sessions and the driver still release) and closes the underlying `neo4j.Driver` when `owns_driver=True`.
  - `transact[T](self, fn: Callable[[CypherTx], T], *, database: str | None = None) -> T` and `read_transact[T](...)`: explicit `session.begin_transaction()` (`WRITE_ACCESS` / `READ_ACCESS`), single-attempt, `commit()` on success, `rollback()` on `BaseException` preserving the primary error if cleanup also raises, and `invalidate()` + close tx/session in `finally`.
  - `_run_read_stream[T](self, fn: Callable[[_RawTx], T], *, database: str | None = None) -> T`: internal single-`READ_ACCESS`-transaction streaming hook for `snapshot.py`, preserving original errors across rollback/close.
- **`session.py` (`Neo4jSession`, `Neo4jGraphDriver`, `connect_neo4j`):**
  - `Neo4jSession(executor: Neo4jDriver | CypherTx, *, database: str | None = None)` holds `database` session-locally and lazily owns one native `Session` shared across `run(query, **params)` (`close_on_read=False`) and `execute_write[**P, T](fn: Callable[Concatenate[Neo4jSession, P], T], *args: P.args, **kwargs: P.kwargs) -> T`, closing it on `close()` / `__exit__()`.
  - `Neo4jGraphDriver.session(self, *, database: str = "") -> Neo4jSession` treats a non-empty `database` argument as a session-local override over the driver's configured default.
- **`_neo4j.py`:** `open_driver(graph_driver: GraphDriver | None = None)` opens `connect_neo4j()` when `graph_driver is None`.

#### Phase 2 — Single-Transaction Streaming Logical Export (`adapters/neo4j/snapshot.py`)

- **`read_snapshot(driver: Neo4jDriver, *, database: str | None = None) -> GraphSnapshot`:**
  - Runs both `MATCH (n) RETURN elementId(n) AS id, labels(n) AS labels, properties(n) AS props` and `MATCH (a)-[r]->(b) RETURN elementId(a) AS a, elementId(b) AS b, type(r) AS kind, properties(r) AS props` inside one `driver._run_read_stream(...)` transaction.
  - Validates raw property mappings (`Mapping[str, object]`) into `dict[str, PropertyValue]` by omitting `None` entries and narrowing every non-null value through `is_property_value` (`TypeGuard`), raising `ValueError` on unsupported values.
  - Derives `NodeKey` via `node_key_of`, rejects duplicate `NodeKey`s and unresolved `elementId` endpoints, assigns snapshot-local per-`(kind, start, end)` multiplicity in `EdgeKey`, counts `ReflexRevision` nodes (rejecting `> 1` with an explicit ambiguity `ValueError`), and sets `base_revision = revision_from_nodes(nodes)`.
- **`snapshot_reader(driver: Neo4jDriver, *, database: str | None = None) -> GraphReader`:**
  - Returns the shared `SnapshotReader` (`adapters/snapshot_reader.py`, shared with `adapters/relate/store.py`) backed by `read_snapshot(...)` and `model.graph.traversal` (`outgoing`, `incoming`, `neighbors`, `subgraph`), allowing inspection of 0-stamp and 1-stamp exports while keeping `.rl` publication gated by `RelateStore.publish()` (`UnstampedSnapshotError`).

## Pros and Cons of the Options

### Option 1: Thin Object Adapter + Facade + Streaming Single-Tx Export (Selected)

- **Good**, because consumers depend strictly on `ports/cypher/` and `ports/graph/` with zero `neo4j` or native-cell leakage.
- **Good**, because `Neo4jDriver` composes `neo4j.Driver` and maps `Result.single()`, `begin_transaction()`, session cleanup, and error preservation cleanly to `RelateDriver` parity without inheritance coupling.
- **Good**, because single-transaction streaming export prevents `elementId()` drift and avoids a second full result cache in memory.
- **Neutral**, because `read_snapshot` assumes a quiescent database in v1 (matching a restored snapshot benchmark workload) and produces snapshot-local edge ordinals.
- **Bad**, because queries returning native `Path` / `Node` / temporal objects fail at the port boundary unless rewritten to explicit projections, and `reflex.build` cannot write directly to Neo4j until a `CYPHER5` compiler emitter is separately designed.

### Option 2: Thin Driver Adapter Only

- **Good**, because it has an even smaller initial file surface (omits `snapshot.py`).
- **Bad**, because live/restored Neo4j graphs with rich annotations (`reflex_purpose`, `louvain`, `node2vec`, `graphEmbedding`) cannot be materialized into `GraphSnapshot` / `GraphReader` for Reflex exploration or `.rl` conversion.

### Option 3: Inheritance-Based Wrapper or Raw `execute_query` Delegation

- **Good**, because trivial boilerplate appears shorter up front.
- **Bad**, because inheritance leaks `neo4j.Driver` methods onto the port surface, and `execute_query` / `execute_write` / `Result.single()` violate `CypherDriver` and `CypherResult` contracts (auto-retries, eager buffering, cursor exhaustion, multi-row warnings).

### Option 4: Full `GraphStore` via `neo4j-admin` + `CYPHER5` Emitter + Legacy Rewrite

- **Good**, because every legacy script and snapshot publication path would share one command surface.
- **Bad**, because `neo4j-admin` CLI wrapping couples Python code to JVM server lifecycle and edition-specific backup/dump constraints for a back-burnered target, and migrating all 16 standalone scripts risks churn without clear near-term payoff.

## More Information

- **Official references consulted:**
  - [Neo4j Python Driver API Documentation](https://neo4j.com/docs/api/python-driver/current/)
  - [Neo4j Python Driver Manual](https://neo4j.com/docs/python-manual/current/)
  - [Neo4j Python Driver Rust Extension (`neo4j-python-driver-rust-ext`)](https://github.com/neo4j/neo4j-python-driver-rust-ext)
  - [Python Typing Specification](https://typing.python.org/en/latest/spec/)
- **Repository artifacts:**
  - [Neo4j Adapter Design Spec](../superpowers/specs/2026-12-25-neo4j-adapter-design.md)
  - [Reflex DESIGN.md](../../bench/cerberus_bench/reflex/DESIGN.md)
  - [Bench Pyrefly Config](../../bench/pyrefly.toml)
- **Follow-on & execution status:** Tasks 1–4 of the [implementation plan](../superpowers/plans/2026-12-25-reflex-neo4j-adapter.md) were implemented on `reflex-analyzers` (`50fc47c`..`33aa0a2`) with serverless tests, Pyrefly `strict` checks, and the opt-in live Neo4j Aura restore acceptance run passing; any future `CYPHER5` compiler emitter or `neo4j-rust-ext` dependency pinning remains a separate decision.
