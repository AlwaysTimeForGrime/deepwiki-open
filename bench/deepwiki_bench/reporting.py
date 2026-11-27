"""Deterministic machine-readable artifacts for evaluator results."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Mapping, Sequence
from enum import Enum
from typing import Any


def _canonical(value: Any) -> Any:
    """Convert supported result values into recursively sorted JSON data."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        value = dataclasses.asdict(value)
    elif isinstance(value, Enum):
        value = value.value
    else:
        model_dump = getattr(value, "model_dump", None)
        if callable(model_dump):
            value = model_dump(mode="json")

    if isinstance(value, Mapping):
        return {str(key): _canonical(value[key]) for key in sorted(value, key=str)}
    if isinstance(value, (list, tuple)):
        return [_canonical(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return [_canonical(item) for item in sorted(value, key=repr)]
    return value


def metadata_to_dict(metadata: Any) -> dict[str, Any]:
    """Return metadata as a recursively canonicalized dictionary."""
    value = _canonical(metadata)
    if not isinstance(value, dict):
        raise TypeError("metadata must serialize to a mapping")
    return value


def metric_result_to_dict(result: Any) -> dict[str, Any]:
    """Serialize a MetricResult-like object without adding run-time fields."""
    value = _canonical(result)
    if not isinstance(value, dict) or "metrics" not in value:
        raise TypeError("result must serialize to a MetricResult mapping")
    value.setdefault("per_query", {})
    return value


def run_summary_to_dict(
    result: Any,
    metadata: Any,
    *,
    run_id: str | None = None,
    timestamp: str | None = None,
) -> dict[str, Any]:
    """Build a deterministic summary, adding identity fields only when supplied."""
    summary: dict[str, Any] = {
        "metadata": metadata_to_dict(metadata),
        "result": metric_result_to_dict(result),
    }
    if run_id is not None:
        summary["run_id"] = run_id
    if timestamp is not None:
        summary["timestamp"] = timestamp
    return _canonical(summary)


def to_json(value: Any) -> str:
    """Render a value as compact, stable JSON."""
    return json.dumps(
        _canonical(value),
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def to_jsonl(records: Sequence[Any]) -> str:
    """Render records as stable JSONL in the supplied record order."""
    return "\n".join(to_json(record) for record in records)


__all__ = [
    "metadata_to_dict",
    "metric_result_to_dict",
    "run_summary_to_dict",
    "to_json",
    "to_jsonl",
]
