# Inference client router

Read the file relevant to your task:

## Module

- [README.md](README.md) — what the client does, every flag, the output contract, and how to run the tests.
- [src/inference/bench.py](src/inference/bench.py) — the CLI: corpus loading, trimming and chunking, `/tokenize` and `/v1/rerank` calls, timing, output.
- [tests/test_bench.py](tests/test_bench.py) — `httpx.MockTransport` tests for trimming, chunking and grouping.

## Rules

- Tests must never need a live endpoint; a test that opens a socket is a bug.
- The request contract is fixed: `POST /tokenize`, `POST /v1/rerank`, the same flags.
- The output labels are the reporting contract: `docs`, `content`, `padded`, `groups`, `ttf doc`, `total rtt`, `runs`.
- `--width` describes the server's `RERANK_WIDTH`; padding happens at the endpoint, not here.
- No scoring, ranking or retrieval logic belongs in this module; that lives in `bench/`.
- Use the repository's `uv` workflow: `uv run --project inference …`.
