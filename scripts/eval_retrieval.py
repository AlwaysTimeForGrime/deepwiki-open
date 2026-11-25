#!/usr/bin/env python
"""Retrieval evaluation: naive word chunking vs cAST structural chunking.

Builds a small query set from doc comments in a Rust repository, indexes a
sample of that repository under each chunker, and measures whether the chunk
containing the documented function is retrieved.

    uv run --project api python scripts/eval_retrieval.py C:\\path\\to\\repo

Queries are natural-language doc comments; the answer is the chunk overlapping
the function they document. This is a proxy: the doc comment lives inside the
chunk, so both variants get an easy signal. It measures the *gap* between
chunkers, not the paper's benchmark, and it favours the chunker with more
chunks (more chances to hit), which is the naive one.
"""

from __future__ import annotations

import argparse
import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import numpy as np
import tree_sitter as ts
import tree_sitter_rust as tsr
from dotenv import load_dotenv

load_dotenv(ROOT / ".env")
load_dotenv()

PARSER = ts.Parser(language=ts.Language(tsr.language()))


# --------------------------------------------------------------------------
# corpus
# --------------------------------------------------------------------------


def rust_files(root: Path, stride: int) -> list[Path]:
    files = sorted(p for p in root.rglob("*.rs") if "target" not in p.parts)
    return files[::stride]


def end_line(node) -> int:
    row, column = node.end_point
    return row if column == 0 and row > node.start_point.row else row + 1


def doc_queries(path: Path, text: str, min_doc: int, min_lines: int) -> list[dict]:
    """Functions that carry a `///` doc comment become (query, answer) pairs."""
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
                        # A doc comment is a sibling of the item, so the
                        # chunk holding it is often not the chunk holding the
                        # function. Track both spans.
                        "doc_start": node.start_point.row + 1 - len(docs),
                        "start": node.start_point.row + 1,
                        "end": end_line(node),
                    }
                )
        stack.extend(node.children)
    return found


def naive_chunks(text: str) -> list[dict]:
    from adalflow.core.types import Document

    from api.config import configs
    from api.rag.pipeline import LineTrackingTextSplitter

    splitter = LineTrackingTextSplitter(**configs["text_splitter"])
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
# embeddings and scoring
# --------------------------------------------------------------------------


def embed(texts: list[str], model: str, dimensions: int | None, batch: int = 64) -> np.ndarray:
    from openai import OpenAI

    client = OpenAI()
    vectors: list[list[float]] = []
    for i in range(0, len(texts), batch):
        kwargs = {"model": model, "input": texts[i : i + batch]}
        if dimensions:
            kwargs["dimensions"] = dimensions
        response = client.embeddings.create(**kwargs)
        vectors.extend(item.embedding for item in response.data)
        print(f"  embedded {min(i + batch, len(texts))}/{len(texts)}", end="\r")
    print()
    array = np.asarray(vectors, dtype=np.float32)
    return array / np.linalg.norm(array, axis=1, keepdims=True)


def embed_cached(key: str, texts: list[str], model: str, dimensions: int | None) -> np.ndarray:
    """Reuse embeddings across metric changes; keyed by content and model."""
    digest = hashlib.sha1("\x00".join(texts).encode("utf8")).hexdigest()[:16]
    path = ROOT / "scripts" / ".cache" / f"{key}-{digest}.npz"
    if path.exists():
        return np.load(path)["vectors"]
    vectors = embed(texts, model, dimensions)
    path.parent.mkdir(parents=True, exist_ok=True)
    np.savez(path, vectors=vectors)
    return vectors


def rank_metrics(
    corpus: list[dict], queries: list[dict], qvecs: np.ndarray, cvecs: np.ndarray
) -> dict:
    similarities = qvecs @ cvecs.T

    def first_hit(query: dict, order, span_start: int, span_end: int) -> int:
        for position, idx in enumerate(order, start=1):
            chunk = corpus[int(idx)]
            if chunk["file"] != query["file"]:
                continue
            start, end = chunk["start"], chunk["end"]
            if start is None or end is None:
                continue
            if start <= span_end and span_start <= end:
                return position
        return 0

    ranks: dict[str, list[int]] = {"strict": [], "unit": []}
    for i, query in enumerate(queries):
        order = np.argsort(-similarities[i])
        ranks["strict"].append(first_hit(query, order, query["start"], query["end"]))
        ranks["unit"].append(
            first_hit(query, order, query.get("doc_start", query["start"]), query["end"])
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
        }

    return {"strict": summarise(ranks["strict"]), "unit": summarise(ranks["unit"])}


# --------------------------------------------------------------------------
# entry
# --------------------------------------------------------------------------


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("path", type=Path)
    parser.add_argument("--stride", type=int, default=20, help="index every Nth file")
    parser.add_argument("--queries", type=int, default=100)
    parser.add_argument("--budget", type=int, default=2000)
    parser.add_argument("--model", default="text-embedding-3-small")
    parser.add_argument("--dimensions", type=int, default=256)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    files = rust_files(args.path, args.stride)
    print(f"files: {len(files)}")

    texts = {f: f.read_text(encoding="utf8", errors="replace") for f in files}

    queries: list[dict] = []
    for file in files:
        for query in doc_queries(file, texts[file], min_doc=60, min_lines=8):
            query["file"] = str(file)
            queries.append(query)
    queries = queries[: args.queries]
    print(f"queries: {len(queries)}")
    if not queries:
        print("no documented functions found; increase --stride coverage")
        return 1

    for variant, builder in (
        ("naive", lambda t, f: naive_chunks(t)),
        ("structured", lambda t, f: structural_chunks(t, f, args.budget)),
    ):
        corpus: list[dict] = []
        for file in files:
            for chunk in builder(texts[file], file):
                chunk["file"] = str(file)
                corpus.append(chunk)

        chars = sum(len(c["text"]) for c in corpus) + sum(len(q["query"]) for q in queries)
        print(
            f"\n{variant}: {len(corpus)} chunks, "
            f"~{chars // 4:,} tokens to embed"
        )
        if args.dry_run:
            continue

        qvecs = embed_cached(
            "queries", [q["query"] for q in queries], args.model, args.dimensions
        )
        cvecs = embed_cached(
            f"corpus-{variant}", [c["text"] for c in corpus], args.model, args.dimensions
        )
        metrics = rank_metrics(corpus, queries, qvecs, cvecs)
        for label, measure in metrics.items():
            print(
                f"  {label:<6}"
                f" recall@1 {measure['recall@1'] * 100:.1f}%"
                f" | recall@5 {measure['recall@5'] * 100:.1f}%"
                f" | recall@10 {measure['recall@10'] * 100:.1f}%"
                f" | MRR {measure['mrr']:.3f}"
                f" | misses {measure['misses']}/{len(queries)}"
            )

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
