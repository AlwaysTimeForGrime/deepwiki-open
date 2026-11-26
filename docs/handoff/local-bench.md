# Local bench — `pplx-embed-v2-context-0.6b` calibration

**Result: directional stand-in, not a numerical one.** The local model preserves
which chunker wins, but it is 10–15 points lower in absolute recall and its
effect sizes are noisy. Use it to screen ideas; keep `voyage-context-4` for the
numbers that matter.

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
  retrieval bench. No reranker in either arm.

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

## Verdict

- **Direction preserved:** cAST beats word in both local runs (+9 points at
  12k, +4 at 16k, against +5 for context-4).
- **Absolute scores lower:** cAST is 10 points below context-4 at 12k (at the
  pre-registered tolerance) and 15 below at 16k; word is 14 below.
- **Settled operating point:** 12 chunks / 4,608 tokens. The 16/8,192 run is a
  sensitivity check, not the default.
- **Effect sizes are not trustworthy:** the weaker baseline exaggerates the
  chunking gap; graph or reranker gains measured locally will look larger than
  they would against context-4.
- **Use:** local screening and failure-mode work. **Do not use:** absolute
  quality claims, final benchmark numbers, or “model X is better” conclusions.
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
- No reranker in the local arm. The API comparison is dense-only too.
- The model is 0.6B and int8-quantized; context-4 is a much larger MoE model.
