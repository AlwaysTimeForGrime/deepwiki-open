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

- [0001-bench-results-hierarchy.myst.md](0001-bench-results-hierarchy.myst.md) — Superseded by [ADR 0005](0005-benchmark-output-contract.myst.md); historical file-backed results hierarchy.
- [0002-documentation-hygiene.myst.md](0002-documentation-hygiene.myst.md) — Sets deterministic documentation generation and integrity checks, including AGENTS.md size/chain caps and consistent local/CI enforcement.
- [0003-bench-refactoring-sprints.myst.md](0003-bench-refactoring-sprints.myst.md) — Proposes file-owned mini-sprints for refactoring `bench/` while preserving benchmark and results contracts.
- [0005-benchmark-output-contract.myst.md](0005-benchmark-output-contract.myst.md) — Accepted: benchmark output is an optional single MyST report at a caller-supplied path; supersedes ADR 0001.
- [0006-apiv2-stateless-pyrefly-adapter.myst.md](0006-apiv2-stateless-pyrefly-adapter.myst.md) — Proposed: apiv2 slice 1 answers "who calls X" by invoking `pyrefly query` per request.
- [0007-apiv2-persistent-lsp-session.myst.md](0007-apiv2-persistent-lsp-session.myst.md) — Proposed: apiv2 slice 1 holds one long-lived `pyrefly lsp` session.
- [0008-apiv2-precomputed-symbol-snapshot.myst.md](0008-apiv2-precomputed-symbol-snapshot.myst.md) — Proposed: apiv2 slice 1 harvests references once into a commit-stamped snapshot.
- [0009-adr-projection-to-azure-devops.myst.md](0009-adr-projection-to-azure-devops.myst.md) — Proposed: one-way, idempotent projection of ADR records into CMMI Change Requests with repository, PR and commit links.
