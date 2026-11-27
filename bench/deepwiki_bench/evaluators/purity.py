"""Deterministic offline purity and target-coverage evaluation."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

from ..models import Chunk, MetricResult, Query, RankedResult

Tokenizer = Callable[[str], Iterable[str]]


def whitespace_tokenizer(text: str) -> tuple[str, ...]:
    """Return non-empty whitespace-delimited tokens."""
    return tuple(text.split())


def line_overlap(chunk: Chunk, query: Query) -> int:
    """Return the inclusive line overlap between a chunk and its query target."""
    if chunk.file != query.target.file:
        return 0
    return max(0, min(chunk.end_line, query.target.end_line) - max(chunk.start_line, query.target.start_line) + 1)


@dataclass(frozen=True)
class PurityRunMetadata:
    """Metadata describing one offline purity evaluation run."""

    evaluator: str
    query_count: int
    k_values: tuple[int, ...]

    @property
    def evaluator_name(self) -> str:
        return self.evaluator

    @property
    def name(self) -> str:
        return self.evaluator


class PurityEvaluator:
    """Evaluate ranked chunks without invoking a provider or network service.

    ``*_purity`` and ``spill_rate`` are unconditional aggregates over every
    chunk in top-k. ``hit_*`` values inspect only the first ranked chunk that
    overlaps the target. ``coverage`` is the union of target lines covered by
    any overlapping top-k chunk.
    """

    name = "purity"

    def __init__(
        self,
        *,
        k_values: Sequence[int] = (1, 5, 10),
        tokenizer: Tokenizer = whitespace_tokenizer,
    ) -> None:
        self.k_values = tuple(k_values)
        if any(k < 1 for k in self.k_values):
            raise ValueError("k values must be positive")
        self.tokenizer = tokenizer

    def evaluate(
        self,
        queries: Sequence[Query],
        ranked: Mapping[str, Sequence[RankedResult]],
    ) -> tuple[MetricResult, PurityRunMetadata]:
        """Score ranked chunks and return metrics with run metadata."""
        query_list = list(queries)
        per_query: dict[str, dict[str, float]] = {}
        for query in query_list:
            results = ranked.get(query.id, ())
            values: dict[str, float] = {}
            for k in self.k_values:
                values.update(self._evaluate_at_k(query, results[:k], k))
            per_query[query.id] = values

        names = [name for k in self.k_values for name in self._metric_names(k)]
        metrics = (
            {name: sum(row[name] for row in per_query.values()) / len(query_list) for name in names}
            if query_list
            else {}
        )
        return MetricResult(metrics=metrics, per_query=per_query), PurityRunMetadata(
            evaluator=self.name,
            query_count=len(query_list),
            k_values=self.k_values,
        )

    def _evaluate_at_k(
        self,
        query: Query,
        results: Sequence[RankedResult],
        k: int,
    ) -> dict[str, float]:
        total_lines = target_lines = total_tokens = inside_tokens = 0.0
        spilled_chunks = 0
        covered_lines: set[int] = set()
        first_hit: tuple[int, int, int] | None = None

        for result in results:
            chunk = result.chunk
            span_lines = chunk.end_line - chunk.start_line + 1
            overlap = line_overlap(chunk, query)
            token_count = len(tuple(self.tokenizer(chunk.text)))
            total_lines += span_lines
            target_lines += overlap
            total_tokens += token_count
            inside_tokens += token_count * overlap / span_lines
            if overlap < span_lines:
                spilled_chunks += 1
            if overlap:
                covered_lines.update(
                    range(
                        max(chunk.start_line, query.target.start_line),
                        min(chunk.end_line, query.target.end_line) + 1,
                    )
                )
                if first_hit is None:
                    first_hit = (overlap, span_lines, token_count)

        hit_lines = hit_target_lines = hit_tokens = hit_inside_tokens = hit_spill = 0.0
        if first_hit is not None:
            overlap, span_lines, token_count = first_hit
            hit_lines = span_lines
            hit_target_lines = overlap
            hit_tokens = token_count
            hit_inside_tokens = token_count * overlap / span_lines
            hit_spill = float(overlap < span_lines)

        target_span = query.target.end_line - query.target.start_line + 1
        return {
            f"line_purity@{k}": target_lines / total_lines if total_lines else 0.0,
            f"token_purity@{k}": inside_tokens / total_tokens if total_tokens else 0.0,
            f"spill_rate@{k}": spilled_chunks / len(results) if results else 0.0,
            f"coverage@{k}": len(covered_lines) / target_span,
            f"hit_line_purity@{k}": hit_target_lines / hit_lines if hit_lines else 0.0,
            f"hit_token_purity@{k}": hit_inside_tokens / hit_tokens if hit_tokens else 0.0,
            f"hit_spill@{k}": hit_spill,
        }

    @staticmethod
    def _metric_names(k: int) -> tuple[str, ...]:
        return (
            f"line_purity@{k}",
            f"token_purity@{k}",
            f"spill_rate@{k}",
            f"coverage@{k}",
            f"hit_line_purity@{k}",
            f"hit_token_purity@{k}",
            f"hit_spill@{k}",
        )


def evaluate_purity(
    queries: Iterable[Query],
    ranked: Mapping[str, Sequence[RankedResult]],
    *,
    k_values: Sequence[int] = (1, 5, 10),
    tokenizer: Tokenizer = whitespace_tokenizer,
) -> MetricResult:
    """Convenience function for callers that only need the metric result."""
    result, _ = PurityEvaluator(k_values=k_values, tokenizer=tokenizer).evaluate(list(queries), ranked)
    return result
