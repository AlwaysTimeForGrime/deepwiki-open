# Local bench — `pplx-embed-v2-context-0.6b` calibration

**Result: directional stand-in dense; reranked parity on this bench.** Dense-only,
the local model preserves which chunker wins but is 10–15 points lower in
absolute recall. With `pplx-decider-v1.3` pointwise over top-100 it reaches 94%
r@5 vs 95% for context-4 (difference 95% CI −3..+5): no detectable difference,
at twice the candidate count (top-100 vs top-50). Use the dense local arm to
screen ideas and the reranked local pipeline for cheap end-to-end screening;
keep context-4 for dense absolute numbers.

## Settled interface facts

Do not relitigate these:

- **Checkpoint:** `perplexity-ai/pplx-embed-v2-context-0.6b`, architecture
  `pplx_contextual_qwen3_5` (v2). There is no v1 in this bench.
- **Methods:** `model.encode(documents, task="document",
  normalize_embeddings=True, batch_size=1)` for documents, and
  `model.encode_queries([[query]], normalize_embeddings=True)` for queries.
  There is **no `encode_documents` method**; calling it is an error.
- **Document shape:** a nested list of ordered, non-overlapping chunks:
  `[[chunk_1, chunk_2, ...], ...]`. The HTTP server accepts that shape.
- **Dimensions:** fixed **1024**. `output_dimension` must be 1024 or omitted;
  512 and 2048 are not supported by this checkpoint, and the server returns 400.
- **Output:** int8-quantized vectors, normalized to unit length when
  `normalize_embeddings=True`; compare with cosine/dot.
- **Loading:** `transformers>=5.4.0`, `trust_remote_code=True`, local snapshot,
  `device_map="cuda"`, `low_cpu_mem_usage=True`, FP16, eager. Preload the
  tokenizer and assign `model._tokenizer`; the lazy property fails under
  Transformers 5.24.
- **Kernels:** reference PyTorch only. Do not install `flash-linear-attention`
  (Triton requires compute 7.0+) or `causal_conv1d` on sm_61.
- **HTTP:** `POST /v1/contextualizedembeddings` (grouped chunks, Voyage-shaped),
  `POST /v1/embeddings` (flat OpenAI-shaped, each input its own document),
  `GET /health`, `GET /debug/memory`.
- **Operating point:** **12 chunks / 4,608 tokens** per document part. The
  server splits larger documents into consecutive parts; a single chunk over
  the token cap is rejected, not truncated. The config advertises 262,144
  positions, but that is not the operating budget.
- `local_files_only=True` is optional: the model loads from a local path and
  the tokenizer is preloaded, so it does not change results.

## Setup

- GTX 1080 Ti (11 GB), i7-8700K, 16 GB RAM, Windows.
- `torch 2.7.1+cu126`, Python 3.13, compute capability 6.1.
- `perplexity-ai/pplx-embed-v2-context-0.6b`, then `serve_pplx.py` over HTTP
  (`/v1/contextualizedembeddings`, 1024-d, int8-quantized normalized vectors).
- Same 310-file `codex-rs` corpus and 100 de-leaked questions as the Phase 1
  retrieval bench. The dense calibration has no reranker; the Decider section
  adds one as a separate stage.

## Memory fix

The first server run hit **10.7 GB dedicated + 1.6 GB shared memory** and
eventually died. The cause was an unsplit 52-chunk document in one eager forward
pass, plus PyTorch's caching allocator retaining reserved blocks. The fix:

- `device_map="cuda"` + `low_cpu_mem_usage=True` (host RSS 0.85 GB at idle
  instead of ~3 GB).
- Consecutive documents split at **12 chunks or 4,608 tokens**; a single chunk
  over the token cap is rejected, not truncated.
- `torch.cuda.empty_cache()` after each document and each request.
- `PYTORCH_CUDA_ALLOC_CONF=max_split_size_mb:128` on Windows.
- NaN/Inf guard; `/debug/memory` returns RSS, CUDA allocated/reserved/peak.

52-chunk document at the settled 12/4,608 point: **2.8 s**, peak **2.51 GB**,
RSS **1.37 GB**, reserved back to ~1.25 GB. Idle is ~1.2 GB VRAM / 0.85 GB RSS.

## Retrieval calibration

Strict r@5; 310 files, 100 questions. Context-4 rows are the cached Phase 1
numbers from `results.md`.

| configuration | chunker | r@5 | r@10 | r@20 | MRR |
|---|---|---|---|---|---|
| `voyage-context-4` | word | 75% | 82% | 89% | 0.667 |
| `voyage-context-4` | cAST | 80% | 84% | 90% | 0.692 |
| pplx 12/4,608 (settled) | word | 61% | 68% | 76% | 0.421 |
| pplx 12/4,608 (settled) | cAST | 70% | 76% | 83% | 0.511 |
| pplx 16/8,192 (sensitivity) | word | 61% | 68% | — | 0.421 |
| pplx 16/8,192 (sensitivity) | cAST | 65% | 73% | — | 0.492 |

r@5 intervals at n=100: pplx 12k cAST 61–79, word 52–71; pplx 16k cAST 56–74,
word 52–71. The 12k vs 16k difference is inside the ±10-point noise. The
16/8,192 row is a sensitivity check, not a second operating point.

Controls (both local configurations): BM25 strict r@5 **10%**, shuffled **1%**.
Those match the API run; the harness is not broken.

## Decider reranker (API)

The dense table above is the embedding-only comparison. This section adds
`pplx-decider-v1.3` as a pointwise second stage: retrieve top-K by cosine, score
each query/chunk pair independently with one `noul` question, and rank by
P(relevant). The embedder, chunker, and local operating point do not change.

Same 310 files and 100 questions. Strict r@5. "Pool" is the number of cosine
candidates sent to the reranker; the ceiling is the fraction of queries whose
target is inside that pool.

| pipeline | pool | r@5 | r@8 | r@20 | MRR |
|---|---:|---:|---:|---:|---:|
| pplx dense | all | 70% | 73% | 83% | 0.511 |
| pplx + Decider | 50 | 85% | 85% | 85% | 0.803 |
| pplx + Decider | 100 | 94% | 94% | 94% | 0.882 |
| context-4 dense | all | 80% | 84% | 90% | 0.692 |
| context-4 + Decider | 50 | 94% | 94% | 94% | 0.886 |
| context-4 + Decider | 100 | 95% | 96% | 96% | 0.898 |

- Both arms saturate their pool. The pplx top-50 ceiling is 85%, top-100 94%;
  context-4 is 94% and 96%. The reranker promotes every pplx hit in the pool
  into the top 5.
- Dense gap 10 points (70 vs 80, p=0.064). Top-50 gap 9 points (85 vs 94,
  p=0.023). Top-100 gap 1 point r@5 (94 vs 95, 95% CI −3..+5, p=1.0) and
  2 points r@8 (94 vs 96, p=0.69).
- On this bench the local embedder's deficit is recoverable candidates in ranks
  51–100, not ranking quality. At equal candidate budgets the dense difference
  remains; the local pipeline needs top-100 to match context-4 at top-100.

### Packed candidate groups

Pointwise is 100 HTTP calls per query. A packed request puts 25 numbered chunks
in one string `state` and asks 25 `noul` questions (`chunk_01` ... `chunk_25`)
in one POST. 100 queries × 4 groups = 400 requests.

| mode | r@5 | r@8 | r@20 | MRR | tokens / 100q | cost / 100q |
|---|---:|---:|---:|---:|---:|---:|
| pointwise top-100 | 94% | 94% | 94% | 0.882 | 4.91M | $0.098 |
| packed 4×25, raw | 93% | 93% | 94% | 0.864 | 4.14M | $0.083 |
| packed 4×25, z-scored per group | 65% | 84% | 93% | 0.324 | — | — |

- Packed raw loses 1 point r@5 (94 → 93, 95% CI −3..0, p=1.0) and 0.018 MRR.
  No detectable difference on r@5; one query loses the target.
- Top-5 membership is less stable: mean overlap with pointwise 64.8%, full 5/5
  on 10/100 queries, Spearman 0.737 mean / 0.366 min. The target usually
  survives; the surrounding distractors change. Use pointwise when the agent
  consumes the whole top-5; packed when request latency dominates.
- **Do not z-score per group.** Raw P(yes) is cross-group comparable; forcing
  each group to mean 0 / sd 1 destroys between-group calibration and drops
  r@5 to 65%.
- Latency: 0.77 s per group mean, 0.86 s p95, four groups per query with
  concurrency. The "<0.6 s" figure is the rate-limit floor for four calls, not
  the observed model latency.
- Cost: $0.083 per 100 queries packed vs $0.098 pointwise. The win is HTTP
  calls (4 vs 100) and latency; tokens are 4.14M vs 4.91M, not 25× lower.

### Reranker caveats

- The model card's default `separate` mode runs each question in its own
  sequence; the cheaper `isolated` layout reads the state once and differs on
  1.5–2.2% of top answers. The hosted grouped API is documented the same way
  (one pass, state billed once, questions do not see each other), consistent
  with the isolated layout. Our 1-point r@5 loss is consistent with that scale.
- `locate` can be mixed with decision questions, but it requires a **string**
  `state`; the pointwise path uses an object, so locate cannot be added there
  without changing the state shape. The packed path uses a string, but its
  ~10K-token state is above the 8K training range, and the model card says
  mixed locate/decision requests use separate forward passes per type. Locate
  is not part of the measured retrieval path. API reference:
  <https://docs.perplexity.ai/api-reference/decisions-post>
- Prices are as of 2026-11-26: `pplx-decider-v1.3` $0.02/M input, output free,
  no per-request fee. A fresh pointwise top-100 run is $0.098 per 100 queries.
  Actual spend for the experiment was about **$0.28**, because the top-100
  runs reused the top-50 scores already paid for.

## Verdict

- **Direction preserved:** cAST beats word in both local runs (+9 points at
  12k, +4 at 16k, against +5 for context-4).
- **Absolute scores lower:** cAST is 10 points below context-4 at 12k (at the
  pre-registered tolerance) and 15 below at 16k; word is 14 below.
- **Settled operating point:** 12 chunks / 4,608 tokens. The 16/8,192 run is a
  sensitivity check, not the default.
- **Reranked parity, with a catch:** pointwise Decider over top-100 puts pplx
  at 94% and context-4 at 95% r@5 (difference CI −3..+5, p=1.0). The local
  pipeline needs twice the candidates (top-100 vs top-50); packed 4×25 groups
  give 93% at four calls per query.
- **Effect sizes are not trustworthy:** the weaker baseline exaggerates the
  chunking gap; graph or reranker gains measured locally will look larger than
  they would against context-4.
- **Use:** dense local screening and failure-mode work; the reranked local
  pipeline for cheap end-to-end screening. **Do not use:** dense absolute
  quality claims, final benchmark numbers, or “model X is better” conclusions.
  Reranked numbers are valid only with the same Decider prompt, mode, and
  candidate budget.
- **No 9B.** The 16 GB host RAM cannot load the 33 GB F32 checkpoint, and the
  4-bit Pascal path is unproven.

## Reproduction

Server (on the GPU box):

```powershell
$env:PPLX_MODEL = "C:\Users\ub\.cache\huggingface\models\perplexity-ai\pplx-embed-v2-context-0.6b"
uv run python serve_pplx.py
```

Client:

```powershell
$env:PPLX_CONTEXT_URL = "http://build.internal:8000/v1/contextualizedembeddings"
api\.venv\Scripts\python.exe scripts\eval_retrieval.py C:\Projects\codex\codex-rs `
  --stride 20 --queries 100 --budget 1400 `
  --provider voyage-context --voyage-model pplx-embed-v2-context-0.6b `
  --voyage-dimensions 1024 --questions scripts\.cache\questions.json
```

### Decider reranker

`PERPLEXITY_API_KEY` must be exported in the environment or placed in the
`.env` at the repository root from which the script is being run. A worktree
needs its own `.env` or an exported key; the evaluator does not read a sibling
checkout's credentials.

```powershell
# pointwise, top-100
api\.venv\Scripts\python.exe scripts\eval_decider_rerank.py --arm pplx --topk 100 --live --reuse-legacy-cache

# packed, four groups of 25
api\.venv\Scripts\python.exe scripts\eval_decider_packed.py --arm pplx `
  --topk 100 --group-size 25 --live --reuse-legacy-cache
```

Both scripts resume from their own score files under `scripts\.cache`. Use
`--arm context4` for the reference arm. Pointwise and packed caches are
separate, and packed evaluation requires the matching pointwise cache as a
comparison source. New API requests are disabled unless `--live` is supplied.
Pre-`run_id` caches can be migrated explicitly with
`--reuse-legacy-cache`; the evaluator copies them into the new run-specific
path, marks the migration as unverified, and writes any new scores only to the
new path. After migration, omit that flag on normal cache-only runs.

### Cost preflight

`scripts/cost.py` holds the price registry (`PRICING_AS_OF` = 2026-11-26) and
quotes a run before it starts. All three eval scripts accept `--quote` and
`--max-cost`:

```powershell
# Decider pointwise
api\.venv\Scripts\python.exe scripts\eval_decider_rerank.py --arm pplx `
  --topk 100 --quote

# packed Decider
api\.venv\Scripts\python.exe scripts\eval_decider_packed.py --arm pplx `
  --topk 100 --group-size 25 --quote

# embedding run (local pplx; set PPLX_CONTEXT_URL first)
api\.venv\Scripts\python.exe scripts\eval_retrieval.py C:\Projects\codex\codex-rs `
  --stride 20 --queries 100 --budget 1400 `
  --provider voyage-context --voyage-model pplx-embed-v2-context-0.6b `
  --voyage-dimensions 1024 --questions scripts\.cache\questions.json --quote
```

`--max-cost` refuses to start when the combined upper bound is over budget.
The quote counts only uncached units: Decider pairs, packed groups, or
embedding texts. Decider tokens use `3.6` chars/token pointwise and `4.0`
packed; embeddings use the project's cl100k tokenizer. Every quote adds a 10%
upper bound. After a run each script prints quoted vs actual.

For embeddings the caches are all-or-nothing per text set, so a cached corpus
shows `0 new` and `$0`; a fresh budget shows the full corpus. Queries are
counted once across the two chunker variants. Voyage's 200M free tokens are
noted but not subtracted; the quote is list price.

Standalone:

```powershell
api\.venv\Scripts\python.exe scripts\cost.py --list
api\.venv\Scripts\python.exe scripts\cost.py --provider voyage `
  --model voyage-context-4 --requests 1 --input-tokens 1000000
```

Prices come from the provider pages; an unknown model raises instead of
guessing. Add new models to `PRICING` in `scripts/cost.py` and update
`PRICING_AS_OF`.

The settled server defaults are **12 chunks / 4,608 tokens**; a plain restart
uses them. To reproduce the 16/8,192 sensitivity check, set
`PPLX_MAX_CHUNKS=16` and `PPLX_MAX_TOKENS=8192`, and use `--voyage-model
"pplx-embed-v2-context-0.6b@16k"` so those vectors get their own cache
namespace. Without a distinct label, a rerun reuses the previous vectors even if
the server's split cap changed.

## Limits

- One repository, 100 synthetic questions, ±10 points at ~50% rate.
- The server's per-document split loses context across part boundaries; larger
  files are affected most.
- The dense calibration has no reranker. The Decider section is a separate
  reranked pipeline; do not compare its rows to the dense rows as if only the
  embedder changed.
- Packed 4×25 preserves the target rank but changes the surrounding top-5
  (64.8% overlap); pointwise is safer when the agent consumes the whole top-5.
- The model card's 1.5–2.2% figure is a top-answer difference between
  `separate` and `isolated`, not a guarantee that packed ranking matches
  pointwise.
- The model is 0.6B and int8-quantized; context-4 is a much larger MoE model.
