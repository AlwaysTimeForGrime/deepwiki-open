"""Canonical retrieval and grounding metrics."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence

from .models import Chunk, MetricResult, Query, RankedResult


def strict_hit(chunk: Chunk, query: Query) -> bool:
    return chunk.span.overlaps(query.target)


def first_line_hit(chunk: Chunk, query: Query) -> bool:
    return chunk.file == query.target.file and chunk.start_line <= query.target.start_line <= chunk.end_line


def first_hit_rank(
    results: Sequence[RankedResult],
    query: Query,
    hit_test: Callable[[Chunk, Query], bool],
) -> int | None:
    """Return the one-based rank of the first result matching ``hit_test``."""
    return next(
        (
            index + 1
            for index, result in enumerate(results)
            if hit_test(result.chunk, query)
        ),
        None,
    )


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
        hit_rank = first_hit_rank(results, query, strict_hit)
        values = {f"recall@{k}": float(hit_rank is not None and hit_rank <= k) for k in k_values}
        values["mrr"] = 0.0 if hit_rank is None else 1.0 / hit_rank
        per_query[query.id] = values

    if not query_list:
        return MetricResult(metrics={}, per_query={})
    names = [f"recall@{k}" for k in k_values] + ["mrr"]
    metrics = {name: sum(row[name] for row in per_query.values()) / len(query_list) for name in names}
    return MetricResult(metrics=metrics, per_query=per_query)


def evaluate_ranked_results_with_first_line(
    queries: Sequence[Query],
    ranked: Sequence[RankedResult],
    *,
    k_values: Sequence[int] = (1, 5, 10),
) -> MetricResult:
    """Score strict retrieval and first-line recall from ranked results."""
    if not queries:
        return MetricResult(metrics={}, per_query={})

    by_query: dict[str, list[RankedResult]] = {}
    for result in ranked:
        by_query.setdefault(result.query_id, []).append(result)

    metric_result = evaluate_ranked_results(queries, by_query, k_values=k_values)

    per_query = {key: dict(value) for key, value in metric_result.per_query.items()}
    for query in queries:
        row = per_query.setdefault(query.id, {})
        hit_rank = first_hit_rank(by_query.get(query.id, ()), query, first_line_hit)
        for k in k_values:
            row[f"first_line_recall@{k}"] = float(
                hit_rank is not None and hit_rank <= k
            )

    metrics = dict(metric_result.metrics)
    for k in k_values:
        name = f"first_line_recall@{k}"
        metrics[name] = sum(row[name] for row in per_query.values()) / len(queries)
    return MetricResult(metrics=metrics, per_query=per_query)
