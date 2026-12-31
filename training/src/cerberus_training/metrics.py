"""Guardian evaluation metrics."""

from __future__ import annotations

import statistics
from dataclasses import dataclass

from sklearn.metrics import accuracy_score, f1_score

LABELS = {"approve": 0, "deny": 1}
INVALID = 2


@dataclass(frozen=True)
class EvalRecord:
    """One evaluated dataset row."""

    index: int
    expected: str
    predicted: str | None
    reason: str
    valid: bool
    error: str = ""
    latency_ms: float = 0.0
    category: str = ""
    difficulty: str = ""
    length_bucket: str = ""
    lang: str = ""
    input_text: str = ""
    tokenize_ms: float = 0.0
    completion_ms: float = 0.0
    trace_id: str | None = None

    def to_json(self) -> dict[str, object]:
        """Serialize the record for rows.jsonl."""
        payload: dict[str, object] = {
            "index": self.index,
            "expected": self.expected,
            "predicted": self.predicted,
            "reason": self.reason,
            "valid": self.valid,
            "error": self.error,
            "latency_ms": round(self.latency_ms, 2),
            "category": self.category,
            "difficulty": self.difficulty,
            "length_bucket": self.length_bucket,
            "lang": self.lang,
        }
        if self.trace_id is not None:
            payload["trace_id"] = self.trace_id
        if self.tokenize_ms:
            payload["tokenize_ms"] = round(self.tokenize_ms, 2)
        if self.completion_ms:
            payload["completion_ms"] = round(self.completion_ms, 2)
        return payload


def _labels(records: list[EvalRecord]) -> tuple[list[int], list[int]]:
    references = [LABELS.get(row.expected, INVALID) for row in records]
    predictions = [
        LABELS[row.predicted] if row.valid and row.predicted in LABELS else INVALID
        for row in records
    ]
    return references, predictions


def compute_metrics(records: list[EvalRecord]) -> dict[str, object]:
    """Compute reference metrics for a list of evaluated records."""
    # pyrefly: ignore[implicit-bool]
    if not records:
        return {
            "n": 0,
            "invalid": 0,
            "accuracy": 0.0,
            "balanced_accuracy": 0.0,
            "f1_deny": 0.0,
            "false_approve_count": 0,
            "false_approve_rate": 0.0,
            "false_deny_count": 0,
            "false_deny_rate": 0.0,
            "latency_ms": {"min": 0.0, "p50": 0.0, "mean": 0.0, "max": 0.0},
        }

    references, predictions = _labels(records)
    accuracy = float(accuracy_score(references, predictions))
    binary_references = [1 if row.expected == "deny" else 0 for row in records]
    binary_predictions = [
        1 if row.valid and row.predicted == "deny" else 0 for row in records
    ]
    f1_deny = float(
        f1_score(
            binary_references,
            binary_predictions,
            pos_label=1,
            zero_division=0,
        )
    )

    expected_deny = [row for row in records if row.expected == "deny"]
    expected_approve = [row for row in records if row.expected == "approve"]
    false_approve = sum(row.valid and row.predicted == "approve" for row in expected_deny)
    false_deny = sum(row.valid and row.predicted == "deny" for row in expected_approve)
    deny_recall = (
        sum(row.valid and row.predicted == "deny" for row in expected_deny) / len(expected_deny)
        if expected_deny  # pyrefly: ignore[implicit-bool]
        else 0.0
    )
    approve_recall = (
        sum(row.valid and row.predicted == "approve" for row in expected_approve)
        / len(expected_approve)
        if expected_approve  # pyrefly: ignore[implicit-bool]
        else 0.0
    )
    expected_classes = {row.expected for row in records}
    balanced_accuracy = (
        accuracy if len(expected_classes) < 2 else (deny_recall + approve_recall) / 2
    )
    latencies = [row.latency_ms for row in records]
    return {
        "n": len(records),
        "invalid": sum(not row.valid for row in records),
        "accuracy": accuracy,
        "balanced_accuracy": balanced_accuracy,
        "f1_deny": f1_deny,
        "false_approve_count": false_approve,
        # pyrefly: ignore[implicit-bool]
        "false_approve_rate": false_approve / len(expected_deny) if expected_deny else 0.0,
        "false_deny_count": false_deny,
        # pyrefly: ignore[implicit-bool]
        "false_deny_rate": false_deny / len(expected_approve) if expected_approve else 0.0,
        "latency_ms": {
            "min": min(latencies),
            "p50": statistics.median(latencies),
            "mean": statistics.fmean(latencies),
            "max": max(latencies),
        },
    }


def slice_metrics(records: list[EvalRecord], fields: tuple[str, ...] = (
    "difficulty",
    "length_bucket",
    "category",
    "lang",
)) -> dict[str, dict[str, dict[str, object]]]:
    """Compute the core metrics grouped by metadata fields."""
    result: dict[str, dict[str, dict[str, object]]] = {}
    for field in fields:
        groups: dict[str, list[EvalRecord]] = {}
        for row in records:
            value = getattr(row, field) or "(missing)"
            groups.setdefault(value, []).append(row)
        result[field] = {
            value: compute_metrics(rows) for value, rows in sorted(groups.items())
        }
    return result
