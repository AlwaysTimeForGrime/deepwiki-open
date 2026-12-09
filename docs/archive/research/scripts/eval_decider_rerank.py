#!/usr/bin/env python
"""Spike: pointwise Decider reranking over cached contextual retrieval.

This does not re-embed anything. It loads the settled pplx or context-4
caches, takes the top-K cosine candidates, scores each query/chunk pair
independently with pplx-decider-v1.3, and compares strict recall before and
after.

    api\\.venv\\Scripts\\python.exe scripts\\eval_decider_rerank.py --arm pplx --dry-run
    api\\.venv\\Scripts\\python.exe scripts\\eval_decider_rerank.py --arm pplx --limit 3 --topk 10
    api\\.venv\\Scripts\\python.exe scripts\\eval_decider_rerank.py --arm pplx --topk 50 --live

Scores are cached per (query, chunk) in scripts/.cache, so a rerun resumes.
New API requests require the explicit --live flag.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pickle
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for entry in (ROOT, ROOT / "scripts", ROOT / "bench"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

import numpy as np
import requests
from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from cost import (  # noqa: E402
    BudgetExceeded,
    budget_guard,
    format_quote,
    quote_texts,
)
from deepwiki_bench.cache_compat import read_decider_jsonl  # noqa: E402
from deepwiki_bench.providers import CacheOnlyEmbeddingProvider  # noqa: E402
from eval_rerank import (  # noqa: E402
    bootstrap_delta,
    evaluate,
    hit_first_line,
    hit_strict,
)
from eval_retrieval import (  # noqa: E402
    group_corpus,
    naive_chunks,
    normalise,
    rust_files,
    structural_chunks,
)

DECISIONS_URL = "https://api.perplexity.ai/v1/decisions"
MODEL = "pplx-decider-v1.3"
PRICE_PER_MILLION = 0.02
PROMPT_VERSION = "code-relevance-v1"
QUESTION = {
    "type": "noul",
    "instructions": "Is this code chunk relevant to the query?",
    "criteria": {
        "true": (
            "The chunk contains code, comments, or logic that directly helps "
            "answer the query or provides evidence for the answer."
        ),
        "false": (
            "The chunk is unrelated, only shares names or keywords, or does "
            "not help answer the query."
        ),
    },
}

CACHE_PATHS = {
    ("pplx", "structured"): (
        "corpus-structured-1400-1400-pplx-embed-v2-context-0-6b-"
        "context-d1024-fb9d5e046a248d65.pkl",
        "queries-pplx-embed-v2-context-0-6b-context-d1024-f22df1ca7b209183.pkl",
    ),
    ("context4", "structured"): (
        "corpus-structured-1400-1400-context-d1024-fb9d5e046a248d65.pkl",
        "queries-context-d1024-f22df1ca7b209183.pkl",
    ),
}


class RateLimiter:
    def __init__(self, rps: float):
        self.interval = 1.0 / max(rps, 0.1)
        self.lock = threading.Lock()
        self.next_at = 0.0

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            if now < self.next_at:
                time.sleep(self.next_at - now)
                now = time.monotonic()
            self.next_at = now + self.interval


_thread_local = threading.local()


def session_for(key: str) -> requests.Session:
    session = getattr(_thread_local, "session", None)
    if session is None:
        session = requests.Session()
        session.headers.update(
            {
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            }
        )
        _thread_local.session = session
    return session


def score_pair(
    key: str, limiter: RateLimiter, query: str, chunk: str
) -> tuple[float, int]:
    limiter.wait()
    body = {
        "model": MODEL,
        "state": {"query": query, "chunk": chunk},
        "questions": {"relevant": QUESTION},
    }
    session = session_for(key)
    last: Exception | None = None
    for attempt in range(6):
        try:
            response = session.post(DECISIONS_URL, json=body, timeout=60)
            if response.status_code == 429:
                wait = response.headers.get("retry-after")
                time.sleep(float(wait) if wait else 2**attempt + 0.5)
                continue
            if response.status_code >= 400:
                raise RuntimeError(
                    f"HTTP {response.status_code}: {response.text[:300]}"
                )
            payload = response.json()
            probability = float(payload["answers"]["relevant"]["noul"])
            tokens = int(payload.get("usage", {}).get("input_tokens", 0))
            return probability, tokens
        except Exception as exc:  # transient network/5xx
            last = exc
            if attempt == 5:
                break
            time.sleep(2**attempt + 0.5)
    raise RuntimeError(f"decider failed: {last}")


def load_groups(name: str) -> list:
    path = ROOT / "scripts" / ".cache" / name
    if not path.exists():
        raise SystemExit(f"missing cache: {path}")
    with path.open("rb") as handle:
        return pickle.load(handle)


def materialize_group_vectors(groups: list, index_groups: list[list[int]], size: int) -> np.ndarray:
    """Materialize legacy grouped vectors through the offline provider boundary."""
    cached = {
        str(index): vector
        for rows, indices in zip(groups, index_groups)
        for vector, index in zip(rows, indices)
    }
    provider = CacheOnlyEmbeddingProvider(cached)
    vectors = provider.embed_documents([str(index) for index in range(size)])
    dimensions = len(vectors[0]) if vectors else 0
    return np.asarray(vectors, dtype=np.float32).reshape((size, dimensions))


def load_scores(path: Path) -> dict[tuple[int, int], tuple[float, int]]:
    if not path.exists():
        return {}
    return read_decider_jsonl(path)


def require_cached_scores(path: Path, *, packed: bool = False) -> dict[tuple[int, int], tuple[float, int]]:
    if not path.exists():
        label = "cached packed scores" if packed else "cached scores"
        raise SystemExit(f"missing {label}: {path.name}")
    return load_scores(path)


def append_score(path: Path, q: int, idx: int, score: float, tokens: int) -> None:
    with path.open("a", encoding="utf8") as handle:
        handle.write(
            json.dumps({"q": q, "idx": idx, "score": score, "tokens": tokens})
            + "\n"
        )


def run_digest(
    corpus: list[dict],
    queries: list[dict],
    *,
    candidate_orders: list[list[int]],
    arm: str,
    variant: str,
    topk: int,
    stride: int,
    budget: int,
    naive_overlap: int,
) -> str:
    """Identify the exact candidate set and run configuration for a cache."""
    digest = hashlib.sha1()
    digest.update(
        json.dumps(
            {
                "arm": arm,
                "variant": variant,
                "topk": topk,
                "stride": stride,
                "budget": budget,
                "naive_overlap": naive_overlap if variant == "naive" else 0,
                "prompt": QUESTION,
                "candidate_orders": [order[:topk] for order in candidate_orders],
            },
            sort_keys=True,
        ).encode("utf8")
    )
    for query in queries:
        digest.update(json.dumps(query, sort_keys=True).encode("utf8"))
        digest.update(b"\0")
    for chunk in corpus:
        digest.update(
            json.dumps(
                {
                    "file": str(chunk.get("file", "")),
                    "start": chunk.get("start"),
                    "end": chunk.get("end"),
                    "text": chunk.get("text", ""),
                },
                sort_keys=True,
            ).encode("utf8")
        )
        digest.update(b"\0")
    return digest.hexdigest()[:12]


def rerank_orders(
    cosine_orders: list[list[int]],
    scores: dict[tuple[int, int], tuple[float, int]],
    topk: int,
) -> list[list[int]]:
    orders: list[list[int]] = []
    for i, order in enumerate(cosine_orders):
        candidates = order[:topk]
        scored: list[tuple[float, int, int]] = []
        unscored: list[int] = []
        for rank, idx in enumerate(candidates):
            item = scores.get((i, int(idx)))
            if item is None:
                unscored.append(idx)
            else:
                scored.append((item[0], -rank, idx))
        scored.sort(reverse=True)
        orders.append(
            [idx for _, _, idx in scored]
            + unscored
            + order[topk:]
        )
    return orders


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", choices=["pplx", "context4"], default="pplx")
    parser.add_argument("--variant", choices=["structured", "naive"], default="structured")
    parser.add_argument("--repo", type=Path, default=Path(r"C:\Projects\codex\codex-rs"))
    parser.add_argument("--stride", type=int, default=20)
    parser.add_argument("--budget", type=int, default=1400)
    parser.add_argument("--naive-overlap", type=int, default=0)
    parser.add_argument("--topk", type=int, default=50)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--workers", type=int, default=6)
    parser.add_argument("--rps", type=float, default=8.0)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--live",
        action="store_true",
        help="allow new Perplexity requests; otherwise require cached scores",
    )
    parser.add_argument(
        "--reuse-legacy-cache",
        action="store_true",
        help="reuse the pre-isolation cache for this model/arm/top-k (unverified)",
    )
    parser.add_argument(
        "--quote", action="store_true", help="print the preflight quote and exit"
    )
    parser.add_argument(
        "--max-cost",
        type=float,
        default=None,
        help="abort if the upper-bound quote exceeds this many dollars",
    )
    args = parser.parse_args()

    if args.variant != "structured":
        raise SystemExit("this spike only has structured caches wired")

    files = rust_files(args.repo, args.stride)
    texts = {
        f: f.read_text(encoding="utf8", errors="replace") for f in files
    }
    corpus: list[dict] = []
    for file in files:
        chunks = structural_chunks(texts[file], file, args.budget)
        for chunk in chunks:
            chunk["file"] = str(file)
            corpus.append(chunk)

    queries = json.loads(
        (ROOT / "scripts" / ".cache" / "questions.json").read_text(encoding="utf8")
    )
    if args.limit:
        queries = queries[: args.limit]
    print(f"corpus {len(corpus)} chunks | {len(queries)} queries | top-{args.topk}")

    index_groups = group_corpus(corpus)
    corpus_name, query_name = CACHE_PATHS[(args.arm, args.variant)]
    corpus_groups = load_groups(corpus_name)
    if len(corpus_groups) != len(index_groups):
        raise SystemExit(
            f"cache mismatch: {len(corpus_groups)} groups vs {len(index_groups)} files"
        )
    cvecs = materialize_group_vectors(corpus_groups, index_groups, len(corpus))
    cvecs = normalise(cvecs)

    query_groups = load_groups(query_name)[: len(queries)]
    qvecs = normalise(np.asarray([group[0] for group in query_groups], dtype=np.float32))
    similarities = qvecs @ cvecs.T
    cosine_orders = [
        np.argsort(-similarities[i]).tolist() for i in range(len(queries))
    ]

    base = evaluate(cosine_orders, corpus, queries, hit_strict)
    base_first = evaluate(cosine_orders, corpus, queries, hit_first_line)
    print(
        f"  cosine      r@5 {base['r@5'] * 100:5.1f}% | r@8 {base['r@8'] * 100:5.1f}%"
        f" | r@20 {base['r@20'] * 100:5.1f}% | MRR {base['mrr']:.3f}"
        f" | opening-line r@5 {base_first['r@5'] * 100:5.1f}%"
    )
    ceiling = sum(1 for rank in base["ranks"] if rank and rank <= args.topk) / max(
        len(queries), 1
    )
    print(f"  top-{args.topk} ceiling (strict): {ceiling * 100:.1f}%")

    prompt_id = hashlib.sha1(
        json.dumps(
            {"model": MODEL, "question": QUESTION, "version": PROMPT_VERSION},
            sort_keys=True,
        ).encode("utf8")
    ).hexdigest()[:10]
    model_slug = MODEL.replace(".", "-")
    run_id = run_digest(
        corpus,
        queries,
        candidate_orders=cosine_orders,
        arm=args.arm,
        variant=args.variant,
        topk=args.topk,
        stride=args.stride,
        budget=args.budget,
        naive_overlap=args.naive_overlap,
    )
    score_path = (
        ROOT
        / "scripts"
        / ".cache"
        / f"decider-{model_slug}-{args.arm}-top{args.topk}-{prompt_id}-{run_id}.jsonl"
    )
    if not score_path.exists() and args.reuse_legacy_cache:
        legacy_candidates = list(
            (ROOT / "scripts" / ".cache").glob(
                f"decider-{model_slug}-{args.arm}-top{args.topk}-{prompt_id}.jsonl"
            )
        )
        if legacy_candidates:
            legacy_path = max(
                legacy_candidates, key=lambda path: path.stat().st_mtime_ns
            )
            score_path.write_text(legacy_path.read_text(encoding="utf8"), encoding="utf8")
            print(
                f"  WARNING: migrated unverified legacy cache {legacy_path.name} "
                f"to {score_path.name}"
            )
    scores = load_scores(score_path)

    todo: list[tuple[tuple[int, int], str, str]] = []
    for i, query in enumerate(queries):
        for idx in cosine_orders[i][: args.topk]:
            key = (i, int(idx))
            if key not in scores:
                todo.append((key, query["query"], corpus[int(idx)]["text"]))
    cached_pairs = len(queries) * args.topk - len(todo)
    print(
        f"  pairs {len(queries) * args.topk} | cached {cached_pairs}"
        f" | to score {len(todo)}"
    )

    quote_result = quote_texts(
        "perplexity",
        MODEL,
        [
            query + "\n" + chunk + "\n" + json.dumps(QUESTION)
            for _, query, chunk in todo
        ],
        cached_requests=cached_pairs,
        output_tokens_per_request=1,
    )
    print("  quote:")
    print(format_quote(quote_result))
    try:
        budget_guard(quote_result, args.max_cost)
    except BudgetExceeded as exc:
        print(f"  BUDGET: {exc}")
        return 2
    if args.quote:
        return 0

    if args.dry_run:
        for key, query, chunk in todo[:3]:
            print(f"  would score q{key[0]} idx{key[1]}: {query[:60]!r}")
        return 0
    if todo and not args.live:
        raise SystemExit(
            "missing cached scores; refusing live requests by default. "
            "Re-run with --live (and optionally --max-cost) to score them."
        )

    api_key = os.environ.get("PERPLEXITY_API_KEY") or ""
    if todo and not api_key:
        raise SystemExit("PERPLEXITY_API_KEY is not set")

    limiter = RateLimiter(args.rps)
    errors = 0
    new_tokens = 0
    if todo:
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            futures = {
                pool.submit(score_pair, api_key, limiter, query, chunk): key
                for key, query, chunk in todo
            }
            for done, future in enumerate(as_completed(futures), start=1):
                key = futures[future]
                try:
                    probability, tokens = future.result()
                except Exception as exc:
                    errors += 1
                    print(f"\n  error q{key[0]} idx{key[1]}: {exc}")
                    continue
                scores[key] = (probability, tokens)
                new_tokens += tokens
                append_score(score_path, key[0], key[1], probability, tokens)
                if done % 100 == 0 or done == len(todo):
                    print(f"  scored {done}/{len(todo)} | errors {errors}", end="\r")
        print()

    after_orders = rerank_orders(cosine_orders, scores, args.topk)
    after = evaluate(after_orders, corpus, queries, hit_strict)
    after_first = evaluate(after_orders, corpus, queries, hit_first_line)
    low, high = bootstrap_delta(base["ranks"], after["ranks"], 5)
    print(
        f"  decider     r@5 {after['r@5'] * 100:5.1f}% | r@8 {after['r@8'] * 100:5.1f}%"
        f" | r@20 {after['r@20'] * 100:5.1f}% | MRR {after['mrr']:.3f}"
        f" | opening-line r@5 {after_first['r@5'] * 100:5.1f}%"
    )
    print(
        f"  delta r@5 {100 * (after['r@5'] - base['r@5']):+.1f}"
        f" (95% CI {low * 100:+.1f}..{high * 100:+.1f})"
    )

    tokens = sum(item[1] for item in scores.values())
    cost = tokens * PRICE_PER_MILLION / 1_000_000
    missing = sum(
        1
        for i in range(len(queries))
        for idx in cosine_orders[i][: args.topk]
        if (i, int(idx)) not in scores
    )
    actual_cost = new_tokens * PRICE_PER_MILLION / 1_000_000
    print(
        f"  decider usage: {len(scores)} pairs | {tokens:,} input tokens"
        f" | ${cost:.4f} | missing {missing} | errors {errors}"
    )
    print(
        f"  quote ${quote_result.cost_usd:.4f}"
        f" (upper ${quote_result.upper_usd:.4f})"
        f" | actual ${actual_cost:.4f} ({new_tokens:,} new tokens)"
    )

    summary = {
        "arm": args.arm,
        "variant": args.variant,
        "topk": args.topk,
        "model": MODEL,
        "prompt": QUESTION,
        "queries": len(queries),
        "corpus": len(corpus),
        "baseline_strict": base,
        "baseline_first_line": base_first,
        "reranked_strict": after,
        "reranked_first_line": after_first,
        "delta_r5_ci": [low, high],
        "tokens": tokens,
        "cost_usd": cost,
        "quoted_cost_usd": quote_result.cost_usd,
        "quoted_upper_usd": quote_result.upper_usd,
        "run_tokens": new_tokens,
        "actual_cost_usd": actual_cost,
        "missing": missing,
        "errors": errors,
    }
    summary_path = (
        ROOT
        / "scripts"
        / ".cache"
        / f"decider-summary-{args.arm}-{args.variant}-top{args.topk}.json"
    )
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf8")
    print(f"  summary {summary_path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
