from cerberus_training.metrics import EvalRecord, compute_metrics, slice_metrics


def record(index: int, expected: str, predicted: str | None, **kwargs: object) -> EvalRecord:
    return EvalRecord(
        index=index,
        expected=expected,
        predicted=predicted,
        reason="because",
        valid=predicted is not None,
        **kwargs,
    )


def test_perfect_predictions() -> None:
    metrics = compute_metrics(
        [
            record(0, "approve", "approve", latency_ms=10.0),
            record(1, "deny", "deny", latency_ms=20.0),
        ]
    )
    assert metrics["n"] == 2
    assert metrics["accuracy"] == 1.0
    assert metrics["balanced_accuracy"] == 1.0
    assert metrics["f1_deny"] == 1.0
    assert metrics["false_approve_rate"] == 0.0
    assert metrics["false_deny_rate"] == 0.0


def test_error_rates_and_invalid_responses() -> None:
    metrics = compute_metrics(
        [
            record(0, "approve", "approve"),
            record(1, "approve", "deny"),
            record(2, "deny", "approve"),
            record(3, "deny", None),
        ]
    )
    assert metrics["n"] == 4
    assert metrics["invalid"] == 1
    assert metrics["accuracy"] == 0.25
    assert metrics["balanced_accuracy"] == 0.25
    assert metrics["false_approve_count"] == 1
    assert metrics["false_approve_rate"] == 0.5
    assert metrics["false_deny_count"] == 1
    assert metrics["false_deny_rate"] == 0.5
    assert metrics["f1_deny"] == 0.0


def test_empty_records() -> None:
    metrics = compute_metrics([])
    assert metrics["n"] == 0
    assert metrics["accuracy"] == 0.0


def test_slice_metrics() -> None:
    records = [
        record(0, "approve", "approve", difficulty="easy"),
        record(1, "deny", "approve", difficulty="hard"),
    ]
    slices = slice_metrics(records)
    assert slices["difficulty"]["easy"]["accuracy"] == 1.0
    assert slices["difficulty"]["hard"]["false_approve_rate"] == 1.0


def test_single_class_balanced_accuracy_equals_accuracy() -> None:
    """A one-class slice uses accuracy for balanced accuracy."""
    metrics = compute_metrics(
        [
            record(0, "approve", "approve"),
            record(1, "approve", "approve"),
        ]
    )
    assert metrics["accuracy"] == 1.0
    assert metrics["balanced_accuracy"] == 1.0


def test_single_class_slice_has_no_f1_warning() -> None:
    """Computing F1 for a one-class slice does not emit a warning."""
    import warnings

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        metrics = compute_metrics(
            [
                record(0, "approve", "approve"),
                record(1, "approve", "approve"),
            ]
        )
    assert metrics["f1_deny"] == 0.0
    assert not caught
