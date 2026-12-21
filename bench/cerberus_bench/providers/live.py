"""Explicit opt-in live provider boundaries.

This module intentionally knows nothing about provider SDKs or network clients.
Callers must inject a callable transport to make a live request possible.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Protocol, TypeAlias, runtime_checkable

# pyrefly: ignore[missing-import]
from cerberus_bench.cost import Quote, budget_guard, quote_texts

from .base import EmbeddingBatch, RankingOrder


class LiveProviderUnavailable(RuntimeError):
    """Raised when a live adapter is used without an injected transport."""


@runtime_checkable
class EmbeddingTransport(Protocol):
    """Callable transport supplied by the caller for live embeddings."""

    def __call__(
        self, texts: Sequence[str], *, input_type: str
    ) -> EmbeddingBatch:
        ...


@runtime_checkable
class RerankTransport(Protocol):
    """Callable transport supplied by the caller for live reranking."""

    def __call__(self, query: str, candidates: Sequence[str]) -> RankingOrder:
        ...


CostGuard: TypeAlias = Callable[[Quote], None]


def _preflight(
    provider: str,
    model: str,
    texts: list[str],
    *,
    max_cost: float | None,
    cost_guard: CostGuard | None,
) -> None:
    if max_cost is None and cost_guard is None:
        return
    result = quote_texts(provider, model, texts)
    if cost_guard is not None:
        cost_guard(result)
    budget_guard(result, max_cost)


class LiveEmbeddingProvider:
    """Embed through an explicitly injected transport only."""

    def __init__(
        self,
        provider: str,
        model: str,
        *,
        transport: EmbeddingTransport | None = None,
        max_cost: float | None = None,
        cost_guard: CostGuard | None = None,
    ) -> None:
        self.provider = provider
        self.model = model
        self._transport = transport
        self._max_cost = max_cost
        self._cost_guard = cost_guard

    def embed_documents(self, texts: Sequence[str]) -> EmbeddingBatch:
        return self._embed(texts, input_type="documents")

    def embed_queries(self, texts: Sequence[str]) -> EmbeddingBatch:
        return self._embed(texts, input_type="queries")

    def _embed(self, texts: Sequence[str], *, input_type: str) -> EmbeddingBatch:
        if self._transport is None:
            raise LiveProviderUnavailable(
                "live embeddings require an explicitly injected transport"
            )
        values = list(texts)
        _preflight(
            self.provider,
            self.model,
            values,
            max_cost=self._max_cost,
            cost_guard=self._cost_guard,
        )
        return self._transport(values, input_type=input_type)


class LiveReranker:
    """Rerank through an explicitly injected transport only."""

    def __init__(
        self,
        provider: str,
        model: str,
        *,
        transport: RerankTransport | None = None,
        max_cost: float | None = None,
        cost_guard: CostGuard | None = None,
    ) -> None:
        self.provider = provider
        self.model = model
        self._transport = transport
        self._max_cost = max_cost
        self._cost_guard = cost_guard

    def rank(self, query: str, candidates: Sequence[str]) -> RankingOrder:
        if self._transport is None:
            raise LiveProviderUnavailable(
                "live reranking requires an explicitly injected transport"
            )
        values = list(candidates)
        _preflight(
            self.provider,
            self.model,
            [query, *values],
            max_cost=self._max_cost,
            cost_guard=self._cost_guard,
        )
        return self._transport(query, values)

    def rerank(self, query: str, candidates: Sequence[str]) -> RankingOrder:
        """Compatibility spelling for callers that use ``rerank``."""
        return self.rank(query, candidates)
