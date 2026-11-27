# HANDOFF — structure-aware chunking experiment

**Branch:** `exp/ast-chunking` (based on `c118393`, main)
**Status:** Phase 1 complete; Phase 2 diagnostic complete — graph work not
justified for module pages, other graph use cases remain open. Local bench:
dense directional stand-in; reranked parity at top-100. No production defaults
changed.
**Entry point for:** anyone picking this up, including a future session with no
context.

Read this page first, then the note you need.

| note | what it covers |
|---|---|
| [`docs/handoff/results.md`](docs/handoff/results.md) | every table: chunk geometry, retrieval, reranking, purity, budget sweep, generation |
| [`docs/handoff/method.md`](docs/handoff/method.md) | how each number was produced, the controls, and how to reproduce it |
| [`docs/handoff/findings.md`](docs/handoff/findings.md) | what was learned, which hypotheses died, what cannot be claimed |
| [`docs/handoff/phase2-eval.md`](docs/handoff/phase2-eval.md) | design for the graph-retrieval evaluation, if that work is greenlit |
| [`docs/handoff/diagnostic-a.md`](docs/handoff/diagnostic-a.md) | Phase 2 gate result: gaps are page scope, not missing relationships |
| [`docs/handoff/local-bench.md`](docs/handoff/local-bench.md) | local `pplx-0.6b` calibration: dense verdict, Decider reranking, packed mode, cost preflight |
| [`docs/handoff/decider-rerank.md`](docs/handoff/decider-rerank.md) | short version: local PPLX versus context-4 with Decider reranking |

## What this branch does

Replaces the word/line chunker with the cAST algorithm (arXiv:2506.15655) for
Rust, and adds an offline harness that measures chunking, retrieval, reranking
and generated-documentation quality without running the API server or frontend.

The single biggest side effect: it found and fixed a line-number bug in
`LineTrackingTextSplitter` that affects every repository, not just Rust.

## Quick start

Needs `OPENAI_API_KEY` (and `VOYAGE_API_KEY` for the Voyage paths) in `.env` at
the worktree root. `.env` is gitignored; copy it from the main checkout.

```bash
# inspect chunks, no API cost
uv run --project api python scripts/chunk_lab.py <file-or-dir> --show
uv run --project api python scripts/chunk_lab.py <dir> --summary --every 300 --max-files 20

# bench validity only, no API cost
uv run --project api python scripts/eval_retrieval.py <repo> --budget 1400 --lexical-only

# retrieval comparison
uv run --project api python scripts/eval_retrieval.py <repo> --stride 20 --budget 1400 \
    --questions scripts/.cache/questions.json --provider voyage-context \
    --voyage-model voyage-context-4 --naive-overlap 0

# reranking on cached embeddings
uv run --project api python scripts/eval_rerank.py <repo> --variant structured --budget 1400

# payload purity / coverage, offline
uv run --project api python scripts/eval_purity.py <repo> --variant structured --budget 1400

# generated documentation + citation validity
uv run --project api python scripts/eval_generation.py <repo> --modules 10
```

Caches live in `scripts/.cache/` (gitignored) and are keyed by content hash,
provider, dimension and budget, so changing a metric costs nothing.

Runtime toggles: `DEEPWIKI_RERANK_ENABLED=1` turns on post-retrieval reranking
(needs `VOYAGE_API_KEY`); the grouped context-4 indexer exists but is not wired.

## Files

| file | role |
|---|---|
| `api/rag/structural_splitter.py` | cAST splitter: recursion, no node allowlist, byte-range slicing, exact line spans |
| `api/rag/pipeline.py` | splitter construction; `LineTrackingTextSplitter` off-by-one fix |
| `scripts/chunk_lab.py` | chunk inspection, naive/current/cast comparison |
| `scripts/eval_retrieval.py` | recall/MRR, BM25 baseline, shuffled control, CIs, OpenAI and Voyage |
| `scripts/gen_questions.py` | de-leaked question generation with `gpt-5.4-mini` |
| `scripts/eval_generation.py` | generate docs, blind order-swapped judge, citation check |
| `scripts/eval_rerank.py` | top-20 reranking against cached embeddings |
| `api/rag/reranker.py` | optional post-retrieval reranking, disabled by default, fails open |
| `api/rag/contextual_embeddings.py` | groups chunks by file for `voyage-context-4`; built and tested, not wired |
| `scripts/eval_purity.py` | payload purity and target coverage |
| `tests/backend/rag/` | 21 tests: splitter, line tracking, reranker, contextual grouping |

## Headline results (details in `results.md`)

- Chunk geometry on `chat_composer.rs`: 422 → 231 chunks, p95 1,766 → 613
  tokens, 100% content coverage, comments 1,148/1,498 → 1,498/1,498.
- Retrieval, 310 files, de-leaked questions, matched size: strict r@5 52% → 57%
  (OpenAI), 50% → 58% (voyage-code-4), 75% → 80% (voyage-context-4).
- Reranking the top-20: AST 80% → 89%, word 75% → 89%, so the chunker's hit-rate
  advantage disappears behind the reranker.
- Payload purity on hits: AST ~69% target lines, word ~46-51%. Structure still
  controls what else rides into the prompt.
- Budget sweep: purity 93/83/69% against coverage 73/84/89% at 600/1,000/1,400
  chars. Budget is the dominant knob.
- Generated docs: the apparent citation advantage (27/53 vs 75/75) was the
  upstream off-by-one; after the fix, 80/80 vs 85/85. Prose preference: 4 vs 3,
  3 ties — no signal. Impl-heavy modules show the same: 59/59 vs 46/46, 1-1-3.

## Phase 2 diagnostic

Full-repo index at `codex-rs` `f67868d050`. Four of five modules drew all eight
context chunks from their own files; the fifth mixed three parent-file chunks
with related protocol code. Pages were grounded and every citation valid. The
computed symbol gaps are unmentioned submodule/large-file items, not symbols a
page claim needed. **Decision: do not build graph retrieval for module-page
generation.** The next lever, if comprehensive pages are wanted, is page length
and including the page's own file set — not relationship context. This is
scoped: the diagnostic did not test multi-hop Q&A, change impact, or cross-file
architecture synthesis. Those remain separate questions with their own gates.
Details in `docs/handoff/diagnostic-a.md`.

## Local test bench

`pplx-embed-v2-context-0.6b` served over HTTP on the 1080 Ti, calibrated against
the cached `voyage-context-4` numbers. Dense-only it preserves the direction
(cAST +9 over word at 12 chunks; BM25 10%, shuffled 1%) but is 10–15 points
lower in absolute recall. With the `pplx-decider-v1.3` pointwise reranker over
top-100 it reaches **94% r@5 vs 95% for context-4** (CI −3..+5, p=1.0) at twice
the candidates; packed 4×25 groups give 93% at four calls per query. Settled
server interface: `model.encode` (not `encode_documents`), fixed 1024-d, 12
chunks / 4,608 tokens. Memory: 1.2 GB VRAM idle, 2.51 GB peak on a 52-chunk
file, 1.37 GB host RSS. Details in `docs/handoff/local-bench.md`.

## Decisions and why

- **cAST, no node allowlist.** Structure comes from recursion; an allowlist drops
  doc comments and attributes, which are siblings of the item in tree-sitter.
- **Bytes, not `str`.** Slicing a decoded string with node byte offsets corrupts
  non-ASCII files.
- **Non-whitespace characters as the budget**, per the paper, so chunkers can be
  compared at equal size.
- **One extension to the paper:** trailing comments/attributes are carried into
  the next window. `chunk_lab.py`'s `cast` stays paper-faithful so the two can be
  compared.
- **No overlap, no chunk expansion.** Paper does not use them; expansion is
  opt-in and off.

## Working alongside other agents

- **Branch from `main` and take your own worktree.** A branch can only be checked
  out once, so `exp/ast-chunking` cannot be shared.
- **Copy `.env` into your worktree.** It is gitignored and does not travel with
  the checkout. Both `OPENAI_API_KEY` and `VOYAGE_API_KEY` are needed for the
  full harness.
- **Reuse `scripts/.cache` instead of re-embedding.** It is gitignored and
  content-keyed; a 318 MB snapshot of the Phase 1 matrix already exists in the
  main checkout, so copy it into a new worktree. Do **not** point two concurrent
  runs at the same cache directory — writes to the same key can interleave.
- **Rate limits are per project, shared by every agent.** OpenAI embeddings are
  1M TPM on `codex-api`; Voyage code-4 is 8M and context-4 is 3M. One 310-file
  pass (~1.2M tokens) saturates the OpenAI limit for about a minute, so stagger
  heavy runs. `--tpm` paces requests.
- **Do not push.** `main` is ahead of `origin` and unpushed; that is a deliberate
  decision, not an oversight.
- **Read `docs/handoff/findings.md` before testing an idea.** Several plausible
  hypotheses are already falsified there, with the commands that killed them.
- **Defaults are untouched on purpose.** If you change chunking, embedding or
  retrieval defaults, say so explicitly in the merge message.

## Phase 1 hygiene

- [x] **Reranker wired into `RAG.call`** (`api/rag/reranker.py`). Disabled by
      default; `DEEPWIKI_RERANK_ENABLED=1` plus `VOYAGE_API_KEY` turns it on.
      Fails open, so a missing key or outage keeps the previous order. Six tests.
- [x] **`impl`-heavy prose check.** Five modules with ≥25% impl blocks: both
      chunkers produced valid citations (naive 59/59, AST 46/46) and the blind
      judge split 1-1 with 3 ties. Splitting large `impl` blocks does not hurt
      generated sections.
- [x] **Grouped context-4 pipeline: decision documented, transformer built.**
      `api/rag/contextual_embeddings.py` groups split documents by `file_path`,
      sends each document's chunks in order, and assigns vectors back; oversized
      documents are split into consecutive parts. Four tests, injectable
      backend, not wired into `prepare_data_pipeline`.

Remaining before context-4 could be a default: choose the **query embedder**
(`input_type="query"`; voyage-4 family shares a space, so a smaller model is
valid) and verify indexing against a real repository end to end.

## Commits

```bash
git log --oneline c118393..HEAD
```
