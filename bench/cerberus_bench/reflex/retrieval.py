"""Opt-in embedding and semantic search for a published Reflex snapshot."""

from __future__ import annotations

import argparse
import json
import math
import time
from collections import defaultdict
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol

from ..providers.live_transports import LiveReranker, build_embedding_provider
from .evidence import revision_of
from .publish import publish_view, read_view
from .relate_session import connect
from .view import GraphView, Node, NodeKey, SetProp, node_key_of


class Embedder(Protocol):
    provider: str
    model: str

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...
    def embed_document_groups(
        self, groups: Sequence[Sequence[str]]
    ) -> list[list[float]]: ...
    def embed_queries(self, texts: Sequence[str]) -> list[list[float]]: ...


class Reranker(Protocol):
    def rank(
        self, query: str, candidates: Sequence[str], *, top_k: int
    ) -> list[int]: ...


def _text(props: Mapping[str, Any]) -> str:
    return "\n\n".join(part for part in (props.get("context"), props["text"]) if part)


def _unit(vector: Sequence[float]) -> list[float]:
    magnitude = math.hypot(*vector)
    if not magnitude or not math.isfinite(magnitude):
        raise ValueError("embedding must have a finite, nonzero norm")
    return [float(value) / magnitude for value in vector]


def attach_embeddings(view: GraphView, provider: Embedder) -> GraphView:
    revision, _ = revision_of(view)
    chunks = sorted(
        (key, n.props) for key, n in view.nodes().items() if "Chunk" in n.labels
    )
    if not chunks:
        raise ValueError("snapshot has no chunks to embed")
    if provider.provider in {"pplx", "voyage-context"}:
        groups = defaultdict(list)
        for _, props in chunks:
            groups[props["path"]].append(props["text"])
        vectors = provider.embed_document_groups(list(groups.values()))
    else:
        vectors = provider.embed_documents([_text(props) for _, props in chunks])
    if len(vectors) != len(chunks) or len({len(v) for v in vectors}) != 1:
        raise ValueError("provider returned inconsistent chunk embeddings")
    ops = [
        SetProp(key, "semantic_vector", _unit(vector))
        for (key, _), vector in zip(chunks, vectors, strict=True)
    ]
    ops.extend(
        (
            SetProp(revision, "embedding_provider", provider.provider),
            SetProp(revision, "embedding_model", provider.model),
            SetProp(revision, "embedding_dimensions", len(vectors[0])),
        )
    )
    return view.apply(*ops)


def search(
    view: GraphView,
    query: str,
    provider: Embedder,
    *,
    top_k: int,
    reranker: Reranker | None = None,
) -> list[dict[str, Any]]:
    _, revision = revision_of(view)
    model = revision.props
    if (provider.provider, provider.model) != (
        model.get("embedding_provider"),
        model.get("embedding_model"),
    ):
        raise ValueError("query embedding model must match the indexed snapshot")
    if top_k < 1:
        raise ValueError("top_k must be positive")
    (vector,) = provider.embed_queries([query])
    unit = _unit(vector)
    candidates: list[tuple[float, NodeKey, Mapping[str, Any]]] = []
    for key, node in view.nodes().items():
        indexed = node.props.get("semantic_vector")
        if "Chunk" not in node.labels or indexed is None:
            continue
        if len(indexed) != len(unit):
            raise ValueError("query embedding dimensions differ from indexed chunks")
        score = math.fsum(a * b for a, b in zip(indexed, unit, strict=True))
        candidates.append((score, key, node.props))
    candidates.sort(key=lambda item: (-item[0], item[1]))
    best = candidates[:top_k]
    if reranker is not None and best:
        order = reranker.rank(
            query, [_text(props) for _, _, props in best], top_k=len(best)
        )
        best = [best[i] for i in order]
    return [
        {
            key: props[key]
            for key in ("path", "chunk_index", "start_line", "end_line", "text")
        }
        | {"cosine_score": score}
        for score, _, props in best
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    index = commands.add_parser("index")
    index.add_argument("--base", type=Path, required=True)
    index.add_argument("--target", type=Path, required=True)
    index.add_argument("--provider", default="voyage")
    index.add_argument("--model", default="voyage-4-large")
    index.add_argument("--dimensions", type=int, default=1024)
    query = commands.add_parser("query")
    query.add_argument("--base", type=Path, required=True)
    query.add_argument("--top-k", type=int, default=10)
    query.add_argument("--rerank", metavar="VOYAGE_MODEL")
    query.add_argument("query")
    args = parser.parse_args(argv)
    started = time.perf_counter()
    if not args.base.is_file():
        parser.error("--base must name a published .rl file")
    with connect(args.base) as db:
        if args.action == "index":
            view = read_view(db)
        else:
            rows = db.execute(
                "MATCH (n) WHERE n:Chunk OR n:ReflexRevision "
                "RETURN labels(n) AS labels, properties(n) AS props"
            )
            view = GraphView.from_records(
                {
                    node_key_of(row["labels"], row["props"]): Node(
                        frozenset(row["labels"]), row["props"]
                    )
                    for row in rows
                },
                {},
            )
    if args.action == "index":
        if args.base.resolve() == args.target.resolve():
            parser.error("publish embeddings to a separate .rl snapshot")
        provider = build_embedding_provider(
            args.provider, args.model, dimensions=args.dimensions
        )
        publish_view(attach_embeddings(view, provider), args.target)
        result = {"semantic_queryable_seconds": time.perf_counter() - started}
    else:
        _, revision = revision_of(view)
        props = revision.props
        if "embedding_model" not in props:
            parser.error("snapshot has no embeddings")
        provider = build_embedding_provider(
            props["embedding_provider"],
            props["embedding_model"],
            dimensions=props["embedding_dimensions"],
        )
        reranker = LiveReranker(args.rerank) if args.rerank else None
        hits = search(view, args.query, provider, top_k=args.top_k, reranker=reranker)
        result = {"semantic_query_seconds": time.perf_counter() - started, "hits": hits}
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
