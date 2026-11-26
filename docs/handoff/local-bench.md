# Local bench — `pplx-embed-v2-context-0.6b` calibration

**Result: directional stand-in, not a numerical one.** The local model preserves
which chunker wins, but it is 10–15 points lower in absolute recall and its
effect sizes are noisy. Use it to screen ideas; keep `voyage-context-4` for the
numbers that matter.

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
- Consecutive documents split at **16 chunks or 8,192 tokens**; a single chunk
  over the token cap is rejected, not truncated.
- `torch.cuda.empty_cache()` after each document and each request.
- `PYTORCH_CUDA_ALLOC_CONF=max_split_size_mb:128` on Windows.
- NaN/Inf guard; `/debug/memory` returns RSS, CUDA allocated/reserved/peak.

52-chunk document: **3.05 s**, peak **3.37 GB**, RSS **1.37 GB**, reserved back
to ~1.25 GB. Idle is ~1.2 GB VRAM / 0.85 GB RSS.

## Retrieval calibration

Strict r@5; 310 files, 100 questions. Context-4 rows are the cached Phase 1
numbers from `results.md`.

| configuration | chunker | r@5 | r@10 | r@20 | MRR |
|---|---|---|---|---|---|
| `voyage-context-4` | word | 75% | 82% | 89% | 0.667 |
| `voyage-context-4` | cAST | 80% | 84% | 90% | 0.692 |
| pplx 12 chunks / 4,608 tok | word | 61% | 68% | 76% | 0.421 |
| pplx 12 chunks / 4,608 tok | cAST | 70% | 76% | 83% | 0.511 |
| pplx 16 chunks / 8,192 tok | word | 61% | 68% | — | 0.421 |
| pplx 16 chunks / 8,192 tok | cAST | 65% | 73% | — | 0.492 |

r@5 intervals at n=100: pplx 12k cAST 61–79, word 52–71; pplx 16k cAST 56–74,
word 52–71. The 12k vs 16k difference is inside the ±10-point noise.

Controls (both local configurations): BM25 strict r@5 **10%**, shuffled **1%**.
Those match the API run; the harness is not broken.

## Verdict

- **Direction preserved:** cAST beats word in both local runs (+9 points at
  12k, +4 at 16k, against +5 for context-4).
- **Absolute scores lower:** cAST is 10 points below context-4 at 12k (at the
  pre-registered tolerance) and 15 below at 16k; word is 14 below.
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

The client cache key includes a model suffix; use `--voyage-model
"pplx-embed-v2-context-0.6b@16k"` to keep a second context-cap run in its own
namespace. Without a distinct label, a rerun reuses the previous vectors even if
the server's split cap changed.

Current server defaults are 16 chunks / 8,192 tokens. Set
`PPLX_MAX_CHUNKS` / `PPLX_MAX_TOKENS` to 12 / 4,608 for the lower-memory,
slightly-higher-absolute configuration.

## Limits

- One repository, 100 synthetic questions, ±10 points at ~50% rate.
- The server's per-document split loses context across part boundaries; larger
  files are affected most.
- No reranker in the local arm. The API comparison is dense-only too.
- The model is 0.6B and int8-quantized; context-4 is a much larger MoE model.
