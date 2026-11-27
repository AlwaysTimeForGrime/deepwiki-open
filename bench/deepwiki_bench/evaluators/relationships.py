"""Deterministic relationship correctness metrics for cached benchmark mappings."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from ..models import MetricResult


def _pairs(relations: Mapping[Any, Any] | Iterable[Mapping[str, Any]]) -> set[tuple[str, str]]:
    """Normalize a source-to-target mapping or relation records into pairs."""
    pairs: set[tuple[str, str]] = set()
    records: Iterable[tuple[Any, Any]]
    if isinstance(relations, Mapping):
        records = relations.items()
    else:
        records = (
            (record.get("source", record.get("from", record.get("subject"))),
             record.get("target", record.get("to", record.get("object"))))
            for record in relations
        )
    for source, targets in records:
        if source is None or targets is None:
            continue
        if isinstance(targets, Mapping):
            targets = targets.keys()
        elif isinstance(targets, str):
            targets = (targets,)
        else:
            try:
                iter(targets)
            except TypeError:
                targets = (targets,)
        for target in targets:
            if target is not None:
                pairs.add((str(source), str(target)))
    return pairs


def relationship_metrics(
    expected: Mapping[Any, Any] | Iterable[Mapping[str, Any]],
    generated: Mapping[Any, Any] | Iterable[Mapping[str, Any]],
) -> dict[str, float | int]:
    """Return set-based precision, recall, F1, and exact-match metrics."""
    expected_pairs = _pairs(expected)
    generated_pairs = _pairs(generated)
    true_positives = len(expected_pairs & generated_pairs)
    false_positives = len(generated_pairs - expected_pairs)
    false_negatives = len(expected_pairs - generated_pairs)
    precision = true_positives / len(generated_pairs) if generated_pairs else 0.0
    recall = true_positives / len(expected_pairs) if expected_pairs else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "expected": len(expected_pairs),
        "generated": len(generated_pairs),
        "true_positives": true_positives,
        "false_positives": false_positives,
        "false_negatives": false_negatives,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "exact_match": float(expected_pairs == generated_pairs),
    }


def _is_direct_mapping(value: Mapping[str, Any]) -> bool:
    """Distinguish source-to-target mappings from query-to-mapping collections."""
    if not value:
        return True
    for item in value.values():
        if isinstance(item, Mapping):
            return False
        if isinstance(item, Sequence) and not isinstance(item, (str, bytes)):
            if item and isinstance(item[0], Mapping):
                return False
    return True


class RelationshipEvaluator:
    """Aggregate relationship metrics over query-keyed expected/generated mappings."""

    name = "relationships"

    def evaluate(
        self,
        expected: Mapping[str, Any],
        generated: Mapping[str, Any],
    ) -> MetricResult:
        if _is_direct_mapping(expected) and _is_direct_mapping(generated):
            row = relationship_metrics(expected, generated)
            return MetricResult(
                metrics={name: float(row[name]) for name in ("precision", "recall", "f1", "exact_match")},
                per_query={"relationships": {name: float(value) for name, value in row.items()}},
            )
        query_ids = tuple(dict.fromkeys((*expected.keys(), *generated.keys())))
        per_query = {
            query_id: relationship_metrics(expected.get(query_id, {}), generated.get(query_id, {}))
            for query_id in query_ids
        }
        if not per_query:
            return MetricResult(metrics={}, per_query={})
        names = ("precision", "recall", "f1", "exact_match")
        return MetricResult(
            metrics={name: sum(float(row[name]) for row in per_query.values()) / len(per_query) for name in names},
            per_query={key: {name: float(value) for name, value in row.items()} for key, row in per_query.items()},
        )


def evaluate_relationships(
    expected: Mapping[str, Mapping[Any, Any] | Iterable[Mapping[str, Any]]],
    generated: Mapping[str, Mapping[Any, Any] | Iterable[Mapping[str, Any]]],
) -> MetricResult:
    return RelationshipEvaluator().evaluate(expected, generated)


__all__ = ["RelationshipEvaluator", "evaluate_relationships", "relationship_metrics"]
