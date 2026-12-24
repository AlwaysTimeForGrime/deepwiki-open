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
| --- | --- | --- |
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

## Status

The package holds **structure** (deterministic, compiler-derived, no gate): the
node and edge set itself — `CALLS`, `CALLS_EXTERNAL`, `IMPORTS`, `CHUNK_OF`,
`INSTANTIATES`, `INHERITS`, `DECLARES`, `OVERRIDES`, `DECORATED_BY`,
`RAISES`, `Module`, plus GDS analytics, indexes, embeddings and retrievers.

`structure.py` is the writer for the last three; `datapi.py` generates the Aura
Data API SDL from the live graph, so the query surface cannot drift behind the
graph.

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
verify     deterministic edge checks (dangling CALLS, self-loops, ...)
```

Every writer mutates the graph only under `--write`; without it they print what
they would do. `verify` is the exception that proves the rule: it is a checker,
not a writer — `--write` there only controls whether flagged edges are stamped.

`build.py --gds` additionally runs `gds.cypher`. Getting the order wrong fails
silently: `nodes` after `spans` collapses every `end_line`, and `context` before
`chunks` produces an empty context.

## Local Relate rebuild

Run from `bench/` with the bench environment. The local path uses the embedded
Relate dependency from the `test` extra. It constructs and verifies a fresh
base graph and publishes a complete `.rl` snapshot.

```powershell
uv run --extra test python -m cerberus_bench.reflex.build --root bench --target base.rl --write
```

Provide `--scip index.scip --lsp-script lsp.json` to replay captured inputs.
Use `--parallel` for the shared-input batch after the SCIP seed, and
`--measure base-times.json` to save stage and wall-clock timings.

The base graph is ready for traversal as soon as that command completes.
Inspect a symbol and its typed relationships in a published snapshot with the
local graph store (no Neo4j configuration or model providers required):

```powershell
uv run --extra test python -m cerberus_bench.reflex.inspect --base base.rl TERM
uv run --extra test python -m cerberus_bench.reflex.inspect --base base.rl caller_one
uv run --extra test python -m cerberus_bench.reflex.inspect --base base.rl caller_one --direction out --type CALLS
```

`--label` restricts candidates to a node label, `--external` searches
`ExternalFunction` and `ExternalClass`, `--depth` bounds traversal and prints
label counts when greater than one, and `--direction` accepts `out`, `in`, or
`both` (default). Repeat `--type` (or pass comma-separated relationship types)
to filter relationships. Ambiguous terms list candidates for narrowing; missing
and stale or unstamped artifacts exit nonzero without modifying the artifact.

Capture and publish runtime evidence against that revision separately.

```powershell
uv run --extra test python -m cerberus_bench.reflex.evidence capture --base base.rl --out trace.json -- pytest tests -x -q
uv run --extra test python -m cerberus_bench.reflex.evidence apply --base base.rl --trace trace.json --target runtime.rl
```

Add `--signatures` to capture runtime signatures and rerun the arity audit
when they are applied. `--signatures` also works without a traced workload.
Artifacts bind to the published revision. A completed but partial workload or
an unmatched trace endpoint leaves an unresolved diagnostic. A saved model
proposal can be applied with `evidence apply --proposal proposal.json`. Use an
envelope containing `revision`, an `evidence` map keyed by evidence ID, and the
structured `proposal` validated by
[`validate_proposal_artifact`](app/evidence/validate.py). Endpoints
can be qualified names, unambiguous names, or graph identity arrays. A null
proposal or an `ABSTAIN` verdict leaves the graph unchanged.

Embedding and query-time reranking are optional. Indexing and querying each
report their elapsed time. The local semantic query scores the stored vectors
with exact cosine similarity.

```powershell
uv run --extra test python -m cerberus_bench.reflex.retrieval index --base runtime.rl --target semantic.rl --provider voyage --model voyage-4-large
uv run --extra test python -m cerberus_bench.reflex.retrieval query --base semantic.rl --rerank rerank-3 "Where does the graph get published?"
```
