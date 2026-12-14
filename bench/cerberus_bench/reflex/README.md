# Reflex: closed-loop code graph enrichment

The graph is both the **context source** for an annotation pass and the
**artifact being measured**. Each round proposes annotations from a node's
subgraph plus its source, writes them back with provenance, and is accepted only
if a held-out metric improves.

> Annotations are generated from the graph's own subgraph context, written back
> with provenance, accepted only if they improve a held-out retrieval metric, and
> never permitted to alter identity or edges — those remain compiler-derived.

## Why it is not the alternatives

| | authority for structure | role of the model |
|---|---|---|
| GraphRAG | graph as a retrieval index | none at build time |
| LLM-extracted graph (Graphiti, GraphRAG-auto) | the model | decides nodes and edges |
| **Reflex** | pyrefly / AST | proposes annotations; measurement decides |

The compiler stays the oracle. The model is a proposer whose proposals must
survive a gate.

## Round shape

1. **Select** a node or edge sample (stratified: by label, degree, subsystem).
2. **Serialize** its neighbourhood: the node, `CALLS` / `CALLS_EXTERNAL`
   targets, enclosing class, `IMPORTS`, chunk spans. Structure goes into the
   prompt, not just file text.
3. **Propose** one of:
   - `role` and one-line `purpose` for a node;
   - an audit verdict (`holds` / `suspect` + reason) for an edge;
   - a pruned `Uses` set for a chunk.
4. **Write** append-only: `iter`, `model`, `prompt_sha`, `evidence`.
5. **Gate**: measure on held-out questions with the judge fixed; accept, or keep
   the annotation as a queryable property that never enters retrieval.

## Invariants

- No new, removed, or retargeted edge. Ever.
- Annotations are versioned; "latest accepted" is a query, not an update in
  place.
- Iteration N+1 never evaluates on questions used to produce iteration N.
- The same model must not both write and judge; audit uses a different reader or
  a human spot-check.
- Negative rounds are recorded, not deleted.

## Status

The package holds two kinds of work, and they are not the same thing:

- **Rounds** (model-proposed, gated): purpose (neutral, retained for future
  use), edge audit (two defects found and fixed), decider gate (the only
  measured improvement so far).
- **Structure** (deterministic, compiler-derived, no gate): the node and edge
  set itself — `CALLS`, `CALLS_EXTERNAL`, `IMPORTS`, `CHUNK_OF`,
  `INSTANTIATES`, `INHERITS`, `DECLARES`, `OVERRIDES`, `DECORATED_BY`,
  `RAISES`, `Module`, plus GDS analytics, indexes, embeddings and retrievers.

`structure.py` is the writer for the last three; `datapi.py` generates the Aura
Data API SDL from the live graph, so the query surface cannot drift behind the
graph. Rounds are recorded in `rounds/`.

## Writers

`build.py` runs them in the only order that works; each is also runnable alone.

```
nodes      pyrefly SCIP -> File, Repository, Function, Class, Variable
spans      AST end_line            (must precede anything that reads spans)
calls      SCIP occurrences + AST call sites -> CALLS
imports    AST direct imports -> IMPORTS
enrich     construction and bases -> INSTANTIATES, INHERITS
external   LSP call hierarchy -> CALLS_EXTERNAL
chunks     cAST -> Chunk, then CHUNK_OF by span overlap, then purity
params     positional parameter names and arity
structure  Module, DECLARES, DECORATED_BY, RAISES, OVERRIDES
context    signature/docstring, chunk context and contextual_text
embed      voyage-4-large vectors
verify     deterministic edge checks (dangling CALLS, self-loops, ...)
```

Every writer mutates the graph only under `--write`; without it they print what
they would do. `verify` is the exception that proves the rule: it is a checker,
not a writer — `--write` there only controls whether flagged edges are stamped.

`build.py --gds` additionally runs `gds.cypher`. Getting the order wrong fails
silently: `nodes` after `spans` collapses every `end_line`, and `context` before
`chunks` produces an empty context. Both are recorded in round 9.
