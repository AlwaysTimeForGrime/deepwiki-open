"""Compact per-stage stdout summary for benchmark runs."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from typing import Any

# pyrefly: ignore[missing-import]
from cerberus_bench.report import StageReport

__all__ = ["format_stage_summary", "format_summary", "summary_payload"]

_HEADLINE = {
    "retrieve": ("recall@5", "mrr"),
    "rerank": ("recall@5", "mrr"),
    "purity": ("hit_line_purity@5", "coverage@5"),
    "generate": ("citation_validity", "citation_presence"),
    "decider": ("recall@5", "mrr"),
}


def _number(value: float) -> str:
    number = float(value)
    return f"{number:.3f}" if math.isfinite(number) else "n/a"


def _duration(duration_ms: float) -> str:
    number = float(duration_ms)
    return f"{number / 1000.0:.1f}s" if math.isfinite(number) else "n/a"


def _jsonable(value: Any) -> Any:
    """Return ``value`` with non-finite floats replaced by ``None``."""
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if value is None or isinstance(value, (bool, int, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else None
    return str(value)


def _interval(interval: tuple[float, float] | None) -> str | None:
    if interval is None:
        return None
    low, high = interval
    return f"[{_number(low)},{_number(high)}]"


def _headline_metrics(stage: StageReport) -> Sequence[str]:
    return _HEADLINE.get(stage.name, tuple(stage.metrics))


def _metric_segment(stage: StageReport, metric: str) -> str | None:
    value = stage.metrics.get(metric)
    if value is None:
        return None
    segment = f"{metric} {_number(value)}"
    interval = _interval(stage.intervals.get(metric))
    return f"{segment} {interval}" if interval is not None else segment


def _delta_segments(stage: StageReport) -> list[str]:
    if stage.name != "rerank":
        return []
    baseline = stage.details.get("baseline")
    if not isinstance(baseline, Mapping):
        return []
    segments: list[str] = []
    for metric in _HEADLINE["rerank"]:
        value = stage.metrics.get(metric)
        reference = baseline.get(metric)
        if value is None or reference is None:
            continue
        if isinstance(value, bool) or isinstance(reference, bool):
            continue
        if not isinstance(value, (int, float)) or not isinstance(
            reference, (int, float)
        ):
            continue
        delta = float(value) - float(reference)
        if not math.isfinite(delta):
            continue
        segments.append(f"{delta:+.3f} {metric}")
    return segments


def _cost_segment(stage: StageReport) -> str | None:
    value = stage.usage.get("cost_usd")
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(float(value)):
        return None
    return f"${_number(value)}"


def format_stage_summary(stage: StageReport) -> str:
    """Render one compact line for a stage without per-query data."""
    segments = [stage.name]
    for metric in _headline_metrics(stage):
        segment = _metric_segment(stage, metric)
        if segment is not None:
            segments.append(segment)
    segments.extend(_delta_segments(stage))
    cost = _cost_segment(stage)
    if cost is not None:
        segments.append(cost)
    segments.append(_duration(stage.duration_ms))
    return " | ".join(segments)


def format_summary(stages: Sequence[StageReport]) -> str:
    """Render one compact line per stage, joined by newlines."""
    return "\n".join(format_stage_summary(stage) for stage in stages)


def summary_payload(stages: Sequence[StageReport]) -> list[dict[str, Any]]:
    """Return the compact JSON-ready form of the per-stage summary."""
    return [
        {
            "stage": stage.name,
            "metrics": _jsonable(stage.metrics),
            "intervals": _jsonable(stage.intervals),
            "usage": _jsonable(stage.usage),
            "duration_ms": _jsonable(float(stage.duration_ms)),
        }
        for stage in stages
    ]
