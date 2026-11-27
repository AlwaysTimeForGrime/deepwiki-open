"""Deterministic operational run summaries from plain cached records."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from ..models import MetricResult

_SUCCESS_STATUSES = {"ok", "success", "succeeded", "complete", "completed"}


def summarize_operations(records: Iterable[Mapping[str, Any]]) -> dict[str, int | float]:
    """Count operations, outcomes, cache use, and recorded cost without side effects."""
    operations = successes = errors = cache_hits = cache_misses = 0
    estimated_cost = 0.0
    for record in records:
        operations += 1
        status = str(record.get("status", "")).lower()
        has_error = bool(record.get("error")) or status in {"error", "failed", "failure"}
        if has_error:
            errors += 1
        elif status in _SUCCESS_STATUSES or not status:
            successes += 1
        if bool(record.get("cache_hit", record.get("cached", False))):
            cache_hits += 1
        else:
            cache_misses += 1
        cost = record.get("estimated_cost", record.get("cost_usd", record.get("cost", 0.0)))
        estimated_cost += float(cost or 0.0)
    return {
        "operations": operations,
        "successes": successes,
        "errors": errors,
        "cache_hits": cache_hits,
        "cache_misses": cache_misses,
        "estimated_cost": estimated_cost,
    }


class OperationalEvaluator:
    """Expose an operational summary as the bench's standard ``MetricResult``."""

    name = "operations"

    def evaluate(self, records: Sequence[Mapping[str, Any]] | Iterable[Mapping[str, Any]]) -> MetricResult:
        summary = summarize_operations(records)
        if not summary["operations"]:
            return MetricResult(metrics={}, per_query={})
        return MetricResult(
            metrics={key: float(value) for key, value in summary.items()},
            per_query={"summary": {key: float(value) for key, value in summary.items()}},
        )


def evaluate_operations(records: Iterable[Mapping[str, Any]]) -> MetricResult:
    return OperationalEvaluator().evaluate(records)


__all__ = ["OperationalEvaluator", "evaluate_operations", "summarize_operations"]
