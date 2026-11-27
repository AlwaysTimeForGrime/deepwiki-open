# Method — how each number was produced

If a number in `results.md` cannot be traced to a command here, treat it as
unverified.

## Corpus

`codex-rs`, sampled by `--stride N` over path-sorted `.rs` files (deterministic,
not random). `--stride 20` → 310 files; `--stride 5` → 1,237. `target/` is
excluded.

Two chunkers, matched on average size:

| | word | cAST |
|---|---|---|
| cut on | every 350 words (`embedder.json`) | syntax nodes |
| overlap | 100 words, or 0 with `--naive-overlap 0` | none |
| budget | 350 words ≈ 264 tok | `--budget` chars, 1,400 ≈ 284 tok |

Matching size matters: comparing 264-token to 372-token chunks measures the
embedder's preference for short passages, not chunking quality.

## Query sets

**Doc comments (retired).** One query per documented function: the `///` text,
answer = the function. Invalid: the comment reuses the code's identifiers, so
BM25 scored 100% recall@5 while embeddings scored 90%. Every number produced
with this set is void.

**Generated (current).** `gen_questions.py` asks `gpt-5.4-mini` for one question
per function, then rejects it if it contains any AST identifier from that
function (identifier / type_identifier / field_identifier / scoped_identifier
nodes, not words in comments or strings). Two attempts per function, ~40%
acceptance. BM25 on the result: ~10% recall@5; shuffled control: 1%.

Remaining bias: questions are authored from the function they should retrieve.
Same for every chunker, so it does not favour either, but it is not a real user
query distribution.

## Answer definitions

| definition | condition |
|---|---|
| `strict` | chunk overlaps the function node's line span |
| `unit` | chunk overlaps doc-comment-start to function-end |
| `first_line` | chunk contains the line where the function starts |

Reported together because a chunker can win `strict` while losing `first_line`,
which means something different for a generator.

## Metrics

- Recall@{1,5,10}, MRR over 100 queries.
- **95% bootstrap CI** (2,000 resamples). At n=100 and p≈0.5 that is ±10 points;
  single-digit differences are not signal.
- **r@20 ceiling** for reranking: reranking can only promote what retrieval
  returned.
- **Purity**: conditional on the set containing the target, the share of the
  *hit chunk* inside the target span. The unconditional version is recall/k and
  is labelled as such.
- **Coverage**: share of the target function's lines present anywhere in the
  retrieved set. Purity without coverage rewards tiny chunks.
- Citation validity: every `file.rs:line` parsed from generated text, checked
  against the real file and line count.

## Controls

| control | expected | what it catches |
|---|---|---|
| BM25 baseline | far below embeddings | queries solvable by string matching |
| shuffled queries | ~0% | broken hit definition |
| equal chunk size | — | size confound |
| `--naive-overlap 0` | ~unchanged | double-indexing confound |
| r@20 ceiling | ≥ r@5 | reranker given nothing to promote |

The overlap control disproved a plausible hypothesis: naive's duplication was
real (139% coverage) but worth only 1–3 points of recall.

## Embedders

- OpenAI `text-embedding-3-small`, 256d — screening harness.
- Voyage `voyage-code-4`, 1024d — `/v1/embeddings`, `input_type` query/document.
- Voyage `voyage-context-4`, 1024d — `/v1/contextualizedembeddings`, inputs are
  one document's chunks in order, grouped by file and reassembled by index.

Context-4 has no truncation: files over the 32K window are split into
consecutive sub-documents at 18K estimated tokens. Those chunks lose cross-part
context; only the largest files are affected.

**Indexing transformer:** `api/rag/contextual_embeddings.py` implements the
grouped path for production (group by `file_path`, ordered chunk lists, vectors
assigned back, oversize splitting, injectable backend). It is tested but not
wired into `prepare_data_pipeline`; doing so also requires choosing a query
embedder.

Pacing: `--tpm` defaults to 600k (the OpenAI project limit is 1M TPM; Voyage
code-4 is 8M, context-4 3M). Retries honour `Retry-After` and add jitter.

## Reranking

Top-20 by cosine → Voyage `/v1/rerank` → reorder. `rerank-3` and `rerank-3-lite`
were compared; lite matched within noise. Responses are cached by content hash,
so `eval_purity.py` can reuse the same orders offline.

**Runtime:** `api/rag/reranker.py` implements the same call inside `RAG.call`.
Disabled by default; enable with `reranker.enabled` in `embedder.json` or
`DEEPWIKI_RERANK_ENABLED=1`, and it requires `VOYAGE_API_KEY`. Failures leave the
retrieval order untouched, so it cannot break retrieval. Six tests cover
ordering, the single-document fast path, fail-open behaviour, and enable/disable
logic.

## Reproduce

```bash
REPO=C:\Projects\codex\codex-rs

# 1. query set (done once; cached)
uv run --project api python scripts/gen_questions.py $REPO --count 100

# 2. embeddings + retrieval, context-4
uv run --project api python scripts/eval_retrieval.py $REPO --stride 20 --budget 1400 \
  --naive-overlap 0 --questions scripts/.cache/questions.json \
  --provider voyage-context --voyage-model voyage-context-4 --tpm 2500000

# 3. reranking on those embeddings
uv run --project api python scripts/eval_rerank.py $REPO --variant structured --budget 1400

# 4. purity and coverage, offline
uv run --project api python scripts/eval_purity.py $REPO --variant structured --budget 1400

# 5. generation and citations
uv run --project api python scripts/eval_generation.py $REPO --modules 10

# 6. budget sweep
for b in 600 1000 1400; do
  uv run --project api python scripts/eval_retrieval.py $REPO --stride 20 --budget $b \
    --naive-overlap 0 --questions scripts/.cache/questions.json \
    --provider voyage-context --voyage-model voyage-context-4 --tpm 2500000
  uv run --project api python scripts/eval_rerank.py $REPO --variant structured --budget $b
  uv run --project api python scripts/eval_purity.py $REPO --variant structured --budget $b
done
```

## Cost

Voyage gives 200M free tokens per account for the 4-series models; the whole
matrix is well inside it. OpenAI usage for the same work was ~13M embedding
tokens (~26 cents) plus ~300k generation tokens. The Batch API's discount does
not apply to free tokens, so standard endpoints are cheaper here.

## Gotchas that cost time

- `pytest.ini` says `testpaths = test` but the directory is `tests/`; use
  `pytest tests/...` or `tests/run_tests.py`.
- A 310-file pass is ~1.2M embedding tokens, which exceeds the 1M TPM project
  limit in a single minute: pace or expect 429s.
- `voyage-context-4` rejects a document over 32K with no truncation, so batching
  must be per document, not just per request.
- Judge agreement is low: order-swapped preferences matched only 2/10 times
  post-fix. Ties dominate; do not treat a judge as a metric.
