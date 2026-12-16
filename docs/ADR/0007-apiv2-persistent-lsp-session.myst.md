---
title: "apiv2 slice 1: one long-lived pyrefly language server"
description: "Hold a single pyrefly LSP session and answer 'who calls X' over JSON-RPC."
date: 2026-12-10
keywords:
  - apiv2
  - pyrefly
  - lsp
label: adr-0007
---

# apiv2 slice 1: one long-lived pyrefly language server

- **Status:** Proposed
- **Decision owner:** deepwiki-open
- **Supersedes:** none
- **Related:** [ADR 0006](0006-apiv2-stateless-pyrefly-adapter.myst.md), [ADR 0008](0008-apiv2-precomputed-symbol-snapshot.myst.md)

## Context and Problem Statement

`apiv2/` is a clean slate. The first slice answers *who calls this symbol* over
our own Python repository, with no confidence values and no heuristics: an edge
is a reference the type checker resolved, or it is absent.

`pyrefly 1.5.3` exposes two ways to ask: a one-shot CLI (`pyrefly query
find-references <file> <line> <column>`) and a language server (`pyrefly lsp`).
The CLI re-parses the project per invocation; the server parses once and stays
warm. If the slice is expected to answer more than one question per session, the
per-query startup of the CLI becomes the dominant cost.

Should the slice own a server process, or call the engine per request?

## Decision Drivers

- An answer must be provable; no confidence values, no heuristics.
- Absence must be meaningful.
- Repeated queries in one working session should not each pay full startup.
- Clean slate: nothing imported from `api/`.
- The freshness guarantee must survive editing, not just initial indexing.
- No test files; correctness is demonstrated by running queries and reading output.

## Considered Options

- **Persistent LSP session** — spawn `pyrefly lsp` once, issue
  `textDocument/references` per query.
- **Stateless CLI oracle** — spawn `pyrefly query` per request.
- **Precomputed symbol snapshot** — batch harvest into a local artifact.
- Pattern candidates reviewed: *Session* (own the server's lifetime explicitly),
  *Proxy* (our object forwards to the remote engine), *Facade* (one narrow
  interface over protocol plumbing). *Connection pool* was rejected: one project
  needs one server, so pooling adds state without adding capacity.

## Decision Outcome

Chosen option: "Persistent LSP session", because it removes per-query parsing
cost while keeping the engine as the sole source of truth — provided freshness is
enforced by the protocol rather than assumed.

### Design Invariants

- Every reference comes from a `textDocument/references` response for the
  current document version.
- Filesystem changes are delivered to the server (`didChange`/`didSave`) before
  any query that could observe them; a query against an unopened file opens it
  first.
- A dead or unresponsive server is an error, never an empty result.
- The module never reads `api/`.

### Consequences

- Good, because the second and subsequent queries cost a protocol round trip
  rather than a project parse.
- Good, because the interface is the same one an editor uses, so behaviour
  matches what a developer sees in their IDE.
- Bad, because the slice now owns a process: startup handshake, shutdown,
  timeouts, and recovery.
- Bad, because staleness becomes possible and must be prevented by discipline —
  the failure mode is silent false negatives.
- Neutral, because the public surface stays identical to ADR 0006's, so the
  choice is reversible behind the interface.

### Confirmation

Demonstrate on the two known cases, then edit a call site and re-run the same
query in the same session: the new reference must appear without restarting.
Read the JSON against source. No test files.

### Proposed Solution Outline

```text
apiv2/
  session.py     # spawn/handshake/shutdown of `pyrefly lsp`; JSON-RPC framing
  documents.py   # open, didChange, didSave bookkeeping per file
  references.py  # position -> references via textDocument/references
  cli.py         # `apiv2 callers <symbol>` reusing one session per process
```

Public surface: `callers(symbol) -> list[Reference]`, plus an explicit
`Session` context manager. Errors raise; empty is empty.

## Pros and Cons of the Options

### Persistent LSP session

- Good, because repeated queries are cheap once the project is loaded.
- Good, because protocol semantics are explicit about document versions.
- Bad, because the slice inherits process lifecycle: handshake, timeouts,
  crash recovery, orphaned servers.
- Bad, because correctness now depends on our change notifications being right;
  a missed `didChange` produces a confidently wrong "no references".

### Stateless CLI oracle

- Good, because freshness is structural: no state, nothing to invalidate.
- Good, because there is no process to own.
- Bad, because every query pays a full project parse.
- Bad, because many-symbol work becomes visibly slow.

### Precomputed symbol snapshot

- Good, because queries are local and instant.
- Bad, because enumeration of callables needs a second source of truth that
  pyrefly does not provide as a command.
- Bad, because staleness is baked in rather than prevented.

## More Information

This option trades a structural guarantee (ADR 0006) for throughput. It is the
right trade only if the slice is used for repeated interrogation in one session;
if most calls are single-shot, ADR 0006 dominates. Revisit when measured
per-query cost on this repository is known.
