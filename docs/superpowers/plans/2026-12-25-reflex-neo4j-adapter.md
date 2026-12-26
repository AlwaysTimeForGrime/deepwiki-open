# Reflex Neo4j Cypher Adapter & Logical Snapshot Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Adapt `neo4j==6.4.1` behind `ports/cypher/` as a first-class `CypherDriver` / `GraphDriver` citizen under `adapters/neo4j/` with consistent single-transaction streaming `GraphSnapshot` export and an opt-in live Neo4j/Aura acceptance test.

**Architecture:** Object Adapter (`Neo4jDriver`, `Neo4jTx`, `Neo4jResult`, `Neo4jRecord`) + Facade (`Neo4jGraphDriver`, `Neo4jSession`, `connect_neo4j`) mirroring `adapters/relate/`, paired with a single-`READ_ACCESS`-transaction streaming snapshot exporter (`read_snapshot`, `snapshot_reader`) and `_neo4j.open_driver()` bridge. Consumers depend strictly on `ports/cypher/`, `ports/graph/`, and `model/graph/`; all `neo4j` handles, native cell types, and exceptions stay behind `adapters/neo4j/`.

**Tech Stack:** Python 3.14, `neo4j==6.4.1` (compatible with drop-in `neo4j-rust-ext==6.4.1.*`), `pytest`, `pyrefly` (`preset = "strict"` in `bench/pyrefly.toml`).

**Spec:** [ADR 0011](../../ADR/0011-reflex-neo4j-cypher-adapter.myst.md) and [Neo4j Adapter Design](../specs/2026-12-25-neo4j-adapter-design.md)

## Global Constraints

- Locked `neo4j==6.4.1` dependency only (`bench/pyproject.toml`); add no new packages.
- Strictly enforce [typing.python.org/en/latest/spec/](https://typing.python.org/en/latest/spec/) under `bench/pyrefly.toml` (`python-version = "3.14"`, `preset = "strict"`, `check-unannotated-defs = true`, `infer-return-types = "checked"`): use `object` over `Any` at validation boundaries, `TypeGuard` narrowing before `Node`/`Edge`/`PropertyValue`, PEP 695 generics (`[T]`, `[**P, T]`), PEP 698 `@override`, and structural `Protocol`s.
- Preserve `DESIGN.md` dependency rules: `neo4j` and `neo4j.exceptions` are imported ONLY inside `adapters/neo4j/` (plus the 16 grandfathered legacy scripts until migrated); `model/`, `ports/`, `cypher/`, `helpers/`, `app/`, and package facades never load `neo4j` or `adapters.neo4j`.
- Every `__init__.py` declares `__all__`. Match `RelateResult` on lazy materialization, repeatable iteration, first-row-or-`None` behavior for `single()` on successful reads, and `consume()` drain/no-op behavior. Apply the owner and failure checks in Task 1 to all three accessors.
- CI stays 100% serverless using `neo4j`-shaped fakes under `bench/tests/`; live Neo4j verification runs strictly opt-in.

## Review Focus

- Nested native Neo4j values (`Node`, `Relationship`, `Path`, `neo4j.time.*`, `neo4j.spatial.*`, `neo4j.vector.Vector`) hidden inside lists or dicts must be rejected with `CypherDriverError` at the `Neo4jRecord`/`Neo4jResult` boundary, and a mid-cursor fetch/validation error on a still-open transaction must latch failure so later reads cannot return the remaining rows (pinned in Task 1).
- An already-drained `Neo4jResult` (`consume()` called while open) must stay empty after its owner closes (`list(res) == []`, `res.single() is None`, `res.consume() is None`). Closing the owner invalidates unread results (pinned in Task 1).
- A primary callback or query exception inside `transact()` / `read_transact()` / `_run_read_stream()` must propagate unchanged even if subsequent `rollback()` or `close()` cleanup also raises, and `Neo4jSession.execute_write()` must bind all callback statements to one native transaction with one rollback on failure (pinned in Task 2).
- `read_snapshot()` must accept valid boolean properties like `isBridge=True` while explicitly rejecting boolean identity coordinates (`line_number=True`, `occurrence_index=False`, `chunk_index=True`) and invalid property values (`dict`, mixed lists, `NaN`/`Inf`, `neo4j.time.*`, `Vector`), preserve `EdgeKey` multiplicity independent of scan order, and distinguish 0 vs. 1 vs. >1 `ReflexRevision` stamps (pinned in Task 3).
- Live restored Neo4j instances may default to Cypher 25 independently of `neo4j==6.4.1`; the opt-in acceptance run must verify/target Cypher 5 compatibility explicitly, project portable fields instead of the cross-community internal `CALLS` query's `RETURN p`, run the already-portable external-dependency aggregation verbatim, and record live run results (pinned in Task 4).

---

### Task 1: Record and Result Adapters (`Neo4jRecord` & `Neo4jResult`)

**Files:**
- Create: `bench/cerberus_bench/reflex/adapters/neo4j/__init__.py`
- Create: `bench/cerberus_bench/reflex/adapters/neo4j/record.py`
- Create: `bench/cerberus_bench/reflex/adapters/neo4j/result.py`
- Create: `bench/tests/test_reflex_neo4j_driver.py`

*(Note: `bench/tests/test_reflex_public_exports.py` is first edited in Task 2 once `tx.py`, `driver.py`, and `session.py` exist alongside `record.py` and `result.py`.)*

**Interfaces:**
- Consumes: `CypherRecord` (`ports/cypher/record.py`), `CypherResult` (`ports/cypher/result.py`), `CypherDriverError` (`ports/cypher/errors.py`), `neo4j.exceptions.{DriverError, Neo4jError}`
- Produces:
  - `type PortableValue = None | bool | int | float | str | bytes | bytearray | list[PortableValue] | dict[str, PortableValue]`
  - `validate_portable_value(value: object, *, path: str = "value") -> PortableValue`
  - `class Neo4jRecord(CypherRecord)` (`__init__(self, record: Mapping[str, object]) -> None`)
  - `class Neo4jResult(CypherResult)` (`__init__(self, cursor: _Neo4jCursor, *, is_owner_open: Callable[[], bool] = ..., on_close: Callable[[], None] | None = None) -> None`)

- [x] **Step 1: Write failing tests for portable value validation and `Neo4jRecord` / `Neo4jResult` states**

In `bench/tests/test_reflex_neo4j_driver.py`, add tests covering:
1. `test_neo4j_record_and_result_reject_nested_native_values`:
   - `Neo4jRecord({"ok": [1, "a", {"b": True, "raw": bytearray(b"x")}]})` succeeds and exposes `CypherRecord` / `Mapping` semantics.
   - `Neo4jRecord` and `Neo4jResult` iteration reject top-level and nested (`[1, {"item": ...}]`) `neo4j.time.Date(2026, 12, 25)`, `neo4j.spatial.CartesianPoint((1.0, 2.0))`, a `neo4j.vector.Vector` instance, plus mock `neo4j.graph.Node` / `Path` / arbitrary object instances with `CypherDriverError`.
2. `test_neo4j_result_lazy_single_iter_and_consume_semantics`:
   - Fake cursor yields rows lazily only upon `__iter__()` or `single()`.
   - `single()` returns first `Neo4jRecord` or `None` when empty, does NOT raise on >1 row, and subsequent `list(result)` yields all rows in order.
   - `consume()` on unread result drains native cursor once, triggers `on_close()`, and later `list(result) == []` and `result.single() is None`.
   - `consume()` on already-materialized result does NOT re-drain a closed cursor and keeps cached rows intact.
3. `test_drained_result_stays_empty_after_owner_close`:
   - `res = Neo4jResult(cursor, is_owner_open=lambda: owner_open, on_close=close_cb)`; call `res.consume()` while `owner_open = True`; set `owner_open = False`; assert `list(res) == []`, `res.single() is None`, `res.consume() is None`.
4. `test_unread_result_raises_after_owner_close_and_maps_driver_errors`:
   - Unread `Neo4jResult` raises `CypherDriverError` on `__iter__()`, `single()`, and `consume()` once `is_owner_open()` returns `False`.
   - Raising `neo4j.exceptions.Neo4jError("boom")` or `DriverError("lost")` during cursor iteration or `consume()` raises `CypherDriverError` while still calling `on_close()` and preserving the mapped `CypherDriverError` if `on_close()` also raises.
5. `test_partial_cursor_error_latches_failure_on_open_transaction`:
   - Cover both a mid-fetch `Neo4jError("mid-stream")` and a row validation error from a nested `neo4j.graph.Node`, each after one valid row. Use a fake cursor that can still deliver another valid row on retry, with `is_owner_open=lambda: True`.
   - After the initial `CypherDriverError`, assert `list(res)`, `res.single()`, and `res.consume()` all raise `CypherDriverError` on the same result. Check that these calls leave the native cursor untouched.

- [x] **Step 2: Run the tests to verify they fail**

Run from `bench/`:
`uv run --project . --locked --extra test python -B -m pytest -o addopts= -p no:cacheprovider tests/test_reflex_neo4j_driver.py -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'cerberus_bench.reflex.adapters.neo4j'`).

- [x] **Step 3: Implement `record.py` (`PortableValue`, `validate_portable_value`, `Neo4jRecord`)**

In `bench/cerberus_bench/reflex/adapters/neo4j/record.py`:
- Define `type PortableValue = None | bool | int | float | str | bytes | bytearray | list[PortableValue] | dict[str, PortableValue]`.
- Implement `validate_portable_value(value: object, *, path: str = "value") -> PortableValue`: recursively validate scalars (`None`, `bool`, `int`, `float`, `str`, `bytes`, `bytearray`), `list` elements, and `dict` entries (requiring `str` keys); raise `CypherDriverError` on any non-portable value (naming the offending type and `path`, instructing callers to project explicit scalar/list/map fields).
- Implement `class Neo4jRecord(CypherRecord)` with `__slots__ = ("_record",)`: validate each key/value via `validate_portable_value` in `__init__(self, record: Mapping[str, object]) -> None` and store `dict[str, PortableValue]`; implement `@override` for `__getitem__`, `__iter__`, `__len__`.

- [x] **Step 4: Implement `result.py` (`Neo4jResult`) and package `__init__.py`**

In `bench/cerberus_bench/reflex/adapters/neo4j/result.py`:
- Define `_Neo4jCursor(Protocol)` (`def __iter__(self) -> Iterator[Mapping[str, object]]: ...`, `def consume(self) -> object: ...`).
- Implement `class Neo4jResult(CypherResult)` with explicit 4-state lifecycle (`unread` / `materialized` / `drained` / `failed`):
  - Unread (`_rows is None and not _consumed and _error is None`) -> checks `self._is_owner_open()`; raises `CypherDriverError` if `False`.
  - Failed (`_error is not None`) -> any mid-cursor `Neo4jError`/`DriverError` or `CypherDriverError` from `Neo4jRecord` latches `_error` (and closes via `on_close()` in `finally`), so subsequent `__iter__()`, `single()`, and `consume()` re-raise `CypherDriverError` instead of resuming the native cursor.
  - Drained (`_consumed and _rows is None and _error is None`) -> `__iter__()` returns `iter(())`, `single()` returns `None`, `consume()` returns `None` without calling `is_owner_open()` or touching `_cursor`.
  - Materialized (`_rows is not None`) -> `__iter__()` returns `iter(self._rows)`, `single()` returns `self._rows[0] if self._rows else None`, `consume()` returns `None` without touching `_cursor`.
- Wrap `Neo4jError` and `DriverError` during cursor iteration/`consume()` into `CypherDriverError`. Always invoke `on_close()` once in `finally` without masking a primary exception if `on_close()` raises.
- Create `bench/cerberus_bench/reflex/adapters/neo4j/__init__.py` declaring `__all__` (initially exporting `Neo4jRecord`, `Neo4jResult`; Task 2 and Task 3 add `Neo4jTx`, `Neo4jDriver`, `read_snapshot`).

- [x] **Step 5: Run tests + Pyrefly strict check on `record.py` and `result.py`**

Run from `bench/`:
`uv run --project . --locked --extra test python -B -m pytest -o addopts= -p no:cacheprovider tests/test_reflex_neo4j_driver.py -v`
`uv run --project . --locked --dev pyrefly check --config pyrefly.toml cerberus_bench/reflex/adapters/neo4j`
Expected: PASS and 0 Pyrefly errors.

- [x] **Step 6: Commit**

`git add bench/cerberus_bench/reflex/adapters/neo4j/__init__.py bench/cerberus_bench/reflex/adapters/neo4j/record.py bench/cerberus_bench/reflex/adapters/neo4j/result.py bench/tests/test_reflex_neo4j_driver.py`
`git commit -m "feat(reflex): add Neo4jRecord portable boundary and Neo4jResult adapter"`

---

### Task 2: Driver, Transactions, Session Facade & Legacy Bridge (`Neo4jTx`, `Neo4jDriver`, `Neo4jGraphDriver`, `_neo4j.py`)

**Files:**
- Create: `bench/cerberus_bench/reflex/adapters/neo4j/tx.py`
- Create: `bench/cerberus_bench/reflex/adapters/neo4j/driver.py`
- Create: `bench/cerberus_bench/reflex/adapters/neo4j/session.py`
- Modify: `bench/cerberus_bench/reflex/adapters/neo4j/__init__.py`
- Modify: `bench/cerberus_bench/reflex/_neo4j.py`
- Modify: `bench/tests/test_reflex_neo4j_driver.py`
- Modify: `bench/tests/test_reflex_static_seams.py`
- Modify: `bench/tests/test_reflex_public_exports.py`

**Interfaces:**
- Consumes: `Neo4jRecord`, `Neo4jResult` (Task 1), `CypherDriver`, `CypherTx`, `CypherCapabilities`, `CYPHER5`, `CypherDriverError`, `Executor`, `TransactionRunner`, `GraphDriver`, `GraphSession` (`ports/cypher/`)
- Produces:
  - `class Neo4jTx(CypherTx)` (`active: bool`, `invalidate() -> None`, `execute(...) -> CypherResult`)
  - `class Neo4jDriver(CypherDriver)` (`dialect = CYPHER5`, `capabilities = CypherCapabilities(rollback=True, unwind_batching=True, call_subquery=True)`, `connect(...)`, `from_env(...)`, `execute(..., *, database: str | None = None)`, `transact[T](..., *, database: str | None = None) -> T`, `read_transact[T](..., *, database: str | None = None) -> T`, `_run_read_stream[T](fn: Callable[[_RawTx], T], *, database: str | None = None) -> T`, `close() -> None`, `closed: bool`)
  - `class Neo4jSession`, `class Neo4jGraphDriver`, `connect_neo4j(...) -> Neo4jGraphDriver`
  - `_neo4j.open_driver(graph_driver: GraphDriver | None = None)` bridged to `connect_neo4j()`

- [x] **Step 1: Write failing tests for driver lifecycle, transactions, error preservation, session facade, and seam/export boundaries**

1. In `bench/tests/test_reflex_neo4j_driver.py`, using fake `neo4j.Driver`/`Session`/`Transaction` doubles, add tests for:
   - `test_neo4j_driver_execute_lifecycle_and_abandoned_stream_cleanup`: `execute()` opens a short-lived `Session`, closes it on materialization/drain, and `driver.close()` closes any remaining open sessions for abandoned unconsumed results; `driver.closed` is idempotent and subsequent `execute()`/`transact()` raise `CypherDriverError`.
   - `test_neo4j_driver_transact_single_attempt_and_escaped_tx`: commits on success, rolls back on callback exception without retrying, and escaped `Neo4jTx` raises `CypherDriverError("transaction is no longer active")` after commit or rollback.
   - `test_transact_preserves_primary_exception_when_rollback_and_close_fail`: if the callback raises `ValueError("boom")` (or query fails with `Neo4jError`) and both `tx.rollback()` and `session.close()` raise `DriverError("disconnect")`, `ValueError("boom")` (or the mapped query `CypherDriverError`) propagates unchanged—never masked by cleanup errors.
   - `test_neo4j_driver_maps_session_open_submit_fetch_and_commit_errors`: `Neo4jError`/`DriverError` at `driver.session()`, `session.run()`/`tx.run()`, cursor iteration, or `tx.commit()` all raise `CypherDriverError`.
   - `test_neo4j_session_database_override_is_session_local`: `Neo4jGraphDriver.session(database="analytics")` passes `database="analytics"` on its `run()` and `execute_write()` calls while a sibling `session()` (or `driver.execute()`) still uses the driver's configured default database (`"neo4j"`).
   - `test_neo4j_session_execute_write_uses_single_native_tx_and_rolls_back`: call `session.execute_write(work)` where `work(tx_session)` runs **two** `tx_session.run(...)` statements and then raises `RuntimeError("abort")`; assert both statements executed on the **same** native `Transaction` instance (`begin_transaction` count == 1), zero auto-commit `session.run(...)` calls occurred, exactly **one** `tx.rollback()` (and zero `tx.commit()`) occurred, and `RuntimeError("abort")` propagated.
   - `test_legacy_open_driver_routes_through_connect_neo4j` and existing writer check (`calls`/`imports` style `with open_driver() as d: with d.session(database="neo4j") as s: ...`): monkeypatch `connect_neo4j` / `GraphDatabase.driver` and verify `_neo4j.open_driver(None)` returns a `Neo4jGraphDriver` and closes it on context exit, while `open_driver(existing)` leaves `existing` unclosed.
2. In `bench/tests/test_reflex_static_seams.py`, extend `test_graph_driver_session_returns_graph_session` (or add a paired probe) verifying `Neo4jGraphDriver` satisfies `GraphDriver` -> `GraphSession`, and `Neo4jDriver` satisfies `CypherDriver`, `Executor`, and `TransactionRunner`.
3. In `bench/tests/test_reflex_public_exports.py`:
   - Add `cerberus_bench.reflex.adapters.neo4j`, `.driver`, `.record`, `.result`, `.tx`, `.session` to expected exports.
   - Add a boundary test asserting `neo4j` is imported ONLY inside `adapters/neo4j/` and the exact 16 legacy allowlisted modules (`annotate.py`, `arityaudit.py`, `audit.py`, `build.py`, `context.py`, `cpg.py`, `enrich.py`, `external.py`, `external_norm.py`, `external_scip.py`, `nodes.py`, `references.py`, `runtime_sig.py`, `structure.py`, `stubresolve.py`, `trace.py`)—specifically verifying `_neo4j.py` no longer imports `neo4j`.

- [x] **Step 2: Run the new tests to verify they fail**

Run from `bench/`:
`uv run --project . --locked --extra test python -B -m pytest -o addopts= -p no:cacheprovider tests/test_reflex_neo4j_driver.py tests/test_reflex_static_seams.py tests/test_reflex_public_exports.py -v`
Expected: FAIL on missing `tx`, `driver`, `session`, and `_neo4j` still importing `neo4j`.

- [x] **Step 3: Implement `tx.py`, `driver.py`, `session.py`, update `adapters/neo4j/__init__.py` and `_neo4j.py`**

- **`tx.py`**: `Neo4jTx(CypherTx)` wraps `neo4j.Transaction` (minimal `_TxRunner` protocol), enforces `_active`, provides `invalidate()`, wraps `Neo4jError`/`DriverError` in `execute()` -> `CypherDriverError`, and passes `is_owner_open=lambda: self._active` to `Neo4jResult`.
- **`driver.py`**: `Neo4jDriver(CypherDriver)` with `dialect = CYPHER5`, `capabilities = CypherCapabilities(rollback=True, unwind_batching=True, call_subquery=True)`.
  - `connect(uri, auth=None, *, database="neo4j")` & `from_env(*, database=None)` (using `NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD`, `NEO4J_DATABASE`).
  - `execute(query, params=None, *, database=None)` tracks the opened `Session` in `_open_sessions` and detaches/closes it via `Neo4jResult`'s `on_close` callback.
  - `_run_tx(access_mode, fn, *, database=None)` shared helper for `transact()` (`WRITE_ACCESS`), `read_transact()` (`READ_ACCESS`), and `_run_read_stream()` (`READ_ACCESS`, passing raw tx cursor runner without `Neo4jResult._rows` caching): preserves primary exception across `rollback()`/`close()`, maps `Neo4jError`/`DriverError` to `CypherDriverError`.
  - `close()` closes all tracked open sessions (suppressing cleanup errors on abandoned streams or raising cleanly after closing driver) and closes the underlying `neo4j.Driver` iff `owns_driver=True`.
- **`session.py`**: `Neo4jSession(executor, *, database=None)`, `Neo4jGraphDriver(driver)`, and `connect_neo4j(uri=None, auth=None, *, database=None)` implement `GraphDriver`/`GraphSession` with session-local database precedence. A standalone façade shares one native session across `run()` and `execute_write()` so Neo4j drains pending autocommit work before beginning the explicit transaction.
- **`_neo4j.py`**: Replace `from neo4j import GraphDatabase` inside `open_driver` with `from .adapters.neo4j.session import connect_neo4j`, closing the opened `Neo4jGraphDriver` in `finally`.

- [x] **Step 4: Run tests and Pyrefly strict checks**

Run from `bench/`:
`uv run --project . --locked --extra test python -B -m pytest -o addopts= -p no:cacheprovider tests/test_reflex_neo4j_driver.py tests/test_reflex_static_seams.py tests/test_reflex_public_exports.py -v`
`uv run --project . --locked --dev pyrefly check --config pyrefly.toml cerberus_bench/reflex/adapters/neo4j cerberus_bench/reflex/_neo4j.py`
Expected: PASS and 0 Pyrefly errors.

- [x] **Step 5: Commit**

`git add bench/cerberus_bench/reflex/adapters/neo4j bench/cerberus_bench/reflex/_neo4j.py bench/tests/test_reflex_neo4j_driver.py bench/tests/test_reflex_static_seams.py bench/tests/test_reflex_public_exports.py`
`git commit -m "feat(reflex): implement Neo4jDriver, session facade, and _neo4j bridge"`

---

### Task 3: Single-Transaction Streaming Logical Export (`adapters/neo4j/snapshot.py`)

**Files:**
- Create: `bench/cerberus_bench/reflex/adapters/neo4j/snapshot.py`
- Modify: `bench/cerberus_bench/reflex/adapters/neo4j/__init__.py`
- Create: `bench/tests/test_reflex_neo4j_snapshot.py`
- Modify: `bench/tests/test_reflex_object_boundaries.py`
- Modify: `bench/tests/test_reflex_public_exports.py`

**Interfaces:**
- Consumes: `Neo4jDriver` (`_run_read_stream`), `Node`, `Edge`, `NodeKey`, `EdgeKey`, `PropertyValue`, `is_property_value`, `node_key_of` (`model/graph/records.py`), `GraphRevision`, `revision_from_nodes` (`model/graph/revision.py`), `GraphSnapshot` (`model/graph/snapshot.py`), `outgoing`, `incoming`, `neighbors`, `subgraph` (`model/graph/traversal.py`), `GraphReader` (`ports/graph/reader.py`), `RelateStore`, `UnstampedSnapshotError`
- Produces:
  - `read_snapshot(driver: Neo4jDriver, *, database: str | None = None) -> GraphSnapshot`
  - `snapshot_reader(driver: Neo4jDriver, *, database: str | None = None) -> GraphReader`

- [x] **Step 1: Write failing tests for single-tx streaming export, multiset parity, revision stamps, and validation diagnostics**

In `bench/tests/test_reflex_neo4j_snapshot.py`, add tests for:
1. `test_read_snapshot_uses_single_read_tx_and_streams_without_result_cache`:
   - Verify node scan (`MATCH (n) RETURN elementId(n) AS id, labels(n) AS labels, properties(n) AS props`) and relationship scan (`MATCH (a)-[r]->(b) RETURN elementId(a) AS a, elementId(b) AS b, type(r) AS kind, properties(r) AS props`) execute on **one** `READ_ACCESS` transaction (`begin_transaction` count == 1, session closed on return), and rows stream without instantiating `Neo4jResult._rows`.
2. `test_read_snapshot_multiset_parity_across_scan_orders_and_bool_int_props`:
   - Graph with parallel edges between the same endpoints (`CALLS` x2 with different `line_number` props), valid `bool` properties (`isBridge=True`) alongside `int` (`louvain=783`, `line_number=47`, `occurrence_index=0`, `chunk_index=0`), float arrays (`node2vec`, `graphEmbedding`), and `str` (`reflex_purpose`).
   - Reversing the edge scan order produces different snapshot-local `EdgeKey` ordinals while canonical node and edge multisets (using `normalize_view` / sorted canonical `(kind, start, end, frozen_props)` multisets) match identically.
3. `test_read_snapshot_revision_provenance_zero_one_and_multiple_stamps`:
   - **0 `ReflexRevision` nodes:** `snap.base_revision is None`; `snapshot_reader(...)` supports `nodes()`, `edges()`, `outgoing()`, `subgraph()`; `RelateStore().publish(snap, target)` raises `UnstampedSnapshotError`.
   - **1 `ReflexRevision` node:** `snap.base_revision` matches extracted `GraphRevision`; publishing via `RelateStore().publish(snap, target)` and reopening via `RelateStore().open(ref)` round-trips the canonical graph identically.
   - **>1 `ReflexRevision` nodes:** `read_snapshot` raises `ValueError` with an ambiguity diagnostic.
4. `test_read_snapshot_diagnostics_for_bad_identities_endpoints_and_properties`:
   - Duplicate `NodeKey`, missing edge `elementId` endpoint, unkeyable node labels, boolean identity coordinates (`Function`/`Class`/`Variable` with `line_number=True` or `occurrence_index=False`, `Chunk` with `chunk_index=True`), non-string/empty `ReflexRevision.revision` or `ReflexEvidence.id`, and invalid general properties (`dict`, mixed-type list, `float("nan")`, `neo4j.time.DateTime(...)`, `neo4j.vector.Vector(...)`) each raise a clear `ValueError`.
5. In `bench/tests/test_reflex_object_boundaries.py`: add paired Pyrefly probe verifying `read_snapshot` / property normalization rejects unnarrowed `object` and accepts `Neo4jDriver` / `is_property_value`.
6. In `bench/tests/test_reflex_public_exports.py`: register `read_snapshot` in `cerberus_bench.reflex.adapters.neo4j` and `.snapshot` (`read_snapshot`, `snapshot_reader`).

- [x] **Step 2: Run the tests to verify they fail**

Run from `bench/`:
`uv run --project . --locked --extra test python -B -m pytest -o addopts= -p no:cacheprovider tests/test_reflex_neo4j_snapshot.py tests/test_reflex_object_boundaries.py tests/test_reflex_public_exports.py -v`
Expected: FAIL (`ImportError: cannot import name 'read_snapshot'`).

- [x] **Step 3: Implement `adapters/neo4j/snapshot.py` and export `read_snapshot`**

In `bench/cerberus_bench/reflex/adapters/neo4j/snapshot.py`:
- Implement `_validate_props(raw: object, *, entity: str) -> dict[str, PropertyValue]`: check `isinstance(raw, Mapping)`, omit keys whose value is `None`, narrow each remaining value with `is_property_value(val)` (`TypeGuard`, allowing valid `bool` props such as `isBridge=True`), and raise `ValueError` naming `entity` and `key` for any non-`PropertyValue` value.
- Implement `_validate_identity_coords(labels: Iterable[str], props: Mapping[str, PropertyValue]) -> None` before calling `node_key_of(labels, props)`: explicitly enforce `type(props[field]) is int` when `line_number` or `occurrence_index` is present on `Function`/`Class`/`Variable`, `type(props["chunk_index"]) is int` on `Chunk`, and non-empty `str` on `ReflexRevision.revision` / `ReflexEvidence.id`, rejecting boolean coordinates (`line_number=True`, `occurrence_index=False`, `chunk_index=True`) that `node_key_of`'s `_prop_int` would otherwise coerce.
- Implement `read_snapshot(driver: Neo4jDriver, *, database: str | None = None) -> GraphSnapshot` (and `_read_snapshot_from_tx` helper):
  - Run both Cypher scans inside `driver._run_read_stream(..., database=database)`.
  - Stream node rows, build `NodeKey` via `node_key_of`, reject duplicates, track `ReflexRevision` count (raise `ValueError` if `> 1`), and map `elementId -> NodeKey`.
  - Stream relationship rows, reject missing `a` or `b` `elementId` keys (`ValueError`), assign snapshot-local ordinal per `(kind, start, end)`, validate props, and return `GraphSnapshot(nodes=nodes, edges=edges, base_revision=revision_from_nodes(nodes))`.
- Implement `_Neo4jSnapshotReader(GraphReader)` using `model.graph.traversal` (`outgoing`, `incoming`, `neighbors`, `subgraph`) and `snapshot_reader(driver: Neo4jDriver, *, database: str | None = None) -> GraphReader`.
- Export `read_snapshot` in `adapters/neo4j/__init__.py` and `["read_snapshot", "snapshot_reader"]` in `snapshot.py`.

- [x] **Step 4: Run tests and Pyrefly strict check**

Run from `bench/`:
`uv run --project . --locked --extra test python -B -m pytest -o addopts= -p no:cacheprovider tests/test_reflex_neo4j_snapshot.py tests/test_reflex_neo4j_driver.py tests/test_reflex_object_boundaries.py tests/test_reflex_public_exports.py -v`
`uv run --project . --locked --dev pyrefly check --config pyrefly.toml cerberus_bench/reflex/adapters/neo4j`
Expected: PASS and 0 Pyrefly errors.

- [x] **Step 5: Commit**

`git add bench/cerberus_bench/reflex/adapters/neo4j/__init__.py bench/cerberus_bench/reflex/adapters/neo4j/snapshot.py bench/tests/test_reflex_neo4j_snapshot.py bench/tests/test_reflex_object_boundaries.py bench/tests/test_reflex_public_exports.py`
`git commit -m "feat(reflex): add single-transaction streaming Neo4j read_snapshot"`

---

### Task 4: Opt-In Live Acceptance Verification (`test_reflex_neo4j_acceptance.py`)

**Files:**
- Create: `bench/tests/test_reflex_neo4j_acceptance.py`

**Interfaces:**
- Consumes: `Neo4jDriver.from_env`, `read_snapshot`, `snapshot_reader`, `RelateStore`, `canonical` (`normalize_view`)
- Produces: Opt-in integration test gated by `REFLEX_NEO4J_ACCEPTANCE=1` (skipped in default serverless CI)

- [x] **Step 1: Write the opt-in live acceptance test**

In `bench/tests/test_reflex_neo4j_acceptance.py`, mark with `@pytest.mark.integration` and `@pytest.mark.skipif(os.environ.get("REFLEX_NEO4J_ACCEPTANCE") != "1", reason="opt-in live Neo4j acceptance check")`. Include the Step 3 invocation in the module docstring.

1. Open `driver = Neo4jDriver.from_env()` and arrange for it to close even if an assertion fails.
2. On the configured database, assert that `CYPHER 5 RETURN 1 AS probe` returns `1` and record the probe result. Explicitly prefix each acceptance query below with `CYPHER 5` at execution. Record the database default language if available, and use the existing adapter API for the snapshot export.
3. Run these query bodies from the [saved Aura benchmark](../../../bench/cerberus_bench/reflex/AURA-gds-bench-results.md) via `driver.read_transact(...)`. Materialize the results inside each callback. Assert each query returns at least one row, each row has exactly the projected columns, and each cell is a portable scalar or `None`. Report the observed row count for each query.

   **Annotation inventory**

   ```cypher
   MATCH (f:Function)
   WHERE f.reflex_purpose IS NOT NULL
   RETURN f.reflex_iter AS annotationIteration,
          f.reflex_model AS model,
          count(*) AS functions,
          count(DISTINCT f.reflex_role) AS distinctRoles
   ORDER BY annotationIteration DESC, functions DESC
   ```

   **Cross-community internal calls**

   Keep the original path-level distinctness, PageRank ordering, and 20-row limit. Keep the final sort explicit so the projected rows are returned in PageRank order. Parallel calls can produce identical projected rows.

   ```cypher
   MATCH p=(a:Function)-[:CALLS]->(b:Function)
   WHERE a.louvain <> b.louvain
     AND (a.isArticulation = true OR b.isArticulation = true)
   WITH DISTINCT p, a, b
   ORDER BY a.pagerank DESC, b.pagerank DESC
   LIMIT 20
   RETURN a.name AS caller_name,
          a.relative_path AS caller_path,
          a.line_number AS caller_line,
          a.louvain AS caller_louvain,
          a.pagerank AS caller_pagerank,
          a.isArticulation AS caller_articulation,
          b.name AS callee_name,
          b.relative_path AS callee_path,
          b.line_number AS callee_line,
          b.louvain AS callee_louvain,
          b.pagerank AS callee_pagerank,
          b.isArticulation AS callee_articulation
   ORDER BY caller_pagerank DESC, callee_pagerank DESC
   ```

   **External-dependency aggregation**

   ```cypher
   MATCH (f:Function)-[r:CALLS_EXTERNAL]->(e:ExternalFunction)
   WHERE f.louvain IS NOT NULL
   WITH e, count(DISTINCT f.louvain) AS communities,
        count(DISTINCT f) AS callers,
        count(r) AS observations
   RETURN coalesce(e.qualified_name, e.name) AS dependency,
          communities, callers, observations
   ORDER BY communities DESC, callers DESC, dependency
   LIMIT 15
   ```

4. Export `snap = read_snapshot(driver)` and assert:
   - Compare exported node and relationship totals against independent `count(*)` queries on the same quiescent database. Select a live parallel-edge group by source, target, and relationship type, then compare its relationship count with the corresponding snapshot edge count.
   - Match live spot-check values for `reflex_purpose`, `louvain`, `node2vec`, and `graphEmbedding` to their exported nodes by logical identity. Select a node with a non-null value for each property so each comparison exercises real data.
   - `reader = snapshot_reader(driver)` exposes the same node/edge counts and traversal results.
   - If `snap.base_revision is not None`, publish to a temp `.rl` via `RelateStore().publish(snap, SnapshotTarget(tmp_path / "aura.rl"))`, reopen with `RelateStore().open(ref)`, and assert canonical multiset equality against `snap` (nodes, edge multisets, properties, and `base_revision`). If `snap.base_revision is None`, assert `RelateStore().publish(...)` raises `UnstampedSnapshotError`.

- [x] **Step 2: Verify default serverless suite skips cleanly and full Reflex suite passes**

Run from `bench/`:
`uv run --project . --locked --extra test python -B -m pytest -o addopts= -p no:cacheprovider -k 'reflex or scip_relate' -q`
Expected: Serverless tests PASS and `test_reflex_neo4j_acceptance.py` reports `1 skipped` when `REFLEX_NEO4J_ACCEPTANCE` is unset.

- [x] **Step 3: Run the live acceptance test against the quiescent restored Neo4j copy and record the outcome**

Run from `bench/` against the quiescent restored database (writers stopped; `NEO4J_URI`, `NEO4J_USERNAME`, `NEO4J_PASSWORD`, and optional `NEO4J_DATABASE` set).

```powershell
$env:REFLEX_NEO4J_ACCEPTANCE = '1'
uv run --project . --locked --extra test python -B -m pytest -o addopts= -p no:cacheprovider tests/test_reflex_neo4j_acceptance.py -v -s
```

Expect one passing test. Record the restored database identifier, Cypher 5 probe result, three query row counts, Neo4j and snapshot totals, the parallel-edge count, the four property spot-check results, and the `.rl` publish/reopen comparison or observed `UnstampedSnapshotError` in the PR or implementation notes. If the restored copy is unavailable, report the blocker and leave this step pending.

- [x] **Step 4: Commit**

`git add bench/tests/test_reflex_neo4j_acceptance.py`
`git commit -m "test(reflex): add opt-in live Neo4j acceptance verification"`

### Live acceptance result

- The local Aura audit restore served the `neo4j` database on Bolt port 52771. Its database default was `CYPHER 5`, and the explicit Cypher 5 probe passed.
- The annotation inventory returned 1 row, the cross-community `CALLS` projection returned 20 rows, and the `CALLS_EXTERNAL` aggregation returned 15 rows.
- The source and snapshot both contained 4,630 nodes and 15,512 relationships. The sampled parallel `CALLS` group contained 3 relationships in both.
- The `reflex_purpose`, `louvain`, `node2vec`, and `graphEmbedding` samples matched the exported properties. The snapshot reader matched the exported graph and traversal.
- The restore was unstamped. Relate publication raised `UnstampedSnapshotError` without creating an artifact. The serverless stamped fixture passed canonical Relate publish/reopen comparison.

The final serverless Reflex/SCIP run passed 533 tests with one opt-in skip. Pyrefly reported zero errors for the changed production modules.
