# Graph schema

Source of truth for indexes: `schema.cypher`. This page describes the shape the
writers produce, as measured from the live database on 2026-12-11.

## Nodes

`*` marks identity. All nodes carry absolute `path` in POSIX form and, except
external labels, `relative_path`.

```cypher
(:Repository { path*, name, is_dependency })

(:File {
  path*, relative_path, name, language, is_dependency })

(:Function {
  name*, path*, line_number*, occurrence_index*,
  relative_path, end_line, lang, is_dependency,
  signature, docstring,                      // from ast
  params, arity,                             // positional names minus the receiver
  signature_inferred, docstring_inferred,    // from pyrefly hover
  reflex_role, reflex_purpose,               // round 1 annotations
  reflex_iter, reflex_model, reflex_prompt_sha,
  // derived (GDS)
  pagerank, articleRank, betweenness, closeness, eigenvector,
  inDegree, outDegree, component, louvain, leiden, scc,
  triangles, clustering, core, isArticulation, isBridge, bridgeCut,
  graphEmbedding,   // FastRP, 1024-d
  node2vec })       // node2vec, 128-d

(:Class {
  name*, path*, line_number*, occurrence_index*,
  relative_path, end_line, lang, is_dependency })

(:Variable {
  name*, path*, line_number*, occurrence_index*,
  relative_path, end_line, lang, is_dependency })

(:Chunk {
  path*, chunk_index*,
  relative_path, start_line, end_line, text, variant, budget_unit,
  context, contextual_text, defines, uses, scope,
  before_names, after_names,
  purity, function_lines,      // fraction of lines inside >=1 Function (coverage,
                               // not single-function purity; capped at 1.0)
  embedding,               // voyage-4-large, 1024-d
  embedding_model })

(:ExternalFunction { qualified_name*, name, module, uri, lang })

(:ExternalClass { name* })

(:Module {
  name*,                    // dotted, from the file's position under its import root
  is_package,               // the file is __init__.py
  importable })             // every dotted segment is an identifier
```

## Relationships

```
(Repository)-[:CONTAINS]->(File)
(File)-[:CONTAINS]->(Function|Class|Variable|Chunk)
(File)-[:IMPORTS]->(File)                 direct imports, AST-resolved
(Function)-[:CALLS]->(Function)           line_number, source, resolution_tier, confidence_label
(Function)-[:CALLS_EXTERNAL]->(ExternalFunction)   line_number, source
(Function)-[:INSTANTIATES]->(Class)       line_number, source
(Class)-[:INHERITS]->(Class|ExternalClass)         source
(Chunk)-[:CHUNK_OF]->(Function)           overlap_lines, reflex_verified, reflex_method, reflex_iter
(Function)-[:SIMILAR_TO]-(Function)       score (undirected, nodeSimilarity)
(Module)-[:CONTAINS]->(File)              module owns its file
(Module)-[:CONTAINS]->(Module)            package owns its submodules
(Class)-[:DECLARES]->(Function)           structural membership, from spans
(Function|Class)-[:DECORATED_BY]->(Function|Class|ExternalFunction)   count, lines
(Function)-[:RAISES]->(Class|ExternalClass)                          count, lines
(Function)-[:OVERRIDES]->(Function)       inherited declaration with matching signature
(Class)-[:REGISTERED_IN]->(Class)         self-registration: attribute, value, registry
(Function)-[:DISPATCHES_TO]->(Class)      registry lookup: attribute, value, registry,
                                          method, confidence
```

`CONTAINS` therefore answers two questions with one edge type: physical layout
(`File` → code) and package layout (`Module` → files and submodules). A function
is contained by its file, and *declared by* its class — not the other way round.

## Provenance

Every derived edge carries `source`:

```
pyrefly-scip+ast     CALLS, INSTANTIATES
pyrefly-scip+ast     DECORATED_BY, RAISES
pyrefly-lsp-call-hierarchy   CALLS_EXTERNAL
pyrefly-scip         INHERITS
ast-imports          IMPORTS
ast-span             DECLARES, OVERRIDES
ast+inherits         REGISTERED_IN, DISPATCHES_TO
import-root          CONTAINS (Module → File|Module)
```

Verification flags where a check has run: `reflex_verified`, `reflex_method`
(`span`, `ast-import`), `reflex_iter`.

## Indexes and constraints

```cypher
// identity
Function (name, path, line_number, occurrence_index)  UNIQUE
Class    (name, path, line_number, occurrence_index)  UNIQUE
Variable (name, path, line_number, occurrence_index)  UNIQUE
File     (path)                                       UNIQUE
Repository (path)                                     UNIQUE
Chunk    (path, chunk_index)                          UNIQUE
ExternalFunction (qualified_name)                     UNIQUE
ExternalClass    (name)                               UNIQUE
Module           (name)                               UNIQUE

// access paths used by writers and readers
Function (path, line_number)   RANGE
Class    (path, line_number)   RANGE
Chunk    (path, start_line)    RANGE

// retrieval
Chunk (embedding)               VECTOR, cosine, 1024  -- chunk_embeddings
Chunk (text, context)           FULLTEXT              -- chunk_text_fts

// inherited, still present
Function (name, path)          RANGE
Class    (name, path)          RANGE
Function (lang) / Class (lang) RANGE
```

## Predicate semantics

Each relationship type is a typed predicate with a declared contract. Domain
and range are enforced by the writers' `MATCH`/`MERGE` patterns; the table below
is the declaration of what they *may* produce. `transitivity`/`symmetry` are
listed only where they carry meaning — every type here is directional and
non-transitive except `CONTAINS` (transitive over `Module`/`File` nesting).

| Predicate | Domain → Range | Provenance (`source`) | Tier |
| --- | --- | --- | --- |
| `CONTAINS` | Repository→File; File→Function\|Class\|Variable\|Chunk; Module→File\|Module; Class\|Function→Function\|Class (def-in-def) | structural + ast | 0–1 |
| `IMPORTS` | File→File (direct only, not closure) | ast-imports | 1 |
| `CALLS` | Function→Function | pyrefly-scip+ast | 1 |
| `CALLS_EXTERNAL` | Function→ExternalFunction | pyrefly-scip-external / pyrefly-lsp-call-hierarchy | 1–2 |
| `REFERENCES` | Function→Function\|Class\|Variable | pyrefly-scip+ast | 1 |
| `REFERENCES_EXTERNAL` | Function→ExternalFunction\|ExternalClass | pyrefly-scip-external | 1 |
| `INSTANTIATES` | Function\|Class→Class | pyrefly-scip+ast | 1 |
| `INHERITS` | Class→Class\|ExternalClass | pyrefly-scip | 1 |
| `DECLARES` | Class→Function (methods only; closures excluded) | ast-span | 1 |
| `DECORATED_BY` | Function\|Class→Function\|Class\|ExternalFunction | pyrefly-scip+ast | 1 |
| `RAISES` | Function→Class\|ExternalClass | pyrefly-scip+ast | 1 |
| `OVERRIDES` | Function→Function | ast-span + signature match | 1 |
| `CHUNK_OF` | Chunk→Function\|Class\|Variable | cAST span overlap | 1 |
| `REGISTERED_IN` | Class→Class (self-registration) | ast+inherits | 2 |
| `DISPATCHES_TO` | Function→Class (registry lookup) | ast+inherits | 2 |
| `SIMILAR_TO` | Function—Function (undirected, GDS nodeSimilarity) | gds | 3 |
| `CALLS_RUNTIME` | Function→Function | sys.monitoring trace | 4 |
| `EVAL_TYPE` | Function\|ExternalFunction\|ExternalClass→Class\|ExternalClass | return-annotation | 1 |

Provenance tiers: **0** structural containment, **1** static resolution
(SCIP/AST), **2** heuristic or cross-boundary resolution (LSP, registry
patterns — `confidence` may be `over-approximation`), **3** computed similarity
(not a fact about the code; a measurement), **4** runtime evidence
(`runtime_sig` import introspection, `trace` sys.monitoring call edges —
ground truth for what executed, blind to what didn't).

The same contract is stored in the relate database's ontology
(`reflex/ontology.yaml` → `db.ontology.set`), so agents querying the graph can
read permitted domain/range before writing Cypher.

`EVAL_TYPE` edges carry `type_role`: `direct` (the annotation *is* the type),
`union` (member of `X | Y` / `Optional` / `Union`), or `type_arg` (element or
parameter type inside a generic — `-> list[Foo]` does not mean the function
returns a `Foo`). Query `type_role = 'direct'` when the claim is "returns T".

Runtime evidence is per-run: each applied trace or signature artifact becomes
its own `ReflexEvidence` node (digest-keyed) and its edges are keyed by that
evidence ID, so observations from different workloads coexist on one
revision. `ReflexRevision.runtime_status` is revision-level and
last-write-wins — it reports the most recently applied trace artifact, which
for mixed runs (a clean run plus a partial or failed one) can differ from any
individual run's outcome. The per-run truth is each `ReflexEvidence` node's
`runtime_status` and `unresolved_count`.

## Invariants

- Node identity is compiler-derived: the SCIP definition decides
  `(name, path, line_number, occurrence_index)`. Nothing is name-matched.
- `CALLS` endpoints are in-repo only; anything without a definition is
  `CALLS_EXTERNAL` or absent.
- `CALLS_EXTERNAL` may store **two parallel edges for one call site** — one
  per writer (`pyrefly-scip-external`, `pyrefly-lsp-call-hierarchy`). `source`
  is part of the edge identity, so both observations survive independently;
  they still describe ONE dependency. The dedup key for "one dependency" is
  the full tuple **(caller, callee, line_number, call_col)** — grouping by
  position alone would collapse distinct calls on the same line, and if the
  two writers resolve different targets at the same site both candidates
  stay visible for review. Counting or blast-radius queries group by that
  tuple and collect the sources as evidence:

  ```cypher
  MATCH (f:Function)-[r:CALLS_EXTERNAL]->(e:ExternalFunction)
  WITH f, e, r.line_number AS line, r.call_col AS col,
       collect(DISTINCT r.source) AS sources
  RETURN f.name AS caller, e.qualified_name AS callee, line, col, sources
  ```

- `REFERENCES`/`REFERENCES_EXTERNAL` cover non-call occurrences only — call
  sites belong to `CALLS`/`CALLS_EXTERNAL`. Module- and class-level
  occurrences are out of scope (IMPORTS/DECLARES/INHERITS own those). The
  separate `scip_relate.py` loader emits `FILE_REFERENCES` instead —
  file-scoped and inclusive of call sites — so the predicate name never
  means two things.
- `IMPORTS` is direct import, not dependency closure.
- `CHUNK_OF` is span overlap, not sole attribution (24% of chunks cover more
  than one function at budget 800).
- `DECLARES` is span containment by the innermost class, excluding functions
  nested inside another function (those are closures, not methods).
- `DECORATED_BY` and `RAISES` merge external targets on `qualified_name` when
  the SCIP symbol yields one, so two `get` decorators from different modules do
  not collapse into one node. `ExternalClass` has only a short name, because
  `INHERITS` created those nodes before SCIP qualified names were available; a
  raised `x.Error` and an inherited `y.Error` would still merge.
- `REGISTERED_IN` and `DISPATCHES_TO` are derived from the self-registration shape
  and the `INHERITS` closure. `confidence` is `over-approximation`: the lookup
  key is a runtime argument, so any registered subclass is a candidate.
- `RAISES` counts sites: one edge per (function, exception) with `count` and the
  list of `lines`.
- Annotations never create, remove, or retarget edges.
- Line numbers are snapshot-bound; editing a file invalidates its nodes until a
  rebuild.
