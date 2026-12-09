#!/usr/bin/env python
"""Retrieval evaluation: naive word chunking vs cAST structural chunking.

    uv run --project api python scripts/eval_retrieval.py <repo>
    uv run --project api python scripts/eval_retrieval.py <repo> --lexical-only

Bench validity checks, all cheap:

* lexical baseline (BM25) -- if keyword matching scores as well as embeddings,
  the queries are solvable without semantics and the benchmark is saturated.
* shuffled control -- query text paired with the wrong answer; must score ~0,
  otherwise the hit definition is too loose.
* hit definitions -- `first_line` (chunk must contain the function's opening
  line), `strict` (any overlap with the function node), `unit` (doc comment plus
  function). A large gap between them means partial chunks are being rewarded.
* bootstrap confidence intervals -- 100 queries carry roughly +/-4 points.

The query set is doc comments. That is a known weakness: the text being searched
for is inside the chunk being indexed. The lexical baseline exists to expose
exactly that.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import pickle
import random
import re
import sys
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for entry in (ROOT, ROOT / "scripts"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))

import numpy as np
import tiktoken
import tree_sitter as ts
import tree_sitter_rust as tsr
from dotenv import load_dotenv

load_dotenv(ROOT / ".env")
load_dotenv()

from cost import Quote, format_quote, get_price, quote_embedding_units  # noqa: E402
from deepwiki_bench.legacy import (  # noqa: E402
    OfflineOnlyError,
    evaluate_retrieval,
)
from deepwiki_bench.models import Chunk, CodeSpan, Query, RankedResult  # noqa: E402

PARSER = ts.Parser(language=ts.Language(tsr.language()))
TOKEN_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
ENC = tiktoken.get_encoding("cl100k_base")
USAGE = {"tokens": 0}


# --------------------------------------------------------------------------
# corpus and queries
# --------------------------------------------------------------------------


def rust_files(root: Path, stride: int) -> list[Path]:
    files = sorted(p for p in root.rglob("*.rs") if "target" not in p.parts)
    return files[::stride]


def end_line(node) -> int:
    row, column = node.end_point
    return row if column == 0 and row > node.start_point.row else row + 1


def doc_queries(path: Path, text: str, min_doc: int, min_lines: int) -> list[dict]:
    root = PARSER.parse(text.encode("utf8")).root_node
    lines = text.splitlines()
    found: list[dict] = []
    seen: set[str] = set()

    stack = [root]
    while stack:
        node = stack.pop()
        if node.type == "function_item" and node.end_point.row - node.start_point.row >= min_lines:
            docs: list[str] = []
            i = node.start_point.row - 1
            while i >= 0 and lines[i].lstrip().startswith("///"):
                docs.append(lines[i].lstrip()[3:].strip())
                i -= 1
            docs.reverse()
            query = " ".join(docs).strip()
            key = query[:80]
            if len(query) >= min_doc and key not in seen:
                seen.add(key)
                found.append(
                    {
                        "query": query,
                        "file": str(path),
                        "doc_start": node.start_point.row + 1 - len(docs),
                        "start": node.start_point.row + 1,
                        "end": end_line(node),
                    }
                )
        stack.extend(node.children)
    return found


def naive_chunks(text: str, overlap: int | None = None) -> list[dict]:
    from adalflow.core.types import Document

    from api.config import configs
    from api.rag.pipeline import LineTrackingTextSplitter

    options = dict(configs["text_splitter"])
    if overlap is not None:
        options["chunk_overlap"] = overlap
    splitter = LineTrackingTextSplitter(**options)
    docs = splitter.call([Document(text=text, meta_data={})])
    return [
        {
            "text": d.text,
            "start": d.meta_data.get("start_line"),
            "end": d.meta_data.get("end_line"),
        }
        for d in docs
    ]


def structural_chunks(text: str, path: Path, budget: int) -> list[dict]:
    from adalflow.core.types import Document

    from api.config import configs
    from api.rag.pipeline import LineTrackingTextSplitter
    from api.rag.structural_splitter import TreeSitterStructuralSplitter

    splitter = TreeSitterStructuralSplitter(
        language="rust",
        max_chunk_size=budget,
        chunk_expansion=False,
        fallback_splitter=LineTrackingTextSplitter(**configs["text_splitter"]),
    )
    docs = splitter.call([Document(text=text, meta_data={"file_path": str(path)})])
    return [
        {
            "text": d.text,
            "start": (d.meta_data or {}).get("start_line"),
            "end": (d.meta_data or {}).get("end_line"),
        }
        for d in docs
    ]


# --------------------------------------------------------------------------
# rankers
# --------------------------------------------------------------------------


def retry_after_seconds(exc: Exception) -> float | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if not headers:
        return None
    try:
        return float(headers.get("retry-after"))
    except (TypeError, ValueError):
        return None


def embed(
    texts: list[str],
    model: str,
    dimensions: int | None,
    batch: int = 64,
    tpm: int = 700_000,
) -> np.ndarray:
    from openai import OpenAI

    client = OpenAI()
    vectors: list[list[float]] = []
    sent: list[tuple[float, int]] = []  # (monotonic time, tokens) inside the last minute

    def pace(tokens: int) -> None:
        """Keep the trailing minute under the token budget before sending."""
        now = time.monotonic()
        while sent and now - sent[0][0] > 60:
            sent.pop(0)
        used = sum(count for _, count in sent)
        if used + tokens > tpm:
            sleep_for = max(60 - (now - sent[0][0]) + 0.05, 0.05)
            print(f"  pacing {sleep_for:.1f}s to stay under {tpm:,} TPM")
            time.sleep(sleep_for)
            pace(tokens)
            return
        sent.append((now, tokens))

    for i in range(0, len(texts), batch):
        batch_texts = texts[i : i + batch]
        kwargs = {"model": model, "input": batch_texts}
        if dimensions:
            kwargs["dimensions"] = dimensions
        pace(sum(len(text) // 4 for text in batch_texts))
        for attempt in range(9):
            try:
                response = client.embeddings.create(**kwargs)
                break
            except Exception as exc:  # rate limits, transient 5xx
                if attempt == 8:
                    raise
                wait = retry_after_seconds(exc)
                if wait is None:
                    wait = 2**attempt + random.uniform(0, 0.75)
                print(f"  retry in {wait:.1f}s ({type(exc).__name__})      ")
                time.sleep(wait)
        usage = getattr(response, "usage", None)
        actual = getattr(usage, "total_tokens", None) if usage else None
        if actual:
            USAGE["tokens"] += int(actual)
            if sent:
                # Replace the estimate with what the API actually charged.
                sent[-1] = (sent[-1][0], int(actual))
        vectors.extend(item.embedding for item in response.data)
        print(f"  embedded {min(i + batch, len(texts))}/{len(texts)}", end="\r")
    print()
    array = np.asarray(vectors, dtype=np.float32)
    return array / np.linalg.norm(array, axis=1, keepdims=True)




CONTEXT_URL = os.environ.get(
    "PPLX_CONTEXT_URL",
    "https://api.voyageai.com/v1/contextualizedembeddings",
)


def cost_provider_for_run(provider: str) -> str:
    if provider == "openai":
        return "openai"
    if provider == "voyage":
        return "voyage"
    if "api.voyageai.com" in CONTEXT_URL:
        return "voyage"
    if "api.perplexity.ai" in CONTEXT_URL:
        return "perplexity"
    return "local"


def model_cache_suffix(model: str) -> str:
    """Keep non-default contextual models in their own cache namespace."""
    if model == "voyage-context-4":
        return ""
    slug = re.sub(r"[^A-Za-z0-9]+", "-", model).strip("-")
    return f"-{slug}" if slug else ""


def voyage_context_embed(
    groups: list[list[str]],
    model: str,
    input_type: str,
    output_dimension: int | None = None,
    tpm: int = 600_000,
    max_request_tokens: int = 20_000,
    max_document_tokens: int = 18_000,
) -> list[list[list[float]]]:
    """Contextualized embeddings: each inner list is one document's chunks.

    Returns one list of vectors per group, in chunk order.
    """
    import requests

    key = os.environ.get("VOYAGE_API_KEY")
    if not key:
        if "api.voyageai.com" in CONTEXT_URL:
            raise RuntimeError(
                "VOYAGE_API_KEY is not set; add it to .env or the environment"
            )
        key = "local"

    results: list[list[list[float]]] = [[] for _ in groups]
    sent: list[tuple[float, int]] = []

    # Contextualized embeddings have no truncation: a single document that
    # exceeds the window is rejected outright. Split oversized documents into
    # consecutive sub-documents; each part loses cross-part context, which is
    # unavoidable at the limit.
    parts: list[tuple[int, list[str]]] = []
    for index, group in enumerate(groups):
        current: list[str] = []
        tokens = 0
        for text in group:
            text_tokens = max(len(text) // 4, 1)
            if current and tokens + text_tokens > max_document_tokens:
                parts.append((index, current))
                current, tokens = [], 0
            current.append(text)
            tokens += text_tokens
        if current:
            parts.append((index, current))

    def pace(tokens: int) -> None:
        now = time.monotonic()
        while sent and now - sent[0][0] > 60:
            sent.pop(0)
        used = sum(count for _, count in sent)
        if used + tokens > tpm:
            time.sleep(max(60 - (now - sent[0][0]) + 0.05, 0.05))
            pace(tokens)
            return
        sent.append((now, tokens))

    start = 0
    while start < len(parts):
        batch: list[list[str]] = []
        tokens = 0
        cursor = start
        while cursor < len(parts) and len(batch) < 200:
            group = parts[cursor][1]
            group_tokens = sum(max(len(text) // 4, 1) for text in group)
            if batch and tokens + group_tokens > max_request_tokens:
                break
            batch.append(group)
            tokens += group_tokens
            cursor += 1

        pace(tokens)
        payload = None
        for attempt in range(9):
            response = requests.post(
                CONTEXT_URL,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json={
                    "inputs": batch,
                    "model": model,
                    "input_type": input_type,
                    **({"output_dimension": output_dimension} if output_dimension else {}),
                },
                timeout=300,
            )
            if response.status_code == 429:
                wait = response.headers.get("retry-after")
                time.sleep(float(wait) if wait else 2**attempt + random.uniform(0, 0.75))
                continue
            if response.status_code >= 400:
                print(f"  voyage error {response.status_code}: {response.text[:600]}")
            response.raise_for_status()
            payload = response.json()
            break
        if payload is None:
            raise RuntimeError("Voyage request failed after retries")

        usage = payload.get("usage", {}).get("total_tokens")
        if usage:
            USAGE["tokens"] += int(usage)
            if sent:
                sent[-1] = (sent[-1][0], int(usage))
        for offset, document in enumerate(payload["data"]):
            owner = parts[start + offset][0]
            items = sorted(document["data"], key=lambda item: item["index"])
            results[owner].extend(item["embedding"] for item in items)
        start += len(batch)
        print(f"  embedded {min(start, len(parts))}/{len(parts)} document parts", end="\r")
    print()
    return results


def group_corpus(corpus: list[dict]) -> list[list[int]]:
    """Corpus indices grouped by file, preserving chunk order within each file."""
    groups: dict[str, list[int]] = {}
    for index, chunk in enumerate(corpus):
        groups.setdefault(chunk["file"], []).append(index)
    return list(groups.values())


def groups_cache_path(
    key: str, groups: list[list[str]], output_dimension: int | None
) -> Path:
    digest = hashlib.sha1(
        "\x01".join("\x00".join(group) for group in groups).encode("utf8")
    ).hexdigest()[:16]
    return (
        ROOT
        / "scripts"
        / ".cache"
        / f"{key}-context-d{output_dimension}-{digest}.pkl"
    )


def texts_cache_path(
    key: str,
    texts: list[str],
    provider: str,
    voyage_dimensions: int | None,
) -> Path:
    digest = hashlib.sha1("\x00".join(texts).encode("utf8")).hexdigest()[:16]
    suffix = "" if provider == "openai" else f"-{provider}-d{voyage_dimensions}"
    return ROOT / "scripts" / ".cache" / f"{key}{suffix}-{digest}.npz"


def embed_groups_cached(
    key: str,
    groups: list[list[str]],
    model: str,
    input_type: str,
    tpm: int,
    output_dimension: int | None = None,
    allow_live: bool = False,
) -> list[list[list[float]]]:
    path = groups_cache_path(key, groups, output_dimension)
    if path.exists():
        print(f"  cached {path.name}")
        with path.open("rb") as handle:
            return pickle.load(handle)
    if not allow_live:
        raise OfflineOnlyError("retrieval embedding cache miss requires explicit live mode")
    groups_out = voyage_context_embed(
        groups, model, input_type, output_dimension=output_dimension, tpm=tpm
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        pickle.dump(groups_out, handle)
    return groups_out


def normalise(array: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(array, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return array / norms


VOYAGE_URL = "https://api.voyageai.com/v1/embeddings"


def voyage_embed(
    texts: list[str],
    model: str,
    input_type: str,
    output_dimension: int | None = None,
    batch: int = 64,
    tpm: int = 600_000,
) -> np.ndarray:
    """Voyage embeddings. input_type separates query and document roles."""
    import requests

    key = os.environ.get("VOYAGE_API_KEY")
    if not key:
        raise RuntimeError("VOYAGE_API_KEY is not set; add it to .env or the environment")

    vectors: list[list[float]] = []
    sent: list[tuple[float, int]] = []

    def pace(tokens: int) -> None:
        now = time.monotonic()
        while sent and now - sent[0][0] > 60:
            sent.pop(0)
        used = sum(count for _, count in sent)
        if used + tokens > tpm:
            time.sleep(max(60 - (now - sent[0][0]) + 0.05, 0.05))
            pace(tokens)
            return
        sent.append((now, tokens))

    for i in range(0, len(texts), batch):
        batch_texts = texts[i : i + batch]
        pace(sum(len(text) // 4 for text in batch_texts))
        for attempt in range(9):
            response = requests.post(
                VOYAGE_URL,
                headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                json={
                    "input": batch_texts,
                    "model": model,
                    "input_type": input_type,
                    **({"output_dimension": output_dimension} if output_dimension else {}),
                },
                timeout=120,
            )
            if response.status_code == 429:
                wait = response.headers.get("retry-after")
                time.sleep(float(wait) if wait else 2**attempt + random.uniform(0, 0.75))
                continue
            if response.status_code >= 400:
                print(f"  voyage error {response.status_code}: {response.text[:600]}")
            response.raise_for_status()
            payload = response.json()
            break
        usage = payload.get("usage", {}).get("total_tokens")
        if usage:
            USAGE["tokens"] += int(usage)
            if sent:
                sent[-1] = (sent[-1][0], int(usage))
        ordered = sorted(payload["data"], key=lambda item: item["index"])
        vectors.extend(item["embedding"] for item in ordered)
        print(f"  embedded {min(i + batch, len(texts))}/{len(texts)}", end="\r")
    print()
    array = np.asarray(vectors, dtype=np.float32)
    return array / np.linalg.norm(array, axis=1, keepdims=True)


def embed_cached(
    key: str,
    texts: list[str],
    model: str,
    dimensions: int | None,
    tpm: int,
    provider: str = "openai",
    input_type: str = "document",
    voyage_dimensions: int | None = None,
    allow_live: bool = False,
) -> np.ndarray:
    path = texts_cache_path(key, texts, provider, voyage_dimensions)
    if path.exists():
        print(f"  cached {path.name}")
        return np.load(path)["vectors"]
    if not allow_live:
        raise OfflineOnlyError("retrieval embedding cache miss requires explicit live mode")
    if provider == "voyage":
        vectors = voyage_embed(
            texts, model, input_type, output_dimension=voyage_dimensions, tpm=tpm
        )
    else:
        vectors = embed(texts, model, dimensions, tpm=tpm)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, vectors=vectors)
    return vectors


def bm25(chunks: list[dict], queries: list[dict], k1: float = 1.5, b: float = 0.75) -> np.ndarray:
    """Lexical baseline: if this matches embeddings, the queries are keyword-solvable."""
    docs = [Counter(TOKEN_RE.findall(c["text"].lower())) for c in chunks]
    lengths = np.array([sum(d.values()) for d in docs], dtype=np.float32)
    avgdl = float(lengths.mean()) if len(lengths) else 1.0

    df: Counter = Counter()
    for doc in docs:
        df.update(doc.keys())
    n = len(docs) or 1
    idf = {token: math.log(1 + (n - count + 0.5) / (count + 0.5)) for token, count in df.items()}

    scores = np.zeros((len(queries), len(docs)), dtype=np.float32)
    for row, query in enumerate(queries):
        terms = set(TOKEN_RE.findall(query["query"].lower()))
        for col, doc in enumerate(docs):
            dl = lengths[col] or 1.0
            total = 0.0
            for term in terms:
                tf = doc.get(term, 0)
                if not tf:
                    continue
                total += idf.get(term, 0.0) * tf * (k1 + 1) / (
                    tf + k1 * (1 - b + b * dl / avgdl)
                )
            scores[row, col] = total
    return scores


# --------------------------------------------------------------------------
# metrics
# --------------------------------------------------------------------------


def first_hit(query: dict, order, corpus: list[dict], span_start: int, span_end: int, mode: str) -> int:
    for position, idx in enumerate(order, start=1):
        chunk = corpus[int(idx)]
        if chunk["file"] != query["file"]:
            continue
        start, end = chunk["start"], chunk["end"]
        if start is None or end is None:
            continue
        if mode == "first_line":
            if start <= query["start"] <= end:
                return position
        elif start <= span_end and span_start <= end:
            return position
    return 0


def rank_metrics(corpus: list[dict], queries: list[dict], similarities: np.ndarray) -> dict:
    ranks = {"first_line": [], "strict": [], "unit": []}
    package_queries = [
        Query(
            id=str(index),
            text=query["query"],
            target=CodeSpan(
                file=query["file"],
                start_line=query["start"],
                end_line=query["end"],
            ),
        )
        for index, query in enumerate(queries)
    ]
    package_ranked: dict[str, list[RankedResult]] = {}
    for i, query in enumerate(queries):
        order = np.argsort(-similarities[i])
        package_ranked[str(i)] = [
            RankedResult(
                query_id=str(i),
                chunk=Chunk(
                    text=corpus[int(idx)].get("text", ""),
                    file=corpus[int(idx)].get("file", query["file"]),
                    start_line=corpus[int(idx)]["start"],
                    end_line=corpus[int(idx)]["end"],
                    variant="legacy",
                ),
                score=float(similarities[i, int(idx)]),
                rank=position,
            )
            for position, idx in enumerate(order, start=1)
        ]
        for mode in ranks:
            span_start = (
                query["start"]
                if mode != "unit"
                else query.get("doc_start", query["start"])
            )
            ranks[mode].append(
                first_hit(query, order, corpus, span_start, query["end"], mode)
            )

    def summarise(values: list[int]) -> dict:
        def recall_at(k: int) -> float:
            return sum(1 for r in values if r and r <= k) / max(len(values), 1)

        return {
            "recall@1": recall_at(1),
            "recall@5": recall_at(5),
            "recall@10": recall_at(10),
            "mrr": sum(1.0 / r for r in values if r) / max(len(values), 1),
            "misses": sum(1 for r in values if not r),
            "values": values,
        }

    result = {mode: summarise(values) for mode, values in ranks.items()}
    strict_result, _ = evaluate_retrieval(
        package_queries, package_ranked, k_values=(1, 5, 10)
    )
    result["strict"].update(strict_result.metrics)
    return result


def _legacy_retrieval_result(queries, ranked, *, k_values=(1, 5, 10)):
    """Call the package wrapper; kept as a small seam for parity tests."""
    from deepwiki_bench.legacy import evaluate_retrieval as package_evaluate_retrieval

    return package_evaluate_retrieval(queries, ranked, k_values=k_values)


def bootstrap_ci(values: list[int], k: int, samples: int = 2000) -> tuple[float, float]:
    hits = np.array([1.0 if r and r <= k else 0.0 for r in values])
    if not len(hits):
        return (0.0, 0.0)
    rng = np.random.default_rng(0)
    draws = rng.integers(0, len(hits), size=(samples, len(hits)))
    means = hits[draws].mean(axis=1)
    low, high = np.percentile(means, [2.5, 97.5])
    return float(low), float(high)


def report(label: str, metrics: dict, queries: list[dict]) -> None:
    for mode, measure in metrics.items():
        low, high = bootstrap_ci(measure["values"], 5)
        print(
            f"  {label:<9} {mode:<10}"
            f" r@1 {measure['recall@1'] * 100:5.1f}%"
            f" | r@5 {measure['recall@5'] * 100:5.1f}%"
            f" ({low * 100:.0f}-{high * 100:.0f})"
            f" | r@10 {measure['recall@10'] * 100:5.1f}%"
            f" | MRR {measure['mrr']:.3f}"
            f" | misses {measure['misses']}/{len(queries)}"
        )


# --------------------------------------------------------------------------
# entry
# --------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--stride", type=int, default=20)
    parser.add_argument("--queries", type=int, default=100)
    parser.add_argument("--budget", type=int, default=2000)
    parser.add_argument("--model", default="text-embedding-3-small")
    parser.add_argument("--dimensions", type=int, default=256)
    parser.add_argument("--provider", choices=["openai", "voyage", "voyage-context"], default="openai")
    parser.add_argument("--voyage-model", default="voyage-code-4")
    parser.add_argument(
        "--voyage-dimensions",
        type=int,
        default=1024,
        help="Voyage output_dimension (256/512/1024/2048)",
    )
    parser.add_argument(
        "--tpm",
        type=int,
        default=int(os.environ.get("EMBED_TPM", "600000")),
        help="token budget per minute (default 600k, below the 1M project limit)",
    )
    parser.add_argument("--lexical-only", action="store_true")
    parser.add_argument("--naive-overlap", type=int, default=None,
                        help="override the configured word overlap (e.g. 0)")
    parser.add_argument("--export", type=Path, default=None,
                        help="write the query set to JSON")
    parser.add_argument("--questions", type=Path, default=None,
                        help="use a JSON query set instead of doc comments")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--live", action="store_true", help="allow provider requests on embedding cache misses"
    )
    parser.add_argument(
        "--quote", action="store_true", help="print embedding cost quotes and exit"
    )
    parser.add_argument(
        "--max-cost",
        type=float,
        default=None,
        help="abort if the combined upper-bound quote exceeds this many dollars",
    )
    args = parser.parse_args()

    files = rust_files(args.path, args.stride)
    texts = {f: f.read_text(encoding="utf8", errors="replace") for f in files}
    print(f"files: {len(files)}")

    if args.questions:
        queries = json.loads(args.questions.read_text(encoding="utf8"))[: args.queries]
        print(f"queries: {len(queries)} (from {args.questions})")
    else:
        queries = []
        for file in files:
            queries.extend(doc_queries(file, texts[file], min_doc=60, min_lines=8))
        queries = queries[: args.queries]
        print(f"queries: {len(queries)} (doc comments)")

    if not queries:
        print("no queries; increase coverage with a smaller --stride")
        return 1

    if args.export:
        args.export.write_text(json.dumps(queries, indent=2), encoding="utf8")
        print(f"wrote {args.export}")

    perm = np.random.default_rng(1).permutation(len(queries))

    corpora: dict[str, list[dict]] = {}
    for variant in ("naive", "structured"):
        corpus: list[dict] = []
        for file in files:
            raw = (
                naive_chunks(texts[file], args.naive_overlap)
                if variant == "naive"
                else structural_chunks(texts[file], file, args.budget)
            )
            for chunk in raw:
                chunk["file"] = str(file)
                corpus.append(chunk)
        corpora[variant] = corpus

    model = args.model if args.provider == "openai" else args.voyage_model
    dims = args.dimensions if args.provider == "openai" else None
    model_suffix = (
        model_cache_suffix(args.voyage_model)
        if args.provider == "voyage-context"
        else ""
    )
    cache_keys = {
        "naive": f"corpus-naive-overlap{args.naive_overlap}",
        "structured": f"corpus-structured-{args.budget}",
    }

    cost_provider = cost_provider_for_run(args.provider)
    query_texts = [q["query"] for q in queries]
    if args.provider == "voyage-context":
        query_path = groups_cache_path(
            f"queries{model_suffix}",
            [[q["query"]] for q in queries],
            args.voyage_dimensions,
        )
    else:
        query_path = texts_cache_path(
            "queries", query_texts, args.provider, args.voyage_dimensions
        )
    query_cached = query_path.exists()

    quotes: list[Quote] = []
    for variant, corpus in corpora.items():
        if args.provider == "voyage-context":
            index_groups = group_corpus(corpus)
            corpus_path = groups_cache_path(
                f"{cache_keys[variant]}-{args.budget}{model_suffix}",
                [[corpus[i]["text"] for i in group] for group in index_groups],
                args.voyage_dimensions,
            )
        else:
            corpus_path = texts_cache_path(
                cache_keys[variant],
                [chunk["text"] for chunk in corpus],
                args.provider,
                args.voyage_dimensions,
            )
        quote_result = quote_embedding_units(
            cost_provider,
            model,
            query_texts=query_texts,
            corpus_texts={variant: [chunk["text"] for chunk in corpus]},
            query_cached=query_cached,
            corpus_cached={variant: corpus_path.exists()},
            # cl100k is the project's comparison tokenizer; Voyage/Perplexity
            # tokenizers differ, but this is closer than chars/3.6 for code.
            token_estimator=lambda text: len(ENC.encode(text)),
        )
        quotes.append(quote_result)
        print(f"  quote ({variant}):")
        print(format_quote(quote_result))
        # The first variant pays for the query cache; later variants reuse it.
        query_cached = True

    total_cost = sum(quote.cost_usd for quote in quotes)
    total_upper = sum(quote.upper_usd for quote in quotes)
    print(f"  combined quote: ${total_cost:.4f} (upper ${total_upper:.4f})")
    if args.max_cost is not None and total_upper > args.max_cost:
        print(
            f"  BUDGET: upper estimate ${total_upper:.4f}"
            f" exceeds max ${args.max_cost:.4f}"
        )
        return 2
    if args.quote:
        return 0

    USAGE["tokens"] = 0
    for variant, corpus in corpora.items():
        print(f"\n{variant}: {len(corpus)} chunks")
        if args.provider != "openai":
            token_sizes = [len(ENC.encode(chunk["text"])) for chunk in corpus]
            largest = max(token_sizes) if token_sizes else 0
            mean = sum(token_sizes) // max(len(token_sizes), 1)
            print(
                f"  tokens (cl100k) mean {mean} max {largest}"
                f" | Voyage est. ~{int(mean * 1.2)}-{int(largest * 1.2)}"
                f" | per-chunk limit 32,000"
            )

        lexical = bm25(corpus, queries)
        print("  lexical baseline (BM25):")
        report("bm25", rank_metrics(corpus, queries, lexical), queries)
        print("  shuffled control (should be ~0):")
        report("shuffled", rank_metrics(corpus, queries, lexical[perm]), queries)

        if args.lexical_only or args.dry_run:
            continue

        if args.provider == "voyage-context":
            q_groups = embed_groups_cached(
                f"queries{model_suffix}",
                [[q["query"]] for q in queries],
                model,
                "query",
                args.tpm,
                args.voyage_dimensions,
                args.live,
            )
            qvecs = normalise(np.asarray([group[0] for group in q_groups], dtype=np.float32))

            index_groups = group_corpus(corpus)
            c_groups = embed_groups_cached(
                f"{cache_keys[variant]}-{args.budget}{model_suffix}",
                [[corpus[i]["text"] for i in group] for group in index_groups],
                model,
                "document",
                args.tpm,
                args.voyage_dimensions,
                args.live,
            )
            cvecs = np.zeros((len(corpus), qvecs.shape[1]), dtype=np.float32)
            for vectors, indices in zip(c_groups, index_groups):
                for vector, index in zip(vectors, indices):
                    cvecs[index] = vector
            cvecs = normalise(cvecs)
        else:
            qvecs = embed_cached(
                "queries",
                [q["query"] for q in queries],
                model,
                dims,
                args.tpm,
                args.provider,
                "query",
                args.voyage_dimensions,
                args.live,
            )
            cvecs = embed_cached(
                cache_keys[variant],
                [chunk["text"] for chunk in corpus],
                model,
                dims,
                args.tpm,
                args.provider,
                "document",
                args.voyage_dimensions,
                args.live,
            )

        print(f"  embeddings ({model}, provider {args.provider}):")
        report("embed", rank_metrics(corpus, queries, qvecs @ cvecs.T), queries)

    if not (args.lexical_only or args.dry_run):
        actual_tokens = USAGE["tokens"]
        price = get_price(cost_provider, model)
        actual_cost = actual_tokens * price.input_per_million / 1_000_000
        print(
            f"\n  quote ${total_cost:.4f} (upper ${total_upper:.4f})"
            f" | actual ${actual_cost:.4f} ({actual_tokens:,} new tokens)"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
