---
status: "Draft for discussion; not accepted"
date: "TBD — set when reviewed"
decision-makers: "DeepWiki open research bench (to confirm)"
consulted: "Owners of current bench changes (to confirm)"
informed: "Bench contributors"
---

# Draft redesign of ADR 0003: Refactor bench around cohesive responsibilities

> Scratchpad draft only. This does not modify or supersede [`docs/ADR/0003-bench-refactoring-sprints.myst.md`](../ADR/0003-bench-refactoring-sprints.myst.md). Confirm current ownership and implementation state before adopting it.

## Context and Problem Statement

The reusable evaluation bench contains distinct responsibilities for repository ingestion, evaluation, runners, providers, workflow execution, results storage and publication, and CLI commands. The current tree already has meaningful seams, but further structural refactoring can easily affect benchmark semantics, public imports, command behavior, and work owned by other contributors.

The decision is how to guide further refactoring so responsibilities remain cohesive and changes stay independently reviewable, without turning a list of design-pattern names or a changing sprint handoff into permanent architecture. The existing ADR 0003's sprint ownership and progress snapshot is coordination state; it must be revalidated rather than treated as current fact.

## Decision Drivers

- Preserve benchmark meaning, metric interpretation, fixtures, controls, artifact formats, and comparability.
- Keep existing public Python imports, CLI commands, options, output, and exit behavior stable unless a separate decision explicitly changes them.
- Improve cohesion only at demonstrated responsibility or dependency boundaries.
- Make changes small enough to test and review, with safe ownership for concurrent contributors.
- Preserve constraints in ADR 0001 and ADR 0002.
- Avoid speculative abstractions, unnecessary dependencies, and structure introduced only to match a named pattern.

## Considered Options

1. **Responsibility-first modularization with explicit integration seams.** Organize implementation by cohesive responsibility, retaining stable public surfaces where callers depend on them. Use bounded, file-owned refactoring steps.
2. **Pattern-led redesign.** Apply Facade, Command, Strategy, and Adapter abstractions broadly as the organizing architecture, whether or not each boundary requires them.
3. **No shared refactoring direction.** Keep the current organization and make only local opportunistic changes, without a common ownership and contract-preservation approach.

## Decision Outcome

Chosen option: **Responsibility-first modularization with explicit integration seams.** Refactor a module only when a concrete responsibility, coupling, or change-isolation problem justifies it. Do not split files merely to reduce line count, and do not require every subsystem to use the same pattern.

Use patterns as candidates based on observed seams:

- **Facade — select for the results public surface.** `bench/deepwiki_bench/results.py` re-exports result models, rendering, storage, catalog, and transaction functions; tests and CLI code call through it. Keep this surface stable while moving implementation behind it. Consider a comparable facade elsewhere only when callers need a stable boundary; do not assume `workflow.py` is already just a facade.
- **Command — retain for CLI command registration/modules.** The CLI has explicit command modules and registration functions. Continue extracting command groups behind explicit registration while preserving the existing CLI contract. A generic command-object hierarchy or queue is not justified by the current need.
- **Strategy — candidate only if a real interchangeable-algorithm boundary emerges.** Separate evaluator or runner implementations alone do not prove that a Strategy interface is needed. Add one only when callers must select among substitutable implementations through a stable contract.
- **Adapter — use only for a concrete compatibility seam.** Preserve local adapters where they serve an identified interface mismatch; do not add a package-wide adapter layer by default.

Execute the work as bounded refactoring steps. Before each step, record its responsibility boundary, exact file/test ownership, invariants to preserve, relevant checks, and stop condition. Assign one integration owner for shared facades, registries, or tests; allow concurrent work only on disjoint ownership. Establish a baseline and resolve active merge or ownership conflicts before editing. Do not stage, resolve, or commit another contributor's work.

Treat the following as hard constraints:

- ADR 0001's results hierarchy and canonical records remain intact; `discover_runs()` remains the single results enumeration, generated catalogs remain deterministic, and the workflow kernel and graph model are not changed by this refactor.
- ADR 0002's documentation-generation and integrity contracts remain intact.
- Preserve benchmark semantics and existing contracts. Use the repository's `uv` workflow; do not change locked dependencies as part of structural extraction.
- Run scoped tests after each step and the full bench suite after integration. Do not use live providers for structural-refactor verification.

## Consequences

### Good

- Changes follow actual responsibilities and dependencies rather than a pattern checklist.
- Existing callers can retain stable import and CLI surfaces while implementation is reorganized.
- Smaller owned steps make regressions and integration conflicts easier to isolate.
- The record describes durable architectural constraints without embedding a soon-stale sprint status table.

### Bad

- Responsibility boundaries and file ownership require review as the code and contributor activity change.
- Preserving facades and contracts can temporarily leave forwarding modules or explicit registration code.
- This decision does not provide a complete sprint schedule; that coordination belongs in a separately maintained plan or handoff.
- Some abstractions that could become useful later (for example, a Strategy interface) are intentionally deferred until a concrete selection requirement exists.

## Confirmation

For each refactoring step, review the diff against its stated boundary and verify that no unrelated behavior changed. Run the relevant tests using the existing `uv` workflow, including contract coverage for affected public imports and CLI behavior. For results changes, verify the results tests and `results index --check`; for workflow changes, verify workflow tests and confirm the graph model and serialized contracts are unchanged. Run the full bench suite after integration. Record exact failures and environment details rather than treating unverified failures as pre-existing.

## Pros and Cons of the Options

### Responsibility-first modularization with explicit integration seams

* Good, because it matches the module boundaries already visible in results, CLI, evaluator, runner, and provider code.
* Good, because Facade and Command are used where current code demonstrates their value, without requiring patterns elsewhere.
* Good, because bounded ownership and explicit contract checks support parallel work without broad overlapping edits.
* Bad, because it requires case-by-case judgment about whether a boundary is cohesive and worth extracting.

### Pattern-led redesign

* Good, because named patterns can provide useful vocabulary when a real design problem matches them.
* Bad, because applying them broadly would introduce interfaces and indirection without demonstrated needs; current code does not establish a general Strategy boundary, and the local Adapter use does not justify a package-wide one.
* Bad, because pattern-first decomposition can distract from preserving benchmark behavior and existing contracts.

### No shared refactoring direction

* Good, because it avoids up-front coordination and architectural constraints.
* Bad, because changes across shared facades, tests, and result/workflow contracts would have no common ownership or verification expectations.
* Bad, because it does not provide a consistent way to isolate regressions or safely parallelize the remaining work.

## More Information

- [Design-pattern reference cheat sheet](https://iretha.github.io/design-patterns/cheat-sheet) — source of candidate patterns, not prescriptions.
- [ADR 0001: Bench-results hierarchy](../ADR/0001-bench-results-hierarchy.myst.md)
- [ADR 0002: Documentation hygiene](../ADR/0002-documentation-hygiene.myst.md)
- [Bench guidance](../../bench/AGENTS.md)
- [Repository MADR template](../ADR/adr-template-full.myst.md)

Current code evidence reviewed for this draft includes `bench/deepwiki_bench/results.py`, `workflow.py`, `bench/deepwiki_bench_cli/cli.py`, `cli_results.py`, and the evaluator/runner modules. Recheck those boundaries, contributor ownership, and the actual test state before proposing or accepting this draft; the handoff snapshot in canonical ADR 0003 may be stale.
