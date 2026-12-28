---
title: "Reflex evaluation port, layer separation, and exhaustive workspace dispatch"
description: "Complete Slice 18's evaluation layer split and Slice 30's exhaustive engine/probe dispatch by introducing ports/evaluation/, adapters/evaluation/, and app/evaluation/ under Pyrefly strict."
date: 2026-12-28
keywords:
  - reflex
  - evaluation
  - workspace
  - ocg
  - ports-and-adapters
  - gof
  - typing
  - slice-18
  - slice-30
label: adr-0013
---

# Reflex evaluation port, layer separation, and exhaustive workspace dispatch

- **Status:** Accepted
- **Decision owner:** Reflex / Evaluation Bench (`bench/cerberus_bench/reflex`)
- **Consulted:** Project Owner (Sol)
- **Supersedes:** none
- **Related:** [Reflex DESIGN.md](../../bench/cerberus_bench/reflex/DESIGN.md), [ADR 0011](0011-reflex-neo4j-cypher-adapter.myst.md), [ADR 0012](0012-reflex-analyzer-port-and-boundary.myst.md), [Bench Pyrefly Config](../../bench/pyrefly.toml)

## Context and Problem Statement

Reflex's evaluation harness benchmarks read parity, bounded write segments, rebuild determinism, and subprocess-isolated peak memory across workspace engines (`relate` and `ocg`). While [DESIGN.md](../../bench/cerberus_bench/reflex/DESIGN.md) places `Workspace` and `WorkspaceFactory` under `ports/evaluation/` and evaluation use cases under `app/evaluation/` (Slice 18), and requires exhaustive engine and probe operation dispatch (Slice 30), four flat modules at `bench/cerberus_bench/reflex/` remain tangled across architectural boundaries:

1. **Inverted and conflated module boundaries in [workspace.py](../../bench/cerberus_bench/reflex/workspace.py):** One 600-line flat module mixes port contracts (`Workspace`, `WorkspaceFactory`, `QueryOutcome`, `WorkspaceDiagnostic`, `ReadQueryFamily`), concrete engine adapters (`RelateWorkspace`, importing `RelateDriver` and `publish.read_view`/`write_view`; `OcgWorkspace`, importing third-party `ocg`), and application evaluation logic (`evaluate_read_parity`, `reflex_read_query_families`, `_edge_lookup_probe`, calling `memory_probe.measure_isolated`).
2. **Circular parent/child coupling and unvalidated pickle boundaries in [memory_probe.py](../../bench/cerberus_bench/reflex/memory_probe.py) and [cli/memory_probe_child.py](../../bench/cerberus_bench/reflex/cli/memory_probe_child.py):** `cli/memory_probe_child.py` imports `WorkspaceFactory` from flat `workspace.py` (which re-imports `memory_probe`), `_run_read_probe` imports `_edge_lookup_probe` back from `workspace.py`, and `run_probe_child` reads untyped `pickle` dictionaries (`dict[str, Any]`) through `_ProbeWorkspaceFactory(Protocol)` returning `Any`. Invalid engine names can only fail inside whichever adapter/factory was opened rather than being validated at normalized boundaries.
3. **Adapter leaks and flat-root coupling in [workspace_write.py](../../bench/cerberus_bench/reflex/workspace_write.py) and [comparison.py](../../bench/cerberus_bench/reflex/comparison.py):** `workspace_write.py` imports `RelateDriver`, `publish.{publish_view,read_view,normalize_view}`, and `WorkspaceFactory` directly to stage unstamped segment `.rl` artifacts. `comparison.py` accepts `GraphStore | None`, falling back to `publish.publish_view` when `graph_store is None`.
4. **Non-exhaustive dispatch & `Any` leaks (Slice 30):** `WorkspaceFactory.open(engine)` lowers `engine` only inside a plain `if/if/raise` chain; `run_probe_child` branches on raw `payload["operation"]` via `if/elif/else` without decoding/validating a typed request before opening a workspace; `QueryOutcome.rows`, `ReadQueryFamily.params`, `Workspace.execute`, `measure_isolated`, `coverage_report`, and `_rebuild_once` still carry `Any` under Pyrefly `strict`.

Note that across the codebase, zero non-test production modules outside `workspace.py`, `workspace_write.py`, `memory_probe.py`, `comparison.py`, and `cli/memory_probe_child.py` import these four flat evaluation modules—only ten test suites reference them.

How should Reflex complete Slice 18's evaluation layer separation and Slice 30's exhaustive engine/operation dispatch under GoF port/adapter boundaries and strict Python 3.14 typing, without altering OCG capability reports, memory probe isolation, or rebuild/write parity baselines?

## Decision Drivers

- **Strict `DESIGN.md` layer compliance:**
  - `model/graph/` owns `GraphSnapshot`, `SnapshotTarget`, `GraphRevision`, and `GraphRecordsSource` (promoted from private `_GraphRecordsSource` in `model/graph/revision.py`), plus `canonical_rows`, `normalize_view`, and `portable_normalized_view`.
  - `ports/evaluation/` imports only `model/` and stdlib; it never imports `app/`, `adapters/`, `cli/`, `helpers/`, sibling ports (`ports/graph/`, `ports/cypher/`, `ports/scip/`), `relate`, or `ocg`.
  - `adapters/evaluation/` imports only `ports/evaluation/`, `ports/cypher/`/`adapters/relate/` (where Relate snapshots are driven), `model/`, and provider packages (`ocg`), isolating `ocg` strictly inside `adapters/evaluation/ocg_workspace.py`.
  - `app/evaluation/` imports only `ports/evaluation/`, `ports/graph/`, `ports/scip/`, `ports/lsp/`, `model/`, `pipeline` (`rebuild`, `stamp_revision`), `lsp_script` (`ScriptedLsp`), and `app/pipeline/working_graph.py` (`GraphView`), never importing `adapters/` or `ocg`.
  - `cli/memory_probe_child.py` (composition root) selects the concrete `WorkspaceFactory` adapter and injects it into `app/evaluation/memory_probe.run_probe_child(...)`.
- **Single-source normalized dispatch (`Slice 30`):** Normalize and validate `EngineName = Literal["relate", "ocg"]` at the concrete factory boundary and decode `ProbeOperation = Literal["read", "write"]` (plus `engine`) at child-request decoding **before** opening a workspace or constructing adapters, using structural `match ... assert_never(...)` so extending `EngineName` or `ProbeOperation` produces a static checker error at every dispatch site.
- **Preserve test-double injection seams:** Convert concrete `WorkspaceFactory` (`workspace.py:248`) into structural `WorkspaceFactory` and `Workspace` `Protocol`s in `ports/evaluation/` paired with concrete `DefaultWorkspaceFactory` in `adapters/evaluation/`. Unit tests (including [test_reflex_workspace.py::test_memory_probe_child_uses_injected_workspace_factory](../../bench/tests/test_reflex_workspace.py#L74) with custom stub engines like `"stub"`) can inject lightweight test doubles directly into `run_probe_child`, `evaluate_read_parity`, and `evaluate_write_segment`, while production composition and direct `WorkspaceFactory()` callers migrate to `DefaultWorkspaceFactory()`.
- **Preserve unstamped segment archival & OCG deferral:** `evaluate_write_segment` tests unstamped intermediate write results (such as `GraphView.empty()`), which `GraphStore.publish` rejects (`UnstampedSnapshotError`). Inject a lightweight `SnapshotArchiver` port (implemented by `RelateSnapshotArchiver` in `adapters/evaluation/`) so `app/evaluation/` neither imports `RelateDriver` nor calls `publish.publish_view`. Keep `import ocg` deferred inside `OcgWorkspace.__init__` so importing `adapters.evaluation` or running `relate`-only evaluations does not fail if `ocg` is absent.
- **Clean caller migration (intentional Python import break):** Migrate `cli/memory_probe_child.py` and the ten test files together, remove flat `workspace`, `workspace_write`, and `comparison` from `test_reflex_public_exports.py`, and delete the four superseded flat evaluation modules (same pattern as ADR 0012's retirement of `analyzers.py` and `treeloom_adapter.py`).

## Considered Options

- **Option 1: Full Layer Split (`ports/evaluation/` + `adapters/evaluation/` + `app/evaluation/`) + Slice 30 Exhaustive Dispatch & Flat Module Retirement (Selected)**
  - Introduce `ports/evaluation/workspace.py` (`EngineName`, `ProbeOperation`, `AccessMode`, `QueryStatus`, `normalize_engine`, `normalize_probe_operation`, `validate_access`, `UnsupportedEngineError`, `WorkspaceSeedError`, `WorkspaceDiagnostic`, `QueryOutcome`, `ReadQueryFamily`, `Workspace`, `WorkspaceFactory`, `SnapshotArchiver`).
  - Introduce `adapters/evaluation/` (`relate_workspace.py`, `ocg_workspace.py`, `factory.py`) isolating `RelateDriver` + `adapters.relate.snapshot.{read_snapshot,write_snapshot}`, lazy `ocg` inside `OcgWorkspace.__init__`, `DefaultWorkspaceFactory` (`match ... assert_never` over `EngineName`), and `RelateSnapshotArchiver`.
  - Move application use cases into `app/evaluation/` (`parity.py`, `write_segment.py`, `memory_probe.py`, `comparison.py`) with `MemoryProbeReport` / typed request validation (`assert_never` over `ProbeOperation`), injecting `WorkspaceFactory` (and `SnapshotArchiver` / `GraphStore`) rather than constructing concrete adapters in `app/`.
  - Update `cli/memory_probe_child.py`, update `test_reflex_public_exports.py` + the ten evaluation/regression test suites, and delete flat `workspace.py`, `workspace_write.py`, `memory_probe.py`, and `comparison.py`.
- **Option 2: Layer Split + Permanent Flat Re-export Shims (`workspace.py`, `workspace_write.py`, `memory_probe.py`, `comparison.py`)**
  - Create `ports/evaluation/`, `adapters/evaluation/`, and `app/evaluation/`, while keeping the four flat modules indefinitely re-exporting `RelateWorkspace`, `OcgWorkspace`, `WorkspaceFactory`, and app helpers.
- **Option 3: Add `assert_never` Validation In-Place Without Moving Modules (Slice 30 Only)**
  - Leave `workspace.py`, `workspace_write.py`, `memory_probe.py`, and `comparison.py` at flat `reflex/` and only tighten `normalize_engine` / `run_probe_child` dispatch in place.
- **Option 4: Bundle Slices 24 (`pilot.py`) and 25 (Runtime Worker Deduplication) Into This ADR**
  - Combine unrelated pipeline-test migration and runtime subprocess deduplication with the evaluation port boundary decision.

## Decision Outcome

Chosen option: **Option 1 — Full Layer Split (`ports/evaluation/` + `adapters/evaluation/` + `app/evaluation/`) + Slice 30 Exhaustive Dispatch & Flat Module Retirement**, because it eliminates the circular `workspace` <-> `memory_probe` <-> `cli/memory_probe_child` dependency, confines `RelateDriver` and `ocg` strictly inside `adapters/evaluation/`, delivers Slice 30's `assert_never` dispatch cleanly at both factory and probe-child entry points, and avoids maintaining permanent flat shims when zero non-test production modules depend on them.

## Design Invariants

1. **Layer dependency firewall:**
   - `model/graph/` promotes `GraphRecordsSource` cleanly without importing outside `model/graph/` and stdlib.
   - `ports/evaluation/` imports only `model/` and stdlib; it never imports `app/`, `adapters/`, `cli/`, `helpers/`, sibling ports (`ports/graph/`, `ports/cypher/`, `ports/scip/`), `relate`, or `ocg`.
   - `adapters/evaluation/` imports only `ports/evaluation/`, `model/`, `adapters/relate/` (`RelateDriver`, `read_snapshot`, `write_snapshot`), and provider `ocg` (`import ocg` deferred inside `OcgWorkspace.__init__`)—never importing `app/`, `cli/`, or flat `publish.py`.
   - `app/evaluation/` imports only `ports/evaluation/`, `ports/graph/`, `ports/scip/`, `ports/lsp/`, `model/`, `app/pipeline/working_graph.py` (`GraphView`), `pipeline` (`rebuild`, `stamp_revision`), `lsp_script` (`ScriptedLsp`), and stdlib—never importing `adapters/`, `publish.py`, `ocg`, or `relate`. Note: `app/evaluation/memory_probe.py` spawns `subprocess.run([sys.executable, "-m", child_module, ...])` targeting a `child_module: str` composition constant (default `"cerberus_bench.reflex.cli.memory_probe_child"`) without importing `cli/` in Python.
   - `cli/memory_probe_child.py` is the composition root for isolated child execution: it selects `DefaultWorkspaceFactory` and injects it into `app/evaluation/memory_probe.run_probe_child`.
2. **Engine and probe normalization before opening workspaces (`Slice 30`):**
   - `DefaultWorkspaceFactory.open(engine, config=None)` calls `normalize_engine(engine)` first and dispatches exclusively over `EngineName = Literal["relate", "ocg"]` with `assert_never`: invalid strings (e.g., `""`, `"not-an-engine"`, `"neo4j"`) and non-strings fail immediately with `UnsupportedEngineError` before constructing any driver or importing `ocg`. Case-insensitive accepted strings (`"Relate"`, `"OCG"`) continue normalizing to `"relate"` / `"ocg"`.
   - `run_probe_child` validates decoded pickle requests into typed `ReadProbeRequest | WriteProbeRequest` **before** calling `factory.open(...)`. Unknown `operation` values or malformed payloads record `memory_probe_error` cleanly (or raise validation error before workspace creation), while dispatching valid operations via `match request.operation: case "read": ... case "write": ... case _ as never: assert_never(never)`.
3. **Preserve injected test doubles at the port boundary:**
   - Convert concrete `WorkspaceFactory` into a `Protocol` in `ports/evaluation/` (`open(self, engine: str, config: Mapping[str, object] | None = None) -> Workspace`), implemented by `DefaultWorkspaceFactory` in `adapters/evaluation/`.
   - `run_probe_child(factory, ...)` does **not** hardcode `normalize_engine` ahead of calling `factory.open(engine)` when an injected factory is supplied; engine normalization and `assert_never` rejection live in `DefaultWorkspaceFactory.open(...)` (the concrete adapter owning `"relate"` | `"ocg"`). That guarantees [test_reflex_workspace.py::test_memory_probe_child_uses_injected_workspace_factory](../../bench/tests/test_reflex_workspace.py#L74) injecting a `StubFactory` for `"stub"` passes through `run_probe_child`, while production composition (`DefaultWorkspaceFactory`) rejects invalid engines before opening any database.
4. **Graph values across the workspace port:**
   - `Workspace.seed(graph: GraphRecordsSource)` accepts `GraphView`, `GraphReader`, or `GraphSnapshot` without coupling `ports/evaluation/` to `app.pipeline.working_graph` or `ports/graph`.
   - `Workspace.snapshot()` returns `GraphSnapshot` (`model/graph/snapshot.py`). `RelateWorkspace` uses `read_snapshot`/`write_snapshot` (`adapters/relate/snapshot.py`) directly rather than `publish.read_view`/`write_view`, and `OcgWorkspace` constructs `GraphSnapshot` directly without importing `GraphView`.
   - When `app/evaluation/` callers (`evaluate_write_segment`, `_unmatched_callshape_rows`, `_picklable_view`) inspect recovered snapshots, they read `_graph_records` / `.nodes` / `.edges` on `GraphSnapshot` (preserving identical canonical graphs, edge counts, and unmatched-callshape diagnostics).
5. **Typed boundaries without `Any`:**
   - Replace `Any` in `QueryOutcome.rows` (`tuple[dict[str, object], ...]`), `ReadQueryFamily.params` (`Mapping[str, object]`), `Workspace.execute(..., params: Mapping[str, object] | None = None)`, `_cypher_props`, `memory_probe.py` (`MemoryProbeReport` `TypedDict`, `ProbePayload`), `comparison.py` (`coverage_report`, `compare_rebuilds`), and `workspace_write.py` (`evaluate_write_segment`) with concrete `Mapping[str, object]` / `TypedDict` / `object` types checked under `bench/pyrefly.toml` (`strict`).
6. **Clean retirement of superseded flat modules:**
   - Delete `workspace.py`, `workspace_write.py`, `memory_probe.py`, and `comparison.py` at the flat `bench/cerberus_bench/reflex/` root in the same migration commit that updates `cli/memory_probe_child.py`, `test_reflex_public_exports.py`, and the evaluation/regression test suites.

### Consequences

- **Positive:**
  - Completes the last major `ports/` + `adapters/` + `app/` split planned in [DESIGN.md](../../bench/cerberus_bench/reflex/DESIGN.md) (`ports/evaluation/` alongside `ports/cypher/`, `ports/graph/`, `ports/scip/`, `ports/lsp/`, `ports/analyzers/`, `ports/runtime/`, `ports/retrieval/`).
  - Eliminates the circular import between `workspace.py` and `memory_probe.py` and removes direct `RelateDriver` / `ocg` / `publish.py` dependencies from evaluation orchestration.
  - Enforces Slice 30's `assert_never` static guarantees at both `DefaultWorkspaceFactory.open` and `run_probe_child`.
- **Negative:**
  - **Intentional Python import break across test suites:** Removing `cerberus_bench.reflex.{workspace,workspace_write,memory_probe,comparison}` from `test_reflex_public_exports.py`'s compatibility table requires updating imports (and monkeypatch targets like `workspace_module.WorkspaceFactory` -> composition helper / `adapters.evaluation.factory.DefaultWorkspaceFactory`) across ~10 test files (`test_reflex_workspace.py`, `test_reflex_workspace_write.py`, `test_reflex_comparison.py`, `test_reflex_snapshot_queries.py`, `test_reflex_scip_ingestion.py`, `test_reflex_evidence_capture.py`, `test_reflex_call_shapes.py`, `test_reflex_object_boundaries.py`, `test_reflex_row_contracts.py`, `test_reflex_public_exports.py`).
  - Returning `GraphSnapshot` instead of `GraphView` from `Workspace.snapshot()` requires any test calling `.materialize()` on a workspace snapshot (or passing a `GraphSnapshot` wrapper) to read `.nodes`/`.edges` or `GraphView.from_records(...)` if it specifically tests `GraphView`.
- **Neutral:**
  - Slices 24 (`pilot.py` retirement) and 25 (runtime worker deduplication) remain cleanly decoupled follow-on implementation tasks with no dependency on this ADR.

### Confirmation

Compliance with this ADR is verified across four gates:

1. **Layer & Public Export Guards (`bench/tests/test_reflex_public_exports.py`, `test_reflex_evaluation_port.py`):**
   - `__init__.py` under `ports/evaluation/`, `adapters/evaluation/`, and `app/evaluation/` each declare `__all__`.
   - Subprocess import probe confirms importing `ports.evaluation` or `app.evaluation` loads neither `adapters.evaluation`, `adapters.relate`, `relate`, nor `ocg`.
   - AST import firewall tests verify: `ports/evaluation/` imports only `model/` and stdlib; `adapters/evaluation/` never imports `app/`, `cli/`, or `publish.py` and defers `ocg` into `OcgWorkspace.__init__`; `app/evaluation/` never imports `adapters/`, `publish.py`, `ocg`, or `relate`.
   - Confirm zero active references to deleted `cerberus_bench.reflex.{workspace,workspace_write,memory_probe,comparison}` remain across `cerberus_bench/` and `bench/tests/`.
2. **Exhaustive Dispatch & Boundary Typing (`bench/pyrefly.toml` strict + `test_reflex_static_seams.py` + `test_reflex_object_boundaries.py`):**
   - `uv run --directory bench --project . --locked --extra test pyrefly check --config pyrefly.toml` reports 0 errors on all changed production and test modules.
   - `DefaultWorkspaceFactory.open` rejects invalid strings (`""`, `"neo4j"`, `"not-an-engine"`) and non-strings (`object()`) with `UnsupportedEngineError` *before* constructing any workspace or touching `ocg`.
   - `run_probe_child` decodes invalid `operation` values into clean `ValueError` diagnostics *before* calling `factory.open`, while `StubFactory` with `"stub"` succeeds through the `WorkspaceFactory` `Protocol`.
3. **Behavioral, Memory Probe & Replay Parity (`test_reflex_workspace.py`, `test_reflex_workspace_write.py`, `test_reflex_comparison.py`):**
   - Relate and OCG workspace read parity, `EDGE_LOOKUP_FAMILY`, capability failures, `evaluate_write_segment` staging/verification/publishing (including unstamped `GraphView.empty()`), `compare_rebuilds` (with `GraphStore`), and isolated child memory reports match baseline outputs verbatim.
   - Subprocess child probe CLI test (`python -m cerberus_bench.reflex.cli.memory_probe_child`) succeeds cleanly with composition-injected `DefaultWorkspaceFactory` and with monkeypatched factory overrides.
4. **Scoped Suite & Docs Hygiene:**
   - `uv run --directory bench --project . --locked --extra test python -B -m pytest -o addopts= -p no:cacheprovider -k "reflex or scip_relate" -q` passes cleanly.
   - Index ADR 0013 in `docs/ADR/AGENTS.md`, run `scripts/generate_llms_txt.py` twice, and verify `bench/tests/test_docs_hygiene.py` passes cleanly.

### Proposed Solution Outline

```text
model/graph/{records,revision,snapshot,canonical}.py
  GraphRecordsSource, GraphSnapshot, SnapshotTarget, normalize_view, canonical_rows
        ▲
        │
ports/evaluation/workspace.py
  EngineName, ProbeOperation, AccessMode, QueryStatus
  normalize_engine, normalize_probe_operation, validate_access
  UnsupportedEngineError, WorkspaceSeedError, WorkspaceDiagnostic, QueryOutcome, ReadQueryFamily
  Workspace (Protocol), WorkspaceFactory (Protocol), SnapshotArchiver (Protocol)
        ▲                                                   ▲
        │                                                   │
adapters/evaluation/                                app/evaluation/
  relate_workspace.py (RelateWorkspace)               parity.py (evaluate_read_parity, edge_lookup_probe)
  ocg_workspace.py (OcgWorkspace; lazy ocg)           write_segment.py (evaluate_write_segment)
  factory.py (DefaultWorkspaceFactory,                memory_probe.py (measure_isolated, run_probe_child)
              RelateSnapshotArchiver)                 comparison.py (ComparisonInputs, compare_rebuilds, ...)
                                                            ▲
                                                            │
                                                    cli/memory_probe_child.py
                                                      injects DefaultWorkspaceFactory()
```

- **Test compatibility & injection asymmetry:**
  - Where tests call `evaluate_read_parity` or `evaluate_write_segment` directly (and where `WorkspaceFactory()` was instantiated directly), update callers to use `DefaultWorkspaceFactory()` explicitly (and `archiver=RelateSnapshotArchiver()` when `directory` is set)—keeping `app/evaluation/` composition-pure rather than hiding default `adapters.evaluation` imports inside `app/`.
  - Preserve the deliberate validation split in `run_probe_child` (protected by [test_reflex_workspace.py::test_memory_probe_child_uses_injected_workspace_factory](../../bench/tests/test_reflex_workspace.py#L74)): `run_probe_child` normalizes `operation` (`ProbeOperation`) via `assert_never` before opening a workspace, but forwards `engine` directly to the injected `WorkspaceFactory` protocol rather than normalizing `EngineName` inside `app/evaluation/memory_probe.py`; `DefaultWorkspaceFactory.open` enforces `EngineName` (`assert_never`) at the adapter boundary.

## Pros and Cons of the Options

### Option 1: Full Layer Split + Slice 30 Dispatch & Clean Retirement (Selected)

- **Good**, because every Reflex subsystem now follows one consistent `model -> ports -> adapters -> app -> cli` architecture.
- **Good**, because `DefaultWorkspaceFactory` and `run_probe_child` validate and exhaustively dispatch `EngineName` and `ProbeOperation` before opening databases.
- **Neutral**, because `WorkspaceFactory` stays a `Protocol` so injected test doubles with synthetic engine names continue working cleanly.
- **Bad**, because retiring the four flat modules updates import paths across ~10 test suites and removes 3 legacy entries from `test_reflex_public_exports.py`.

### Option 2: Layer Split + Permanent Flat Re-export Shims

- **Good**, because existing test imports stay unchanged temporarily.
- **Bad**, because zero non-test callers rely on the flat modules, leaving stale root entry points that mask accidental `workspace` <-> `memory_probe` coupling.

### Option 3: Slice 30 Dispatch In-Place Without Layer Split

- **Good**, because fewer files move.
- **Bad**, because `workspace.py` continues violating Slice 18's layer boundaries (`adapters/`, `publish.py`, `ocg`, and `app` in one flat root module).

### Option 4: Bundle Slices 24 and 25 Into ADR 0013

- **Good**, because all remaining Reflex cleanup happens in one document.
- **Bad**, because retiring `pilot.py` and deduplicating `_runtime_worker.py` / `_tracer.py` are unrelated cleanups already decided in `DESIGN.md`; bundling them obscures single-decision traceability.

## More Information

- [Reflex DESIGN.md](../../bench/cerberus_bench/reflex/DESIGN.md) (Slice 18, Slice 24, Slice 25, Slice 30, Ingestion and evaluation wiring)
- [Python Typing Specification — Literal & Exhaustiveness](https://typing.python.org/en/latest/spec/enums.html#enum-literal-expansion)
- **Next action:** Send ADR 0013 to Sol for architectural review. Once accepted, execute Slices 24, 25, and 30 (ADR 0013) via task-by-task implementation plans.
