---
title: Refactor bench in isolated mini-sprints
description: Proposed file-owned mini-sprints for refactoring the bench package while preserving its contracts.
date: 2026-11-29
label: adr-bench-refactoring-sprints
---

**Status:** Proposed  
**Decision owner:** deepwiki-open research bench  
**Supersedes:** none  
**Related:** [ADR 0001](0001-bench-results-hierarchy.myst.md) (bench-results hierarchy), [ADR 0002](0002-documentation-hygiene.myst.md) (documentation hygiene), `bench/AGENTS.md`

## Problem

The requested refactor covers all of `bench/`, not only its CLI. The package spans CLI entrypoints, workflow contracts and graph execution, results publishing, runners, evaluators, providers, and shared infrastructure. Several modules are large, while the checkout also contains work from other contributors. Broad, overlapping edits make it difficult to distinguish semantic regressions from integration conflicts and make parallel work unsafe.

The current completion estimate of roughly 25% is a planning estimate, not a measurable count. No fixed target such as “split every file” is useful: some modules already have sound boundaries, and unnecessary fragmentation would make the package harder to maintain.

## Goals

- Review the full `bench/` package and refactor genuine high-coupling or oversized boundaries.
- Divide the remaining work into short, independently verifiable sprints.
- Permit concurrent work by assigning disjoint file ownership and reserving integration files.
- Preserve benchmark execution, metric meaning, artifact formats, configuration behavior, and public CLI contracts.
- Keep one canonical source for results discovery and preserve `results index --check` as specified by ADR 0001/0002.

## Non-goals

- Changing metric definitions, benchmark datasets, fixtures, expected outputs, or statistical interpretation.
- Changing the workflow graph schema or semantics; ADR 0001 explicitly makes graph-model changes a non-goal.
- Replacing the results hierarchy, adding a database, or changing artifact-retention policy.
- Splitting every file regardless of whether a stable internal boundary exists.
- Changing dependencies or lockfiles as part of a structural refactor.

## Decision

Use bounded, file-owned mini-sprints. Each sprint has one integration owner, an explicit file set, a narrow acceptance check, and a stop condition. Contributors may work in parallel only on disjoint files. The owner of a shared façade integrates completed modules; two contributors must not edit the same façade or test file concurrently.

The default extraction pattern is a focused implementation module plus a thin existing public module that re-exports the established public symbols. Keep registration and export lists explicit. Do not add generic plugin systems, compatibility shims, or new abstraction layers solely to make extraction possible.

All bench commands and checks use the existing `uv` workflow. Before each sprint, establish that its assigned files are not in an unresolved merge or owned by another contributor. Never resolve, abort, stage, or commit another contributor’s work as part of a refactor sprint.

## Current handoff snapshot

This table is coordination state, not an architectural decision. It reflects the last selective commit-draft review; revalidate ownership with contributors before assigning work.

| Files or work | State / owner | Guard |
| :--- | :--- | :--- |
| `api/README.md`, `api/repository.py`, `api/services/codemap.py`, `tests/backend/services/test_codemap.py`, `tests/test_extract_repo_name.py` | Concurrent changes; owner not established here | Leave untouched. |
| `docs/AGENTS.md`, `docs/documentation-compiler-spike-plan.myst.md`, `docs/llms.txt`, `docs/llms-full.txt` | Concurrent docs changes; owner not established here | Do not edit or regenerate until the docs owner resolves the merge. |
| Other staged paths | Staged by other contributors; paths not identified in this handoff | Keep staged state untouched; selective commit only after merge resolution. |
| `bench/deepwiki_bench/results.py`, `results_store.py`, `results_catalog.py`, `workflow.py`, `workflow_types.py`, `provenance.py` | Current refactor work; bench tests pass, but these changes are uncommitted | Refactor owner only; do not overlap these files. |
| `docs/ADR/0003-bench-refactoring-sprints.myst.md`, `docs/ADR/AGENTS.md` | Proposed plan authored by refactor owner | Keep status Proposed; generated docs refresh awaits docs merge resolution. |

The results models/rendering and rollback helpers have checkpoint commits. The results storage/catalog extraction and workflow contract/provenance extraction are the current uncommitted slice. Previously extracted CLI modules are already committed; remaining CLI evaluation and preparation handlers are still in scope.

### Sprint 0 — Safe handoff and baseline

**Purpose:** establish a conflict-free starting point before parallel code work.

- Reconcile any active merge through the owner of that merge; do not edit its conflicted or staged files.
- Agree on one owner for shared integration files: `bench/deepwiki_bench_cli/cli.py`, `bench/deepwiki_bench/workflow.py`, and `bench/deepwiki_bench/results.py`.
- Run the bench tests through `uv` and record failures by exact test and environment. Do not relabel unconfirmed failures as pre-existing.

**Exit:** every sprint has a named owner and non-overlapping file list; baseline failures are recorded, not silently filtered.

### Sprint 1A — Results models, rendering, rollback helpers (completed)

**Files:** `results_models.py`, `results_render.py`, `results_transactions.py`, and `bench/tests/test_results.py`.

- Keep the public `deepwiki_bench.results` surface stable while moving implementation behind it.
- Preserve schema fields, deterministic Markdown bytes, and transactional rollback behavior.

**Status:** checkpointed; `test_results.py` passed after extraction.

### Sprint 1B — Results storage, discovery, and catalog (in flight)

**Files:** `results.py`, `results_store.py`, `results_catalog.py`, and `bench/tests/test_results.py`.

- Keep `discover_runs()` as the single enumeration of the ADR 0001 hierarchy.
- Preserve path validation, record sorting, index output bytes, and `results index --check`.
- Keep result models/renderers behind the existing `deepwiki_bench.results` import surface.

**Status:** targeted results, CLI, and workflow tests pass; changes remain uncommitted while the merge is active.

### Sprint 1C — Results publication orchestration

**Files:** `results.py`, a focused `results_publish.py`, and `bench/tests/test_results.py`.

- Move `publish_run()` out of the façade only after Sprint 1B is integrated.
- Preserve staging, archive placement, rollback order, metadata creation, run IDs, and index refresh.

**Acceptance:** `uv run --project bench --locked --extra test pytest bench/tests/test_results.py`; verify the CLI `results publish` and `results index --check` contracts.

### Sprint 2A — Workflow contracts and provenance (in flight)

**Files:** `workflow.py`, `workflow_types.py`, `provenance.py`, and `bench/tests/test_workflow.py`.

- Keep `deepwiki_bench.workflow` as the stable import surface for existing workflow types and capture functions.
- Preserve provenance digest inputs, repository/output exclusions, serialized model fields, and defaults.

**Status:** extraction is in the uncommitted slice; workflow, CLI, recipe, and results tests passed.

### Sprint 2B — Workflow nodes and graph integration

**Files:** `workflow.py`, an internal `workflow_nodes.py` only if the dependency boundary holds. Sprint 2A retains edit ownership of `test_workflow.py`.

- Keep node kinds, edge validation, planning, execution order, manifests, failure accounting, and provider accounting unchanged.
- ADR 0001 explicitly rules out changing the workflow graph model; this sprint is internal organization only.

**Acceptance:** workflow tests plus direct runner/CLI callers pass. Do not run live providers.

### Sprint 3 — CLI evaluation handlers

**Files:** one command module per assigned group; `deepwiki_bench_cli/cli.py`, `test_cli.py`, and `test_cli_entrypoint.py` are integration-owner-only.

- Remaining handlers: `retrieve`, `run`, `rerank`, `generate`, `purity`, and `compare`.
- Preserve command names, options/defaults, text/JSON output, exit codes, confirmation behavior, and the console entrypoint.
- Command-module owners do not edit `cli.py`; the integration owner registers completed modules.

**Acceptance:** CLI and entrypoint tests pass; launch each extracted command’s `--help` using the bench venv.

### Sprint 4 — CLI preparation and utility handlers

**Files:** separate assigned modules for `scan`, `chunks`, `questions`, `init`, and `completion`. The CLI integration owner retains `cli.py`, `test_cli.py`, and `test_cli_entrypoint.py`.

- Preserve validation rules, output schemas, global options, and shared settings/error rendering.
- Handler owners do not edit the shared CLI tests; the integration owner adds any necessary command-level contract assertion.

**Acceptance:** command-specific checks plus the integration owner’s `test_cli.py` and `test_cli_entrypoint.py` pass.

### Sprint 5 — Runner implementations (one owner/file at a time)

1. **Retrieval:** `runners/retrieval.py`, `test_retrieval_runner.py`; the retrieval evaluator test is owned by Sprint 8.
2. **Reranking:** `runners/rerank.py`, `test_rerank_runner.py`.
3. **Generation:** `runners/generate.py`, `test_generate_runner.py`; the generation evaluator test is owned by Sprint 8.
4. **Deciding:** `runners/decider.py`; `test_workflow.py` is owned by Sprint 2 and may be run, not edited, for regression coverage.
5. **Purity:** `runners/purity.py`; workflow regression tests are owned by Sprint 2 and evaluator tests by Sprint 8.

These modules are already separated by task. Refactor only concrete duplication or misplaced responsibility; do not split solely to reduce line count. Keep retry, caching, ranking, token/cost accounting, and artifacts stable.

**Acceptance:** each runner’s assigned tests and affected callers pass; no live-provider calls.

### Sprint 6 — Providers, cache, and configuration

1. **Provider transports:** `providers/base.py`, `live.py`, `live_transports.py`, `cache_only.py`; corresponding behavior is verified through assigned runner tests.
2. **Cache/config:** `cache.py`, `cache_compat.py`, `config.py`; edit ownership of `test_cache_compat.py` and `test_config.py` belongs here.
3. **Cost/retry/logging:** `cost.py`, `retry.py`, `logging_setup.py`; edit ownership of `test_cost.py` belongs here.

Each item has one owner. No credential/network use, dependency changes, or lockfile edits.

### Sprint 7 — Repository ingestion and chunking

**Files:** `ast.py`, `source.py`, `corpus.py`, `chunking.py`; `test_ast.py`, `test_corpus.py`, `test_foundation.py`, and directly affected retrieval tests.

- Keep source filtering, chunk boundaries, offsets, file ordering, and token budgets unchanged.
- Work on one module boundary at a time; coordinate shared fixtures before changing them.

**Acceptance:** scoped ingestion/chunking tests plus retrieval tests pass.

### Sprint 8 — Query, ranking, and metric primitives

**Files:** `queries.py`, `ranking.py`, `metrics.py`, `ir_metrics.py`, `stats.py`, and the evaluator files assigned to that sprint.

- Keep metric formulas, denominator/empty-input rules, confidence intervals, and evaluator selection unchanged.
- Assign `evaluators/retrieval.py`, `purity.py`, `relationships.py`, `operations.py`, and `generation.py` to distinct owners; serialize any shared `test_*evaluator.py` edits.

**Acceptance:** `test_queries.py`, `test_metrics_ranking.py`, `test_ir_metrics.py`, `test_retrieval_evaluator.py`, `test_purity_evaluator.py`, `test_relationships_operations.py`, and `test_generation_evaluator.py` pass.

### Sprint 9 — Run artifacts, inspection, and legacy entrypoints

**Files:** `runio.py`, `inspection.py`, `reporting.py`, `legacy.py`; `test_inspection.py` and legacy wrapper tests. `test_results.py` remains owned by Sprint 1.

- Preserve manifest/artifact formats, path resolution, report content, and legacy wrapper output.
- Keep the CLI adapters separate from these core services.

**Acceptance:** inspection and legacy wrapper tests pass; run I/O is verified by the Sprint 1 results suite without editing its test file.

### Sprint 10 — Final integration and documentation

**Files:** remaining reviewed `bench/` modules; docs-generated outputs only after their current owner resolves the docs merge.

- Review all remaining modules, but leave already-cohesive modules unchanged.
- Regenerate and check documentation from the single source of truth; preserve ADR 0002’s exact generated-doc and size-guard contracts.
- Run the complete bench suite once after all sprint changes are integrated, then run `results index --check`.

**Acceptance:** complete bench suite passes on the supported bench interpreter; generated-doc freshness and results-index checks pass. Report any remaining failure with exact test, environment, and owner.
