---
title: "apiv2 slice 1: pyrefly as a stateless CLI oracle"
description: "Answer 'who calls X' by invoking pyrefly per query; no server, no cache, no index."
date: 2026-12-10
keywords:
  - apiv2
  - pyrefly
  - code-intelligence
label: adr-0006
---

# apiv2 slice 1: pyrefly as a stateless CLI oracle

- **Status:** Proposed
- **Decision owner:** deepwiki-open
- **Supersedes:** none
- **Related:** [ADR 0007](0007-apiv2-persistent-lsp-session.myst.md), [ADR 0008](0008-apiv2-precomputed-symbol-snapshot.myst.md)

## Context and Problem Statement

`apiv2/` is a clean slate. The first slice answers one question — *who calls this
symbol* — over our own Python repository. The corpus is bounded and known, so
every answer can be checked against source.

The previous approach built a graph, resolved calls heuristically, and attached
a confidence number to each edge. That produced plausible edges that were wrong
and left consumers unable to distinguish fact from guess. `apiv2` treats
resolution as a lookup against a type checker, not an inference: an edge exists
or it does not.

`pyrefly 1.5.3` is installed and answers both questions directly:

```text
pyrefly query find-references <file> <line> <column>   # JSON ranges
pyrefly query call-hierarchy  <file> <line> <column>   # JSON incoming/outgoing
```

How should the slice invoke that engine: per request, through a persistent
session, or ahead of time?

## Decision Drivers

- An answer must be provable from source; no confidence values, no heuristics.
- Absence must be meaningful: no result means no reference, not "we could not tell".
- Interactive latency for a single query on this repository.
- Clean slate: `apiv2/` imports nothing from `api/`.
- Fewest moving parts that still meet the above.
- No test files; correctness is demonstrated by running queries and reading output.

## Considered Options

- **Stateless CLI oracle** — spawn `pyrefly query` per request.
- **Persistent LSP session** — one `pyrefly lsp` process, `textDocument/references` per query.
- **Precomputed symbol snapshot** — batch every callable once, answer from the artifact.
- Pattern candidates reviewed: *Adapter* (wrap the engine behind our interface),
  *Facade* (one narrow entry point over two pyrefly commands), *Cache-aside*
  (rejected here — a cache without invalidation reintroduces staleness as truth).

## Decision Outcome

Chosen option: "Stateless CLI oracle", because it is the only option whose
correctness argument needs no lifecycle, no invalidation, and no enumeration:
every answer is produced by the engine at the moment it is asked.

### Design Invariants

- Every returned reference is a `(uri, range)` emitted by pyrefly for this query.
- No result is ever synthesised, widened, or repaired.
- Empty output is a valid, final answer.
- The module never reads `api/`.

### Consequences

- Good, because there is no stale state to reason about: an edited file changes
  the next answer immediately.
- Good, because failure is local and visible — a non-zero exit or malformed JSON
  surfaces as an error, not as a partial graph.
- Bad, because each query pays engine startup; batch enumeration would be slow.
- Bad, because callers that need many symbols must loop and accept that cost.
- Neutral, because the wrapper is thin enough to be replaced by ADR 0007 or 0008
  without changing the public interface.

### Confirmation

Demonstrate on the two cases the previous tool answered wrongly:
`_extract_repo_name` must return `api/repository.py:168`, and
`is_token_limit_error` must return the import and the call in
`api/services/research.py`. Read the JSON against the source. No test files.

### Proposed Solution Outline

```text
apiv2/
  resolve.py     # name -> definition position (pyrefly hover / definition query)
  references.py  # position -> references (pyrefly find-references)
  cli.py         # `apiv2 callers <symbol>`
```

Public surface: `callers(symbol: str) -> list[Reference]`, where `Reference` is a
file and 1-based line, or an empty list. Errors are raised, never returned as
empty.

## Pros and Cons of the Options

### Stateless CLI oracle

- Good, because there is nothing to invalidate; freshness is structural.
- Good, because the whole slice is one subprocess call and one JSON parse.
- Good, because it stays honest under editing, which is when the answer matters.
- Bad, because per-query startup dominates for many-symbol work.
- Bad, because it re-parses the project on each call, so cost scales with corpus.

### Persistent LSP session

- Good, because startup is amortised across queries.
- Neutral, because it needs the same JSON mapping as the CLI option.
- Bad, because a long-lived process has lifecycle, restart, and partial-state
  failure modes that must then be answered for.
- Bad, because "the server is up" can diverge from "the file on disk changed".

### Precomputed symbol snapshot

- Good, because queries become local lookups.
- Bad, because it requires enumerating every callable, which pyrefly does not
  expose as a command; that enumeration would be a second, weaker source of truth.
- Bad, because the artifact is stale the moment a file changes, and staleness
  here reads as a false negative — the exact failure this slice exists to avoid.

## More Information

The engine is trusted as an oracle, not consulted as an opinion: no confidence
fields exist in the output, and no fallback runs when it returns nothing. If a
later slice needs bulk analysis, ADR 0008 becomes relevant again — but as an
optimisation over this interface, not as a replacement for its guarantees.
