import pytest

from cerberus_bench.ir_metrics import evaluate_ir_metrics


def test_evaluate_ir_metrics_aggregate_and_per_query() -> None:
    qrels = {"q1": {"a": 1, "b": 1}, "q2": {"c": 1}}
    run = {"q1": ["x", "a", "b"], "q2": ["x", "c"]}

    result = evaluate_ir_metrics(qrels, run, k_values=(1, 2, 3))

    assert result.metrics == pytest.approx(
        {"recall@1": 0.0, "recall@2": 0.75, "recall@3": 1.0, "mrr": 0.5}
    )
    assert result.per_query["q1"] == pytest.approx(
        {"recall@1": 0.0, "recall@2": 0.5, "recall@3": 1.0, "rr": 0.5}
    )
    assert result.per_query["q2"] == pytest.approx(
        {"recall@1": 0.0, "recall@2": 1.0, "recall@3": 1.0, "rr": 0.5}
    )


def test_evaluate_ir_metrics_includes_query_without_results() -> None:
    result = evaluate_ir_metrics(
        {"found": {"a": 1}, "missing": {"b": 1}},
        {"found": ["a"]},
        k_values=(1,),
    )

    assert result.metrics == pytest.approx({"recall@1": 0.5, "mrr": 0.5})
    assert result.per_query["missing"] == pytest.approx({"recall@1": 0.0, "rr": 0.0})


@pytest.mark.parametrize("k_values", [(), (0,), (-1, 2)])
def test_evaluate_ir_metrics_rejects_invalid_cutoffs(k_values: tuple[int, ...]) -> None:
    with pytest.raises(ValueError, match="positive cutoffs"):
        _ = evaluate_ir_metrics({"q": {"a": 1}}, {"q": ["a"]}, k_values=k_values)
