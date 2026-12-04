---
type: operations
title: Benchmark Results and Provenance
description: Explains how workflow runs capture provenance, how successful runs are published into a navigable results hierarchy, and how indexes and artifacts are handled.
tags: [benchmark, results, provenance, storage]
verified:
  - by: openwiki/0.9.0
    at: 2026-12-04T19:16:07.938Z
sources:
  - id: openwiki-source-fdacb265e3503dd04391b5e5
    resource: repo://bench/deepwiki_bench/provenance.py
  - id: openwiki-source-c768f50f07d522912f8fa7a3
    resource: repo://bench/deepwiki_bench/results_catalog.py
  - id: openwiki-source-9711324949fa2af4272d59b5
    resource: repo://bench/deepwiki_bench/results_publish.py
  - id: openwiki-source-17a286af077345619d1d2f12
    resource: repo://bench/deepwiki_bench/results_store.py
generated: { by: "omp", at: "2026-12-04T19:16:07.938Z" }
---

# Benchmark Results and Provenance

The bench separates execution output from its curated results catalog. A workflow writes its run manifest and artifacts first; publication then creates a canonical record under a research-semantic hierarchy, manages optional raw-artifact retention, and regenerates human- and machine-readable navigation. The accepted storage decision is documented in [ADR 0001](../../docs/ADR/0001-bench-results-hierarchy.myst.md); it records explicit differences between that design and current implementation, so use the source behavior below as the operational contract.

## Run provenance

Workflow planning captures code and input provenance when the context does not already provide it. Code provenance includes package and Python versions, bench revision/dirty state, worktree and dependency digests, and a combined code digest. Input provenance records repository revision/dirty state and worktree digest, optional lockfile and question-file digests, and a combined input digest. Workflow plans and run manifests carry these identities alongside the graph digest, metrics, node runs, and usage.

Single-task runners write files such as `manifest.json`, query/ranking artifacts, metrics, and usage in their run directory. A run records `succeeded`, `failed`, or (for retrieval interruption) `cancelled` status. Child stages retain parent-run relationships, allowing later steps to be interpreted in the context of retrieval inputs rather than as standalone scores.

## Publishing into the results hierarchy

`publish_run` accepts a completed workflow run and semantic keys for repository, campaign, experiment, and variant. It refuses missing or non-succeeded workflow manifests, validates identifiers, and places the canonical record under `repo/campaign/experiment/variant/runs/<run_id>/`. When an automatic timestamp ID collides it chooses a replicate suffix; explicitly requested collisions require `force`.

Publication stages the small record and selected files before installing them. `run.json` records repository and code references, recipe/input statistics, node metrics, a selected headline, usage, notes, retention mode, and artifact hashes/locations. Metrics and questions are copied into the record tree; decisions are inlined only when at most 1 MiB. Heavy chunk/ranking artifacts are hashed, not copied into the Git-tracked record. With archiving enabled (the default), run and child-node files are staged in an artifact archive; the default is under `.artifacts/` and an explicit artifact root can point elsewhere. This is a filesystem retention mechanism, not proof of durable remote storage.

The publisher installs the staged archive and run record, creates missing level metadata, and regenerates indexes. It snapshots generated indexes and keeps backups of overwritten run/archive directories; failures trigger rollback of installed directories, newly created metadata, and generated indexes. This limits partial publication, while rollback itself can report cleanup errors if filesystem recovery fails.

## Discovery and generated catalogs

`discover_runs` finds `run.json` records, validates each model and run ID, checks that record identity matches its directory path, and sorts records by repository, semantic hierarchy, and creation time. `index_results` uses this one discovered sequence to regenerate `AGENTS.md`, `INDEX.md`, and root `index.json` throughout the hierarchy. `--check` mode uses write-if-changed logic to report stale output without writing. Human navigation and structured catalogs are generated views, not authoritative run records.

## Conformance and retention cautions

The accepted ADR explicitly notes conformance gaps: publisher artifact roots are filesystem paths rather than the proposed object-store URIs; archiving alone does not enforce Git-ignore or blob-size policies and does not establish durable retention; some slug/schema/index contracts in the decision are not fully implemented. Treat these as known distinctions rather than assuming the design document guarantees an invariant. The [Evaluation System Architecture](evaluation-system.md) and [Benchmark Experiment Workflows](experiment-workflows.md) explain how published records relate to evaluation execution.
