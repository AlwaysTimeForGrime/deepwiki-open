"""Small provider contracts used by the offline benchmark adapters."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, TypeAlias, runtime_checkable

EmbeddingVector: TypeAlias = Sequence[float]
EmbeddingBatch: TypeAlias = Sequence[EmbeddingVector]
RankingOrder: TypeAlias = Sequence[int | str]


@runtime_checkable
class EmbeddingProvider(Protocol):
    """Provider capable of embedding document and query text batches."""

    def embed_documents(self, texts: Sequence[str]) -> EmbeddingBatch:
        ...

    def embed_queries(self, texts: Sequence[str]) -> EmbeddingBatch:
        ...


@runtime_checkable
class RerankingProvider(Protocol):
    """Provider returning the cached order for a query's candidates."""

    def rank(self, query: str, candidates: Sequence[str]) -> RankingOrder:
        ...


# The implementation plan calls this contract ``Reranker``; keep both names
# available while the package settles on one public spelling.
Reranker = RerankingProvider
