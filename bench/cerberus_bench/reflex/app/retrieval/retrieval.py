"""Semantic indexing and querying over an application-owned working graph."""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Mapping, Sequence
from typing import Any

from ...model.graph.changes import SetProp
from ...model.graph.records import NodeKey
from ...model.retrieval.retrieval import IndexMetadata, SearchHit
from ...ports.graph.reader import GraphReader
from ...ports.retrieval.embedder import Embedder
from ...ports.retrieval.reranker import Reranker
from ..evidence.binding import require_stamped, revision_of
from ..pipeline.working_graph import GraphView

_GROUPED_PROVIDERS = frozenset({"pplx", "voyage-context"})
_EMBEDDING_FIELDS = ("embedding_provider", "embedding_model", "embedding_dimensions")


def _text(props: Mapping[str, Any]) -> str:
    return "\n\n".join(part for part in (props.get("context"), props["text"]) if part)


def _unit(vector: Sequence[float]) -> list[float]:
    magnitude = math.hypot(*vector)
    if not magnitude or not math.isfinite(magnitude):
        raise ValueError("embedding must have a finite, nonzero norm")
    return [float(value) / magnitude for value in vector]


def _valid_batch(vectors: Any, expected: int) -> list[list[float]]:
    try:
        values = list(vectors)
    except TypeError as exc:
        raise ValueError("provider returned inconsistent chunk embeddings") from exc
    if len(values) != expected:
        raise ValueError("provider returned inconsistent chunk embeddings")
    try:
        widths = {len(vector) for vector in values}
    except TypeError as exc:
        raise ValueError("provider returned inconsistent chunk embeddings") from exc
    if len(widths) != 1:
        raise ValueError("provider returned inconsistent chunk embeddings")
    return values


def _embedding_fields(props: Mapping[str, Any]) -> tuple[str, str, int] | None:
    """Return the validated embedding identity, or ``None`` when unindexed.

    A partially recorded or malformed identity is a corrupt index, not an
    absent one, so it raises ``ValueError``.
    """
    values = {field: props.get(field) for field in _EMBEDDING_FIELDS}
    if all(value is None for value in values.values()):
        return None
    provider = values["embedding_provider"]
    model = values["embedding_model"]
    dimensions = values["embedding_dimensions"]
    if not isinstance(provider, str) or not provider:
        raise ValueError("embedding_provider must be a non-empty string")
    if not isinstance(model, str) or not model:
        raise ValueError("embedding_model must be a non-empty string")
    if (
        isinstance(dimensions, bool)
        or not isinstance(dimensions, int)
        or dimensions <= 0
    ):
        raise ValueError("embedding_dimensions must be a positive integer")
    return provider, model, dimensions


def index_metadata(view: GraphReader) -> IndexMetadata | None:
    """Return the embedding identity recorded on the snapshot, if indexed.

    ``None`` means no embedding metadata was recorded; a partially or
    invalidly recorded index raises ``ValueError``.
    """
    _key, revision = revision_of(view)
    fields = _embedding_fields(revision.props)
    if fields is None:
        return None
    provider, model, dimensions = fields
    return IndexMetadata(provider=provider, model=model, dimensions=dimensions)


def attach_embeddings(view: GraphReader, provider: Embedder) -> GraphView:
    """Attach normalized chunk vectors and embedding metadata to a snapshot."""
    working = view if isinstance(view, GraphView) else GraphView.from_reader(view)
    require_stamped(working)
    if not isinstance(provider.provider, str) or not provider.provider:
        raise ValueError("embedding provider identity must be a non-empty string")
    if not isinstance(provider.model, str) or not provider.model:
        raise ValueError("embedding model identity must be a non-empty string")
    revision, _ = revision_of(working)
    def _chunk_sort_key(item: tuple[NodeKey, Mapping[str, Any]]) -> NodeKey:
        return item[0]

    chunks = sorted(
        (
            (key, node.props)
            for key, node in working.nodes().items()
            if "Chunk" in node.labels
        ),
        key=_chunk_sort_key,
    )
    if not chunks:
        raise ValueError("snapshot has no chunks to embed")
    keys = [key for key, _props in chunks]
    if provider.provider in _GROUPED_PROVIDERS:
        groups: dict[str, list[tuple[NodeKey, str]]] = defaultdict(list)
        for key, props in chunks:
            groups[str(props["path"])].append((key, str(props["text"])))
        vectors = _valid_batch(
            provider.embed_document_groups(
                [[text for _key, text in group] for group in groups.values()]
            ),
            len(chunks),
        )
        aligned_keys = [key for group in groups.values() for key, _text_value in group]
    else:
        vectors = _valid_batch(
            provider.embed_documents([_text(props) for _key, props in chunks]),
            len(chunks),
        )
        aligned_keys = keys
    vector_by_key = dict(zip(aligned_keys, vectors, strict=True))
    ops = [
        SetProp(key, "semantic_vector", _unit(vector_by_key[key])) for key in keys
    ]
    ops.extend(
        (
            SetProp(revision, "embedding_provider", provider.provider),
            SetProp(revision, "embedding_model", provider.model),
            SetProp(revision, "embedding_dimensions", len(vectors[0])),
        )
    )
    return working.apply(*ops)


def _stored_vector(indexed: object, dimensions: int) -> Sequence[int | float]:
    """Return a validated stored chunk vector or raise ``ValueError``."""
    if not isinstance(indexed, (list, tuple)) or any(
        isinstance(value, bool)
        or not isinstance(value, (int, float))
        or not math.isfinite(value)
        for value in indexed
    ):
        raise ValueError("indexed chunk has a malformed semantic_vector")
    if len(indexed) != dimensions:
        raise ValueError(
            "stored chunk embedding dimensions differ from recorded index metadata"
        )
    return indexed


def _rerank_order(order: Any, size: int) -> list[int]:
    """Validate a reranker's permutation of ``range(size)`` before indexing."""
    if (
        not isinstance(order, (list, tuple))
        or len(order) != size
        or any(type(index) is not int or not 0 <= index < size for index in order)
        or len(set(order)) != size
    ):
        raise ValueError("reranker must return each candidate index exactly once")
    return list(order)


def search(
    view: GraphReader,
    query: str,
    provider: Embedder,
    *,
    top_k: int,
    reranker: Reranker | None = None,
) -> list[dict[str, Any]]:
    """Rank indexed chunks by cosine similarity with deterministic ties.

    The recorded provider, model, and dimensions must match the query embedder
    and the query vector width, and every stored chunk vector must have the
    recorded width. Chunks missing ``semantic_vector`` make the index
    incomplete and raise ``ValueError`` rather than being silently skipped.
    """
    recorded = index_metadata(view)
    if recorded is None:
        raise ValueError("snapshot has no embedding metadata")
    if (provider.provider, provider.model) != (recorded.provider, recorded.model):
        raise ValueError("query embedding model must match the indexed snapshot")
    if top_k < 1:
        raise ValueError("top_k must be positive")
    query_vectors = list(provider.embed_queries([query]))
    if len(query_vectors) != 1:
        raise ValueError("provider must return one embedding per query")
    (vector,) = query_vectors
    if len(vector) != recorded.dimensions:
        raise ValueError(
            "query embedding dimensions differ from recorded index metadata"
        )
    unit = _unit(vector)
    candidates: list[tuple[float, NodeKey, Mapping[str, Any]]] = []
    chunks = 0
    missing = 0
    for key, node in view.nodes().items():
        if "Chunk" not in node.labels:
            continue
        chunks += 1
        indexed = node.props.get("semantic_vector")
        if indexed is None:
            missing += 1
            continue
        vector = _stored_vector(indexed, recorded.dimensions)
        score = math.fsum(
            left * right for left, right in zip(vector, unit, strict=True)
        )
        candidates.append((score, key, node.props))
    if missing:
        raise ValueError(
            "indexed snapshot is incomplete: "
            f"{missing} of {chunks} chunks lack semantic_vector"
        )
    if not candidates:
        raise ValueError("snapshot has indexed metadata but no chunk vectors")
    def _candidate_key(
        item: tuple[float, NodeKey, Mapping[str, Any]],
    ) -> tuple[float, NodeKey]:
        return (-item[0], item[1])

    candidates.sort(key=_candidate_key)
    best = candidates[:top_k]
    if reranker is not None and best:
        order = reranker.rank(
            query,
            [_text(props) for _score, _key, props in best],
            top_k=len(best),
        )
        best = [best[index] for index in _rerank_order(order, len(best))]
    return [
        SearchHit(
            path=props["path"],
            chunk_index=props["chunk_index"],
            start_line=props["start_line"],
            end_line=props["end_line"],
            text=props["text"],
            cosine_score=score,
        ).as_dict()
        for score, _key, props in best
    ]


__all__ = ["attach_embeddings", "index_metadata", "search"]
