---
title: "apiv2 slice 1: precomputed reference snapshot"
description: "Harvest pyrefly answers for every callable once, answer 'who calls X' from a local artifact."
date: 2026-12-10
keywords:
  - apiv2
  - pyrefly
  - snapshot
label: adr-0008
---

# apiv2 slice 1: precomputed reference snapshot

- **Status:** Proposed
- **Decision owner:** deepwiki-open
- **Supersedes:** none
- **Related:** [ADR 0006](0006-apiv2-stateless-pyrefly-adapter.myst.md), [ADR 0007](0007-apiv2-persistent-lsp-session.myst.md)

## Context and Problem Statement

`apiv2/` is a clean slate. The first slice answers *who calls this symbol* over
our own Python repository, with no confidence values: a reference the type
checker resolved, or nothing.

Both other designs answer one question at a time. But the questions we actually
ask are rarely singular: dead code wants every callable, impact analysis wants a
neighbourhood, review wants "what touches this module". `pyrefly query` answers
each one from scratch.

Should the slice ask the engine per question, or harvest once and answer from
the result?

## Decision Drivers

- An answer must be provable; no confidence values, no heuristics.
- Absence must be meaningful, including at whole-repository scale.
- Whole-corpus questions (dead code, module impact) should not require N engine
  invocations at the moment they are asked.
- Clean slate: nothing imported from `api/`.
- The artifact's validity must be visible, not assumed.
- No test files; correctness is demonstrated by running queries and reading output.

## Considered Options

- **Precomputed reference snapshot** — enumerate callables once, ask pyrefly for
  each, store references keyed by definition.
- **Stateless CLI oracle** — one engine invocation per question.
- **Persistent LSP session** — one warm server, one protocol round trip per question.
- Pattern candidates reviewed: *Repository* (the snapshot is a queryable store of
  domain facts), *Materialized view* (derived data with an explicit source
  version), *Cache-aside* (rejected: a cache answers "unknown" as "absent").
  The distinguishing requirement is that the artifact carries the commit it
  describes.

## Decision Outcome

Chosen option: "Precomputed reference snapshot", because the questions that
justify this slice are corpus-wide, and answering them by looping an engine call
per symbol makes the useful queries the slow ones.

### Design Invariants

- The snapshot records the commit and the pyrefly version it was built with.
- A query against a snapshot whose commit does not match `HEAD` fails loudly
  rather than answering from stale data.
- Every stored reference is an engine-emitted `(uri, range)`; nothing is derived.
- Callable enumeration is the only non-engine step, and it must not infer
  relationships — it only lists definitions.
- The module never reads `api/`.

### Consequences

- Good, because dead code and module impact become single local queries.
- Good, because the cost is paid once, in a visible build step.
- Bad, because the snapshot is stale by construction; freshness must be checked,
  not assumed.
- Bad, because enumeration of callables needs a definition lister that pyrefly
  does not expose as a command, introducing a second, weaker component.
- Bad, because a partial build (engine failure mid-harvest) must be detected, or
  absence becomes ambiguous — the failure this slice exists to prevent.

### Confirmation

Build the snapshot for this repository, then answer the two known cases from it:
`_extract_repo_name` and `is_token_limit_error` must return the same references
the engine returns live. Then change one call site and confirm the stale-commit
guard refuses the query instead of answering. No test files.

### Proposed Solution Outline

```
apiv2/
  enumerate.py   # list callables (definitions only; no relationship inference)
  harvest.py     # per callable -> pyrefly references; writes snapshot
  snapshot.py    # open, verify commit/version, query by symbol
  cli.py         # `apiv2 build` | `apiv2 callers <symbol>`
```

Snapshot format: one JSON object per callable, `{symbol, def_site, references[]}`,
plus a header `{commit, pyrefly_version, built_at}`.

## Pros and Cons of the Options

### Precomputed reference snapshot

- Good, because corpus-wide questions are the reason the slice exists, and this
  is the only option that answers them cheaply.
- Good, because the build cost is explicit and one-time per commit.
- Bad, because "no references" is only as trustworthy as the build was complete;
  a failed harvest looks identical to dead code unless the build is verified.
- Bad, because enumeration is a second component with its own correctness
  question, and it is not the engine.

### Stateless CLI oracle

- Good, because freshness is structural.
- Good, because there is one component: the engine.
- Bad, because N-symbol questions cost N project parses.

### Persistent LSP session

- Good, because repeated questions are cheap without a build step.
- Good, because freshness is maintained by the protocol.
- Bad, because corpus-wide questions still need one round trip per symbol, and
  the session must stay alive for the whole traversal.

## More Information

This option is the only one that can answer "which functions have no callers" in
one query, which is the second of the three things this module exists to do. Its
weakness is concentrated in two places — enumeration and build completeness —
and both are observable, which is why the commit guard and build verification are
invariants rather than niceties.
