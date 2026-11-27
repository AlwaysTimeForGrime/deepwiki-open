#!/usr/bin/env python
"""Payload purity: how much of the retrieved context actually belongs to the target?

Recall metrics only ask whether a chunk touches the target. They cannot see that
a word chunk also dragged in the tail of the previous function, or two hundred
lines of unrelated code after the symbol. For a generator, that noise competes
for attention and context window.

Everything here is offline: chunks, ground-truth spans and cached vectors. No
API calls.

    uv run --project api python scripts/eval_purity.py <repo> --variant structured

Metrics, per query and averaged over the query set at k = 5 and 8:

* line purity   - share of retrieved lines that fall inside the target span
* token purity  - same, weighted by chunk token counts (what the model reads)
* spill rate    - share of retrieved chunks containing any line outside the span
"""

from __future__ import annotations

import argparse
import glob
import hashlib
import json
import pickle
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for entry in (ROOT, ROOT / "bench", ROOT / "scripts"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

import numpy as np
import tiktoken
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
from deepwiki_bench.evaluators import PurityEvaluator  # noqa: E402
from deepwiki_bench.models import Chunk, CodeSpan, Query, RankedResult  # noqa: E402

ENC = tiktoken.get_encoding("cl100k_base")


def load_groups(pattern: str, expected: int, exact: bool = True) -> list:
    for path in glob.glob(str(ROOT / "scripts" / ".cache" / pattern)):
        with open(path, "rb") as handle:
            groups = pickle.load(handle)
        if (len(groups) == expected) if exact else (len(groups) >= expected):
            return groups
    raise SystemExit(f"no cache covering {expected} items matching {pattern}")


def rerank_order(query: dict, candidates: list[int], corpus: list[dict], model: str) -> list[int] | None:
    documents = [corpus[j]["text"] for j in candidates]
    digest = hashlib.sha1(
        (model + "\x00" + query["query"] + "\x00" + "\x00".join(documents)).encode("utf8")
    ).hexdigest()[:16]
    path = ROOT / "scripts" / ".cache" / f"rerank-{model}-{digest}.json"
    if not path.exists():
        return None
    positions = json.loads(path.read_text(encoding="utf8"))
    return [candidates[p] for p in positions]


def overlap_of(chunk: dict, query: dict) -> tuple[int, int] | None:
    start, end = chunk["start"], chunk["end"]
    if start is None or end is None:
        return None
    span = max(end - start + 1, 1)
    overlap = max(0, min(end, query["end"]) - max(start, query["start"]) + 1)
    return overlap, span


def measure(corpus: list[dict], queries: list[dict], orders: list[list[int]], k: int) -> dict:
    """Two families of numbers.

    Unconditional purity over the whole top-k is dominated by the k-1 unrelated
    chunks, so with one relevant chunk it cannot exceed 1/k and mostly restates
    recall. The conditional numbers look only at the chunk that actually
    contains the target: that is where boundary bleed shows up.
    """
    query_models = [
        Query(
            id=str(index),
            text=query["query"],
            target=CodeSpan(file=query["file"], start_line=query["start"], end_line=query["end"]),
        )
        for index, query in enumerate(queries)
    ]
    ranked = {}
    for query_index, order in enumerate(orders):
        ranked[str(query_index)] = tuple(
            RankedResult(
                query_id=str(query_index),
                chunk=Chunk(
                    text=corpus[index]["text"],
                    file=corpus[index]["file"],
                    start_line=corpus[index]["start"],
                    end_line=corpus[index]["end"],
                    variant="legacy",
                ),
                score=0.0,
                rank=rank + 1,
            )
            for rank, index in enumerate(order[:k])
            if corpus[index]["start"] is not None and corpus[index]["end"] is not None
        )

    result, _ = PurityEvaluator(k_values=(k,), tokenizer=lambda text: ENC.encode(text)).evaluate(
        query_models, ranked
    )
    values = result.metrics
    tokens = sum(
        len(ENC.encode(corpus[index]["text"]))
        for order in orders
        for index in order[:k]
        if corpus[index]["start"] is not None and corpus[index]["end"] is not None
    )
    per_query = result.per_query
    return {
        "line_purity": values[f"line_purity@{k}"],
        "token_purity": values[f"token_purity@{k}"],
        "spill_rate": values[f"spill_rate@{k}"],
        "tokens": tokens,
        "hits": sum(per_query[str(index)][f"hit_line_purity@{k}"] > 0 for index in range(len(queries))),
        "hit_line_purity": values[f"hit_line_purity@{k}"],
        "hit_token_purity": values[f"hit_token_purity@{k}"],
        "hit_spill": values[f"hit_spill@{k}"],
        "coverage": values[f"coverage@{k}"],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--variant", choices=["naive", "structured"], required=True)
    parser.add_argument("--stride", type=int, default=20)
    parser.add_argument("--budget", type=int, default=1400)
    parser.add_argument("--naive-overlap", type=int, default=0)
    parser.add_argument("--models", default="none,rerank-3,rerank-3-lite")
    args = parser.parse_args()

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
    index_groups = group_corpus(corpus)
    if args.variant == "naive":
        prefix = f"corpus-naive-overlap{args.naive_overlap}-{args.budget}-context-d1024-*.pkl"
    else:
        prefix = f"corpus-structured-{args.budget}-{args.budget}-context-d1024-*.pkl"
    corpus_groups = load_groups(prefix, len(index_groups))
    dims = len(corpus_groups[0][0])
    cvecs = np.zeros((len(corpus), dims), dtype=np.float32)
    for vectors, indices in zip(corpus_groups, index_groups):
        for vector, index in zip(vectors, indices):
            cvecs[index] = vector
    cvecs = normalise(cvecs)

    query_groups = load_groups("queries-context-d1024-*.pkl", len(queries), exact=False)[: len(queries)]
    qvecs = normalise(np.asarray([g[0] for g in query_groups], dtype=np.float32))

    cosine = [np.argsort(-(qvecs[i] @ cvecs.T)).tolist() for i in range(len(queries))]

    print(f"{args.variant}: {len(corpus)} chunks | {len(queries)} queries")
    for model in [m.strip() for m in args.models.split(",") if m.strip()]:
        if model == "none":
            orders = cosine
        else:
            orders = []
            missing = 0
            for i, query in enumerate(queries):
                candidates = cosine[i][:20]
                order = rerank_order(query, candidates, corpus, model)
                if order is None:
                    missing += 1
                    order = candidates
                orders.append(order)
            if missing:
                print(f"  {model}: {missing} rerank results missing from cache, used cosine order")
        for k in (5, 8):
            m = measure(corpus, queries, orders, k)
            print(
                f"  {model:<11} k={k}"
                f" | all: line {m['line_purity'] * 100:5.1f}% tok {m['token_purity'] * 100:5.1f}%"
                f" | hit chunks ({m['hits']}): line {m['hit_line_purity'] * 100:5.1f}%"
                f" tok {m['hit_token_purity'] * 100:5.1f}%"
                f" spill {m['hit_spill'] * 100:4.1f}%"
                f" | target coverage {m['coverage'] * 100:5.1f}%"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
