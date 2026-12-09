---
title: Store benchmark results in a hierarchical file-backed catalog
description: Decision on a file-backed hierarchy for benchmark records, generated catalogs, and artifact retention.
date: 2026-11-27
label: adr-bench-results-hierarchy
---

**Status:** Superseded by [ADR 0005](0005-benchmark-output-contract.myst.md)  
**Superseded by:** [ADR 0005: Benchmark output is an optional MyST report at a caller-supplied path](0005-benchmark-output-contract.myst.md)  
**Decision-makers:** deepwiki-open research bench

# Store benchmark results in a hierarchical file-backed catalog

## Context and Problem Statement

Benchmark runs produce canonical metadata, derived metrics, and potentially
large or source-bearing artifacts. Flat run directories become difficult to
browse as results accumulate, metadata gets duplicated across files, and raw
evidence can end up in Git or temporary locations with no retention guarantee.
Researchers need to find one result, compare repeated runs, and recover
provenance without loading a global catalog or committing large artifacts.

The initial `codex-rs` sample used 310 source files and 40 queries and produced
large `chunks.jsonl` and `ranked.jsonl` files (about 6 MB and 1.3 MB). At 100
runs, a flat layout would create hundreds of sibling directories. The first
sample was in a temporary directory and was not durable; it is a single sample,
not a statistical benchmark. How should results be stored so they are
progressively navigable, traceable, and small in Git without introducing an
unneeded database or service? Non-goals are building a web UI or query engine,
replacing MLflow/SQL Server or another external tracker, automatically planning
experiments, claiming statistical significance, changing the workflow graph, or
defining repository-wide docs hygiene (covered by ADR 0002).

## Decision Drivers

* Preserve run identity, provenance, configuration, and metric meaning.
* Support repeated runs of one configuration without changing the hierarchy.
* Let humans and agents browse from a short router to detailed records.
* Derive all indexes from one authoritative enumeration so they are
  reproducible and cannot drift.
* Keep large or source-bearing artifacts out of Git while stating retention
  guarantees accurately.
* Avoid a database, service, or object framework unless measured scale or query
  needs justify one.
* Preserve the public Python and CLI interfaces while implementation modules
  evolve.

## Considered Options

* A file-backed semantic hierarchy with canonical per-run records and generated
  catalogs (chosen).
* Flat run records with one global catalog.
* A database or external experiment-tracking service.
* A repository/date/run layout, or an experiment/variant/run layout without a
  repository level.
* Putting result tables in `AGENTS.md` or committing all raw artifacts.
* Cross-cutting pattern candidates: Composite for the directory hierarchy,
  Iterator for record discovery, Facade for the public results API, and Builder
  for run-record construction. These are candidates, not storage alternatives
  or prescriptions.

## Decision Outcome

Chosen option: **Use a file-backed semantic hierarchy with canonical per-run
records and generated catalogs**, because it supports progressive navigation,
repeated runs, and reproducible indexes without adding a service dependency.
The hierarchy is a storage and navigation convention; it does not require
modeling directories as a polymorphic object tree.

### Design Invariants

The accepted design is governed by these invariants:

1. **Use a five-part hierarchy:**
   `repo/campaign/experiment/variant/runs/<run_id>/`. The first four levels
   express research semantics; `runs/<run_id>/` permits replicates and reruns
   without changing a variant's path.
2. **One per-run record is authoritative.** `run.json` holds the run's metadata,
   provenance, configuration, metrics, usage, artifact references, and notes.
   Generated files are views of canonical records, not additional sources of
   truth.
3. **Generate navigation and catalogs.** `AGENTS.md`, `INDEX.md`, and the root
   `index.json` are generated from one deterministic run discovery operation.
   They are not hand-maintained membership lists.
4. **Keep router and data roles separate.** `AGENTS.md` is concise prose
   navigation. Structured catalogs, metrics, counts, and artifact links belong
   in `INDEX.md`; canonical run data belongs in `run.json`.
5. **Validate identity and paths.** Run IDs and semantic path segments are
   validated; record metadata must agree with its directory; filesystem paths
   must not permit traversal. The uniqueness scope for run IDs must be explicit
   and discovery must not silently collapse distinct records. Ordering and
   rendering are deterministic, and publishing/indexing must be repeatable and
   recover safely from failures.
6. **Make artifact retention explicit.** Git-tracked records must not imply
   that raw artifacts are durable when the selected retention mode does not
   guarantee that. The record states the retention mode and artifact location.
7. **Preserve the caller-facing seam.** Keep `deepwiki_bench.results` as the
   stable public import surface while storage, publishing, rendering, and
   indexing internals evolve.
8. **Defer infrastructure until justified.** A database or managed tracking
   service requires concrete scale, concurrency, or query needs that outweigh
   its operational and migration costs.

### Consequences

#### Positive

* Runs are navigable by repository, research question, experiment, and variant.
* A single canonical record provides clear provenance while generated views
  remain reproducible.
* Multiple runs per variant do not require renaming the variant or flattening
  the hierarchy.
* Large raw artifacts can be kept outside Git while small records remain
  reviewable.
* The stable results facade allows internal modules to change without forcing
  callers to follow each refactor.

#### Negative

* Publishing and indexing are explicit operations; an unpublished run is not
  discoverable in the hierarchy.
* Filesystem traversal, schema validation, generated views, and path safety need
  ongoing tests.
* Local or optional artifact archiving is not equivalent to a durable managed
  artifact store.
* Human and machine-readable catalogs create generation and stale-check work.
* Large catalogs may eventually make full in-memory enumeration expensive; a
  streaming or service-backed design would then require evidence and a separate
  decision.

### Confirmation

The decision is confirmed by tests and deterministic CLI checks:

* Publishing tests verify record creation, provenance/metrics, questions and
  small-decision handling, hierarchy/path validation, repeated runs, and safe
  identifiers.
* Index tests verify deterministic generation, idempotence, stale detection,
  run coverage, generated links, and prose-only routers.
* Artifact tests verify the chosen retention mode, path handling, and rollback
  behavior. Git-ignore and blob-size guards must ensure raw artifacts are not
  committed.
* `results index --check` reports stale generated surfaces without writing.
* CLI and compatibility tests protect the results command and the
  `deepwiki_bench.results` public import surface.

A repository implementation review for this template conversion found that
some accepted contracts are not fully demonstrated by current code or tests.
These conformance notes do not change the accepted decision:

* The current `RunRecord` schema differs from the detailed schema sketch in the
  original ADR; artifact fields are represented differently and `headline` can
  be absent. Discovery does not currently enforce all semantic-slug and
  unknown-field rules described below. The accepted ADR does not clearly state
  whether run IDs are globally unique or unique within a hierarchy path; current
  discovery uses the full path as identity and permits the same ID under
  different variants.
* The current publisher archives by default, but `--artifact-root` accepts
  filesystem paths rather than the documented `s3://` or `gs://` URIs. Its CLI
  opt-out (`--no-archive-artifacts`) also differs from the original proposed
  `--archive-artifacts` option. An external artifact root can be represented as
  an absolute host URI, contrary
  to the accepted repository-relative-or-uniform-URI path contract.
* Archiving copies workflow and child-run files; the implementation does not
  itself enforce the `.artifacts/` Git-ignore/blob-size policy or the specified
  exclusion of report/raw files from Git. Archiving is not proof of durable
  retention.
* Current index rendering does not implement every per-level table shape
  listed below. Headline selection can fall back to `recall@1`, beyond the
  original `first_line_recall@1` selector.
* Tests cover publishing, retention options, rollback, router checks, and index
  idempotence/stale detection, but do not establish every schema, object-store,
  Git-ignore, report-exclusion, and full index-schema requirement.

### Proposed Solution Outline

#### 1. Taxonomy and on-disk layout

The hierarchy is:

```text
repo / campaign / experiment / variant / runs / <run_id>
```

* **repo** is the target codebase, such as `codex-rs`.
* **campaign** names the research question, such as `decider-quality`.
* **experiment** names a controlled comparison within a campaign.
* **variant** names one configuration or arm.
* **run** is one execution of a variant, identified by a timestamp and
  optional replicate suffix.

Dataset size, revision, model versions, thresholds, and costs belong in the
run record, not in directory names. A variant always has a `runs/` directory,
even when it contains only one run.

A representative layout is:

```text
docs/bench-results/
├── AGENTS.md                         # generated prose router
├── INDEX.md                          # generated repository catalog
├── index.json                        # generated machine catalog
├── meta.json                         # root policy prose
├── .artifacts/                       # ignored raw-artifact store
│   └── <repo>/<campaign>/<experiment>/<variant>/<run_id>/
└── <repo>/
    ├── AGENTS.md
    ├── INDEX.md
    ├── meta.json
    └── <campaign>/<experiment>/<variant>/
        ├── AGENTS.md
        ├── INDEX.md
        ├── meta.json
        └── runs/<run_id>/
            ├── AGENTS.md
            ├── INDEX.md
            ├── run.json
            ├── questions.json
            ├── metrics/
            └── decisions.jsonl
```

#### 2. Generated navigation and metadata

At every semantic level and run:

* `AGENTS.md` is generated prose navigation. It may provide concise context,
  links to children, and a link to `INDEX.md`; at run level it may include
  `run.json.notes` and links to the run record. It must not contain tables,
  metrics, hashes, volatile counts, or artifact schemas.
* `INDEX.md` is the generated structured catalog. It contains the counts,
  latest-run information, headline metrics, costs, provenance, and artifact
  links appropriate to that level.
* `meta.json` is the hand-authored prose source for semantic-level routers.
  Publishing may create a minimal file when a level is first created but must
  not overwrite existing prose.
* `run.json` is the canonical per-run record.
* `docs/bench-results/index.json` is the generated machine catalog at the
  results root; per-level machine catalogs are not required.

The proposed `INDEX.md` views are:

* root: repository, campaign count, run count, latest run;
* repository: campaign, question, experiment count, run count, latest run;
* campaign: experiment, variant count, run count, best headline, updated time;
* experiment: variant, configuration, run count, headline, cost;
* variant: run, date, headline, cost, status;
* run: node, kind, headline, cost, provenance, and artifact links.

Catalogs use deterministic ordering: lexical order for names and newest-first
for runs. Volatile generation timestamps are omitted so check mode is
reproducible.

`meta.json` contains human-authored prose such as level kind, title, question,
success criteria, hypothesis, and notes. Run notes belong in `run.json`, not a
separate run-level `meta.json`.

#### 3. Canonical run record and validation

A run record captures, at minimum:

* schema version, run ID, and creation time;
* repository identity, revision, dirty state, and source-tree provenance;
* campaign, experiment, and variant;
* workflow/recipe identity and input dataset statistics;
* benchmark-code provenance and runtime/package versions;
* per-node metrics and usage, selected headline, and aggregate usage;
* artifact retention mode, location, hashes, inline-artifact state, and notes.

The original schema sketch also specifies these validation rules:

* `run_id` matches the directory and the format
  `^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{4}Z(?:-r[0-9]+)?$`.
* Repository, campaign, experiment, and variant metadata match their path
  segments; slugs reject empty values, traversal, separators, and absolute
  paths.
* Metrics are copied from workflow outputs; they are not invented.
* The headline selector defaults to decider `first_line_recall@1`, falling
  back to retrieval, and the selected metric is recorded.
* Stored filesystem references are repository-relative POSIX paths or uniform
  URIs such as `file://`, `s3://`, or `gs://`; host-local absolute paths are
  never committed.
* Writes reject unknown fields; readers tolerate newer non-breaking fields
  for forward compatibility.

The complete example schema and function-level design in the original ADR were
illustrative. The concrete serialization contract must be kept aligned with
the `RunRecord` model, serialization tests, and actual consumers; deviations
from the requirements above must be resolved explicitly rather than inferred
from an old example.

#### 4. Artifact and retention policy

The Git-tracked per-run record may include:

* `run.json`;
* `questions.json` when the source query file is available;
* `metrics/*.csv`;
* `decisions.jsonl` when it is at most 1 MiB;
* generated `AGENTS.md` and `INDEX.md`.

The following are not committed to Git: source-bearing `chunks.jsonl` and
`ranked.jsonl`, query payloads where `questions.json` is the dataset record,
`report.html`, embeddings, and raw provider payloads. The default is to archive raw artifacts outside Git under:

```text
docs/bench-results/.artifacts/<repo>/<campaign>/<experiment>/<variant>/<run_id>/
```

The local store is intended to be Git-ignored and must be protected by
blob-size/ignore verification. An external artifact root may be used when the
deployment supports it. If archival is explicitly skipped, `retention_mode` is
`metadata_only`, the artifact URI is null, and hashes may still be recorded. A
local ignored archive is not called durable unless backup and retention
guarantees support that claim. The record must state what raw evidence remains
available.

#### 5. Discovery, publishing, and indexing

There is one deterministic discovery/enumeration operation for the hierarchy.
It validates records against paths, rejects invalid identities and duplicates
under the defined storage identity, and returns a stable ordering. Catalog
rendering and checks consume this result rather than implementing separate
membership scans.

Publishing accepts a successful workflow run and:

1. validates semantic slugs and run identity;
2. derives a run ID from the workflow timestamp, adding a replicate suffix when
   the target already exists and replacement was not requested;
3. builds the canonical record from manifest provenance, node runs, metrics,
   headline, and usage;
4. creates the hierarchy and any missing semantic-level `meta.json` files
   without overwriting existing prose;
5. copies available questions, metrics, and small decision records;
6. archives raw child-run artifacts according to the selected retention mode;
7. writes `run.json`, regenerates generated views, and returns the run path.

Publishing and indexing must be repeatable, validate paths, detect stale output,
and roll back safely on failure. `results index --check` compares generated
surfaces without writing. `index_results` uses the same discovered records for
`AGENTS.md`, `INDEX.md`, and root `index.json`, and verifies generated links.

The CLI surface is:

```text
deepwiki-bench results publish <workflow-run-dir>
    --repo TEXT --campaign TEXT --experiment TEXT --variant TEXT
    [--run-id TEXT] [--notes TEXT] [--questions PATH]
    [--artifact-root PATH] [--archive-artifacts] [--force]

deepwiki-bench results index [--root PATH] [--check]
```

Validation, I/O, and stale-check failures use distinct nonzero exit codes and
report actionable diagnostics. The public `deepwiki_bench.results` module
remains the caller-facing facade while implementation is split across focused
modules.

#### 6. Pattern candidates

* **Facade — retain at the caller boundary.** `deepwiki_bench.results` offers a
  stable interface over result operations. This is a useful subsystem boundary
  and is already part of the public compatibility contract.
* **Composite — do not impose on the storage hierarchy.** Nested directories
  and grouped records do not by themselves require primitive and composite
  objects with a common recursive interface. Ordinary records and grouping
  data are sufficient unless uniform recursive operations become necessary.
* **Iterator — defer streaming.** Deterministic discovery may return a sorted
  collection today. A streaming iterator is justified by demonstrated memory
  or scale pressure, not by the fact that the storage is hierarchical.
* **Builder — do not introduce on current evidence.** Constructing a run record
  from a workflow manifest does not establish a need for a configurable,
  multi-step builder API.

#### 7. Test and rollout criteria

Tests should cover:

1. Publishing writes a canonical record, metrics, and small decisions, while
   keeping heavy source-bearing files out of the published Git-tracked run.
2. Questions are copied from an explicit source or retrieval manifest when
   available.
3. Metadata/path mismatches, unsafe slugs, and duplicate target run IDs are
   rejected unless the documented replacement behavior is requested.
4. Index generation is idempotent; check mode detects stale files without
   writing.
5. Every discovered run appears exactly once in the root catalog and generated
   links resolve.
6. Routers contain no tables, metrics, or hashes.
7. Multiple runs under one variant render newest-first.
8. Retention modes, artifact path handling, and publish rollback behave as
   documented.

The original rollout sequence is:

1. Add the result models, publisher, indexer, CLI group, and tests.
2. Add the documentation-hygiene guard from ADR 0002.
3. Generate the root bench-results router, catalog, machine index, and metadata.
4. Publish the initial `codex-rs` sample into the six-level hierarchy, keeping
   its notes clear that it is one sample and not a statistical benchmark.
5. Link the hierarchy from `docs/AGENTS.md` and apply the Git-ignore policy.
6. Run the index check and bench test suite.

## Pros and Cons of the Options

### File-backed semantic hierarchy with canonical per-run records and generated catalogs

* Good, because it supports progressive navigation and multiple runs without
  requiring an external service.
* Good, because one record enumeration can drive deterministic human- and
  machine-readable indexes.
* Good, because it matches the repository's results facade and current storage
  boundaries.
* Bad, because filesystem traversal, generated views, and schema evolution
  require ongoing validation and tests.

### Flat run records with one global catalog

* Good, because it reduces directory taxonomy and can simplify storage.
* Bad, because it makes one global catalog the primary navigation surface and
  weakens campaign/experiment/variant browsing.
* Bad, because it would require migration and diverge from the accepted
  hierarchy without a demonstrated need.

### Database or external experiment-tracking service

* Good, because it can support richer queries, concurrency, and centralized
  artifact policy at larger scale.
* Bad, because it adds operations, credentials, service failure modes, and
  backup/migration requirements.
* Bad, because current evidence does not establish requirements that justify
  those costs.

### Repository/date/run or experiment/variant/run without repository

* Good, because chronology is simple in the first layout, and the second omits
  a level when campaigns span only one repository.
* Bad, because chronology scatters comparable variants across dates, while
  omitting the repository level weakens target-specific navigation.
* Bad, because neither alternative matches the research units and
  repository-first browsing needs captured by the accepted hierarchy.

### Put result tables in `AGENTS.md`

* Good, because an agent can see structured results while loading the router.
* Bad, because tables, metrics, and hashes make context routers verbose and
  volatile; those belong in generated `INDEX.md` and canonical records.

### Commit all artifacts

* Good, because raw evidence is colocated with each record in Git.
* Bad, because chunks and ranked lists contain source text, reports are large,
  and committing them scales poorly while increasing exposure and review cost.

### Pattern candidates as implementation structure

The pattern intents below are taken from the design-pattern reference. They are
candidates for the corresponding problem, not mandatory abstractions.

* **Composite:** Good, if recursive operations need a uniform interface over
  leaf records and grouped levels. Bad, because a directory hierarchy alone
  does not require an object tree.
* **Iterator:** Good, if callers need sequential access without knowing storage
  representation or if records must be streamed. Bad, because current needs are
  met by deterministic collection discovery and no scale limit is established.
* **Facade:** Good, because a stable results API hides internal module
  boundaries. This candidate is retained as the public caller-facing seam.
* **Builder:** Good, if record construction becomes configurable and
  multi-stage. Bad, because the current manifest-to-record flow does not show
  that need.

## More Information

* [Documentation router](../AGENTS.md)
* [ADR 0002: Documentation hygiene](0002-documentation-hygiene.myst.md)
* [Design-pattern reference cheat sheet](https://iretha.github.io/design-patterns/cheat-sheet)
* [Results facade](../../bench/deepwiki_bench/results.py)
* [Results storage and discovery](../../bench/deepwiki_bench/results_store.py)
* [Results catalog generation](../../bench/deepwiki_bench/results_catalog.py)
* [Results publication](../../bench/deepwiki_bench/results_publish.py)
* [Results CLI](../../bench/deepwiki_bench/cli.py)
* [Results tests](../../bench/tests/test_results.py)
* [Full ADR template](adr-template-full.myst.md)
