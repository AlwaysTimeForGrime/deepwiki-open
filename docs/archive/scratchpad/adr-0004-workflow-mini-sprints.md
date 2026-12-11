---
status: "Draft implementation schedule; not accepted"
date: "2026-11-29"
decision-makers: "DeepWiki open research bench (to confirm)"
---

# Workflow refactor mini-sprints

> Companion schedule for [Plan: Refactor workflow implementation behind preserved contracts](adr-0004-workflow-refactor-plan.md). Scratchpad only; does not authorize edits or supersede ADR 0001, ADR 0002, or proposed ADR 0003. Revalidate concurrent ownership before each sprint. One integration owner owns `workflow.py`, internal workflow modules, and `test_workflow.py` throughout.

## Shared rules

- Preserve behavior and public imports. No live providers, credentials, or network calls.
- Use `uv` and locked dependencies. Do not change dependencies or benchmark meaning.
- A sprint is done only when its stated check passes after its final edit. A failing check blocks the next dependent sprint until fixed or explicitly recorded as a blocker; do not narrow the contract to obtain a pass.
- Each sprint owns only the listed files. Coordinate any unavoidable shared-file overlap with the integration owner; no concurrent edits to the shared facade or workflow test file.
- Proposed internal module names are candidates. If imports would cycle or responsibility boundaries do not hold, stop that extraction and retain the existing implementation rather than adding indirection.

## Sprint 0 — Ownership and baseline

**Goal:** establish a safe, measurable starting point.

**Files:** none.

**Work:** confirm clean ownership/merge state for `workflow.py`, `workflow_types.py`, `provenance.py`, `test_workflow.py`, `recipes.py`, and direct consumers. Run the scoped baseline and record environment and exact failures. Identify existing assertions for public imports, node serialization, graph behavior/digest, manifests, failure usage, recipe compilation, and results publication. Add no tests unless an externally observable behavior at risk is currently unprotected.

**Check:**

```text
uv run --project bench --locked --extra test pytest bench/tests/test_workflow.py bench/tests/test_recipes.py bench/tests/test_results.py
```

**Stop:** unresolved ownership, active merge conflicts, or baseline failure without an assigned disposition. Do not edit around those conditions.

## Sprint 1 — Extract node support helpers

**Goal:** separate generic node dispatch helpers from graph/run orchestration so node implementations can depend on them without importing the workflow facade.

**Files:** `workflow.py`, new `workflow_node_support.py` only if its import direction is one-way.

**Work:** move `_resolve_provider` and `_require_run_input` together. Keep node-ID-before-kind provider lookup, fallback caching, builder call timing, missing-slot error text, and runtime behavior unchanged. Do not move `_usage_from_provider` or `_node_provider_model`; those depend on concrete node kinds and stay with lifecycle integration until an acyclic boundary is demonstrated.

**Check:**

```text
uv run --project bench --locked --extra test pytest bench/tests/test_workflow.py
```

**Stop:** changed provider precedence/cache mutation or error behavior; new dependency from helper module to concrete node classes.

## Sprint 2 — Extract retrieval preparation

**Goal:** separate retrieval preparation/caching and baseline-path resolution from graph orchestration without changing cache keys or prepared values.

**Files:** `workflow.py`, new `workflow_preparation.py` only if imports remain one-way, `test_workflow.py` only if an uncovered observable contract needs protection.

**Work:** move `_retrieval_spec`, `_prepared_key`, `_prepared_for`, `_retrieval_prepared`, `_average_chunk_tokens`, and `_resolve_baseline` as a cohesive preparation group. Keep exact serialization inputs, digests, file reads, cache behavior, path candidate order, and error messages. Leave node calls and provider selection in place.

**Check:**

```text
uv run --project bench --locked --extra test pytest bench/tests/test_workflow.py
```

**Stop:** any change to digest inputs, retrieval preparation count/order, plan estimates, or baseline resolution.

## Sprint 3 — Extract concrete workflow nodes

**Goal:** move node schemas and node-specific planning/execution to one cohesive implementation module while retaining canonical `workflow` exports.

**Files:** `workflow.py`, new `workflow_nodes.py` only if the import direction holds, `test_workflow.py` (integration owner).

**Work:** move `BaseStageNode`, `RetrieveNode`, `RerankNode`, `PurityNode`, `GenerateNode`, `DeciderNode`, `FunctionNode`, and the discriminated `WorkflowNode` union together. Keep fields/defaults/validators, provider construction, runner arguments, callable resolution, node outputs, and imports through `deepwiki_bench.workflow` unchanged. Keep graph validation, plan/run orchestration, and manifest lifecycle in place. Nodes may import `workflow_node_support`, `workflow_preparation`, and `workflow_types`; they must not import the `workflow` facade. Avoid splitting classes from their union in a way that changes Pydantic parsing.

**Check:**

```text
uv run --project bench --locked --extra test pytest bench/tests/test_workflow.py bench/tests/test_recipes.py
```

**Stop:** cycle between node definitions and graph model, Pydantic discriminator/schema changes, changed provider preflight timing, or changed `FunctionNode` artifacts/errors. If the module boundary does not hold, stop and preserve the single module.

## Sprint 4 — Extract graph algorithms

**Goal:** isolate graph topology and deterministic identity from workflow side effects.

**Files:** `workflow.py`, new `workflow_graph.py` only if a one-way dependency is demonstrated, `test_workflow.py` (integration owner).

**Work:** extract graph validation, effective edges, incoming-slot mapping, terminal detection, topological order, and graph digest as a cohesive unit. Preserve `BenchWorkflow` construction and methods through the existing public surface. Keep planning and execution loops in `workflow.py` for this sprint; no persistence or provider behavior changes. Do not create a second graph representation.

**Check:**

```text
uv run --project bench --locked --extra test pytest bench/tests/test_workflow.py bench/tests/test_recipes.py
```

**Stop:** any difference in implicit sequential edges, explicit slots, validation errors, topological order, or graph digest.

## Sprint 5 — Extract workflow run lifecycle

**Goal:** isolate workflow manifest lifecycle and success/failure accounting only if it can consume graph/node contracts without a reverse dependency.

**Files:** `workflow.py`, new `workflow_execution.py` only if justified, `test_workflow.py` (integration owner).

**Work:** move workflow run directory creation, initial/final manifest writes, node dispatch, usage aggregation, failure record construction, and `WorkflowRunError` wrapping as one lifecycle responsibility. Preserve exact preflight-before-directory behavior, execution ordering, manifest fields/status, exceptions, partial usage accounting, outputs, and timestamps' placement. Keep `FunctionNode`'s child-run manifest path distinct; do not unify it as part of this sprint. `_usage_from_provider` and `_node_provider_model` may move with lifecycle only if their concrete-node dependency is one-way.

**Check:**

```text
uv run --project bench --locked --extra test pytest bench/tests/test_workflow.py bench/tests/test_results.py
```

**Stop:** any observable manifest, failure, usage, provider lookup, or run lineage change; any import cycle between graph, nodes, and execution. Abandon extraction rather than introduce callbacks/registries solely to force it.

## Sprint 6 — Review workflow type dependency direction

**Goal:** make an evidence-based decision on the retrieval runner type imported by shared workflow contracts.

**Files:** `workflow_types.py`, `workflow.py` facade/imports only if needed, `test_workflow.py` (integration owner).

**Work:** inspect the actual `PreparedRetrieval` shape and cache consumers. Remove the concrete runner import only if an existing contract or minimal type boundary preserves runtime validation, cache behavior, and single-source ownership. Otherwise leave the import unchanged and record it as an accepted residual dependency; no new generic cache interface.

**Check:**

```text
uv run --project bench --locked --extra test pytest bench/tests/test_workflow.py bench/tests/test_recipes.py
```

**Stop:** weaker runtime guarantees, duplicate value schema, changed cache behavior, or circular import.

## Sprint 7 — Facade and consumer integration

**Goal:** ensure all current workflow symbols and callers continue to resolve through existing public paths after extractions.

**Files:** `workflow.py`, `recipes.py` or CLI caller files only if a missed direct import must migrate, `test_workflow.py`, `test_recipes.py`, `test_cli.py`, `test_cli_entrypoint.py`, `test_results.py` as needed.

**Work:** check `workflow.__all__` against current public exports; retain the stable facade and migrate no consumer unless required. Remove superseded code and temporary forwarding paths, not established public re-exports. Verify CLI recipe behavior and results consumption without changing command or results contracts.

**Check:**

```text
uv run --project bench --locked --extra test pytest bench/tests/test_workflow.py bench/tests/test_recipes.py bench/tests/test_cli.py bench/tests/test_cli_entrypoint.py bench/tests/test_results.py
```

**Stop:** any consumer must import a new internal module, or CLI/result behavior changes as a side effect.

## Sprint 8 — Final integration and closeout

**Goal:** establish whole-bench compatibility after all structural edits are complete.

**Files:** affected workflow modules and tests only; no unrelated cleanup.

**Work:** review new import directions for cycles and redundant ownership; compare public imports, model serialization/defaults, graph digest, plans/runs, manifests, provider accounting, and representative artifact lineage with the baseline. Run the full bench suite once. Run results-index and generated-document checks only if result/generated surfaces were touched; workflow-only refactoring should not regenerate docs.

**Check:**

```text
uv run --project bench --locked --extra test pytest bench/tests
```

**Exit:** all protected contracts pass; residual dependencies are documented; no live-provider calls; no unrelated files changed as part of this work.

## Dependency order and parallelism

Sprints 0–2 are prerequisites. Sprints 3–6 are strictly serial: each changes the shared workflow implementation boundary and must be accepted before the next begins. Sprint 7 follows all extractions; Sprint 8 is final integration. Do not parallelize these workflow sprints. Independent bench work may proceed only on disjoint files and must not edit the shared workflow tests or facade.
