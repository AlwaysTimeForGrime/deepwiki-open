# inference

Client for the local rerank endpoint. It sends `/tokenize` and `/v1/rerank`
requests and reports latency and throughput; it does not serve models.

## Run

```powershell
uv run --project inference rerank-bench --tokens 160 --group-size 20 --runs 30
```

## Flags

| flag | default | meaning |
|---|---|---|
| `--url` | `http://192.168.1.5:8080/v1/rerank` | rerank endpoint |
| `--base` | `http://192.168.1.5:8080` | server root, used for `/tokenize` |
| `--query` | `Where is the chunk pooling computed?` | query sent with every document |
| `--docs` | `20` | maximum documents to build |
| `--tokens` | `0` | trim each document to this many tokens (`0` = off) |
| `--max-tokens` | `8192` | chunk any document larger than this |
| `--margin` | `128` | headroom kept below `--max-tokens` for the query |
| `--group-size` | `1` | documents per request |
| `--width` | `192` | server `RERANK_WIDTH`, used only to label padded tokens |
| `--runs` | `30` | measured repetitions |
| `--warmup` | `5` | untimed repetitions before measuring |
| `--source` | `<repo>/bench/deepwiki_bench/reflex/*.py` | document corpus |

## Output

```text
docs      20
content   2,814 tokens (141/doc avg, 159/doc max)
padded    3,840 tokens (192 width)
groups    1 of 20
ttf doc   min 346  p50 358  max 359 ms
total rtt min 346  p50 358  max 359 ms
runs      346 358 359
```

- `content` tokens are measured by the server's `/tokenize` (unpadded).
- `padded` is `docs × width`: what the GPU actually computes.
- `ttf doc` is the first group to return, `total rtt` the last. With
  `--group-size 1` they are the same call.
- All timings are client-side wall clock around the HTTP call, so they include
  the network.

## Tests

```powershell
uv run --project inference pytest inference/tests
```

Tests use `httpx.MockTransport` and never touch a live endpoint.
