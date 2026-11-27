#!/usr/bin/env python
"""Compare packed 25-candidate Decider groups with cached pointwise scores."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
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
from eval_decider_rerank import (  # noqa: E402
    CACHE_PATHS,
    DECISIONS_URL,
    MODEL,
    PROMPT_VERSION,
    QUESTION,
    RateLimiter,
    load_groups,
    load_scores,
    materialize_group_vectors,
    run_digest,
    session_for,
)
from eval_rerank import evaluate, hit_first_line, hit_strict  # noqa: E402
from eval_retrieval import (  # noqa: E402
    group_corpus,
    normalise,
    rust_files,
    structural_chunks,
)

PACKED_VERSION = "packed-code-relevance-v1"
CRITERIA = QUESTION["criteria"]


def load_scores(path: Path) -> dict[tuple[int, int], tuple[float, int]]:
    if not path.exists():
        return {}
    return read_decider_jsonl(path)


def require_cached_scores(path: Path, *, packed: bool = False) -> dict[tuple[int, int], tuple[float, int]]:
    if not path.exists():
        label = "cached packed scores" if packed else "cached scores"
        raise SystemExit(f"missing {label}: {path.name}")
    return load_scores(path)


def prompt_id(group_size: int) -> str:
    payload = json.dumps(
        {
            "model": MODEL,
            "version": PACKED_VERSION,
            "group_size": group_size,
            "criteria": CRITERIA,
        },
        sort_keys=True,
    )
    return hashlib.sha1(payload.encode("utf8")).hexdigest()[:10]


def build_state(query: str, chunks: list[str]) -> str:
    parts = [f"QUERY:\n{query}", "CANDIDATES:"]
    for i, text in enumerate(chunks, start=1):
        parts.append(f"[chunk_{i:02d}]\n{text}")
    return "\n\n".join(parts)


def build_questions(n: int) -> dict:
    return {
        f"chunk_{i:02d}": {
            "type": "noul",
            "instructions": f"Is chunk_{i:02d} relevant to the query?",
            "criteria": CRITERIA,
        }
        for i in range(1, n + 1)
    }


def score_group(
    api_key: str, limiter: RateLimiter, query: str, chunks: list[str]
) -> tuple[list[float], int, float]:
    limiter.wait()
    body = {
        "model": MODEL,
        "state": build_state(query, chunks),
        "questions": build_questions(len(chunks)),
    }
    session = session_for(api_key)
    started = time.monotonic()
    last: Exception | None = None
    for attempt in range(6):
        try:
            response = session.post(DECISIONS_URL, json=body, timeout=120)
            if response.status_code == 429:
                wait = response.headers.get("retry-after")
                time.sleep(float(wait) if wait else 2**attempt + 0.5)
                continue
            if response.status_code >= 400:
                raise RuntimeError(
                    f"HTTP {response.status_code}: {response.text[:300]}"
                )
            payload = response.json()
            elapsed = time.monotonic() - started
            scores = [
                float(payload["answers"][f"chunk_{i:02d}"]["noul"])
                for i in range(1, len(chunks) + 1)
            ]
            tokens = int(payload.get("usage", {}).get("input_tokens", 0))
            return scores, tokens, elapsed
        except Exception as exc:
            last = exc
            if attempt == 5:
                break
            time.sleep(2**attempt + 0.5)
    raise RuntimeError(f"packed decider failed: {last}")


def spearman(a: list[float], b: list[float]) -> float:
    if len(a) < 2:
        return float("nan")
    ra = np.argsort(np.argsort(np.asarray(a, dtype=float)))
    rb = np.argsort(np.argsort(np.asarray(b, dtype=float)))
    if ra.std() == 0 or rb.std() == 0:
        return float("nan")
    return float(np.corrcoef(ra, rb)[0, 1])


def orders_from_scores(
    cosine_orders: list[list[int]],
    scores: dict[tuple[int, int], float],
    topk: int,
) -> list[list[int]]:
    orders: list[list[int]] = []
    for i, order in enumerate(cosine_orders):
        candidates = order[:topk]
        scored = sorted(
            [(scores[(i, int(idx))], idx) for idx in candidates if (i, int(idx)) in scores],
            reverse=True,
        )
        orders.append(
            [idx for _, idx in scored]
            + [idx for idx in candidates if (i, int(idx)) not in scores]
            + order[topk:]
        )
    return orders


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", choices=["pplx", "context4"], default="pplx")
    parser.add_argument("--repo", type=Path, default=Path(r"C:\Projects\codex\codex-rs"))
    parser.add_argument("--stride", type=int, default=20)
    parser.add_argument("--budget", type=int, default=1400)
    parser.add_argument("--topk", type=int, default=100)
    parser.add_argument("--group-size", type=int, default=25)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--workers", type=int, default=4)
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
        help="reuse pre-isolation pointwise/packed caches (unverified)",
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

    files = rust_files(args.repo, args.stride)
    texts = {f: f.read_text(encoding="utf8", errors="replace") for f in files}
    corpus: list[dict] = []
    for file in files:
        for chunk in structural_chunks(texts[file], file, args.budget):
            chunk["file"] = str(file)
            corpus.append(chunk)
    queries = json.loads(
        (ROOT / "scripts" / ".cache" / "questions.json").read_text(encoding="utf8")
    )
    if args.limit:
        queries = queries[: args.limit]
    print(f"corpus {len(corpus)} chunks | {len(queries)} queries | top-{args.topk}")

    index_groups = group_corpus(corpus)
    corpus_groups = load_groups(CACHE_PATHS[(args.arm, "structured")][0])
    cvecs = materialize_group_vectors(corpus_groups, index_groups, len(corpus))
    q_groups = load_groups(CACHE_PATHS[(args.arm, "structured")][1])[: len(queries)]
    qvecs = normalise(np.asarray([g[0] for g in q_groups], dtype=np.float32))
    sims = qvecs @ normalise(cvecs).T
    cosine_orders = [np.argsort(-sims[i]).tolist() for i in range(len(queries))]

    run_id = run_digest(
        corpus,
        queries,
        candidate_orders=cosine_orders,
        arm=args.arm,
        variant="structured",
        topk=args.topk,
        stride=args.stride,
        budget=args.budget,
        naive_overlap=0,
    )
    pointwise_prompt_id = hashlib.sha1(
        json.dumps(
            {"model": MODEL, "question": QUESTION, "version": PROMPT_VERSION},
            sort_keys=True,
        ).encode("utf8")
    ).hexdigest()[:10]
    pointwise_path = (
        ROOT
        / "scripts"
        / ".cache"
        / f"decider-pplx-decider-v1-3-{args.arm}-top{args.topk}-"
        f"{pointwise_prompt_id}-{run_id}.jsonl"
    )
    if not pointwise_path.exists() and args.reuse_legacy_cache:
        legacy_candidates = list(
            (ROOT / "scripts" / ".cache").glob(
                f"decider-pplx-decider-v1-3-{args.arm}-top{args.topk}-"
                f"{pointwise_prompt_id}.jsonl"
            )
        )
        if legacy_candidates:
            legacy_path = max(
                legacy_candidates, key=lambda path: path.stat().st_mtime_ns
            )
            pointwise_path.write_text(
                legacy_path.read_text(encoding="utf8"), encoding="utf8"
            )
            print(
                f"WARNING: migrated unverified legacy pointwise cache "
                f"{legacy_path.name} to {pointwise_path.name}"
            )
    if not pointwise_path.exists():
        raise SystemExit(
            f"no cached pointwise scores for this run: {pointwise_path.name}; "
            "run pointwise with --live first"
        )
    pointwise = {
        key: value[0] for key, value in load_scores(pointwise_path).items()
    }
    print(f"pointwise cache {pointwise_path.name}: {len(pointwise)} pairs")

    pid = prompt_id(args.group_size)
    cache_path = (
        ROOT
        / "scripts"
        / ".cache"
        / f"decider-packed-{args.arm}-top{args.topk}-g{args.group_size}-"
        f"{pid}-{run_id}.jsonl"
    )
    if not cache_path.exists() and args.reuse_legacy_cache:
        legacy_cache_path = (
            ROOT
            / "scripts"
            / ".cache"
            / f"decider-packed-{args.arm}-top{args.topk}-g{args.group_size}-{pid}.jsonl"
        )
        if legacy_cache_path.exists():
            cache_path.write_text(
                legacy_cache_path.read_text(encoding="utf8"), encoding="utf8"
            )
            print(
                f"WARNING: migrated unverified legacy packed cache "
                f"{legacy_cache_path.name} to {cache_path.name}"
            )

    packed: dict[tuple[int, int], float] = {}
    group_rows: list[dict] = []
    if cache_path.exists():
        for line in cache_path.read_text(encoding="utf8").splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            group_rows.append(row)
            for idx, score in zip(row["indices"], row["scores"]):
                packed[(int(row["q"]), int(idx))] = float(score)
    print(f"packed cache {cache_path.name}: {len(group_rows)} groups")

    todo: list[tuple[int, int, list[int]]] = []
    cached_groups = 0
    for i in range(len(queries)):
        candidates = cosine_orders[i][: args.topk]
        for start in range(0, len(candidates), args.group_size):
            group = candidates[start : start + args.group_size]
            if not all((i, int(idx)) in packed for idx in group):
                todo.append((i, start // args.group_size, group))
            else:
                cached_groups += 1
    print(f"groups to score: {len(todo)} | cached: {cached_groups}")

    quote_result = quote_texts(
        "perplexity",
        MODEL,
        [
            build_state(
                queries[i]["query"],
                [corpus[int(idx)]["text"] for idx in group],
            )
            + "\n"
            + json.dumps(build_questions(len(group)))
            for i, _, group in todo
        ],
        cached_requests=cached_groups,
        output_tokens_per_request=args.group_size,
        # Packed label/JSON text tokenizes more efficiently than code. The
        # 100-query run measured ~4.1 chars/token; 4.0 keeps the quote slightly
        # conservative without the 20% overshoot of the pointwise 3.6 ratio.
        chars_per_token=4.0,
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
        for i, g, group in todo[:3]:
            print(f"  q{i} group {g}: {len(group)} candidates")
        return 0
    if todo and not args.live:
        raise SystemExit(
            "missing cached packed scores; refusing live requests by default. "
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
                pool.submit(
                    score_group,
                    api_key,
                    limiter,
                    queries[i]["query"],
                    [corpus[int(idx)]["text"] for idx in group],
                ): (i, g, group)
                for i, g, group in todo
            }
            for done, future in enumerate(as_completed(futures), start=1):
                i, g, group = futures[future]
                try:
                    scores, tokens, elapsed = future.result()
                except Exception as exc:
                    errors += 1
                    print(f"\n  error q{i} group {g}: {exc}")
                    continue
                new_tokens += tokens
                row = {
                    "q": i,
                    "group": g,
                    "indices": [int(idx) for idx in group],
                    "scores": scores,
                    "tokens": tokens,
                    "elapsed": elapsed,
                }
                group_rows.append(row)
                with cache_path.open("a", encoding="utf8") as handle:
                    handle.write(json.dumps(row) + "\n")
                for idx, score in zip(group, scores):
                    packed[(i, int(idx))] = float(score)
                if done % 25 == 0 or done == len(todo):
                    print(f"  groups {done}/{len(todo)} | errors {errors}", end="\r")
        print()

    # Comparisons.
    correlations = []
    overlaps = []
    for i in range(len(queries)):
        candidates = cosine_orders[i][: args.topk]
        pairs = [
            (pointwise[(i, int(idx))], packed[(i, int(idx))])
            for idx in candidates
            if (i, int(idx)) in pointwise and (i, int(idx)) in packed
        ]
        if len(pairs) >= 2:
            correlations.append(spearman([a for a, _ in pairs], [b for _, b in pairs]))
            top_p = {
                int(idx)
                for idx in sorted(
                    candidates,
                    key=lambda idx: pointwise.get((i, int(idx)), -1),
                    reverse=True,
                )[:5]
            }
            top_k = {
                int(idx)
                for idx in sorted(
                    candidates,
                    key=lambda idx: packed.get((i, int(idx)), -1),
                    reverse=True,
                )[:5]
            }
            overlaps.append(len(top_p & top_k) / 5)

    pointwise_orders = orders_from_scores(cosine_orders, pointwise, args.topk)
    packed_orders = orders_from_scores(cosine_orders, packed, args.topk)

    packed_norm = {}
    for row in group_rows:
        values = np.asarray(row["scores"], dtype=float)
        if len(values) > 1 and values.std() > 1e-9:
            values = (values - values.mean()) / values.std()
        for idx, value in zip(row["indices"], values):
            packed_norm[(int(row["q"]), int(idx))] = float(value)
    packed_norm_orders = orders_from_scores(cosine_orders, packed_norm, args.topk)

    def show(name: str, orders: list[list[int]]) -> None:
        strict = evaluate(orders, corpus, queries, hit_strict)
        first = evaluate(orders, corpus, queries, hit_first_line)
        print(
            f"  {name:<12} r@5 {strict['r@5'] * 100:5.1f}%"
            f" | r@8 {strict['r@8'] * 100:5.1f}%"
            f" | r@20 {strict['r@20'] * 100:5.1f}%"
            f" | MRR {strict['mrr']:.3f}"
            f" | opening-line r@5 {first['r@5'] * 100:5.1f}%"
        )

    print("  ranking comparison:")
    show("pointwise", pointwise_orders)
    show("packed raw", packed_orders)
    show("packed norm", packed_norm_orders)
    print(
        f"  spearman mean {np.nanmean(correlations):.3f}"
        f" | median {np.nanmedian(correlations):.3f}"
        f" | min {np.nanmin(correlations):.3f}"
    )
    print(
        f"  top-5 overlap mean {np.mean(overlaps) * 100:.1f}%"
        f" | full 5/5 {sum(1 for x in overlaps if x == 1.0)}/{len(overlaps)}"
    )

    elapsed = [row["elapsed"] for row in group_rows]
    tokens = sum(row["tokens"] for row in group_rows)
    cost = tokens * 0.02 / 1_000_000
    actual_cost = new_tokens * 0.02 / 1_000_000
    print(
        f"  groups {len(group_rows)} | tokens {tokens:,} | ${cost:.4f}"
        f" | latency mean {np.mean(elapsed):.2f}s"
        f" p95 {np.percentile(elapsed, 95):.2f}s"
        f" | errors {errors}"
    )
    print(
        f"  quote ${quote_result.cost_usd:.4f}"
        f" (upper ${quote_result.upper_usd:.4f})"
        f" | actual ${actual_cost:.4f} ({new_tokens:,} new tokens)"
    )

    summary = {
        "arm": args.arm,
        "topk": args.topk,
        "group_size": args.group_size,
        "queries": len(queries),
        "groups": len(group_rows),
        "spearman_mean": float(np.nanmean(correlations)),
        "top5_overlap_mean": float(np.mean(overlaps)),
        "pointwise": evaluate(pointwise_orders, corpus, queries, hit_strict),
        "packed_raw": evaluate(packed_orders, corpus, queries, hit_strict),
        "packed_norm": evaluate(packed_norm_orders, corpus, queries, hit_strict),
        "tokens": tokens,
        "cost_usd": cost,
        "quoted_cost_usd": quote_result.cost_usd,
        "quoted_upper_usd": quote_result.upper_usd,
        "run_tokens": new_tokens,
        "actual_cost_usd": actual_cost,
        "latency_mean_s": float(np.mean(elapsed)),
        "latency_p95_s": float(np.percentile(elapsed, 95)),
        "errors": errors,
    }
    summary_path = (
        ROOT
        / "scripts"
        / ".cache"
        / f"packed-summary-{args.arm}-top{args.topk}-g{args.group_size}.json"
    )
    summary_path.write_text(json.dumps(summary, indent=2), encoding="utf8")
    print(f"  summary {summary_path.name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
