# Round 9 — full rebuild from a fresh index

**Date:** 2026-12-11
**Iteration:** 9
**Trigger:** round 8 found `bench.scip` older than the working tree: 8 files absent (all
of `reflex/`) and line numbers shifted in the edited files.

## Sequence

```
pyrefly check --report-scip bench-pyrefly.scip       126 docs, 7,257 defs
pyrefly check --report-scip api-pyrefly.scip          50 docs, 2,229 defs
snapshot annotations + chunk context hashes
DETACH DELETE derived labels                          4,081 nodes
build_graph (bench, api)                              Function/Class/Variable
bench_scip_edges (bench, api)                         CALLS
write_imports (bench, api)                            IMPORTS
reflex.enrich (bench, api)                            INSTANTIATES, INHERITS
lsp_calls (bench, api)                                CALLS_EXTERNAL
write_chunks --budget 800 (bench, api)                Chunk
fill_spans · chunk_context · fill_params
reflex.structure (bench, api)                         Module, DECLARES, DECORATED_BY,
                                                      RAISES, OVERRIDES
relink_ast                                            CHUNK_OF, purity
embed (voyage-4-large, delta only)                    1,337 new/changed
GDS a–d                                               full analytics + SIMILAR_TO
reflex.verify --iter 9                                IMPORTS, CHUNK_OF
```

The index run is not slow: 1.5 s for 126 files. The expensive pass is
`lsp_calls` (one long-lived `pyrefly lsp` session, 950 + 295 functions).

## Node counts, before → after

| label | before | after |
|---|---|---|
| Function | 1,206 | 1,254 |
| Class | 181 | 182 |
| Variable | 866 | 892 |
| Chunk | 1,331 | 1,417 |
| Module | 127 | 186 |
| File | 168 | 177 |
| ExternalFunction | 343 | 334 |
| ExternalClass | 27 | 40 |

`ExternalFunction` fell while the corpus grew, because decorator targets now
merge on `qualified_name` instead of short name.

## Edge counts after

| edge | count |
|---|---|
| CONTAINS | 4,261 |
| CALLS_EXTERNAL | 3,947 |
| SIMILAR_TO | 1,737 |
| CHUNK_OF | 1,710 |
| CALLS | 1,631 |
| INSTANTIATES | 459 |
| DECLARES | 323 |
| DECORATED_BY | 222 |
| IMPORTS | 210 |
| RAISES | 197 |
| INHERITS | 99 |
| OVERRIDES | 13 |

## Verification

| check | result |
|---|---|
| CALLS call site inside caller span | 0 violations of 1,631 |
| IMPORTS against AST import text | 0 failures of 210 |
| CHUNK_OF fully inside function spans | 0 failures of 1,710 |
| chained names left (`outer().inner`) | 0 |
| duplicate `(path, line_number)` functions | 0 |
| functions missing `end_line` / `arity` / `signature` | 0 / 0 / 0 |
| chunks missing embedding | 0 of 1,417 |
| chunks with no enclosing function | 176 of 1,417 (module-level code) |
| owners missing from graph (structure pass) | 0 |
| vector / full-text index state | ONLINE / ONLINE |

Chunk purity after relink: 80%. Call graph: 312 components, one 2-node SCC.

## What did not survive, and why

- **96 annotations of 1,206** could not be re-attached. Annotations were keyed by
  node identity `(path, name, line_number)`; a rebuild re-derives lines, so the
  only stable key left is `(path, name)`, which is ambiguous for methods with the
  same name in one file (`__init__` in three classes). They stay in
  `annotations-snapshot.json`. 1,110 re-bound on unique keys.

That is the cost of identity being compiler-derived: there is no durable handle
that survives a re-index except `(path, name)`, and that is not an identity.

## Observation

`write_chunks` reads files from disk but attaches chunks with
`MATCH (f:File {path})`, so any file absent from the index is silently
un-chunked rather than reported. That is how `reflex/` stayed invisible: the
chunk writer was happy to skip 8 files. It should count skips.

## Next

- GraphQL Data API: the console schema is still the pre-round-8 shape, so
  `Module`, `DECLARES`, `OVERRIDES`, `DECORATED_BY` and `RAISES` are not
  queryable there until it is regenerated.
- `reflex/verify.py` uses `ID(r)`; use `elementId(r)` before the next release.

---

## Addendum — the Data API regeneration found three defects

Regenerating the SDL from the live graph (`reflex/datapi.py`) is what exposed
them, which is the argument for generating it rather than pasting it by hand.

**1. `chunk_context` depends on `CHUNK_OF` and ran before the linker.** Every
chunk got an empty `defines`, `uses`, `before_names` and `after_names`, and
`context` was nothing but `# <path>` plus, sometimes, a class scope. The
embeddings built on that text were embedding a file path.

Correct order: `write_chunks` → `relink_ast` (CHUNK_OF) → `chunk_context` →
embed. Re-run in that order:

| field | before | after |
|---|---|---|
| chunks with `defines` | 0 / 1,406 | 682 |
| chunks with `uses` | 0 / 1,406 | 562 |
| chunks with sibling names | 0 / 1,406 | 1,299 |
| chunks with scope | 114 | 737 |

All 1,406 chunks were re-embedded after the context changed.

**2. The chunk writer dropped files silently.** `write_chunks` chunked every
`*.py` on disk but attached chunks with `MATCH (f:File {path})`, so a file absent
from the index produced chunks that vanished at write time. It now reports
`WARNING n files have no File node and are not chunked` — and immediately caught
`reflex/datapi.py`, created minutes after the index was built.

**3. `datapi.py` itself.** New in this round: reads labels, scalar types,
nullability and relationships from the live graph and emits the console's own
SDL shape, so `Module`, `DECLARES`, `OVERRIDES`, `DECORATED_BY` and `RAISES` are
in `datapi.graphql` instead of missing. Two things it had to get right: Neo4j
reports `LIST<NOTHING>` for a list that is empty on every node (no element type
to infer), and `LIST<STRING NOT NULL> NOT NULL` carries nullability at both
levels. Properties that are empty everywhere are omitted and reported, because a
field that can only ever return `[]` is worse than an absent one.

`datapi.graphql` is now 32 types and parses under `graphql-core`; the console
still has to be told, because Aura pins the schema at creation.

`verify.py`: `ID(r)` → `elementId(r)`, and an unused local that ruff flagged.

---

## Addendum 2 — the index can be silently inconsistent, and the writer order matters

**`pyrefly check --report-scip` is not reproducible from a different cwd.** A
second run over the same tree produced an index where definitions were under
project `deepwiki-bench 0.1.0` and references under `bench .` with a
directory-prefixed module path (`bench.deepwiki_bench.providers.base`). The two
halves never match, so every reference looks external:

| pass | consistent index | inconsistent index |
|---|---|---|
| CALLS candidates written | 1,808 | **0** |
| INSTANTIATES candidates | 414 | **0** |
| DECORATED_BY | 160 + 62 | 235 |
| RAISES | 144 + 53 | 235 |

Nothing errors. The edges that do get written are plausible and wrong — mostly
external nodes that should have been in-repo. The tell is
`len(refs ∩ defs) / len(refs)`: 3,222/4,042 when consistent, near zero when not.

`structure.py` now refuses to run when that ratio drops below half, and prints
the fix (`-c <pyrefly.toml>`). The benchmark is: always pass `-c` explicitly,
and check the ratio before trusting any edge written from an index.

**`build_graph` overwrites `end_line`.** It sets it from the SCIP definition
range, which covers only the name, so every function collapses to one line. Run
after `fill_spans`, it silently undoes it:

| | after `fill_spans` | after `build_graph` |
|---|---|---|
| CHUNK_OF | 1,710 | 1,236 |
| purity | 80% | 54% |
| DECLARES | 323 | 139 |

Order is therefore fixed: `build_graph` → edges → `fill_spans` → `relink` →
`chunk_context` → embed. Any pass that writes `end_line` after the writers
that read spans has to be re-run to the end of the chain.

Both of these were found by measuring a number that suddenly looked wrong
(purity 80 → 54, DECLARES 323 → 139), not by reading the code.

**Since then the writers live in this package.** `build.py` sequences
`nodes → spans → calls → imports → enrich → external → chunks → params →
structure → context → embed`, so the order is code rather than a paragraph in a
round record, and every step is still runnable on its own. The snapshots that
only existed under `%TEMP%` are in `bench/data/reflex/`.
