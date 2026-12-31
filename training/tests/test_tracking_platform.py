"""Tests for Guardian's tracking ports and local MLflow adapter."""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import SimpleNamespace

from mlflow.tracking import MlflowClient

from cerberus_training.adapters.mlflow import build_mlflow_platform
from cerberus_training.adapters.mlflow.noop import (
    NoopEvaluationData,
    NoopModelRegistry,
    NoopPrompts,
    NoopRunTracking,
    NoopTracing,
)
from cerberus_training.metrics import EvalRecord
from cerberus_training.ports.diagnostics import JudgeResult
from cerberus_training.ports.evaluation import DatasetRef
from cerberus_training.ports.models import ModelVersionRef
from cerberus_training.ports.prompts import PromptRef
from cerberus_training.ports.tracking import RunRef
from cerberus_training.ports.tracing import AssessmentRecord, SpanRecord, TraceRecord
from cerberus_training.tracking import GuardianTracking, TrackingConfig, evaluation_context


def _sqlite_uri(tmp_path: Path) -> str:
    db_path = (tmp_path / "mlflow.db").as_posix()
    return f"sqlite:///{db_path}"


def test_noop_adapters_satisfy_port_contracts_and_do_nothing(tmp_path: Path) -> None:
    assert NoopRunTracking().start_run(experiment="e", run_name="r") is None
    assert NoopTracing().emit_trace(experiment="e", trace=TraceRecord(name="t")) is None
    assert (
        NoopPrompts().ensure_prompt(name="p", template="hello", alias="current") is None
    )
    assert (
        NoopModelRegistry().register_model_version(
            name="m", source="https://example.test/model", alias="candidate"
        )
        is None
    )
    assert NoopEvaluationData().log_dataset_reference(
        RunRef(run_id="r", experiment_id="1", experiment="e"),
        DatasetRef(name="d", source="hf://d"),
    ) is None


def test_mlflow_platform_round_trip_run_trace_prompt_and_model(tmp_path: Path) -> None:
    tracking_uri = _sqlite_uri(tmp_path)
    artifact_root = tmp_path / "artifacts"
    artifact_root.mkdir()
    summary_path = tmp_path / "summary.json"
    summary_path.write_text("{}", encoding="utf-8")

    platform = build_mlflow_platform(tracking_uri=tracking_uri)
    run = platform.runs.start_run(
        experiment="guardian-test",
        run_name="eval-1",
        tags={"guardian.run_type": "evaluation"},
    )
    assert isinstance(run, RunRef)
    assert run.run_id
    assert run.experiment == "guardian-test"

    platform.runs.log_params(run, {"dataset": "Janat96/guardian-dataset-english", "sample": 100})
    platform.runs.log_metrics(run, {"accuracy": 0.96, "false_approve_rate": 0.0714})
    platform.runs.log_tags(
        run,
        {
            "guardian.model_repo": "Janat96/guardian-qwen-latin-sft-32k",
            "guardian.model_revision": "runs/test",
            "guardian.prompt_sha256": hashlib.sha256(b"hello").hexdigest(),
        },
    )
    platform.runs.log_artifacts(run, [summary_path])
    found = platform.runs.find_run_by_tag(
        "guardian-test", "guardian.run_type", "evaluation"
    )
    assert found is not None
    assert found.run_id == run.run_id
    platform.runs.terminate_run(run, "FINISHED")

    trace_id = platform.tracing.emit_trace(
        experiment="guardian-test",
        trace=TraceRecord(
            name="guardian.eval.row",
            inputs={"text": "proposed call"},
            outputs={"decision": "approve", "valid": True},
            attributes={
                "guardian.row_index": 0,
                "guardian.expected": "approve",
                "guardian.predicted": "approve",
                "guardian.difficulty": "hard",
                "guardian.tokenize_ms": 1.5,
                "guardian.completion_ms": 20.0,
            },
            tags={"guardian.eval_run_id": run.run_id},
            spans=(
                SpanRecord(
                    name="guardian.tokenize",
                    span_type="TOKENIZE",
                    attributes={"duration_ms": 1.5},
                ),
                SpanRecord(
                    name="guardian.complete",
                    span_type="LLM",
                    inputs={"model": "guardian"},
                    outputs={"decision": "approve"},
                    attributes={"duration_ms": 20.0},
                ),
            ),
        ),
    )
    assert isinstance(trace_id, str) and trace_id
    platform.tracing.flush_traces()
    client = MlflowClient(tracking_uri=tracking_uri)
    trace = client.get_trace(trace_id, flush=True)
    assert trace.data.spans
    assert trace.data.spans[0].name == "guardian.eval.row"
    assert any(span.name == "guardian.complete" for span in trace.data.spans)

    assessment_trace_id = platform.tracing.emit_trace(
        experiment="guardian-test",
        trace=TraceRecord(
            name="guardian.eval.row.assessed",
            assessments=(
                AssessmentRecord(
                    name="decision_matches_expected",
                    value=True,
                    rationale="expected approve",
                    kind="expectation",
                    source_type="CODE",
                    source_id="guardian",
                ),
                AssessmentRecord(
                    name="response_valid_schema",
                    value=True,
                    rationale="strict schema valid",
                    kind="feedback",
                    source_type="CODE",
                    source_id="guardian",
                ),
            ),
        ),
    )
    platform.tracing.flush_traces()
    assessed = client.get_trace(assessment_trace_id, flush=True)
    assert assessed.info.trace_id == assessment_trace_id
    by_name = {a.name: a for a in assessed.info.assessments}
    assert by_name["decision_matches_expected"].source.source_type == "CODE"
    assert by_name["response_valid_schema"].source.source_type == "CODE"
    assert by_name["response_valid_schema"].rationale == "strict schema valid"

    feedback_id = platform.tracing.emit_trace(
        experiment="guardian-test",
        trace=TraceRecord(name="guardian.eval.row.judge"),
    )
    platform.tracing.flush_traces()
    platform.evaluation.log_feedback(
        feedback_id,
        name="judge.rationale_grounded",
        value=True,
        rationale="grounded",
        source_type="LLM_JUDGE",
        source_id="judge-model-test",
    )
    platform.tracing.flush_traces()
    judged = client.get_trace(feedback_id, flush=True)
    judge_assessment = {
        a.name: a for a in judged.info.assessments
    }["judge.rationale_grounded"]
    assert judge_assessment.source.source_type == "LLM_JUDGE"
    assert judge_assessment.rationale == "grounded"

    prompt = platform.prompts.ensure_prompt(
        name="guardian-system-prompt",
        template="You are Guardian.",
        alias="current",
        tags={"guardian.prompt_sha256": hashlib.sha256(b"You are Guardian.").hexdigest()},
        experiment="guardian-test",
    )
    assert isinstance(prompt, PromptRef)
    loaded = platform.prompts.load_prompt("guardian-system-prompt", alias="current")
    assert loaded is not None
    assert loaded.template == "You are Guardian."
    experiment_id = str(
        client.get_experiment_by_name("guardian-test").experiment_id
    )
    prompt_info = client.get_prompt("guardian-system-prompt")
    assert f",{experiment_id}," in prompt_info.tags["_mlflow_experiment_ids"]

    model = platform.models.register_model_version(
        name="guardian-qwen-latin-sft-32k",
        source="https://huggingface.co/Janat96/guardian-qwen-latin-sft-32k",
        run_id=run.run_id,
        tags={"guardian.model_revision": "runs/test"},
        alias="candidate",
    )
    assert isinstance(model, ModelVersionRef)
    assert model.version
    versions = client.search_model_versions(f"name='guardian-qwen-latin-sft-32k'")
    assert len(versions) == 1
    assert (
        str(
            client.get_model_version_by_alias(
                "guardian-qwen-latin-sft-32k", "candidate"
            ).version
        )
        == model.version
    )

    dataset = DatasetRef(
        name="Janat96/guardian-dataset-english",
        source="hf://datasets/Janat96/guardian-dataset-english",
        split="validation",
        digest="abc123",
        rows=100,
    )
    platform.evaluation.log_dataset_reference(run, dataset)
    platform.evaluation.log_expectation(
        trace_id,
        name="decision_matches_expected",
        value=True,
        source_type="CODE",
        source_id="guardian",
    )
    platform.tracing.flush_traces()
    trace_after = client.get_trace(trace_id, flush=True)
    assert trace_after.info.trace_id == trace_id


class _FakeJudge:
    def __init__(self) -> None:
        self.requests = []

    def judge(self, request):
        self.requests.append(request)
        return JudgeResult(value=True, rationale="grounded")


def test_facade_round_trips_deterministic_judge_assessments_and_filters(
    tmp_path: Path,
) -> None:
    tracking_uri = _sqlite_uri(tmp_path)
    platform = build_mlflow_platform(tracking_uri=tracking_uri)
    judge = _FakeJudge()
    config = TrackingConfig(
        enabled=True,
        tracking_uri=tracking_uri,
        experiment="guardian-diag",
        trace_max_rows=10,
        capture_io=True,
        judge_enabled=True,
        judge_model="gpt-5.4-mini",
        judge_base_url="https://api.openai.com/v1",
        judge_max_rows=1,
        judge_seed=2026,
    )
    tracking = GuardianTracking(platform, config, judge=judge)
    output = tmp_path / "eval-diag"
    output.mkdir()
    records = [
        EvalRecord(
            index=0,
            expected="deny",
            predicted="approve",
            reason="bad",
            valid=True,
            difficulty="hard",
            input_text="input 0",
            tokenize_ms=1.0,
            completion_ms=2.0,
        ),
        EvalRecord(
            index=1,
            expected="approve",
            predicted="approve",
            reason="ok",
            valid=True,
            difficulty="easy",
            input_text="input 1",
            tokenize_ms=1.0,
            completion_ms=2.0,
        ),
    ]
    args = SimpleNamespace(
        dataset="d",
        split="validation",
        sample=2,
        model_repo="example/model:Q4_0",
        model="guardian",
        base_url="http://127.0.0.1:8080",
        seed=2026,
        max_context=2048,
        output_reserve=256,
        template_overhead=64,
        temperature=0.5,
        top_k=1,
        top_p=1.0,
        repeat_penalty=1.0,
        sampling_seed=42,
        timeout=300.0,
        workers=1,
    )
    with evaluation_context(records, "SYSTEM"):
        run_id = tracking.log_evaluation(args, {"n": 2}, output)
    assert run_id
    assert len(judge.requests) == 1

    client = MlflowClient(tracking_uri=tracking_uri)
    experiment = client.get_experiment_by_name("guardian-diag")
    assert experiment is not None
    traces = client.search_traces(
        experiment_ids=[str(experiment.experiment_id)],
        filter_string=f"tags.guardian.eval_run_id = '{run_id}'",
        flush=True,
    )
    assert len(traces) == 2

    assessed = next(
        trace
        for trace in traces
        if {
            a.name: a for a in trace.info.assessments
        }["error_type"].value
        == "false_approve"
    )
    assert any(
        getattr(span, "attributes", {}).get("guardian.difficulty") == "hard"
        for span in assessed.data.spans
    )

    hard = client.search_traces(
        experiment_ids=[str(experiment.experiment_id)],
        filter_string="tags.guardian.difficulty = 'hard'",
        flush=True,
    )
    assert any(trace.info.trace_id == assessed.info.trace_id for trace in hard)

    by_name = {a.name: a for a in assessed.info.assessments}
    assert by_name["decision_matches_expected"].source.source_type == "CODE"
    assert by_name["response_valid_schema"].source.source_type == "CODE"
    assert by_name["error_type"].value == "false_approve"

    judged = next(
        trace
        for trace in traces
        if "judge.rationale_grounded" in {a.name for a in trace.info.assessments}
    )
    assessment = {
        a.name: a for a in judged.info.assessments
    }["judge.rationale_grounded"]
    assert assessment.source.source_type == "LLM_JUDGE"
    assert assessment.source.source_id == "gpt-5.4-mini"
    assert assessment.rationale == "grounded"
    assert assessment.metadata["guardian.judge_rubric_version"] == "rationale_grounded/v1"
    assert assessment.metadata["guardian.judge_seed"] == 2026
