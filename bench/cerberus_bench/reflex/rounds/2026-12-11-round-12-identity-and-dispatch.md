# Round 12 — identity repair, registry dispatch, receiver by position

**Date:** 2026-12-11
**Iteration:** 12

## What triggered it

Adding `bench/tests/test_chunking_python_ast.py` meant one new file, so the graph
was rebuilt. The rebuild exposed three failures that a single-file increment
should not have been able to cause.

## Failure 1 — `nodes` is additive, so shifted lines become new nodes

The commit hooks run `ruff format`, which moved lines in the files added during
the packaging work. `build_graph` MERGEs on `(name, path, line_number,
occurrence_index)`, so a shifted function is a *different* node and the old one
survives:

```
graph 1,750   index 1,688   stale 62 (Function 44, Variable 16, Class 2)
duplicate (path, name) keys: 71, involving 152 nodes
```

The follow-on `calls` pass then wrote **0** edges, because the derived
caller/callee positions no longer matched the duplicated nodes.

Recovery: compute the index's identity set and delete nodes outside it.

## Failure 2 — the index depends on the process cwd

`pyrefly check --report-scip` run from `bench/` via `Push-Location` produced an
index carrying two project identities, so no reference resolved:

| invocation | refs ∩ defs | refs with ` python bench . ` |
| --- | --- | --- |
| `Push-Location bench` | 294 / 4,648 | 2,945 |
| process cwd = `bench/` | 3,309 / 4,151 | 0 |

The same command, same tree. `structure.py` already refuses to run below 50%
overlap; `calls.py` has no such guard, which is why it wrote zero and printed
`done: 0` — indistinguishable from "there are no call sites".

## Failure 3 — chunks were computed but never written

`write_chunks` computes chunks for every `*.py` on disk and attaches them with
`MATCH (f:File {path})`. Earlier runs computed 1,085 chunk rows and wrote 1,011:
74 chunks belonged to files with no `File` node and were dropped without a
message. The skip report added in round 11 is what surfaced this.

## Registry dispatch

`ChatStreamer` (in `api/chat/_stream.py`) registers subclasses in
`__init_subclass__` and hands them out from `create()`. A static call graph
records two callers of `respond_stream` and nothing about the nine classes that
implement it.

New edges, derived from the shape plus the inheritance chain:

```
(impl)-[:REGISTERED_IN {attribute, value, registry}]->(base)
(factory)-[:DISPATCHES_TO {attribute, value, registry, method, confidence}]->(impl)
```

9 register, 9 dispatch. `_OpenAICompatStreamer` is excluded correctly: it
declares no `provider`, so it can never be registered.

Two defects in the first implementation, both caught by inspecting the edges:

- the factory resolved to `__init_subclass__`, because the registry *write* is
  also a subscript; requiring a load-context read fixed it;
- the mapping name was compared against the literal `_registry`, which is one
  repository's convention. The name is now read from the assignment and required
  again at the read site, so `_providers` is found identically.

## Receiver by position

`params.py` stripped the first parameter only when it was named `self` or `cls`.
`def __init_subclass__(subcls, **kwargs)` is legal Python; keeping the receiver
made the arity wrong, and `OVERRIDES` matches on arity and parameter names.

The receiver is now dropped for any bound method and kept for static methods and
plain functions. Measured effect on this corpus: **0 functions change** — the
coupling was latent, not active.

## State after repair

```
Function 1,293 · Class 184 · Variable 904 · Chunk 1,500 · Module 199 · File 190
CALLS 1,682 · CHUNK_OF 1,775 · CALLS_EXTERNAL 4,261 · SIMILAR_TO 1,780
CONTAINS 4,436 · INSTANTIATES 455 · DECLARES 332 · IMPORTS 239
DECORATED_BY 222 · RAISES 202 · INHERITS 97 · OVERRIDES 13
DISPATCHES_TO 9 · REGISTERED_IN 9
```

78 chunks that had never been materialised were embedded; purity 79%.
Bench suite: 302 passed, 1 skipped.

## What this round says about long-horizon execution

All three failures are partial-re-execution semantics, not syntax problems:

- a stage re-entered against a moved tree must converge on the compiler's
  identity rather than append to it;
- a stage whose inputs are stale must fail loudly, not produce zero;
- work that cannot be attached must be reported, not dropped.

Every one of them passed silently. The graph is currently a batch artifact, so
they cost a repair; over a long horizon they would persist.
