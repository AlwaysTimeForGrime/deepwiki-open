# Round 11 — writers into the package, context corrected

**Date:** 2026-12-11
**Iteration:** 11

## Moved

Every graph writer now lives in `reflex/`; `%TEMP%` holds nothing the graph
depends on.

| was | now |
|---|---|
| `build_graph.py` | `nodes.py` |
| `bench_scip_edges.py` | `calls.py` |
| `write_imports.py` | `imports.py` |
| `lsp_calls.py` | `external.py` |
| `write_chunks.py` | `chunks.py` (also links CHUNK_OF and scores purity) |
| `fill_spans.py` | `spans.py` |
| `fill_params.py` | `params.py` |
| `chunk_context.py` | `context.py` |
| `embed_voyage4.py` | `embed.py` |
| `relink_ast.cypher` | `chunks.py` |
| `gds_a..d.cypher` | `gds.cypher` |
| `scip_pb2.py` | `scip_pb2.py` |

`build.py` sequences them, and `paths.py` derives the repo from `__file__` so
the absolute paths are gone. `enrich.py` had been `exec`-ing a slice of
`build_graph.py` out of TEMP to borrow `name_of`; it imports it now.

The order is not documentation any more:

```
nodes → spans → calls → imports → enrich → external
      → chunks → params → structure → context → embed
```

`spans` before `nodes` collapses every `end_line`; `context` before `chunks`
produces an empty context. Both failures are silent, which is why they cost a
rebuild each.

## Fixed

`context.py` had `before`/`after` swapped: chunk 0 at line 1 of a file had
`before = [module_of, expr_position, name_of]` and `after = []`, so every
embedded context line named its neighbours under the opposite heading. Now:

```
chunk 0  (line 1)   before []                              after [module_of, expr_position, name_of]
chunk 2  (line 57)  before [module_of, expr_position, ...] after [main]
```

Effect on retrieval, 100 questions, voyage-4-large, 1,422 chunks:

| | before fix | after fix |
|---|---|---|
| r@1 | 0.790 | 0.790 |
| r@5 | 0.960 | **0.970** |
| r@10 | 1.000 | 1.000 |

Small, and within noise, but the stored fields are now truthful. All 1,422
chunks were re-embedded after the context changed.

## Guards

- `graphrag.py` refuses to retrieve when `Chunk.embedding_model` does not match
  `--embedder`. It fired immediately: `embed.py` had stopped writing
  `embedding_model`, so all 1,422 vectors were unattributed. Backfilled, and the
  writer sets it again.
- `--hybrid` is now opt-in. The fused arm measured 0.010 at r@1 on both
  embedders; running it by default only produced a misleading column.
- `chunks.py` reports files that have no `File` node instead of silently
  dropping their chunks.

## State

1,422 chunks, all with `voyage/voyage-4-large` vectors, 1,730 CHUNK_OF, purity
80%. Vector-only retrieval: r@1 0.790, r@5 0.970, r@10 1.000.
