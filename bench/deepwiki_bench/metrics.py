"""Canonical retrieval and grounding metrics."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence

from .models import Chunk, MetricResult, Query, RankedResult


def strict_hit(chunk: Chunk, query: Query) -> bool:
    return chunk.span.overlaps(query.target)


def first_line_hit(chunk: Chunk, query: Query) -> bool:
    return chunk.file == query.target.file and chunk.start_line <= query.target.start_line <= chunk.end_line


def evaluate_ranked_results(
    queries: Iterable[Query],
    ranked: Mapping[str, Sequence[RankedResult]],
    *,
    k_values: Sequence[int] = (1, 5, 10),
) -> MetricResult:
    query_list = list(queries)
    per_query: dict[str, dict[str, float]] = {}
    for query in query_list:
        results = ranked.get(query.id, ())
        hit_rank = next((index + 1 for index, result in enumerate(results) if strict_hit(result.chunk, query)), None)
        values = {f"recall@{k}": float(hit_rank is not None and hit_rank <= k) for k in k_values}
        values["mrr"] = 0.0 if hit_rank is None else 1.0 / hit_rank
        per_query[query.id] = values

    if not query_list:
        return MetricResult(metrics={}, per_query={})
    names = [f"recall@{k}" for k in k_values] + ["mrr"]
    metrics = {name: sum(row[name] for row in per_query.values()) / len(query_list) for name in names}
    return MetricResult(metrics=metrics, per_query=per_query)