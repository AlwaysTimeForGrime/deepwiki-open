# Round 7 — embeddings, vector index, hybrid retrieval

**Date:** 2026-12-11
**Iteration:** 7
**Tools:** `reflex/embed.py`, `reflex/graphrag.py`

## What was built

- `Chunk.embedding` (1024-d) for all 1,331 chunks, from `context + "\n\n" + text`
  via `voyage-context-4`, grouped per file.
- `chunk_embeddings` — VECTOR index, cosine, 1024 dims.
- `chunk_text_fts` — FULLTEXT index on `[text, context]`.
- Retrieval through the official `neo4j-graphrag` retrievers with a custom
  embedder wrapper: `VectorRetriever` and `HybridRetriever`.

## Results

100 docstring-derived questions, top_k 30, chunk-overlap hit metric:

| k | vector | hybrid |
|---|---|---|
| 1 | 0.630 | **0.740** |
| 5 | 0.920 | 0.960 |
| 10 | 0.960 | 0.990 |

Paired bootstrap, 5,000 resamples:

| k | delta | 95% CI | p(delta <= 0) |
|---|---|---|---|
| 1 | **+0.110** | **[+0.040, +0.190]** | **0.002** |
| 5 | +0.040 | [-0.020, +0.100] | 0.128 |

## Verdict

**Hybrid improves top-1 retrieval; its advantage at k=5 is not established.**

The pattern is consistent with what full-text adds: lexical matches on
identifiers fix the cases where the embedding confidently returns a semantically
similar but wrong chunk. Once five results are allowed, the vector arm already
recovers the target.

## Caveats

- Hit criterion here is chunk/span overlap; the bench's `r@5` is stricter. The
  two numbers are not comparable across harnesses.
- `neo4j-graphrag` currently issues `db.index.vector.queryNodes` and
  `db.index.fulltext.queryNodes` rather than the `SEARCH` clause, so its queries
  emit deprecation warnings on 2026.11 and bypass in-index filtering.
- Full-text queries need Lucene-safe text: raw questions containing `()` or
  `${}` raise `SearchQueryParseError`. The runner strips non-word characters
  before the hybrid arm, which is itself a lossy step.

## Cost

~1,331 texts embedded once; retrieval cost per arm negligible.

## Next

- Wire `Chunk.embedding` into the bench so graph-side retrieval and bench
  retrieval share one metric.
- Test `VectorCypherRetriever` with `CHUNK_OF → Function → CALLS` expansion —
  the graph-native retrieval the current arms do not use.

---

## Correction — model sweep

The verdict above was measured on `voyage-context-4`. Re-running the same
comparison with two other embedders reverses it:

| embedder | vector r@1 | hybrid r@1 | delta r@1 | vector r@5 | hybrid r@5 |
|---|---|---|---|---|---|
| voyage-context-4 | 0.630 | 0.740 | **+0.110** (p=0.002) | 0.920 | 0.960 |
| openai text-embedding-3-large | 0.840 | 0.260 | **-0.580** (p=1.000) | 1.000 | 0.940 |
| voyage-4-large | 0.770 | 0.280 | **-0.490** (p=1.000) | 0.970 | 0.930 |

**Hybrid fusion hurts top-1 with the two stronger embedders.** The single
positive result came from the weakest one, where vector top-1 was 0.630 and the
full-text arm acted as a correction. Once the embedder reaches 0.77-0.84 at
rank 1, the full-text arm displaces correct answers.

So "hybrid improves precision at rank 1" is withdrawn. The supportable
statement is narrower: **equal-weight fusion helps only when the dense retriever
is weak at rank 1, and hurts when it is strong.** Any hybrid claim needs the
embedder named, which the earlier version of this record did not require.

Graph state after the sweep: `Chunk.embedding` is `voyage-4-large` `@1024`,
`embedding_model = 'voyage/voyage-4-large'`.
