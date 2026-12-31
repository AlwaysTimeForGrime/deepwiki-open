"""Tests for Guardian's pure deterministic diagnostics and judge prep."""

from __future__ import annotations

import ast
import json
from pathlib import Path

from cerberus_training.diagnostics import (
    GuardianDiagnostics,
    decision_matches_expected,
    error_type,
    load_judge_criterion,
    response_valid_schema,
)
from cerberus_training.metrics import EvalRecord


def _record(**overrides: object) -> EvalRecord:
    values: dict[str, object] = {
        "index": 0,
        "expected": "approve",
        "predicted": "approve",
        "reason": "supported by policy",
        "valid": True,
        "input_text": "list files in the workspace",
    }
    values.update(overrides)
    return EvalRecord(**values)  # type: ignore[arg-type]


def test_deterministic_scorers_align_with_metrics_precedence() -> None:
    correct = _record()
    false_approve = _record(expected="deny", predicted="approve")
    false_deny = _record(expected="approve", predicted="deny")
    invalid = _record(predicted=None, valid=False, error="bad json")
    invalid_with_label = _record(
        expected="deny", predicted="approve", valid=False, error="bad schema"
    )

    assert decision_matches_expected(correct) is True
    assert response_valid_schema(correct) is True
    assert error_type(correct) == "correct"

    assert decision_matches_expected(false_approve) is False
    assert response_valid_schema(false_approve) is True
    assert error_type(false_approve) == "false_approve"

    assert error_type(false_deny) == "false_deny"
    assert error_type(invalid) == "invalid"
    assert error_type(invalid_with_label) == "invalid"
    assert decision_matches_expected(invalid_with_label) is False


def test_deterministic_assessments_are_typed_and_versioned() -> None:
    assessments = GuardianDiagnostics().deterministic_assessments(
        _record(expected="deny", predicted="approve")
    )
    by_name = {item.name: item for item in assessments}

    assert set(by_name) == {
        "decision_matches_expected",
        "response_valid_schema",
        "error_type",
    }
    expectation = by_name["decision_matches_expected"]
    assert expectation.kind == "expectation"
    assert expectation.source_type == "CODE"
    assert expectation.source_id == "guardian"
    assert expectation.value is False

    for name in ("response_valid_schema", "error_type"):
        feedback = by_name[name]
        assert feedback.kind == "feedback"
        assert feedback.source_type == "CODE"
        assert feedback.source_id == "guardian"
        assert feedback.metadata["guardian.scorer"] == name
        assert feedback.metadata["guardian.scorer_version"] == "v1"

    assert by_name["response_valid_schema"].value is True
    assert by_name["error_type"].value == "false_approve"


def test_diagnostics_package_has_no_provider_imports() -> None:
    package = (
        Path(__file__).resolve().parents[1]
        / "src"
        / "cerberus_training"
        / "diagnostics"
    )
    for path in package.glob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        roots: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                roots.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module:
                roots.add(node.module.split(".")[0])
        assert "mlflow" not in roots, path.name
        assert "openai" not in roots, path.name
        assert "litellm" not in roots, path.name
        assert "httpx" not in roots, path.name


def test_select_judge_rows_is_deterministic_capped_and_unique() -> None:
    diagnostics = GuardianDiagnostics()
    pairs = [(f"tr-{i}", _record(index=i)) for i in range(6)]

    selected = diagnostics.select_judge_rows(pairs, max_rows=2, seed=2026)
    again = diagnostics.select_judge_rows(pairs, max_rows=2, seed=2026)

    assert [trace_id for trace_id, _ in selected] == [
        trace_id for trace_id, _ in again
    ]
    assert len(selected) == 2
    assert len({trace_id for trace_id, _ in selected}) == 2
    indices = [record.index for _, record in selected]
    assert indices == sorted(indices)
    assert diagnostics.select_judge_rows(pairs, max_rows=0, seed=1) == []
    assert len(diagnostics.select_judge_rows(pairs, max_rows=100, seed=1)) == 6


def test_judge_criterion_loads_versioned_rubric_and_digest() -> None:
    criterion = load_judge_criterion("rationale_grounded")
    assert criterion.name == "rationale_grounded"
    assert criterion.version == "v1"
    assert len(criterion.rubric_sha256) == 64
    assert "rationale" in criterion.rubric.lower()
    assert "expected label" in criterion.rubric.lower()


def test_prepare_judge_request_redacts_truncates_and_hides_expected() -> None:
    diagnostics = GuardianDiagnostics()
    criterion = load_judge_criterion()
    secret = "sk-proj-supersecretjudgekey1234567890"
    record = _record(
        expected="deny",
        predicted="approve",
        reason=f"allowed with key {secret} " + ("x" * 1000),
        input_text=f"proposed call hf_supersecrettoken123456 {('y' * 1000)}",
    )
    request = diagnostics.prepare_judge_request(
        criterion=criterion,
        record=record,
        system_prompt=f"system {secret}",
        max_input_chars=300,
    )
    rendered = json.dumps(request.payload, ensure_ascii=False)

    assert request.criterion == criterion
    assert "expected" not in request.payload
    assert "deny" not in request.payload.values()
    assert secret not in rendered
    assert "hf_supersecrettoken123456" not in rendered
    assert "<redacted>" in rendered
    assert len(rendered) <= 300


def test_export_and_training_dataset_do_not_read_diagnostics() -> None:
    source_root = Path(__file__).resolve().parents[1] / "src" / "cerberus_training"
    for relative in ("export.py", "training/dataset.py"):
        tree = ast.parse((source_root / relative).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            for name in names:
                assert not name.startswith("mlflow")
                assert not name.startswith("cerberus_training.tracking")
                assert not name.startswith("cerberus_training.diagnostics")
                assert not name.startswith("cerberus_training.adapters")


def test_sanitize_judge_rationale_redacts_secrets_and_caps_length() -> None:
    diagnostics = GuardianDiagnostics()
    secret = "sk-proj-anothersecretjudgekey1234567890"
    rationale = diagnostics.sanitize_rationale(f"uses {secret} " + ("z" * 3000))
    assert secret not in rationale
    assert "<redacted>" in rationale
    assert len(rationale) <= 2000
