# Results

Every number here is reproducible with the commands in `method.md`. Caches make
re-runs free unless the chunking or the query set changes.

## 1. Chunk geometry — `chat_composer.rs`, 11,678 lines

| | before (word chunker) | after (cAST) |
|---|---|---|
| chunks | 422 | 231 |
| p95 tokens | 1,766 | 613 |
| content coverage | 151% (duplicated) | 100% |
| comments kept | 1,148 / 1,498 | 1,498 / 1,498 |
| attributes kept | 236 / 251 | 251 / 251 |
| line numbers | none | exact |

The word chunker's own output was also corrupted on this file before the
rewrite: the WIP splitter sliced a decoded `str` with byte offsets, producing
fragments like `ate::key_hint;`.

## 2. Retrieval — 310 files, 100 de-leaked questions, matched chunk size

Strict definition: the retrieved chunk overlaps the function node. Opening-line:
the chunk contains the line where the function starts.

| embedder | word r@5 | cAST r@5 | word open r@5 | cAST open r@5 |
|---|---|---|---|---|
| OpenAI text-embedding-3-small, 256d | 52% | 57% | 43% | 53% |
| Voyage code-4, 1024d | 50% | 58% | 39% | 54% |
| Voyage context-4, 1024d | 75% | 80% | 63% | 76% |

Other metrics, context-4: word r@10 82%, MRR 0.667; cAST r@10 84%, MRR 0.692.
CIs at r@5 overlap in every row (±10 points at n=100, ~50% rate).

## 3. Retrieval at 4× corpus — 1,237 files

| metric | word | cAST | BM25 |
|---|---|---|---|
| r@5 strict | 38% (29–47) | 43% (34–53) | 6% |
| r@10 strict | 44% | 53% | 7% |
| r@5 opening line | 33% | 40% | — |
| r@10 opening line | 38% | 49% | — |
| MRR | 0.269 | 0.295 | 0.044 |

Absolute scores drop with more distractors; the direction does not reverse and
the r@10 gap widens. This run used OpenAI 256d, not Voyage.

## 4. Reranking — 310 files, context-4, top-20 reordered

| arm | r@5 | r@8 | r@20 ceiling | MRR | opening r@5 |
|---|---|---|---|---|---|
| AST, cosine | 80% | 84% | 90% | 0.692 | 76% |
| AST, rerank-3 | 89% (+9, CI +3..+15) | 90% | — | 0.851 | 86% |
| AST, rerank-3-lite | 90% (+10, CI +5..+16) | 90% | — | 0.849 | 86% |
| word, cosine | 75% | 81% | 89% | 0.667 | 63% |
| word, rerank-3 | 89% (+14, CI +8..+21) | 89% | — | 0.853 | 85% |
| word, rerank-3-lite | 88% (+13, CI +6..+21) | 89% | — | 0.860 | 83% |

Reranking recovers almost the whole distance to the r@20 ceiling. The chunking
difference collapses to ~1 point.

## 5. Payload purity — context-4, offline, k=5

Conditional on the retrieved set containing the target, how much of the *hit
chunk* belongs to the target function:

| arm | hits | line purity | token purity | spill |
|---|---|---|---|---|
| AST, cosine | 83 | 68.2% | 69.6% | 77.1% |
| AST, rerank-3 | 90 | 69.1% | 70.8% | 83.3% |
| AST, rerank-3-lite | 91 | 69.4% | 71.0% | 82.4% |
| word, cosine | 78 | 50.8% | 50.4% | 76.9% |
| word, rerank-3 | 92 | 46.1% | 46.0% | 89.1% |
| word, rerank-3-lite | 90 | 46.2% | 46.0% | 88.9% |

Unconditional purity at k=5 is ~16% for both and is not usable for comparison:
with one relevant chunk per query it cannot exceed 1/k and mostly restates
recall.

## 6. Budget sweep — AST, context-4, rerank-3-lite

Purity alone favours chunks that contain little of the function; coverage closes
the loop.

| budget | chunks | mean tok | purity on hits | coverage k=5 | coverage k=8 | tokens/query k=5 |
|---|---|---|---|---|---|---|
| 600 | 7,201 | 127 | 92.7% | 72.8% | 77.7% | ~635 |
| 1,000 | 4,449 | 206 | 83.0% | 84.1% | 87.1% | ~1,030 |
| 1,400 | 3,235 | 284 | 69.4% | 89.4% | 89.4% | ~1,420 |

Cosine r@5 is 84/82/80 and reranked r@5 is 88/88/90 — flat within noise. The
budget trades purity against coverage, not against hit rate.

## 7. Generated documentation — 10 modules, `gpt-5.4-mini`

| | word | cAST |
|---|---|---|
| valid citations, before line fix | 27/53 (51%) | 75/75 (100%) |
| valid citations, after line fix | 80/80 (100%) | 85/85 (100%) |
| prose preference (blind, order-swapped) | 4 | 3 (3 ties) |

Citations are checked against the real file: path exists and the line range is
within it. The pre-fix gap was the upstream off-by-one, not chunking.

### Impl-heavy spot check — 5 modules, ≥25% impl blocks

Modules where recursion splits large `impl` blocks across chunks:

| | word | cAST |
|---|---|---|
| valid citations | 59/59 | 46/46 |
| prose preference (blind, order-swapped) | 1 | 1 (3 ties) |

No regression from splitting `impl` blocks, and no measurable prose advantage
either.

## 8. Upstream bug

`LineTrackingTextSplitter` computed `end_line = start_line +
chunk.text.count("\n")`. Deterministic audit over 310 files / 4,524 chunks:

| | chunks whose end_line exceeds EOF |
|---|---|
| before | 310 (exactly one per file, the tail chunk) |
| after | 0 |

## Known measurement limits

- 100 synthetic questions; ±10 points at a ~50% hit rate.
- 310-file sample for everything except the 4× run.
- OpenAI rows are 256d, Voyage rows 1024d; cross-provider absolute numbers mix
  model quality with dimensionality.
- Files over 32K tokens are split into sub-documents for context-4 (no
  truncation on that endpoint).
