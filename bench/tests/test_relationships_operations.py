import pytest

from cerberus_bench.evaluators.operations import OperationalEvaluator, summarize_operations
from cerberus_bench.evaluators.relationships import (
    RelationshipEvaluator,
    relationship_metrics,
)


def test_relationship_metrics_score_set_precision_recall_and_f1() -> None:
    result = relationship_metrics(
        {"A": ["B", "C"], "B": ["C"]},
        {"A": ["B", "D"], "B": ["C"]},
    )

    assert result == {
        "expected": 3,
        "generated": 3,
        "true_positives": 2,
        "false_positives": 1,
        "false_negatives": 1,
        "precision": pytest.approx(2 / 3),
        "recall": pytest.approx(2 / 3),
        "f1": pytest.approx(2 / 3),
        "exact_match": 0.0,
    }


def test_relationship_evaluator_accepts_one_direct_expected_and_generated_mapping() -> None:
    result = RelationshipEvaluator().evaluate({"A": ["B"]}, {"A": ["B", "C"]})

    assert result.per_query["relationships"]["true_positives"] == 1.0
    assert result.metrics["precision"] == pytest.approx(0.5)


def test_relationship_evaluator_handles_cached_mappings_and_empty_expected_set() -> None:
    result = RelationshipEvaluator().evaluate(
        {"q1": {"A": ["B"]}, "q2": {}},
        {"q1": {"A": ["B"]}, "q2": {"X": ["Y"]}},
    )

    assert result.metrics == {
        "precision": 0.5,
        "recall": 1.0,
        "f1": 0.5,
        "exact_match": 0.5,
    }
    assert result.per_query["q1"]["f1"] == 1.0
    assert result.per_query["q2"]["precision"] == 0.0
    assert result.per_query["q2"]["recall"] == 1.0


def test_operation_summary_counts_status_cache_and_cost_from_plain_mappings() -> None:
    rows = [
        {"status": "ok", "cache_hit": True, "cost_usd": 0.0},
        {"status": "ok", "cache_hit": False, "estimated_cost": 0.12},
        {"status": "error", "error": "timeout", "cache_hit": False, "cost_usd": 0.03},
    ]

    assert summarize_operations(rows) == {
        "operations": 3,
        "successes": 2,
        "errors": 1,
        "cache_hits": 1,
        "cache_misses": 2,
        "estimated_cost": pytest.approx(0.15),
    }


def test_operational_evaluator_aggregates_runs_and_defines_empty_input() -> None:
    result = OperationalEvaluator().evaluate(
        [
            {"status": "ok", "cache_hit": True, "cost_usd": 0.0},
            {"status": "error", "cache_hit": False, "cost_usd": 0.2},
        ]
    )

    assert result.metrics == {
        "operations": 2.0,
        "successes": 1.0,
        "errors": 1.0,
        "cache_hits": 1.0,
        "cache_misses": 1.0,
        "estimated_cost": 0.2,
    }
    assert result.per_query["summary"]["errors"] == 1.0
    assert OperationalEvaluator().evaluate([]).metrics == {}
