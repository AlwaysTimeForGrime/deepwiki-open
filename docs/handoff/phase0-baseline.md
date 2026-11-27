# Phase 0 baseline and migration safety checkpoint

Date: 2026-11-26
Worktree: `C:\Projects\deepwiki-open\.worktrees\deepwiki-open`

This checkpoint freezes the smallest sanitized legacy contracts before extracting shared package code. It is intentionally offline and does not copy production caches, vectors, credentials, or provider responses.

## Canonical fixtures

- `tests/fixtures/legacy/rust_boundary.rs` — Unicode identifier, comments, attribute, multiline function, trailing newline.
- `tests/fixtures/legacy/questions.json` — flat legacy query records with `query`, `file`, `doc_start`, `start`, and `end`.
- `tests/fixtures/legacy/rerank-order.json` — candidate-index order `[1, 2, 0]`.
- `tests/fixtures/legacy/decider-pointwise.jsonl` — sanitized `{q, idx, score, tokens}` rows.
- `tests/fixtures/legacy/manifest.json` — schema, historical configuration, artifact shapes, and golden boundary rules.

## Legacy contracts recorded

| Surface | Contract preserved | Live/cache boundary |
|---|---|---|
| `scripts/eval_retrieval.py` | query/chunk dictionaries; first-line, strict, and unit hit semantics; rank summary fields | pure helper functions only for baseline; embedding cache misses and provider calls excluded |
| `scripts/eval_rerank.py` | rerank order is corpus-index order; JSON order cache shape | cache fixture only; HTTP is excluded |
| `scripts/eval_decider_rerank.py` | pointwise JSONL row fields and score-key identity | cache fixture only; missing scores must remain offline failures |
| `scripts/eval_generation.py` | symbol/citation result fields and fallback semantics | helper-only coverage; no client construction |
| `scripts/cost.py` | quote fields, cached-request accounting, upper-bound margin | pure deterministic calculation |

## Historical configuration metadata

The fixture manifest records the documented Rust-first benchmark profile: sorted Rust files with stride 20, 350-word chunks with 100-word overlap, 1,400-character structural chunks, 100 queries, top-20 reranking, 2,000 bootstrap resamples, and network disabled.

The original full-size cache families remain ignored and untouched. Their naming and value shapes are recorded in the manifest and in the implementation plan; no production vectors or JSONL runs are committed here.

## Offline compatibility test

`tests/bench/test_legacy_compat.py` dynamically loads only pure legacy helpers and asserts:

- explicit manifest and fixture shape;
- inclusive line-span and ranking semantics through `eval_retrieval.first_hit` and `rank_metrics`;
- cached-request accounting and upper-bound quoting through `cost.quote_texts`.

The test never invokes a script `main()`, creates a provider client, performs HTTP, or writes under `scripts/.cache`.

Command:

```text
uv run --project api pytest -q tests/bench/test_legacy_compat.py
```

Observed result: **3 passed**.

## Remaining Phase 0 work

- Capture historical result fixtures only after confirming they contain no credentials or environment-specific paths.
