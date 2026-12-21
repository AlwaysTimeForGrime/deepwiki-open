"""Offline retrieval evaluation orchestration."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from .. import metrics
from ..models import MetricResult, Query, RankedResult


@dataclass(frozen=True)
class RetrievalRunMetadata:
    """Metadata describing one offline retrieval evaluation run."""

    evaluator: str
    query_count: int
    k_values: tuple[int, ...]

    @property
    def evaluator_name(self) -> str:
        return self.evaluator

    @property
    def name(self) -> str:
        return self.evaluator


class RetrievalEvaluator:
    """Evaluate ranked retrieval results without invoking a provider."""

    name = "retrieval"

    def __init__(self, *, k_values: Sequence[int] = (1, 5, 10)) -> None:
        self.k_values = tuple(k_values)

    def evaluate(
        self,
        queries: Sequence[Query],
        ranked: Mapping[str, Sequence[RankedResult]],
    ) -> tuple[MetricResult, RetrievalRunMetadata]:
        """Score the supplied ranked results and return metrics with run metadata."""
        result = metrics.evaluate_ranked_results(
            # pyrefly: ignore[bad-argument-type]
            queries, ranked, k_values=self.k_values
        )
        metadata = RetrievalRunMetadata(
            evaluator=self.name,
            query_count=len(queries),
            k_values=self.k_values,
        )
        # pyrefly: ignore[bad-return]
        return result, metadata
