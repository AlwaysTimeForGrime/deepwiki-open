---
title: "Benchmark output is an optional MyST report at a caller-supplied path"
description: "A benchmark run emits at most one optional MyST report; no results hierarchy, catalog, or required tracker."
date: 2026-12-08
keywords:
  - benchmark
  - output-contract
  - myst
  - context-economy
label: adr-0005-benchmark-output-contract
---

# Benchmark output is an optional MyST report at a caller-supplied path

- **Status:** Accepted
- **Decision owner:** deepwiki-open research bench
- **Supersedes:** [ADR 0001](0001-bench-results-hierarchy.myst.md) (benchmark results hierarchy)
- **Related:** [ADR 0002](0002-documentation-hygiene.myst.md) (documentation hygiene), `bench/AGENTS.md`

## Context and Problem Statement

Benchmark runs produce measurements, provenance, and potentially large
per-query evidence. A researcher or agent may need a durable record of one run,
but most repeated runs exist only to confirm a result and should not add files
or consume an agent's context. The repository should also not accumulate
benchmark evidence or generated catalogs by default.

How can a run preserve useful evidence when asked, without imposing a storage
hierarchy, a service dependency, or a mandatory output on every invocation?

## Decision Drivers

- Keep repeated runs cheap in agent context; do not print or persist evidence
  the caller did not request.
- Let the caller decide whether and where a durable record exists.
- Keep one run's output self-describing and reproducible.
- Avoid a default results directory, generated catalogs, and automatic Git
  writes.
- Avoid a required database, tracking service, or background process.
- Keep run execution independent of output rendering.
- Make the output contract small enough to test and stable enough to compare
  over time.

## Considered Options

- An optional single MyST report written to a caller-supplied path.
- A mandatory report in a fixed results hierarchy with generated catalogs
  (ADR 0001).
- A database or external experiment tracker as the system of record.
- No durable output; stdout only.

## Decision Outcome

Chosen option: **an optional single MyST report written to a caller-supplied
path**, because it preserves evidence on demand without imposing storage,
service, or context costs on runs that do not need it.

A run produces at most one durable output: a MyST Markdown report at the path
the caller supplies. Output is opt-in. Without an output path, the run writes no
report. The default stdout surface is a compact summary; a quiet mode suppresses
it. The report is the only durable artifact; caches and intermediate files are
ephemeral.

## Design Invariants

1. **At most one durable output.** A run writes one report when `--output PATH`
   is supplied, and no report otherwise. It does not create a results
   directory, per-run record, catalog, or index.
2. **Caller-controlled location.** The report is written exactly where the
   caller asks. There is no default results path and no automatic Git write.
3. **Opt-in output.** The default invocation writes no files. `--output` is the
   only way to produce a durable report.
4. **Compact default surface.** Without `--quiet`, the run prints a short
   summary: run identity, headline metrics, and the report path when one was
   written. `--quiet` prints nothing; the exit code still reports success or
   failure.
5. **Self-describing report.** The report carries the provenance needed to
   interpret and reproduce the run: source revision, environment,
   configuration, corpus and query-set identity, metric definitions, aggregate
   results, per-query evidence, and stated limitations.
6. **Ephemeral intermediates.** Chunks, embeddings, rankings, and caches are
   execution state, not outputs. They may be retained for reuse but are not part
   of the output contract.
7. **No required tracker.** A database or external tracking service is not
   required to run or interpret a benchmark. If one is added later, it must be
   opt-in and must not become a required output.
8. **Stable report schema.** The report format is a compatibility contract.
   Changes that affect machine-readable fields are versioned.

### Consequences

- Good, because repeated runs do not add files or fill an agent's context.
- Good, because the caller controls whether evidence is retained and where it
  lives.
- Good, because the benchmark has no required service, database, or generated
  catalog.
- Good, because one self-describing report is easy to review, archive, or
  discard.
- Bad, because cross-run comparison requires collecting reports or using
  optional external tooling.
- Bad, because retention and organization are the caller's responsibility.
- Bad, because the report schema must carry provenance that a database would
  otherwise enforce.
- Neutral, because per-query appendices can make a requested report large; that
  cost is paid only when requested.

### Confirmation

- A default run writes no files.
- A run with `--output PATH` writes exactly one `.myst.md` file at that path.
- The report contains source revision, environment, configuration,
  corpus/query identity, metrics, per-query evidence, and limitations.
- The default stdout is compact; `--quiet` produces no stdout; exit codes are
  unchanged.
- No results hierarchy, generated catalog, or tracker is required for any of
  the above.
- Tests cover path handling, refusal to write outside the requested path,
  report schema, and quiet/default behavior.

### Proposed Solution Outline

- Add `--output PATH` and `--quiet` to the benchmark run command.
- Render the report from the run's in-memory result and provenance, not from a
  persisted run record.
- Keep the default summary to a few lines; print the report path only when a
  report was written.
- Remove the results hierarchy, catalog, and publishing commands from the
  active surface.
- Keep caches internal and out of the output contract.

## Pros and Cons of the Options

### Optional single MyST report at a caller-supplied path

- Good, because it matches the evidence need without imposing a storage model.
- Good, because it is context-efficient for repeated runs.
- Good, because it keeps the benchmark independent of services and Git.
- Bad, because it does not provide built-in cross-run query or cataloging.

### Mandatory report in a fixed results hierarchy with generated catalogs

- Good, because runs are discoverable and comparable in one place.
- Bad, because every run writes files and generates catalog maintenance work.
- Bad, because it requires a storage taxonomy and consistency checks.
- Bad, because repeated runs accumulate context and repository noise.

### Database or external experiment tracker as the system of record

- Good, because it supports cross-run queries and a shared UI.
- Bad, because it adds a service, credentials, and operational failure modes.
- Bad, because the report is no longer the portable artifact.
- Bad, because it is unnecessary for a single run's evidence.

### No durable output; stdout only

- Good, because it is the smallest possible surface.
- Bad, because evidence cannot be retained or reviewed after the run.
- Bad, because comparison requires re-running or copying terminal output.

## More Information

- Supersedes [ADR 0001](0001-bench-results-hierarchy.myst.md), which is marked
  superseded by this record. ADR 0005 is accepted.
- [ADR 0002](0002-documentation-hygiene.myst.md) still governs documentation
  written under `docs/`; a report written elsewhere is outside that policy.
- `bench/AGENTS.md` governs benchmark changes and comparability.
- Implementation plan: [Bench output contract implementation plan](../plans/2026-12-08-bench-output-contract-implementation.myst.md).

### Resolved decisions

- The default summary is one line per stage.
- `--json` emits `{stages: [...], report?: PATH}`.
- `--fail-under` exits 1 when a metric is below its threshold.
- Stages execute in canonical order: `retrieve`, `rerank`, `purity`, `generate`.
- `--output -` writes the full report to stdout and suppresses the summary;
  combining it with `--quiet` or `--json` exits 2.
- The report schema is version 1, recorded in front matter and in the
  machine-readable block.
- The machine-readable block is a fenced `json` section under
  `## Machine-readable summary`.
- The report includes a metric-definitions section and per-query text, target,
  rank, and hit evidence.
- `compare` is deferred; reports can be read or diffed directly until a
  follow-up adds it.
- Caches and intermediate files are internal execution state; no durable run
  directory is part of the contract.
