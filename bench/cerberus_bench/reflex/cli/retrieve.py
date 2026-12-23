"""Index and query semantic embeddings in published Reflex snapshots."""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

from ..adapters.relate.store import RelateStore
from ..adapters.retrieval import LiveReranker, build_embedding_provider
from ..app.retrieval.retrieval import attach_embeddings, search
from ..app.evidence import revision_of
from ..model.graph.snapshot import GraphSnapshot, SnapshotTarget
from ..ports.graph.store import GraphStore, GraphStoreError

from ._common import open_snapshot


def main(
    argv: list[str] | None = None,
    *,
    graph_store: GraphStore | None = None,
    embedder_factory: Any = None,
    reranker_factory: Any = None,
) -> int:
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

    store = graph_store if graph_store is not None else RelateStore()
    try:
        view = open_snapshot(store, args.base)
    except GraphStoreError as exc:
        parser.error(f"--base must name a published .rl file: {exc}")
    result: dict[str, Any]
    if args.action == "index":
        if args.base.resolve() == args.target.resolve():
            parser.error("publish embeddings to a separate .rl snapshot")
        factory = (
            embedder_factory
            if embedder_factory is not None
            else build_embedding_provider
        )
        provider = factory(args.provider, args.model, dimensions=args.dimensions)
        indexed = attach_embeddings(view, provider)
        store.publish(GraphSnapshot.from_graph(indexed), SnapshotTarget(args.target))
        result = {"semantic_queryable_seconds": time.perf_counter() - started}
    else:
        _key, revision = revision_of(view)
        props = revision.props
        if "embedding_model" not in props:
            parser.error("snapshot has no embeddings")
        factory = (
            embedder_factory
            if embedder_factory is not None
            else build_embedding_provider
        )
        provider = factory(
            props["embedding_provider"],
            props["embedding_model"],
            dimensions=props["embedding_dimensions"],
        )
        reranker_ctor = (
            reranker_factory if reranker_factory is not None else LiveReranker
        )
        reranker = reranker_ctor(args.rerank) if args.rerank else None
        hits = search(view, args.query, provider, top_k=args.top_k, reranker=reranker)
        result = {
            "semantic_query_seconds": time.perf_counter() - started,
            "hits": hits,
        }
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
