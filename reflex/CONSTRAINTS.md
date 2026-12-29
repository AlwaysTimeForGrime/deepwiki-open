# What is Reflex?

Reflex is a tool for exploring codebases using semantic analysis and graph
traversal — essentially a deepwiki without LLMs. It builds a deterministic
code graph from compiler-derived facts (pyrefly SCIP, AST, LSP call
hierarchies) and lets you walk it: symbols, typed edges, bounded traversal,
semantic retrieval over the same revision.

Execution is meant to be deterministic and reproducible — mostly that is.
The distinction matters, so it is worth being precise about it.

## Why Reflex?

The alternatives each give up something Reflex keeps:

- **GraphRAG** treats the graph as a retrieval index; the model never sees
  structure at build time.
- **LLM-extracted graphs** (Graphiti, GraphRAG-auto) let the model decide
  nodes and edges — the graph's authority is the model's say-so.
- **Reflex** keeps the compiler as the oracle. Structure is derived, never
  proposed. Models may annotate, but annotations are append-only,
  provenance-stamped, and admitted only if they survive a held-out
  measurement gate. Identity and edges are untouchable — those remain
  compiler-derived, forever.

The graph is both the context source for an annotation pass and the
artifact being measured. That closed loop is the point: proposals must
survive measurement against the graph they claim to improve.

## How it executes

Structure is a fixed writer pipeline (`nodes → spans → calls → imports →
enrich → external → chunks → params → structure → context → verify`),
each stage mutation-gated behind `--write`, all of it reproducible: the
same inputs produce byte-identical snapshots, and `comparison.py` exists
specifically to prove that on pinned rebuilds.

Everything publishes as a revision-stamped `.rl` snapshot. Evidence —
traces, signature probes, model proposals — binds to that revision and
merges incrementally. An hours-long run is not a special case; it is the
same contract as a fast one, just slower.

### Derived snapshot publication

Layout, retrieval indexing, and evidence application publish to a separate
artifact. Relate patches an atomic copy when the result changes only
properties of existing nodes and preserves the base revision, node labels
and identities, and logical relationship multiset. It checks the source
artifact ID before patching. Structural changes, including new evidence
nodes or relationships, use full publication. Pass `--full` to force the
same full publication path for any derived snapshot.

On the 8,691-node, 50,569-relationship Reflex snapshot, property-only layout
publication took **3.79 seconds**, including reopening the base and checking
patch compatibility. Full publication previously took roughly 10–11 minutes
for that graph. Layout calculation took 10.00 seconds in the incremental
run. The published result matched the source's logical graph after excluding
layout fields. A patched artifact preserves the source's internal layout and
may have different bytes from a full publish of the same logical graph.

## How it is composed

The package is ports-and-adapters around a pure model core:

- **`model/`** — the domain with no I/O: `Node`/`Edge`/keys and the
  closed `PropertyValue` domain, the `Op` union through which *all*
  mutation flows, revisions, snapshots, canonical forms, and the stage
  contracts.
- **`ports/`** — the seams: `GraphReader`/`GraphStore`, `Stage` +
  `GraphReadProtocol`, the Cypher driver/session/result protocols, the
  SCIP decoder port, the LSP port, the runtime-probe port.
- **`adapters/`** — the only place externals live: Relate driver/store/
  snapshot IO, the pyrefly SCIP decoder, the runtime tracer/worker, and
  neo4j behind `_neo4j.py` helpers.
- **`app/pipeline/`** — `GraphView` (the in-memory working graph:
  `fork`/`apply`/`materialize`), `seed_view` (`ScipIndex → GraphView`),
  and ~15 `Stage`s that each emit `Op`s for the runner to apply.
- **`app/evidence/`** — capture (trace/signature → revision-bound
  artifacts) and apply (evidence/proposals → new `GraphView`).
- **Top level** — CLI composition roots: the legacy writers, `publish`,
  `workspace`/`workspace_write` cross-engine verification,
  `comparison`'s determinism proof, and the `cli/` entry points.

```text
SCIP + AST + LSP ──► seed ──► GraphView ──► stages (ops) ──► apply ──► GraphView
                                                             │
                                                    write_snapshot / publish
                                                             │
                                                             ▼
                                                 .rl snapshot (revision)
                                                             │
                                      evidence capture ──────┤──► trace/proposal
                                      (trace, signatures)   │      artifacts
                                                             ▼
                                                 evidence apply ──► GraphView
                                                             │
                                                 inspect / retrieval
```

The property that matters: everything above `model/` talks to ports,
everything below talks to adapters. `GraphView` never knows whether its
graph came from SCIP, a `.rl` snapshot, or a test double; a `Stage`
never knows its backing store. Evidence producers — fast or slow — sit
behind the same artifact contract. The seams are narrow enough that new
capabilities slot in without redesign, which is the same property the
typing work just enforced at the signature level.

## Determinism, honestly scoped

- **Structure is deterministic.** Compiler-derived facts do not vary run
  to run. This is the spine, and it is what "reproducible" claims cover.
- **Evidence is empirical.** A trace records what a workload *observed*,
  under `sys.monitoring`, stamped with `run`/`ts`/`iter`. Re-running the
  same workload on the same revision reproduces it; a different workload
  legitimately produces different evidence. Evidence is reproducible
  *conditionally* — under its recorded conditions — not universally.

## The narrowing rule

Dynamic evidence narrows the graph toward observed reality — but only in
one direction. The static graph is an over-approximation: SCIP says these
calls *may* happen. A trace says which ones *did*. What a trace never says
is which ones *cannot* — a path not taken in run N may fire in run N+1.

So evidence annotates; it does not delete. Unobserved edges get marked,
demoted, or left alone — they are never removed on absence of evidence.
This is what keeps hours of accumulated observation trustworthy: the
graph can only get more precise, never quietly wrong.

## Long-running analysis is not prevented

The evidence contract — revision-bound artifact in, provenance-stamped
evidence out, gate decides admission — is capability-agnostic. A
`sys.monitoring` trace and a three-hour concolic run produce the same
shape; the graph never learns which producer was expensive. Annotation
and capture runs are incremental by construction: each run adds
revision-bound evidence, hit counts triage which functions deserve
deeper runs, and the graph improves a slice at a time rather than being
rebuilt.

This was not foresight. The design does not constrain what may produce
evidence, so bounded execution, emulation, and whatever comes next slot
in without redesign. DeepWiki pays its hours up front in one generation
pass; Reflex spreads them across evidence accumulation, and every
intermediate state is a valid, queryable graph.

See `AGENTS.md` for the annotation-round protocol and invariants, and
`README.md` for the comparison table and pipeline details.

## Running the CLI

All commands run from `bench/` via `uv run --extra test python -m
cerberus_bench.reflex.<module>` — there is no console script; the module
entry points are the interface.

**Build a snapshot** — structure pipeline plus optional replayed inputs,
parallel batch, and timing capture:

```powershell
uv run --extra test python -m cerberus_bench.reflex.build --root bench --target base.rl --write
uv run --extra test python -m cerberus_bench.reflex.build --root bench --target base.rl --write --scip index.scip --lsp-script lsp.json --parallel --measure base-times.json
```

`--write` is required to publish; without it the stages report what they
would do. `--parallel` runs the shared-input batch after the SCIP seed.
The base graph is queryable as soon as the command completes.

**Inspect** — resolve a term to graph identities and traverse typed
relationships inside a published snapshot:

```powershell
uv run --extra test python -m cerberus_bench.reflex.inspect --base base.rl TERM
uv run --extra test python -m cerberus_bench.reflex.inspect --base base.rl caller_one --direction out --type CALLS --depth 2
```

`--label` restricts candidates, `--external` searches external nodes,
`--direction` accepts `out`/`in`/`both` (default), and `--type` filters
relationship types (repeatable or comma-separated). Ambiguous terms list
candidates for narrowing; missing or unstamped artifacts exit nonzero.

**Evidence** — capture runtime facts against a revision, then apply
them (or a saved proposal) into a new snapshot:

```powershell
uv run --extra test python -m cerberus_bench.reflex.evidence capture --base base.rl --out trace.json --signatures -- pytest tests -x -q
uv run --extra test python -m cerberus_bench.reflex.evidence apply --base base.rl --trace trace.json --target runtime.rl
uv run --extra test python -m cerberus_bench.reflex.evidence apply --base base.rl --proposal proposal.json --target annotated.rl
```

The workload after `--` is what gets traced (`pytest`, a script, etc.).
`--signatures` also works without a traced workload. Artifacts bind to
the published revision; a partial workload or unmatched endpoint leaves
an unresolved diagnostic rather than failing the apply.

**Retrieval** — optional embedding index and semantic query over a
published snapshot:

```powershell
uv run --extra test python -m cerberus_bench.reflex.retrieval index --base runtime.rl --target semantic.rl --provider voyage --model voyage-4-large
uv run --extra test python -m cerberus_bench.reflex.retrieval query --base semantic.rl --rerank rerank-3 "Where does the graph get published?"
```

Indexing and querying each report elapsed time; the local semantic
query scores stored vectors with exact cosine similarity.
