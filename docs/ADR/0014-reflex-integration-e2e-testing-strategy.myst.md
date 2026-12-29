---
title: "Reflex integration and E2E verification strategy (bench/reflex)"
description: "Close high-ROI cross-layer integration and E2E gaps in bench/cerberus_bench/reflex without adding redundant isolated unit tests, fix bench/moon.yml source tracking, and wire bench:test-integration."
date: 2026-12-28
keywords:
  - reflex
  - testing
  - integration
  - e2e
  - pyrefly
  - moonrepo
label: adr-0014
---

# Reflex integration and E2E verification strategy (`bench/reflex`)

- **Status:** Accepted
- **Decision owner:** Reflex / Evaluation Bench (`bench/cerberus_bench/reflex`)
- **Consulted:** Project Owner (Sol)
- **Supersedes:** none
- **Related:** [Reflex DESIGN.md](../../reflex/DESIGN.md), [ADR 0010](0010-moonrepo-test-runner-modernization.myst.md), [ADR 0011](0011-reflex-neo4j-cypher-adapter.myst.md), [ADR 0012](0012-reflex-analyzer-port-and-boundary.myst.md), [ADR 0013](0013-reflex-evaluation-port-and-boundary.myst.md) *(Note: Reflex was subsequently extracted from `bench/` into standalone top-level `reflex/`, moving these targets to `reflex/moon.yml`, `reflex:tests`, and `reflex:typecheck`.)*

## Context and Problem Statement

With Slices 1–32 and ADRs 0011–0013 landed, Reflex already has **591 passing tests** under `-k "reflex or scip_relate"`, plus AST dependency firewalls, `pyrefly strict` object-boundary checks (`test_reflex_object_boundaries.py`), frozen golden fixtures (`tests/fixtures/reflex_analyzer/`), and a differential Python-vs-Cypher Op harness (`test_reflex_ops_differential.py`). Adding more isolated unit tests inside already-guarded `model/`, `ports/`, or stage helpers yields diminishing returns.

However, inspecting the current `bench/` test suite and task runner configuration surfaces four real verification gaps inside `bench/cerberus_bench/reflex/`:

1. **Stale [bench/moon.yml](../../bench/moon.yml) `sources` and `noop` integration task:**
   - `fileGroups.sources` in `bench/moon.yml:4-6` still tracks `deepwiki_bench/**/*.py` and `deepwiki_bench_cli/**/*.py` (which were renamed to `cerberus_bench/` and `cerberus_bench_cli/`), so Moonrepo cache invalidation misses edits inside `bench/cerberus_bench/reflex/`.
   - `bench:test-integration` (`bench/moon.yml:37-40`) is still `command: noop`, and no Moon task runs `pyrefly check` across Reflex. Notice also that running `pyrefly check --config pyrefly.toml cerberus_bench/reflex` today surfaces **19** pre-existing strict errors across four legacy modules (`adapters/igraph_layout.py`, `app/exploration/cypher.py`, `cli/service.py`, `context.py`), while legacy test helpers in `tests/test_reflex_service.py` carry **36** pre-existing strict errors under `preset = "strict"`.
2. **Untested live `PyreflyScipGenerator` integration:** Across `bench/tests/`, `PyreflyScipGenerator` appears only in `test_reflex_public_exports.py` (`SUPPORTED_IMPORTS`). `test_reflex_cli.py:85` (`test_pipeline_main_dispatches_injected_generator_and_store`) injects a fake generator returning pinned bytes, leaving real `pyrefly check --report-scip` -> `PyreflyScipDecoder` -> `rebuild` integration uncovered.
3. **Disconnected CLI / `.rl` / Service end-to-end chain:** `test_reflex_cli.py` tests `build --target` on a pinned SCIP file and `--help` forwarding; `test_reflex_service.py` tests `QueryService` and `_QueryHTTPServer` over a small synthetic `_reader()` fixture; `test_reflex_public_exports.py` invokes `--help` on `evidence`, `retrieval`, and `inspect`. No single E2E test runs **`cli.build` -> `cli.capture` -> `cli.layout` -> `cli.inspect` -> `cli.service` (HTTP)** over one shared published `.rl` artifact.
4. **Uncovered `memory_probe` child fault/timeout paths & unscoped gate habits:** `app/evaluation/memory_probe.py` subprocess failure handling (`child_module` non-zero exit -> `RuntimeError` and `timeout_seconds` expiry) has no dedicated regression test in `bench/tests/`, and recent slice verification ran `-k "reflex or scip_relate"` (deselecting `314` non-Reflex bench tests) rather than the full `bench` suite + package-wide `pyrefly check`.

How should Reflex focus future test investment inside `bench/cerberus_bench/reflex/` to catch real cross-process and cross-adapter defects cleanly while avoiding test bloat?

## Decision Drivers

- **Zero low-value unit-test bloat:** Do not duplicate `pyrefly strict` or existing per-stage coverage with mock-heavy unit tests inside `model/` or `ports/`.
- **Test real seams via composition & subprocesses:** Focus on unmocked boundaries where process startup, serialization, disk artifacts, CLI forwarding, or third-party binaries (`pyrefly`, `treeloom`, `relate`, `ocg`) interact.
- **Keep default `moon run bench:tests` deterministic and fast:** Use the existing `slow` marker (`@pytest.mark.slow`, already declared under `--strict-markers` in [bench/pyproject.toml](../../bench/pyproject.toml) and excluded by `bench:test-unit` via `-m "not slow"`). Live external dependencies with non-deterministic environments (such as an external Neo4j server in `test_reflex_neo4j_acceptance.py` using `@pytest.mark.integration` + env-var skip) stay opt-in, while local embedded tools (`relate`, `ocg`, `treeloom`, and `pyrefly` in the locked `.venv`) run offline under `bench:test-integration` via `-m "slow"`.
- **Accurate Moonrepo caching:** `bench/moon.yml` must invalidate whenever any file in `cerberus_bench/`, `cerberus_bench_cli/`, `tests/`, `pyproject.toml`, `pyrefly.toml`, or `uv.lock` changes.

## Considered Options

- **Option 1: Targeted Cross-Boundary E2E + Moon/Pyrefly Task Repair (`bench:test-integration` + `bench:typecheck`) (Selected)**
  - Fix `bench/moon.yml` `fileGroups.sources` (`cerberus_bench/**/*.py`, `cerberus_bench_cli/**/*.py`, `tests/**/*.py`) while preserving task `inputs` (`@group(sources)`, `/prek.toml`, `pyproject.toml`, `pyrefly.toml`, `uv.lock`); wire `bench:test-integration` to `pytest bench/tests -m "slow" -q` using the existing `@pytest.mark.slow` marker (so `bench:test-unit`'s `-m "not slow"` excludes local E2E/subprocess tests with zero new marker plumbing); and add `bench:typecheck` running `pyrefly check --config pyrefly.toml` over `cerberus_bench/reflex` plus strict-clean Reflex test files (`tests/test_reflex_object_boundaries.py`, `tests/test_reflex_evaluation_port.py`, `tests/test_reflex_public_exports.py`, and new `tests/test_reflex_e2e_workflow.py`) after clearing the 19 pre-existing strict errors in legacy `cerberus_bench/reflex` modules.
  - Add strictly scoped integration tests targeting the four observed gaps:
    1. One end-to-end **workflow chain** test (`tests/test_reflex_e2e_workflow.py`, marked `@pytest.mark.slow`) running `cli.build` (with real SCIP index) -> `cli.capture` (`capture` + `apply`) -> `TreeloomAdapter` -> `cli.layout` -> `cli.inspect` -> `cli.service` (real HTTP requests to `/health`, `/search`, `/neighbors`, `/cypher`, `/expand`) against one published `.rl` lineage (running `cli.layout` after graph mutations so `stored_layout` covers all enriched nodes).
    2. One **real `PyreflyScipGenerator` smoke test** (marked `@pytest.mark.slow`) running `PyreflyScipGenerator().generate(fixture_root)` -> `PyreflyScipDecoder` -> `app/pipeline/seed` / `rebuild` -> `RelateStore.publish` on a tiny synthetic Python fixture inside `tmp_path` (verifying `PyreflyScipGenerator` flag compatibility with the locked `pyrefly` binary).
    3. Subprocess fault and timeout tests for `app/evaluation/memory_probe.measure_isolated` in `tests/test_reflex_evaluation_port.py` using injected `child_module` helpers under `bench/tests/support/` (with `PYTHONPATH` pointing at `bench/tests`): a fast non-zero exit child (`sys.exit(2)` -> `RuntimeError` preserving exit code and stderr), and a `@pytest.mark.slow` timeout test whose child helper sleeps `10.0s` against `timeout_seconds=0.2` (50x margin) so `subprocess.TimeoutExpired` fires reliably without CI timing flakiness.
    4. Full `uv run --directory bench --project . --locked --extra test python -B -m pytest -o addopts= -p no:cacheprovider -q` + `moon run bench:typecheck` as the pre-merge gate.
- **Option 2: Blanket Coverage Target Across All `bench/cerberus_bench/reflex/` Lines**
  - Chase an arbitrary percentage (e.g., 95%+ line coverage) by adding mocked unit tests for every private helper and CLI flag permutation.
- **Option 3: Leave `bench/moon.yml` as `noop` and Keep Manual Filtered `pytest -k` Runs Only**
  - Rely exclusively on ad-hoc `-k "reflex or scip_relate"` developer invocations and keep `deepwiki_bench` stale paths in `bench/moon.yml`.

## Decision Outcome

Chosen option: **Option 1 — Targeted Cross-Boundary E2E + Moon/Pyrefly Task Repair (`bench:test-integration` + Full Suite)**, because Reflex's remaining defect surface sits cleanly at CLI/process/tool boundaries (`pyrefly`, `.rl` lifecycle across CLI commands, `QueryService` HTTP framing, subprocess crash/timeout handling, and stale Moon caching) rather than untested pure functions.

## Design Invariants

1. **Strict scope boundary:** This ADR governs only `bench/cerberus_bench/reflex/`, `bench/tests/`, and `bench/moon.yml` (`bench:test-unit`, `bench:test-integration`, `bench:typecheck`). `reflex-web/` frontend/browser testing remains outside scope.
2. **Accurate Moon source tracking:** `bench/moon.yml` `fileGroups.sources` replaces the dead `deepwiki_bench/**/*.py` and `deepwiki_bench_cli/**/*.py` globs with `cerberus_bench/**/*.py` and `cerberus_bench_cli/**/*.py` while retaining `tests/**/*.py`; task `inputs` keep `'@group(sources)'`, `'/prek.toml'`, `'pyproject.toml'`, `'pyrefly.toml'`, and `'uv.lock'`.
3. **One canonical `.rl` pipeline -> HTTP service E2E smoke test:** Every link in the Reflex user workflow (`build` -> `capture` -> `TreeloomAdapter` -> `layout` -> `inspect` -> `service`) is exercised at least once (`@pytest.mark.slow`) against one published `.rl` lineage without mocking `QueryService` or `RelateStore`.
4. **Live `PyreflyScipGenerator` smoke without external services:** At least one deterministic `@pytest.mark.slow` integration test invokes the locked `pyrefly` binary via `PyreflyScipGenerator` on a self-contained `tmp_path` package so upgrades to `pyrefly` in `uv.lock` fail loudly if `--report-scip` CLI flags or SCIP wire output shift.
5. **Opt-in boundary stays clean for external servers:** Live Neo4j Aura (`NEO4J_ACCEPTANCE_URI`) stays opt-in under `@pytest.mark.integration` (skipped by default), and live inference servers remain outside default runs so `bench:test-unit` (`-m "not slow"`) and `bench:test-integration` (`-m "slow"`) run cleanly offline.
6. **Whole-subsystem typecheck & full-bench verification before merge:** Pre-merge verification includes `moon run bench:typecheck` (`pyrefly check --config pyrefly.toml` across `cerberus_bench/reflex` and the strict-clean Reflex test suites `tests/test_reflex_object_boundaries.py`, `tests/test_reflex_evaluation_port.py`, `tests/test_reflex_public_exports.py`, and `tests/test_reflex_e2e_workflow.py`, leaving legacy untyped fakes in `tests/test_reflex_service.py` out until separately typed) plus unscoped `bench` pytest (no silent `-k` exclusions hiding unrelated regressions).

### Consequences

- **Positive:**
  - Catches `pyrefly` binary/SCIP format drift, CLI -> `.rl` -> HTTP service schema breaks, and `memory_probe` child failures automatically.
  - Restores reliable Moonrepo caching and turns `bench:test-integration` from a `noop` into a real signal.
  - Prevents low-value test churn and keeps fast feedback loops intact (`test-unit` vs `test-integration`).
- **Negative:**
  - `bench:test-integration` adds a few seconds for spawning real `python -m` and `pyrefly` subprocesses when integration inputs change.
- **Neutral:**
  - Existing unit and boundary suites remain unchanged; no runtime production code changes are required unless an exposed integration defect warrants a fix.

### Confirmation

Compliance with this ADR is verified when:

1. `bench/moon.yml` `fileGroups.sources` lists `cerberus_bench/**/*.py`, `cerberus_bench_cli/**/*.py`, and `tests/**/*.py` (zero `deepwiki_bench` globs) with `pyproject.toml`, `pyrefly.toml`, `uv.lock`, and `/prek.toml` in task `inputs`; `bench:test-integration` runs `pytest bench/tests -m "slow" -q` instead of `noop`; and `bench:typecheck` runs `pyrefly check --config pyrefly.toml cerberus_bench/reflex tests/test_reflex_object_boundaries.py tests/test_reflex_evaluation_port.py tests/test_reflex_public_exports.py tests/test_reflex_e2e_workflow.py` with zero errors (after resolving the 19 pre-existing strict errors in `cerberus_bench/reflex`).
2. `bench/tests/test_reflex_evaluation_port.py` covers `measure_isolated` non-zero child exit (`RuntimeError`) and `@pytest.mark.slow` deterministic `timeout_seconds` expiry via injected `child_module` helpers under `bench/tests/support/`.
3. `bench/tests/test_reflex_e2e_workflow.py` (`@pytest.mark.slow`) passes headless offline: `PyreflyScipGenerator` -> `build` -> `capture` -> `TreeloomAdapter` -> `layout` -> `inspect` -> HTTP `service` query verification against one `.rl` lineage.
4. `moon run bench:tests`, `moon run bench:typecheck`, full unscoped `pytest`, and `tests/test_docs_hygiene.py` (after indexing ADR 0014 in `docs/ADR/AGENTS.md`) pass cleanly.

## Pros and Cons of the Options

### Option 1: Targeted Cross-Boundary E2E + Moon/Pyrefly Task Repair (Selected)

- **Good**, because every added test targets a genuine unexercised boundary (locked `pyrefly` binary flags, full `.rl` command chain, child crash/timeout, stale Moon globs).
- **Good**, because separating `test-unit` and `test-integration` keeps rapid inner-loop runs fast while `moon run bench:tests` covers both.
- **Bad**, because running `pyrefly` binary and HTTP subprocesses adds minor runtime cost to `bench:test-integration`.

### Option 2: Blanket Line-Coverage Target

- **Good**, because naive coverage metrics tick upward.
- **Bad**, because mocking internal stage/CLI branches creates brittle tests that slow refactoring without catching real cross-boundary failures.

### Option 3: Keep `noop` Integration & Manual Filtered Runs

- **Good**, because zero work is needed up front.
- **Bad**, because stale `deepwiki_bench` globs break Moon cache correctness and cross-command `build` -> `service` regressions stay invisible until manual runs.

## More Information

- [bench/moon.yml](../../bench/moon.yml) ([reflex/moon.yml](../../reflex/moon.yml) post-extraction)
- [test_reflex_cli.py](../../reflex/tests/test_reflex_cli.py)
- [test_reflex_service.py](../../reflex/tests/test_reflex_service.py)
- [test_reflex_evaluation_port.py](../../reflex/tests/test_reflex_evaluation_port.py)
