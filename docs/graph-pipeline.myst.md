# Graph pipeline

The repository now carries its own code graph: a compiler-backed set of nodes and
edges, written by code in `bench/deepwiki_bench/reflex/` and rebuildable from a
fresh clone. This page records what the nine commits that introduced it do, why
they are ordered the way they are, and what is still open.

The graph answers structural questions about this repository — what calls what,
which class declares which method, which module owns which file, what a function
raises — and serves as the retrieval substrate for the bench. It replaced the
writing half of a third-party producer, whose reading half may still be used as a
CLI.

## What the commits do

| commit | change | why |
|---|---|---|
| `build(bench): add neo4j and neo4j-graphrag` | two direct dependencies | every graph writer imports the driver; the retrieval harness uses the official retrievers rather than a hand-rolled one |
| `fix(chunking)!: parse Python with ast…` | CPython `ast` instead of tree-sitter for Python; non-whitespace code points; budget 1400 → 800 | the CST cannot recover decorators or comments reliably, and the old prefix summed bytes rather than code points |
| `feat(bench): wire graph context and the decider stage` | optional `(path, line) → text` map prepended at embed time; decider becomes a run stage | graph-derived context has to reach the embedding step, and the decider needed a place in the pipeline |
| `feat(reflex): add compiler-backed graph writers` | nodes, spans, calls, imports, enrichment, external calls, chunks, params, structure, verify | the replacement itself: SCIP supplies identity, the AST supplies spans, call sites and imports |
| `feat(reflex): add annotation, embedding, retrieval and paired-gate loop` | annotate, audit, context, embed, graphrag, gate, GDS, Data API SDL | the graph as a context source for a model that proposes, and as the artifact being measured |
| `docs(adr): add 0009 projecting ADR records into Azure DevOps` | ADR plus the utility that applies it | records the projection decision and registers it in the ADR index |
| `docs(research): add CodeGraphContext evaluation` | measured study of the producer being replaced | preserves the evidence behind the replacement |
| `feat(bench): add docstring-derived question generator` | questions from docstrings, symbol names removed | a question set that cannot be answered by matching an identifier |
| `chore(bench): add local run profiles` | two run configurations | reproducible local runs; kept inside `bench/` because the CLI resolves `bench.toml` against the working directory |

## Why this order

Two orderings are load-bearing and fail silently when wrong, which is why the
pipeline is a program (`build.py`) rather than a paragraph in a note.

`nodes` writes `end_line` from the SCIP definition range, which covers only the
symbol name. Run after `spans`, it collapses every function to one line:
`CHUNK_OF` 1,710 → 1,236, chunk purity 80% → 54%, `DECLARES` 323 → 139. No error
is raised at any point.

`context` reads `CHUNK_OF`. Run before `chunks` links them, every chunk gets an
empty `defines` and `uses` and a context consisting of the file path. Every
embedding produced afterwards is computed from that.

The current order is:

```
nodes → spans → calls → imports → enrich → external
      → chunks → params → structure → context → embed
```

## Identity

A node is `(name, path, line_number, occurrence_index)` taken from the SCIP
definition. Nothing is matched by name. The consequence is that an edit
invalidates the nodes of that file, and that annotations attached to a node do
not survive a rebuild unless they can be re-bound by `(path, name)` — which is
ambiguous for same-named methods in one file. Of 1,206 annotations, 96 could not
be re-bound; they are preserved in
`bench/data/reflex/annotations-snapshot.json`.

## State at the time of writing

Measured after the last rebuild, 2026-12-11:

```
Function 1,254 · Class 182 · Variable 892 · Chunk 1,422 · Module 186 · File 177
CALLS 1,631 · CHUNK_OF 1,730 · CALLS_EXTERNAL 3,947 · SIMILAR_TO 1,737
CONTAINS 4,261 · INSTANTIATES 459 · DECLARES 323 · DECORATED_BY 222
IMPORTS 210 · RAISES 197 · INHERITS 99 · OVERRIDES 13
```

Deterministic checks: call sites inside their caller span, imports against the
AST import text, and `CHUNK_OF` inside function spans all report zero failures.
Chunk purity is 80%.

Retrieval over 100 docstring-derived questions, `voyage-4-large` at 1024
dimensions: `r@1` 0.790, `r@5` 0.970, `r@10` 1.000.

## Registry dispatch

A class that registers its subclasses in ``__init_subclass__`` and hands them
out from a factory method defeats a static call graph: the factory returns one of
N classes, and the graph records no edge from it to any of them.

`structure.py` detects the shape without relying on names: a method called
``__init_subclass__`` stores the new subclass in a class-level mapping, keyed by
an attribute that ``getattr`` reads, and a sibling method indexes that same
mapping. The mapping attribute is whatever the assignment targets — ``_registry``
is not assumed, and a differently named mapping is found the same way. It then
takes the ``INHERITS`` closure of the base and keeps the subclasses that declare
the guard attribute as a literal.

```
(impl:Class)-[:REGISTERED_IN {attribute, value}]->(base:Class)
(factory:Function)-[:DISPATCHES_TO {attribute, value, method, confidence}]->(impl:Class)
```

`confidence` is `over-approximation`, because the lookup key is a runtime
argument: any registered subclass is a candidate. For this repository that is
`ChatStreamer.create` and nine subclasses, six of which declare their own
`respond_stream`; the other three inherit it. The direct caller count for that
method is two, so the dispatch edge is the difference between "two callers" and
"two callers and six implementations behind a registry".

The registry *write* is also a subscript on the mapping, which is why the factory
is identified by a load-context read rather than by the first method that mentions
the registry.

The detector matches one shape and emits nothing for the others: registration by
decorator, by ``__subclasses__()``, or through an entry point is not recognised.
It fails closed rather than guessing.

## What was measured and rejected

- **Hybrid retrieval.** Equal-weight fusion of the vector and full-text arms
  scores 0.010 at rank 1 on both embedders tested while keeping 0.93–0.95 at
  rank 5: the correct chunk is in the fused list and something else is always
  placed above it. Full-text alone scores 0.020 at rank 10, which is chance. The
  arm is available behind `--hybrid` and is not used.
- **In-database embedding through the GenAI plugin.** Aura does not expose
  `genai.openai.baseurl`; the plugin's settings live in `genai.conf` on
  self-managed instances. Voyage therefore has to be called client-side.
- **Choosing between Voyage and OpenAI on this corpus.** A paired bootstrap over
  the same questions and chunks puts zero inside the interval at every `k`; the
  two are indistinguishable here, and 25 of 100 questions flip at rank 1. Voyage
  is canonical on external evidence, not on this measurement.

## Rebuilding

```
pyrefly check -c bench/pyrefly.toml --report-scip bench.scip
uv run --project bench python -m deepwiki_bench.reflex.build \
    --root bench --scip bench.scip --write --gds
```

`--gds` additionally runs `reflex/gds.cypher`. Each writer is runnable on its
own with the same flags; `build.py` only sequences them.

Before writing edges from an index, check that its references resolve: an index
produced from a different working directory can carry two project identities,
after which every reference looks external and the writers produce plausible but
wrong edges. `structure.py` refuses to run when the overlap drops below half.

### Committing

The commit hooks run `python scripts/deptry_check.py`, so an interpreter named
`python` has to be on `PATH`; on Windows the `py` launcher alone is not enough
and the hook fails with "program not found" before any other check runs.

A `bench.toml` at the repository root also breaks six tests: the CLI resolves
that filename against the working directory, so it shadows the configuration
files the CLI tests create in their temporary directories. Run configurations
belong inside `bench/`, where they are found when the CLI is run from there and
are invisible from the root.

## What it assumes about source shape

Two places read Python by shape rather than by a language rule, and both fail
closed:

- A method's receiver is identified by position, not by the name `self` or `cls`.
  `def __init_subclass__(subcls, **kwargs)` is legal Python; identifying the
  receiver by name would treat it as a one-parameter function and break override
  matching.
- Registry dispatch requires an `__init_subclass__` that stores the new subclass
  in a class-level mapping, a guard read through `getattr`, and a sibling method
  that indexes the same mapping. Registration by decorator, by
  `__subclasses__()`, or through an entry point produces no edges rather than a
  guess.

Everything else the writers compare against is a CPython protocol name
(`__init__`, `__init_subclass__`, `__name__`), a field of the standard `ast`
module, or a wire format from a dependency: SCIP symbol punctuation, `file:///`
URIs from LSP, and `LIST<…>` / `NOTHING` / `NULL` from Neo4j's `valueType`.

## What is next

1. **Incremental sync.** A one-line edit currently costs a full rebuild and a
   re-embedding of the corpus. Identity is path-scoped, so the blast radius is
   one file plus the edges pointing into it, which makes a diff tractable. Until
   this exists the graph is a photograph rather than a tool.
2. **Change-impact queries.** Transitive `CALLS` callers, `OVERRIDES` in
   subclasses and `RAISES` from callers together answer "what breaks if this
   signature changes", which is the thing a graph can do that search cannot.
3. **The Data API surface.** `reflex/datapi.py` generates the SDL from the live
   graph, but Aura pins the schema at creation, so `Module`, `DECLARES`,
   `OVERRIDES`, `DECORATED_BY` and `RAISES` stay unqueryable there until the
   console schema is regenerated.
4. **A lexical field worth querying.** `chunk_text_fts` indexes prose plus
   synthetic context; prose queries match the inherited `api/` fork rather than
   the code they describe. If lexical retrieval is wanted, the field is the
   thing to change, not the fusion weight.
