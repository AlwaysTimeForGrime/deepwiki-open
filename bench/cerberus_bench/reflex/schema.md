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

## Invariants

- Node identity is compiler-derived: the SCIP definition decides
  `(name, path, line_number, occurrence_index)`. Nothing is name-matched.
- `CALLS` endpoints are in-repo only; anything without a definition is
  `CALLS_EXTERNAL` or absent.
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
