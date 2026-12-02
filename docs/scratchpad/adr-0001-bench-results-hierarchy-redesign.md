---
status: "Draft for discussion; canonical ADR 0001 remains accepted"
date: "TBD — set when reviewed"
decision-makers: "DeepWiki open research bench (to confirm)"
consulted: "Owners of bench results storage and publishing (to confirm)"
informed: "Bench contributors"
---

# Draft redesign of ADR 0001: Keep benchmark results traceable and navigable

> Scratchpad draft only. The accepted [`docs/ADR/0001-bench-results-hierarchy.myst.md`](../ADR/0001-bench-results-hierarchy.myst.md) remains in force. This draft does not supersede it; confirm the current implementation and owners before considering any canonical update.

## Context and Problem Statement

Benchmark runs produce canonical metadata, derived metrics, and potentially large or source-bearing artifacts. Researchers need to navigate results progressively, compare multiple runs of a configuration, and recover provenance without committing large raw artifacts or letting generated indexes drift.

The current implementation has a file-backed hierarchy, a `RunRecord` model, a single results discovery path, generated catalogs, and a stable `deepwiki_bench.results` import surface. However, some detailed proposals in the accepted ADR no longer match the code: for example, artifact archiving is configurable and the present record model differs from the original schema sketch. The decision is which durable storage and discovery boundaries to preserve, and which details must be defined from current code and actual retention requirements rather than historical examples.

## Decision Drivers

- Preserve run identity, provenance, configuration, and metric meaning.
- Support repeated runs of a variant without changing the hierarchy shape.
- Make results browsable by humans and agents, from a small router to detailed records.
- Keep generated views reproducible and derived from one authoritative enumeration.
- Keep large/source-bearing artifacts out of Git while stating artifact-retention guarantees accurately.
- Avoid a database, service, or object framework unless a concrete scale or query requirement justifies it.
- Preserve the public Python and CLI interfaces while internal modules evolve.

## Considered Options

1. **File-backed semantic hierarchy with canonical per-run records and generated catalogs.** Store each run under repository/campaign/experiment/variant/run, and generate navigation and indexes from discovered run records.
2. **Flat run records with a single global catalog.** Store runs in one flat location and rely on one index or search for navigation.
3. **Database or external experiment-tracking service.** Store records and query/index data in a separate service, retaining only references in the repository.

## Decision Outcome

Chosen option: **File-backed semantic hierarchy with canonical per-run records and generated catalogs**, subject to the explicit contracts below. Keep the hierarchy as a storage and navigation convention, not as a requirement to model directories as a polymorphic object tree.

- A single per-run record is authoritative for the run's metadata and provenance. Derive `AGENTS.md`, `INDEX.md`, and machine catalogs from discovered records; generated files are not hand-edited.
- Keep one deterministic discovery/enumeration function for the hierarchy. Catalogs and checks consume its result rather than implementing separate membership scans. Preserve the current `discover_runs()` role unless a measured need justifies an explicit change.
- Keep `AGENTS.md` as short prose navigation, structured/higher-volume information in `INDEX.md`, and the canonical run record in `run.json`. Tests must verify the generated surfaces agree with the canonical records.
- Make artifact retention a separate, explicit contract. The current publisher defaults to archiving heavy artifacts but allows that behavior to be disabled and accepts an external artifact root. Do not describe the storage as durable unless the chosen deployment guarantees it; document whether a published run is complete when raw artifacts are not archived.
- Treat path safety, deterministic ordering/rendering, repeat publishing, stale detection, and rollback behavior as contracts with tests. Define whether run IDs are unique globally or within a variant; the current storage identity includes the full path, so the implementation permits the same run ID under different variants.
- Derive the record schema and compatibility policy from the current `RunRecord` model and serialization tests. Do not promote the old ADR's illustrative schema, sample metrics, or unknown-field policy to requirements without checking current code and consumers.

### Pattern candidates

The [design-pattern cheat sheet](https://iretha.github.io/design-patterns/cheat-sheet) supplies candidates, not prescriptions:

- **Facade — retain.** `bench/deepwiki_bench/results.py` deliberately re-exports the results API used by tests and CLI code. Preserve this as the stable caller-facing surface while implementation modules evolve.
- **Composite — do not select for the storage hierarchy.** Nested directories and grouped records do not by themselves require a class tree with uniform primitive/composite behavior. Use ordinary record and grouping data unless recursive operations with a common interface become necessary.
- **Iterator — defer.** `discover_runs()` currently produces a deterministically sorted collection. A streaming iterator would be justified by a demonstrated memory or scale problem, not by the pattern name.
- **Builder — do not select on current evidence.** Constructing a record during publication does not establish a need for a configurable multi-step builder API.

## Consequences

### Good

- A run has a clear source of truth while its navigation surfaces remain reproducible.
- The file hierarchy supports progressive inspection and multiple runs per variant without introducing a service dependency.
- The existing results facade gives callers a stable seam for future internal extraction.
- Explicit artifact policy prevents a metadata record from overstating the availability of raw evidence.

### Bad

- Filesystem traversal and generated views need ongoing checks as the schema and directory conventions evolve.
- Large catalogs may eventually make full in-memory enumeration expensive; that would require evidence and a separate design decision.
- Local or optional artifact archiving is not equivalent to a durable managed artifact store.
- Maintaining both human and machine-readable views creates generation and stale-check work.

## Confirmation

- Tests cover the canonical record serialization and hierarchy/path validation, multiple runs per variant, deterministic ordering, and safe identifiers.
- Publishing tests verify the selected artifact-retention policy, path handling, idempotence/stale detection, and rollback behavior.
- Catalog tests verify that all records discovered by the single enumeration appear in the appropriate generated surfaces, with no unintended duplicates or dangling links.
- `results index --check` detects stale generated files without writing; generated routers contain prose only.
- Review the public `deepwiki_bench.results` imports and CLI behavior as compatibility contracts.
- Before accepting a revised retention or identity policy, test it against real run/artifact sizes and confirm the requirement with bench owners.

## Pros and Cons of the Options

### File-backed semantic hierarchy with canonical per-run records and generated catalogs

* Good, because it supports progressive navigation and multiple runs without an external service.
* Good, because a single record enumeration can drive deterministic human- and machine-readable indexes.
* Good, because it matches the current implementation's storage and results facade boundaries.
* Bad, because generated catalogs and filesystem consistency require explicit checks.

### Flat run records with a single global catalog

* Good, because it reduces directory taxonomy and can simplify storage operations.
* Bad, because it weakens campaign/experiment/variant navigation and makes one global catalog the primary progressive-entry point.
* Bad, because it would require migration and would diverge from the accepted hierarchy without a demonstrated need.

### Database or external experiment-tracking service

* Good, because it could support richer queries, concurrency, and centralized artifact policy at larger scale.
* Bad, because it adds service operations, credentials, failure modes, and migration/backup requirements.
* Bad, because current evidence does not establish query or scale requirements that justify those costs.

## More Information

- [Design-pattern reference cheat sheet](https://iretha.github.io/design-patterns/cheat-sheet)
- [Accepted ADR 0001](../ADR/0001-bench-results-hierarchy.myst.md)
- [ADR 0002: Documentation hygiene](../ADR/0002-documentation-hygiene.myst.md)
- [Results facade](../../bench/deepwiki_bench/results.py)
- [Results storage/discovery](../../bench/deepwiki_bench/results_store.py)
- [Results catalog generation](../../bench/deepwiki_bench/results_catalog.py)
- [Results publication](../../bench/deepwiki_bench/results_publish.py)
- [Results tests](../../bench/tests/test_results.py)
- [Repository MADR template](../ADR/adr-template-full.myst.md)

The implementation details above were checked against the current results modules and tests. Revalidate schema, artifact-retention behavior, and any claimed acceptance coverage before moving this draft into the canonical ADR.
