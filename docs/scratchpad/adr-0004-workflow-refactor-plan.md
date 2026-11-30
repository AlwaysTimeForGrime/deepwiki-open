---
status: "Implementation plan for discussion; not an accepted ADR"
date: "2026-11-29"
decision-makers: "DeepWiki open research bench (to confirm)"
consulted: "Owners of current bench changes (to confirm)"
informed: "Bench contributors"
---

# Plan: Refactor workflow implementation behind preserved contracts

> Scratchpad plan only. This document does not amend or supersede ADR 0001, ADR 0002, or proposed ADR 0003. Revalidate contributor ownership and the current state of the worktree before implementation.

## Context and problem

`bench/deepwiki_bench/workflow.py` combines the serialized node types and their validation, planning, provider construction, and runner calls with graph validation/execution, run-manifest persistence, usage accounting, retrieval preparation/caching, baseline resolution, and provenance initialization. `workflow_types.py` also imports `PreparedRetrieval` from a concrete retrieval runner. The package already has task-specific runners and provider transports; the problem is the workflow kernel's responsibility concentration and its dependency direction, not a lack of a replacement benchmark system.

Workflow consumers include `recipes.py`, `deepwiki_bench_cli/cli_recipe.py`, and tests importing `deepwiki_bench.workflow`. Workflow output is consumed by results publication. Existing node schemas, graph semantics, plans, run records, artifacts, provenance, provider injection, and CLI behavior are compatibility constraints.

## Decision proposed

Refactor the workflow implementation in bounded steps, preserving all existing behavior and public import paths. Keep `deepwiki_bench.workflow` as the canonical compatibility facade for the current exported symbols. Separate cohesive implementation responsibilities only where existing dependencies support a clear boundary. Do not replace the graph model, runners, provider protocols, persistence formats, or evaluation system. Do not introduce a generic plugin/strategy framework.

Treat compatibility as exact for serialized field names/defaults, node kinds, graph digest inputs, manifest shape and lineage, errors and timing, usage totals, provider lookup precedence, recipe compilation, CLI output/exit behavior, and benchmark metric meaning. Any behavior change discovered as necessary requires a separate decision and plan.

## Boundaries and target dependency direction

Target organization, subject to the extraction checks below:

- **Workflow contract/facade (`workflow.py`):** preserve established public names and imports; explicitly re-export implementation symbols. Keep this facade thin after extraction.
- **Node definitions and adapters:** own node schemas, node-specific validation/planning/execution, and translation to existing runners. They may depend on workflow value contracts, cost/configuration, provider transports, and runners; they must not own graph traversal or workflow manifest lifecycle.
- **Graph kernel:** own graph validation, edge handling, topological order, graph digest, plan aggregation, and dispatch of the existing node contract. It must not construct provider SDK clients or implement retrieval preparation.
- **Run lifecycle/provenance:** isolate only the concrete cohesive responsibility proven during extraction—workflow run directory/manifest lifecycle, provenance attachment, and total/failure usage recording. Avoid creating an abstraction whose sole purpose is moving lines.
- **Shared workflow contracts (`workflow_types.py`):** keep serialized Pydantic contracts stable. Remove the concrete `PreparedRetrieval` import only if a narrow type boundary can be expressed without weakening runtime behavior or adding a generic abstraction. Otherwise leave this dependency explicit and document it as a deferred knot.
- **Existing components:** runners remain the authority for task execution and child artifacts; `providers.live_transports` remains the authority for provider transports; `runio` remains the artifact/run I/O utility; `provenance.py` remains the source of provenance capture and digest behavior.

No workflow import cycle may be introduced. Any module split that requires graph types, nodes, and execution to import each other cyclically is not a valid extraction boundary; retain a single implementation module for that responsibility instead.

## Contracts to preserve

1. **Public Python surface:** symbols currently in `workflow.__all__` remain importable from `deepwiki_bench.workflow`; recipe and CLI callers keep their current imports.
2. **Node serialization:** discriminators `retrieve`, `rerank`, `purity`, `generate`, `decider`, `function`; fields, defaults, validation, JSON representations, and `FunctionNode.callable_ref` behavior remain unchanged.
3. **Graph semantics:** implicit sequential edges when no explicit edges are provided; explicit slot behavior; duplicate/missing/self-edge and cycle rejection; ranked-input capability checks; stable topological execution behavior; graph digest payload and hashing remain unchanged.
4. **Planning:** the same prepared retrieval inputs, plan fields/order, cost quotes, estimates, provenance digests, and unpriced-model behavior.
5. **Providers:** injected node ID takes precedence over kind-key fallback, fallback is cached by node ID, live provider authentication is checked before run-directory creation, and provider usage is accounted on success/failure as today.
6. **Execution and persistence:** same node order, runner arguments, child-run lineage, workflow run directory naming, manifest fields/status transitions, artifact paths, success/failure records, exception wrapping, and error codes/messages.
7. **Recipe and CLI behavior:** preserve recipe formats/legacy-stage compilation, overrides, plan/dry-run and cost confirmation behavior, command options, output, and exit codes.
8. **Research validity:** no changes to datasets, fixtures, metric formulas, evaluation interpretation, or artifact meaning.
9. **ADR 0001/0002:** keep results hierarchy and canonical record behavior unchanged; preserve deterministic generated docs and checks. Workflow implementation refactoring does not authorize results-storage changes.

## Migration sequence

### 0. Ownership and baseline

- Assign one integration owner for `workflow.py`, workflow contract modules, and `test_workflow.py`; check ownership/merge state before edits.
- Record the current targeted test baseline, including exact failures and environment, without editing unrelated work.
- Capture representative serialized workflow/node/plan/run/manifests and graph-digest behavior from existing tests or fixtures. Do not create new tests merely to echo implementation details; add assertions only for uncovered externally observable contracts that are at risk in the extraction.
- No live providers or credential/network use.

**Exit:** ownership is unambiguous; targeted baseline is recorded; contract assertions cover the observable surfaces touched by the first extraction.

### 1. Extract node implementation

- Move concrete node classes, node union, node-specific helpers, and runner/provider adapters into one focused internal module if imports can be made acyclic.
- Leave `workflow.py` exporting the same public symbols through explicit re-exports.
- Keep graph code and node behavior byte-/value-equivalent; do not change schemas or provider resolution semantics.

**Files:** `workflow.py`, new internal node module only if justified, `test_workflow.py` (integration owner).

**Acceptance:** `uv run --project bench --locked --extra test pytest bench/tests/test_workflow.py bench/tests/test_recipes.py`; also run `bench/tests/test_results.py` because workflow output is consumed by results publishing. No live provider calls.

### 2. Isolate graph kernel from run lifecycle

- After step 1 settles, extract workflow graph operations from workflow run lifecycle only where the node/kernel contract remains one-way and explicit.
- Keep graph validation, digest, planning and execution ordering identical. Keep manifest lifecycle, provenance, failure accounting, and provider usage semantics identical.
- Avoid a second persistence path: preserve the existing runner artifact conventions and `FunctionNode` callable/artifact semantics. Do not unify its distinct artifact output with run output unless exact compatibility is demonstrated.

**Files:** `workflow.py`, focused internal module(s) only as warranted, `workflow_types.py` only if its contract changes internally without changing serialized behavior, and `test_workflow.py`.

**Acceptance:** repeat workflow, recipe, and results tests above; include CLI recipe contract coverage via `bench/tests/test_cli.py` and `bench/tests/test_cli_entrypoint.py` if the CLI boundary or output path changes.

### 3. Evaluate dependency direction and close

- Reassess the `workflow_types.py → runners.retrieval.PreparedRetrieval` edge. Remove it only if replacing it with an existing suitable contract or a minimal local value type preserves actual cache behavior and introduces no duplicate source of truth. Otherwise retain it and explicitly defer.
- Review every new module's import direction and public exports. Remove superseded implementations; no aliases beyond the established public facade.
- Verify with the scoped checks above after the final edit. At final integration, run the full bench test suite once under the existing `uv` workflow and perform the relevant results-index/documentation checks if generated or results surfaces were affected.

**Exit:** no changed behavior in protected contracts; no unnecessary abstraction; all affected tests pass; unresolved deviations are recorded as failures rather than silently narrowed scope.

## Options considered

1. **Local fixes only:** lowest immediate migration risk, but leaves provider construction, node behavior, graph operations, and run persistence entangled in one kernel. Rejected as the complete plan.
2. **Bounded structural refactor behind current contracts:** chosen. Addresses observed coupling while reusing tested nodes, runners, providers, models, storage, and caller-facing imports.
3. **Rebuild workflow or all of bench:** rejected. Current tests and separate runners/providers/evaluators/results components demonstrate reusable behavior and coherent seams. Rebuilding increases semantic and data-format risk without evidence that the existing graph or task execution contracts are defective.

## Consequences

### Benefits

- Node-specific changes and graph/lifecycle changes can be reviewed and verified at their respective boundaries.
- Consumers retain current imports and serialized formats while internals move.
- Existing runners and provider transports remain the execution authority; benchmark semantics are not rewritten.
- The dependency on runner-owned retrieval preparation is addressed only if there is a sound, behavior-preserving seam.

### Costs and risks

- Explicit re-exports and temporary forwarding modules are required during extraction.
- The node union, graph validator, `FunctionNode`, and Pydantic parsing may impose tighter coupling than filenames suggest; a proposed split must be abandoned if it creates cyclic imports or duplicated schema ownership.
- Manifest/error/accounting differences can change reproducibility and downstream result interpretation despite unchanged successful metrics.
- Existing tests provide strong workflow coverage but may not freeze every external consumer's serialized expectations. The extraction must preserve current behavior, not merely satisfy a narrowed test selection.

## Relationship to existing decisions

- **ADR 0001:** results hierarchy and canonical records remain unchanged; changing workflow graph semantics remains out of scope.
- **ADR 0002:** generated-doc integrity rules remain unchanged; scratchpad plans are not generated documentation sources.
- **Proposed ADR 0003:** this plan specializes the workflow slice. Its handoff/ownership notes are coordination data and must be revalidated. The proposed graph-model non-goal is respected: only internal responsibility placement changes.
- **`bench/AGENTS.md`:** benchmark meaning, fixtures, metrics, determinism, and controls remain protected.

## Confirmation

For each extraction, compare public imports, model serialization/defaults, graph digest, plan/run models, manifests, runner arguments, and success/failure accounting. Run the targeted acceptance tests using the locked `uv` workflow after the final edit. Structural success is not measured by fewer lines or modules; it is demonstrated by a one-way responsibility boundary with unchanged observable behavior.
