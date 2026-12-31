# Architecture Decision Records

This directory contains architectural and research decision records. Read the relevant ADR before work that may affect its decision. Check each record’s **Status**, **Supersedes**, and **Related** fields; distinguish accepted decisions from proposals and open questions. Preserve decision history and cross-references when updating records.

## Before authoring an ADR

Before proposing an architectural design or authoring an ADR:

- Inspect the requirements and relevant existing implementation, including applicable ADRs.
- Review the [design-pattern reference cheat sheet](https://iretha.github.io/design-patterns/cheat-sheet) and use its index to identify established patterns that plausibly address the stated design problem.
- Treat applicable patterns as candidates, not prescriptions. Include relevant pattern candidates in **Considered Options** alongside viable non-pattern alternatives.
- Do not introduce a pattern solely because a named pattern exists.
- Explain why the selected approach fits the decision drivers and why material alternatives were rejected.
- Author the ADR from the repository’s [MADR template](adr-template-full.myst.md). For MyST ADRs, follow the conventions demonstrated in [0002-documentation-hygiene.myst.md](0002-documentation-hygiene.myst.md).

## ADRs

- [0002-documentation-hygiene.myst.md](0002-documentation-hygiene.myst.md) — Sets deterministic documentation generation and integrity checks, including AGENTS.md size/chain caps and consistent local/CI enforcement.
- [0006-apiv2-stateless-pyrefly-adapter.myst.md](0006-apiv2-stateless-pyrefly-adapter.myst.md) — Proposed: apiv2 slice 1 answers "who calls X" by invoking `pyrefly query` per request.
- [0007-apiv2-persistent-lsp-session.myst.md](0007-apiv2-persistent-lsp-session.myst.md) — Proposed: apiv2 slice 1 holds one long-lived `pyrefly lsp` session.
- [0008-apiv2-precomputed-symbol-snapshot.myst.md](0008-apiv2-precomputed-symbol-snapshot.myst.md) — Proposed: apiv2 slice 1 harvests references once into a commit-stamped snapshot.
- [0009-adr-projection-to-azure-devops.myst.md](0009-adr-projection-to-azure-devops.myst.md) — Proposed: one-way, idempotent projection of ADR records into CMMI Change Requests with repository, PR and commit links.
- [0010-moonrepo-test-runner-modernization.myst.md](0010-moonrepo-test-runner-modernization.myst.md) — Accepted: adopt moonrepo's test-runner surfaces for affected-based CI, smart caching, and task gating.
- [0011-reflex-neo4j-cypher-adapter.myst.md](0011-reflex-neo4j-cypher-adapter.myst.md) — Accepted: adapt `neo4j==6.4.1` behind `ports/cypher/` as a first-class `CypherDriver`/`GraphDriver` citizen with single-transaction streaming logical snapshot export.
- [0012-reflex-analyzer-port-and-boundary.myst.md](0012-reflex-analyzer-port-and-boundary.myst.md) — Accepted: finish Slice 18's static-analyzer layer split into `ports/analyzers/`, `adapters/analyzers/treeloom.py`, and `app/evidence/analyzers.py` with strict object-boundary typing.
- [0013-reflex-evaluation-port-and-boundary.myst.md](0013-reflex-evaluation-port-and-boundary.myst.md) — Accepted: finish Slice 18's evaluation layer split into `ports/evaluation/`, `adapters/evaluation/`, and `app/evaluation/` with Slice 30 exhaustive engine/probe dispatch.
- [0014-reflex-integration-e2e-testing-strategy.myst.md](0014-reflex-integration-e2e-testing-strategy.myst.md) — Accepted: close cross-boundary `bench/reflex` integration/E2E gaps via `@pytest.mark.slow`, repair `bench/moon.yml` sources and `bench:test-integration`, and enforce `bench:typecheck` over `cerberus_bench/reflex` + strict-clean Reflex suites.
- [0015-codium-shell-moon-gulp-task-wrapping.myst.md](0015-codium-shell-moon-gulp-task-wrapping.myst.md) — Accepted: wrap upstream `.vscodium/vscode` Gulp `vscode-win32-x64-min-packing` under `codium-shell:pack-client` with `checks.fingerprint`.
- [0016-guardian-autoround-gguf-quantization.myst.md](0016-guardian-autoround-gguf-quantization.myst.md) — Proposed: add an optional AutoRound GGUF export/benchmark path for Guardian with local GGUF evaluation and same-protocol quantization gates.
- [0017-guardian-mlflow-tracking-and-lineage.myst.md](0017-guardian-mlflow-tracking-and-lineage.myst.md) — Accepted: adopt local-first MLflow as Guardian's experiment, tracing, evaluation, prompt, and model-lineage platform/server integration behind hexagonal ports/adapters, with staged rollout (UI presentation deferred).
- [0018-guardian-mlflow-diagnostics.myst.md](0018-guardian-mlflow-diagnostics.myst.md) — Accepted: add deterministic-first optional Guardian diagnostics over ADR 0017 traces (typed expectations/CODE feedback, opt-in bounded LLM_JUDGE assessments with provenance/calibration, and UI-first MLflow review/playground workflows) without changing canonical gates.
- [0019-reflex-workspace-activation-and-diagnostics.myst.md](0019-reflex-workspace-activation-and-diagnostics.myst.md) — Proposed: gate Reflex in `cerberus-ide` behind a three-stage per-folder contract (open `.code-workspace`, explicit `ms-python-envs` `isPython` opt-in, and `pyrefly.toml` presence; else `Not Eligible`), separate Reflex host runtime from target project Python, and surface per-folder decisions in `Cerberus Status`.
- [0020-workspace-folder-ispython-classification.myst.md](0020-workspace-folder-ispython-classification.myst.md) — Proposed: add optional tri-state `folders[].isPython?: boolean` to `.code-workspace` (`codium-shell` schema patch), keep `pet` policy-free, and expose a reactive per-folder classification API from `ms-python.vscode-python-envs` for `ms-python.python` and `cerberus-ide`.
- [0021-local-data-and-database-storage.myst.md](0021-local-data-and-database-storage.myst.md) — Proposed: standardize local DB storage under `%LOCALAPPDATA%\Cerberus\` (and OS equivalents), separating durable `mlflow/` (`mlflow.db` + `mlruns/`) from rebuildable `reflex/<slug>-<sha12>/` `.rl` caches, with `CERBERUS_DATA_DIR` and `MLFLOW_TRACKING_URI` overrides.
