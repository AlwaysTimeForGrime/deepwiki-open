# Findings — what survived, what died, what cannot be claimed

This page is the honest summary. Numbers are in `results.md`; method in
`method.md`.

## Established

1. **The upstream line-number bug was real.** One chunk per file reported an end
   line past EOF, and the generator copied it into citations. Fixed; 310 → 0;
   naive citation validity went 27/53 → 80/80.
2. **cAST preserves content the previous splitter lost.** In the WIP version, doc
   comments and attributes were dropped, chunk text was corrupted on non-ASCII
   files (byte offsets applied to a `str`), and line metadata was absent. The
   rewrite fixes all three.
3. **Chunking gives a small, consistent retrieval edge at fixed budget.**
   +5 to +8 points at r@5, +10 to +15 on "contains the function's opening line",
   across three embedders and two corpus sizes. CIs overlap at r@5.
4. **Reranking is the largest actionable retrieval lever.** +9 to +14 points,
   CIs excluding zero, and it reaches the r@20 ceiling. `rerank-3-lite` matches
   `rerank-3`.
5. **Once reranked, hit rate stops distinguishing the chunkers** (~1 point).
6. **Payload purity still distinguishes them.** Among hit chunks, cAST delivers
   ~69% target lines, word chunks ~46–51%.
7. **Budget dominates boundaries.** Purity swings ~24 points across 600/1,000/
   1,400 chars; boundaries swing ~19 at fixed budget. Coverage moves the other
   way: 73/84/89%.
8. **A larger candidate pool plus pointwise judging can erase the local embedder gap.**
   On the 100-question `codex-rs` benchmark, local `pplx-embed-v2-context-0.6b`
   plus Decider reached 94% r@5 / 0.882 MRR at pool 100, versus 95% / 0.898
   for context-4 plus Decider. At pool 50, the gap remained 85% versus 94%.
   This is operational comparability under a larger pool, not dense-retrieval
   equivalence. Full details are in [`decider-rerank.md`](decider-rerank.md).

## Hypotheses that died

- **"Naive wins by 20+ points."** It was three measurement faults: the answer
  span excluded the doc comment, chunk sizes differed, and the queries were
  lexically solvable (BM25 100%). After fixing all three, the sign reversed.
- **"Naive's overlap inflates recall."** Removing it moved recall by 1–3 points.
  Duplication is real but near-duplicate chunks crowd each other out.
- **"The citation advantage proves chunking quality."** It was the off-by-one
  bug in the other splitter. After the fix the gap is zero.
- **"Structure produces cleaner context" — first rejected, then confirmed.**
  The first purity metric was unconditional over the top-5, which with one
  relevant chunk cannot exceed 1/k and mostly restated recall. Conditional on
  hits, structure's ~19-point advantage appears.

## Lever ordering (magnitude of effect)

| lever | effect on retrieval | cost |
|---|---|---|
| document-contextualized embeddings | +20–25 points absolute | embedder swap, grouped pipeline |
| cross-encoder reranking | +9–14 points | one call site, $0.02/M |
| chunk budget (600 ↔ 1,400) | flat hit rate, 24-point purity/coverage trade | one constant |
| AST vs word boundaries | +5–8 points, ~19 points purity | already implemented |

The embedder dominates. Chunking is a second-order decision that matters for
what the prompt contains, not for whether the right file is found.

## Cannot be claimed

- That cAST improves retrieval **once a reranker is present** (the difference is
  inside the noise).
- That cAST improves generated prose (4 vs 3, 3 ties).
- Any absolute number as a property of the method: every result is on 100
  synthetic questions over a 310-file Rust sample.
- That results transfer to other languages: only `.rs` files are parsed
  structurally; everything else falls back to the word splitter.

## Product implications

- Ship the line-number fix unconditionally.
- `voyage-context-4` + `rerank-3-lite` is the strongest measured stack.
- **The reranker is now implemented** (`api/rag/reranker.py`, called from
  `RAG.call`). It is off by default, fails open, and is enabled with
  `DEEPWIKI_RERANK_ENABLED=1` plus `VOYAGE_API_KEY`.
- **The contextual indexer is staged but not wired**
  (`api/rag/contextual_embeddings.py`). Wiring it requires choosing a query
  embedder; until then, indexing stays on the existing embedder.
- Keep AST chunking, but justify it on payload quality (purity, exact spans),
  not on recall.
- Choose the budget by the generator's context allowance: 1,400 chars for ~89%
  coverage, 1,000 chars for ~84% coverage at ~83% purity and ~1k tokens.
- Impl-heavy modules behave like everything else: valid citations either way,
  judge indifferent. No special handling needed.
- Single-function retrieval is close to saturated. Further gains need
  relationship-aware retrieval, which the current eval cannot measure — see
  `phase2-eval.md`.
