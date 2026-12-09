#!/usr/bin/env python
"""Does a cross-encoder reranker improve what reaches the generator?

Takes the cached Voyage embeddings for one chunker, ranks candidates by cosine
similarity, then reorders the top-20 with a Voyage reranker and compares the
metrics before and after.

    uv run --project api python scripts/eval_rerank.py <repo> --variant structured

Reports the recall@20 ceiling next to recall@5/8, because reranking can only
reorder what retrieval already returned. A flat result with a low ceiling means
the reranker had nothing to promote.

With a single target chunk per query, precision@k is just recall@k / k, so it
carries no extra information here; recall and MRR are the honest measures.
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import os
import pickle
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for entry in (ROOT, ROOT / "scripts"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

import numpy as np
from dotenv import load_dotenv

load_dotenv(ROOT / ".env")
load_dotenv()

from eval_retrieval import (  # noqa: E402
    group_corpus,
    naive_chunks,
    normalise,
    rust_files,
    structural_chunks,
)
from deepwiki_bench.legacy import OfflineOnlyError, evaluate_rerank  # noqa: E402
from deepwiki_bench.models import Chunk, CodeSpan, Query, RankedResult  # noqa: E402


class LegacyOfflineOnlyError(OfflineOnlyError, AssertionError):
    """Preserve the legacy assertion-shaped cache-miss failure."""

RERANK_URL = "https://api.voyageai.com/v1/rerank"


def load_pickle_groups(pattern: str, expected: int, exact: bool = True) -> list:
    """Find a cached group set matching (or at least covering) the corpus."""
    for path in glob.glob(str(ROOT / "scripts" / ".cache" / pattern)):
        with open(path, "rb") as handle:
            groups = pickle.load(handle)
        ok = len(groups) == expected if exact else len(groups) >= expected
        if ok:
            print(f"  cache {Path(path).name} ({len(groups)} groups)")
            return groups
    raise SystemExit(f"no cached group set covering {expected} items matching {pattern}")


def rerank(
    key: str,
    query: str,
    documents: list[str],
    model: str,
    cache: Path,
    *,
    allow_live: bool = False,
) -> list[int]:
    """Return corpus indices ordered by relevance."""
    digest = hashlib.sha1(
        (model + "\x00" + query + "\x00" + "\x00".join(documents)).encode("utf8")
    ).hexdigest()[:16]
    cached = ROOT / "scripts" / ".cache" / f"rerank-{model}-{digest}.json"
    if cached.exists():
        return json.loads(cached.read_text(encoding="utf8"))

    if not allow_live:
        try:
            evaluate_rerank([], None)
        except OfflineOnlyError as exc:
            raise LegacyOfflineOnlyError(
                f"legacy cache miss must not call HTTP: {exc}"
            ) from exc

    import requests

    body = {"model": model, "query": query, "documents": documents, "top_k": 20}
    for attempt in range(6):
        response = requests.post(
            RERANK_URL,
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json=body,
            timeout=120,
        )
        if response.status_code == 429:
            wait = response.headers.get("retry-after")
            time.sleep(float(wait) if wait else 2**attempt + 0.5)
            continue
        if response.status_code >= 400:
            print(f"  rerank error {response.status_code}: {response.text[:400]}")
        response.raise_for_status()
        payload = response.json()
        break
    order = [item["index"] for item in sorted(payload["data"], key=lambda d: -d["relevance_score"])]
    cached.write_text(json.dumps(order), encoding="utf8")
    return order


def hit_strict(chunk: dict, query: dict) -> bool:
    if chunk["file"] != query["file"]:
        return False
    start, end = chunk["start"], chunk["end"]
    if start is None or end is None:
        return False
    return start <= query["end"] and query["start"] <= end


def hit_first_line(chunk: dict, query: dict) -> bool:
    if chunk["file"] != query["file"]:
        return False
    start, end = chunk["start"], chunk["end"]
    if start is None or end is None:
        return False
    return start <= query["start"] <= end


def evaluate(orders: list[list[int]], corpus: list[dict], queries: list[dict], hit) -> dict:
    package_queries = [
        Query(
            id=str(index),
            text=query["query"],
            target=CodeSpan(file=query["file"], start_line=query["start"], end_line=query["end"]),
        )
        for index, query in enumerate(queries)
    ]
    ranked = {
        str(index): [
            RankedResult(
                query_id=str(index),
                chunk=Chunk(
                    text=corpus[corpus_index]["text"],
                    file=corpus[corpus_index]["file"],
                    start_line=corpus[corpus_index]["start"],
                    end_line=corpus[corpus_index]["end"],
                    variant="legacy",
                ),
                score=float(len(order) - position),
                rank=position,
            )
            for position, corpus_index in enumerate(order, start=1)
        ]
        for index, order in enumerate(orders)
    }
    evaluate_rerank(package_queries, ranked)
    ranks = []
    for order, query in zip(orders, queries):
        rank = 0
        for position, index in enumerate(order, start=1):
            if hit(corpus[index], query):
                rank = position
                break
        ranks.append(rank)

    def at(k: int) -> float:
        return sum(1 for r in ranks if r and r <= k) / max(len(ranks), 1)

    return {
        "r@5": at(5),
        "r@8": at(8),
        "r@20": at(20),
        "mrr": sum(1.0 / r for r in ranks if r) / max(len(ranks), 1),
        "ranks": ranks,
    }


def bootstrap_delta(before: list[int], after: list[int], k: int) -> tuple[float, float]:
    a = np.array([1.0 if r and r <= k else 0.0 for r in before])
    b = np.array([1.0 if r and r <= k else 0.0 for r in after])
    rng = np.random.default_rng(0)
    idx = rng.integers(0, len(a), size=(2000, len(a)))
    deltas = b[idx].mean(axis=1) - a[idx].mean(axis=1)
    low, high = np.percentile(deltas, [2.5, 97.5])
    return float(low), float(high)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--variant", choices=["naive", "structured"], default="structured")
    parser.add_argument("--stride", type=int, default=20)
    parser.add_argument("--budget", type=int, default=1400)
    parser.add_argument("--naive-overlap", type=int, default=0)
    parser.add_argument("--models", default="rerank-3,rerank-3-lite")
    parser.add_argument("--limit", type=int, default=0, help="limit queries (debug)")
    parser.add_argument("--live", action="store_true", help="allow rerank provider requests on cache misses")
    args = parser.parse_args()

    key = os.environ.get("VOYAGE_API_KEY", "")
    if args.live and not key:
        raise SystemExit("VOYAGE_API_KEY is not set")

    files = rust_files(args.path, args.stride)
    texts = {f: f.read_text(encoding="utf8", errors="replace") for f in files}
    corpus: list[dict] = []
    for file in files:
        chunks = (
            naive_chunks(texts[file], args.naive_overlap)
            if args.variant == "naive"
            else structural_chunks(texts[file], file, args.budget)
        )
        for chunk in chunks:
            chunk["file"] = str(file)
            corpus.append(chunk)
    queries = json.loads((ROOT / "scripts" / ".cache" / "questions.json").read_text(encoding="utf8"))
    if args.limit:
        queries = queries[: args.limit]
    print(f"corpus {len(corpus)} chunks | {len(queries)} queries")

    index_groups = group_corpus(corpus)
    if args.variant == "naive":
        prefix = f"corpus-naive-overlap{args.naive_overlap}-{args.budget}-context-d1024-*.pkl"
    else:
        prefix = f"corpus-structured-{args.budget}-{args.budget}-context-d1024-*.pkl"
    corpus_groups = load_pickle_groups(prefix, len(index_groups))
    dims = len(corpus_groups[0][0])
    cvecs = np.zeros((len(corpus), dims), dtype=np.float32)
    for vectors, indices in zip(corpus_groups, index_groups):
        for vector, index in zip(vectors, indices):
            cvecs[index] = vector
    cvecs = normalise(cvecs)

    query_groups = load_pickle_groups(
        "queries-context-d1024-*.pkl", len(queries), exact=False
    )[: len(queries)]
    qvecs = normalise(np.asarray([g[0] for g in query_groups], dtype=np.float32))

    similarities = qvecs @ cvecs.T
    cosine_orders = [np.argsort(-similarities[i]).tolist() for i in range(len(queries))]

    base = evaluate(cosine_orders, corpus, queries, hit_strict)
    base_first = evaluate(cosine_orders, corpus, queries, hit_first_line)
    print(
        f"  cosine      r@5 {base['r@5'] * 100:5.1f}% | r@8 {base['r@8'] * 100:5.1f}%"
        f" | r@20 {base['r@20'] * 100:5.1f}% | MRR {base['mrr']:.3f}"
        f" | opening-line r@5 {base_first['r@5'] * 100:5.1f}%"
    )

    for model in [m.strip() for m in args.models.split(",") if m.strip()]:
        reranked_orders = []
        for i, query in enumerate(queries):
            candidates = cosine_orders[i][:20]
            order = rerank(
                key,
                query["query"],
                [corpus[j]["text"] for j in candidates],
                model,
                ROOT / "scripts" / ".cache",
                allow_live=args.live,
            )
            reranked_orders.append([candidates[pos] for pos in order])
        after = evaluate(reranked_orders, corpus, queries, hit_strict)
        after_first = evaluate(reranked_orders, corpus, queries, hit_first_line)
        low, high = bootstrap_delta(base["ranks"], after["ranks"], 5)
        print(
            f"  {model:<11} r@5 {after['r@5'] * 100:5.1f}% | r@8 {after['r@8'] * 100:5.1f}%"
            f" | MRR {after['mrr']:.3f}"
            f" | opening-line r@5 {after_first['r@5'] * 100:5.1f}%"
            f" | delta r@5 {100 * (after['r@5'] - base['r@5']):+.1f}"
            f" (95% CI {low * 100:+.1f}..{high * 100:+.1f})"
        )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
