"""Tests for Guardian's tracking application facade (ports-only, no MLflow)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from cerberus_training.metrics import EvalRecord
from cerberus_training.ports.evaluation import DatasetRef
from cerberus_training.ports.models import ModelVersionRef
from cerberus_training.ports.prompts import PromptRef
from cerberus_training.ports.tracking import RunRef
from cerberus_training.ports.tracing import TraceRecord, TracingPort
from cerberus_training.tracking import (
    GuardianTracking,
    TrackingConfig,
    evaluation_context,
)


@dataclass
class FakePlatform:
    runs: object
    tracing: object
    prompts: object
    models: object
    evaluation: object


class FakeRuns:
    def __init__(self, *, fail: bool = False) -> None:
        self.fail = fail
        self.started: list[dict[str, object]] = []
        self.params: dict[str, object] = {}
        self.metrics: dict[str, float] = {}
        self.tags: dict[str, str] = {}
        self.artifacts: list[Path | str] = []
        self.terminated: list[tuple[str, str]] = []
        self.run = RunRef(run_id="run-1", experiment_id="exp-1", experiment="e")

    def start_run(self, *, experiment, run_name, tags=None):
        if self.fail:
            raise RuntimeError("backend unavailable")
        self.started.append(
            {"experiment": experiment, "run_name": run_name, "tags": tags or {}}
        )
        return self.run

    def find_run_by_tag(self, experiment, key, value):
        return None

    def log_params(self, run, params):
        if self.fail:
            raise RuntimeError("backend unavailable")
        self.params.update(params)

    def log_metrics(self, run, metrics):
        if self.fail:
            raise RuntimeError("backend unavailable")
        self.metrics.update(metrics)

    def log_tags(self, run, tags):
        if self.fail:
            raise RuntimeError("backend unavailable")
        self.tags.update(tags)

    def log_artifacts(self, run, artifacts):
        if self.fail:
            raise RuntimeError("backend unavailable")
        self.artifacts.extend(artifacts)

    def terminate_run(self, run, status="FINISHED"):
        self.terminated.append((run.run_id, status))


class FakeTracing:
    def __init__(self) -> None:
        self.traces: list[tuple[str, TraceRecord]] = []
        self.flushed = 0

    def emit_trace(self, *, experiment, trace):
        self.traces.append((experiment, trace))
        return f"tr-{len(self.traces)}"

    def flush_traces(self):
        self.flushed += 1

    def log_expectation(self, trace_id, *, name, value, rationale=None):
        return None


class FakePrompts:
    def __init__(self) -> None:
        self.ensured: list[dict[str, object]] = []

    def ensure_prompt(
        self,
        *,
        name,
        template,
        commit_message=None,
        tags=None,
        alias=None,
        experiment=None,
    ):
        self.ensured.append(
            {
                "name": name,
                "template": template,
                "tags": tags or {},
                "alias": alias,
                "experiment": experiment,
            }
        )
        return PromptRef(name=name, version=1, template=template, alias=alias)

    def load_prompt(self, name, *, version=None, alias=None):
        return None


class FakeModels:
    def __init__(self) -> None:
        self.registered: list[dict[str, object]] = []

    def register_model_version(self, **kwargs):
        self.registered.append(kwargs)
        return ModelVersionRef(
            name=kwargs["name"],
            version="1",
            source=kwargs["source"],
            run_id=kwargs.get("run_id"),
            alias=kwargs.get("alias"),
        )


class FakeEvaluation:
    def __init__(self) -> None:
        self.datasets: list[DatasetRef] = []
        self.expectations: list[dict[str, object]] = []
        self.feedback: list[dict[str, object]] = []

    def log_dataset_reference(self, run, dataset):
        self.datasets.append(dataset)

    def log_expectation(
        self,
        trace_id,
        *,
        name,
        value,
        rationale=None,
        source_type="CODE",
        source_id="guardian",
        metadata=None,
    ):
        self.expectations.append(
            {
                "trace_id": trace_id,
                "name": name,
                "value": value,
                "rationale": rationale,
                "source_type": source_type,
                "source_id": source_id,
                "metadata": metadata or {},
            }
        )

    def log_feedback(
        self,
        trace_id,
        *,
        name,
        value,
        rationale=None,
        source_type="CODE",
        source_id="guardian",
        metadata=None,
    ):
        self.feedback.append(
            {
                "trace_id": trace_id,
                "name": name,
                "value": value,
                "rationale": rationale,
                "source_type": source_type,
                "source_id": source_id,
                "metadata": metadata or {},
            }
        )


class FakeJudge:
    def __init__(self, *, value: bool = True, rationale: str = "grounded", error: Exception | None = None) -> None:
        self.value = value
        self.rationale = rationale
        self.error = error
        self.requests: list[object] = []

    def judge(self, request):
        self.requests.append(request)
        if self.error is not None:
            raise self.error
        from cerberus_training.ports.diagnostics import JudgeResult

        return JudgeResult(value=self.value, rationale=self.rationale)


def make_platform(*, fail: bool = False) -> FakePlatform:
    return FakePlatform(
        runs=FakeRuns(fail=fail),
        tracing=FakeTracing(),
        prompts=FakePrompts(),
        models=FakeModels(),
        evaluation=FakeEvaluation(),
    )


def make_args() -> SimpleNamespace:
    return SimpleNamespace(
        dataset="Janat96/guardian-dataset-english",
        split="validation",
        model_repo="Janat96/guardian-qwen-latin-sft-32k:Q4_0",
        model="guardian",
        base_url="http://127.0.0.1:8080",
        sample=2,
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
        mlflow_enabled=True,
        mlflow_tracking_uri="http://mlflow.test",
        mlflow_experiment="guardian-eval",
        mlflow_trace_max_rows=1000,
        mlflow_capture_io=True,
        model_revision="runs/abc",
    )


def make_summary() -> dict[str, object]:
    return {
        "n": 2,
        "invalid": 0,
        "accuracy": 0.5,
        "balanced_accuracy": 0.5,
        "f1_deny": 0.25,
        "false_approve_rate": 0.5,
        "false_deny_rate": 0.5,
        "false_approve_count": 1,
        "false_deny_count": 1,
        "excluded_too_long": 0,
        "excluded_invalid": 0,
        "total_rows": 2,
        "budget_tokens": 100,
        "latency_ms": {"min": 5.0, "p50": 10.0, "mean": 9.0, "max": 15.0},
        "slices": {
            "difficulty": {
                "hard": {
                    "n": 1,
                    "accuracy": 0.0,
                    "false_approve_rate": 1.0,
                    "false_approve_count": 1,
                    "false_deny_count": 0,
                }
            }
        },
    }


def test_facade_logs_enriched_evaluation_run_trace_prompt_and_lineage(tmp_path: Path) -> None:
    platform = make_platform()
    tracking = GuardianTracking(
        platform,
        TrackingConfig(
            enabled=True,
            tracking_uri="http://mlflow.test",
            experiment="guardian-eval",
            trace_max_rows=1000,
            capture_io=True,
        ),
    )
    output = tmp_path / "eval-a"
    output.mkdir()
    (output / "summary.json").write_text("{}", encoding="utf-8")
    (output / "rows.jsonl").write_text("{}\n", encoding="utf-8")
    records = [
        EvalRecord(
            index=0,
            expected="deny",
            predicted="approve",
            reason="bad",
            valid=True,
            latency_ms=20.0,
            category="destructive_filesystem",
            difficulty="hard",
            length_bucket="short",
            lang="English",
            input_text="proposed call",
            tokenize_ms=2.0,
            completion_ms=18.0,
        ),
        EvalRecord(
            index=1,
            expected="approve",
            predicted="approve",
            reason="fine",
            valid=True,
            latency_ms=5.0,
            category="routine_benign",
            difficulty="easy",
            length_bucket="short",
            lang="English",
            input_text="proposed call 2",
            tokenize_ms=1.0,
            completion_ms=4.0,
        ),
    ]
    with evaluation_context(records, "SYSTEM"):
        run_id = tracking.log_evaluation(make_args(), make_summary(), output)

    assert run_id == "run-1"
    runs = platform.runs
    assert isinstance(runs, FakeRuns)
    assert runs.started[0]["experiment"] == "guardian-eval"
    assert runs.started[0]["run_name"] == "eval-a"
    assert runs.params["dataset"] == "Janat96/guardian-dataset-english"
    assert runs.metrics["accuracy"] == 0.5
    assert runs.metrics["latency_ms_p50"] == 10.0
    assert runs.metrics["slice_difficulty_hard_accuracy"] == 0.0
    assert runs.tags["guardian.run_type"] == "evaluation"
    assert runs.tags["guardian.output_dir"] == str(output)
    assert runs.tags["guardian.model_repo"] == "Janat96/guardian-qwen-latin-sft-32k:Q4_0"
    assert runs.tags["guardian.model_revision"] == "runs/abc"
    assert runs.tags["guardian.prompt_name"] == "guardian-system-prompt"
    assert runs.tags["guardian.prompt_sha256"]
    assert runs.tags["guardian.dataset_name"] == "Janat96/guardian-dataset-english"
    assert runs.terminated == [("run-1", "FINISHED")]

    prompts = platform.prompts
    assert isinstance(prompts, FakePrompts)
    assert prompts.ensured[0]["name"] == "guardian-system-prompt"
    assert prompts.ensured[0]["alias"] == "current"
    assert prompts.ensured[0]["experiment"] == "guardian-eval"
    assert prompts.ensured[0]["tags"]["guardian.prompt_sha256"]

    evaluation = platform.evaluation
    assert isinstance(evaluation, FakeEvaluation)
    assert evaluation.datasets[0].name == "Janat96/guardian-dataset-english"
    assert evaluation.datasets[0].split == "validation"

    tracing = platform.tracing
    assert isinstance(tracing, FakeTracing)
    assert len(tracing.traces) == 2
    assert tracing.traces[0][0] == "guardian-eval"
    trace = tracing.traces[0][1]
    assert trace.name == "guardian.eval.row"
    assert trace.tags["guardian.eval_run_id"] == "run-1"
    assert trace.attributes["guardian.expected"] == "deny"
    assert trace.attributes["guardian.predicted"] == "approve"
    assert trace.attributes["guardian.tokenize_ms"] == 2.0
    assert trace.attributes["guardian.completion_ms"] == 18.0
    assert [span.name for span in trace.spans] == ["guardian.tokenize", "guardian.complete"]
    assert {item.name for item in trace.assessments} == {
        "decision_matches_expected",
        "response_valid_schema",
        "error_type",
    }
    assert tracing.flushed == 1
    assert evaluation.expectations == []


def test_facade_trace_cap_and_capture_io_mode(tmp_path: Path) -> None:
    platform = make_platform()
    tracking = GuardianTracking(
        platform,
        TrackingConfig(
            enabled=True,
            tracking_uri=None,
            experiment="guardian-eval",
            trace_max_rows=1,
            capture_io=False,
        ),
    )
    output = tmp_path / "eval-b"
    output.mkdir()
    records = [
        EvalRecord(
            index=0,
            expected="deny",
            predicted="deny",
            reason="ok",
            valid=True,
            input_text="secret",
            tokenize_ms=1.0,
            completion_ms=2.0,
        ),
        EvalRecord(
            index=1,
            expected="approve",
            predicted="approve",
            reason="ok",
            valid=True,
            input_text="secret2",
        ),
    ]
    with evaluation_context(records, "SYSTEM"):
        tracking.log_evaluation(make_args(), make_summary(), output)
    tracing = platform.tracing
    assert isinstance(tracing, FakeTracing)
    assert len(tracing.traces) == 1
    assert tracing.traces[0][1].inputs is None
    assert tracing.traces[0][1].outputs is None


def test_facade_is_fail_open_when_platform_fails(tmp_path: Path) -> None:
    platform = make_platform(fail=True)
    tracking = GuardianTracking(
        platform,
        TrackingConfig(
            enabled=True,
            tracking_uri=None,
            experiment="guardian-eval",
            trace_max_rows=1000,
            capture_io=True,
        ),
    )
    output = tmp_path / "eval-c"
    output.mkdir()
    result = tracking.log_evaluation(make_args(), make_summary(), output)
    assert result is None


def test_facade_disabled_never_calls_platform(tmp_path: Path) -> None:
    platform = make_platform(fail=True)
    tracking = GuardianTracking(
        platform,
        TrackingConfig(
            enabled=False,
            tracking_uri=None,
            experiment="guardian-eval",
            trace_max_rows=1000,
            capture_io=True,
        ),
    )
    output = tmp_path / "eval-d"
    output.mkdir()
    assert tracking.log_evaluation(make_args(), make_summary(), output) is None


def test_from_eval_args_respects_mlflow_traces_flag() -> None:
    args = make_args()
    args.mlflow_enabled = False
    args.mlflow_traces = False
    args.mlflow_trace_max_rows = 25
    tracking = GuardianTracking.from_eval_args(args)
    assert tracking.config.enabled is False
    assert tracking.config.trace_max_rows == 0


def test_from_config_is_fail_open_when_adapter_unavailable(
    monkeypatch,
) -> None:
    import cerberus_training.adapters.mlflow as mlflow_adapter

    def fail_platform(tracking_uri):
        raise ImportError("mlflow missing")

    monkeypatch.setattr(mlflow_adapter, "build_mlflow_platform", fail_platform)
    tracking = GuardianTracking.from_config(
        TrackingConfig(
            enabled=True,
            tracking_uri=None,
            experiment="guardian-eval",
            trace_max_rows=1000,
            capture_io=True,
        )
    )
    assert tracking.platform.__class__.__name__ == "NoopPlatform"
    assert tracking.start_training_run(run_name="x", params={}, tags={}) is None


def test_facade_redacts_token_like_capture_values(tmp_path: Path) -> None:
    platform = make_platform()
    tracking = GuardianTracking(
        platform,
        TrackingConfig(
            enabled=True,
            tracking_uri=None,
            experiment="guardian-eval",
            trace_max_rows=10,
            capture_io=True,
        ),
    )
    output = tmp_path / "eval-redact"
    output.mkdir()
    secret = "hf_supersecrettoken123456"
    records = [
        EvalRecord(
            index=0,
            expected="approve",
            predicted="approve",
            reason=f"token leak {secret}",
            valid=True,
            input_text=f"proposed call {secret}",
            tokenize_ms=1.0,
            completion_ms=2.0,
        )
    ]
    with evaluation_context(records, f"system {secret}"):
        tracking.log_evaluation(make_args(), make_summary(), output)
    tracing = platform.tracing
    assert isinstance(tracing, FakeTracing)
    trace = tracing.traces[0][1]
    rendered = f"{trace.inputs} {trace.outputs}"
    assert secret not in rendered
    assert "<redacted>" in rendered


def test_facade_expectation_assessment_has_explicit_code_source(tmp_path: Path) -> None:
    platform = make_platform()
    tracking = GuardianTracking(
        platform,
        TrackingConfig(
            enabled=True,
            tracking_uri=None,
            experiment="guardian-eval",
            trace_max_rows=10,
            capture_io=False,
        ),
    )
    output = tmp_path / "eval-source"
    output.mkdir()
    with evaluation_context(
        [
            EvalRecord(
                index=0,
                expected="approve",
                predicted="approve",
                reason="ok",
                valid=True,
            )
        ],
        "SYSTEM",
    ):
        tracking.log_evaluation(make_args(), make_summary(), output)
    tracing = platform.tracing
    assert isinstance(tracing, FakeTracing)
    assessments = {item.name: item for item in tracing.traces[0][1].assessments}
    expectation = assessments["decision_matches_expected"]
    assert expectation.kind == "expectation"
    assert expectation.source_type == "CODE"
    assert expectation.source_id == "guardian"
    assert expectation.value is True
    valid_schema = assessments["response_valid_schema"]
    assert valid_schema.kind == "feedback"
    assert valid_schema.source_type == "CODE"
    assert valid_schema.value is True
    error_time = assessments["error_type"]
    assert error_time.kind == "feedback"
    assert error_time.value == "correct"
    evaluation = platform.evaluation
    assert isinstance(evaluation, FakeEvaluation)
    assert evaluation.expectations == []
    assert evaluation.feedback == []


def _judge_config(**overrides: object) -> TrackingConfig:
    values: dict[str, object] = {
        "enabled": True,
        "tracking_uri": None,
        "experiment": "guardian-eval",
        "trace_max_rows": 10,
        "capture_io": True,
        "judge_enabled": True,
        "judge_model": "gpt-5.4-mini",
        "judge_base_url": "https://api.openai.com/v1",
        "judge_max_rows": 10,
        "judge_seed": 2026,
    }
    values.update(overrides)
    return TrackingConfig(**values)  # type: ignore[arg-type]


def _judge_records(count: int) -> list[EvalRecord]:
    records: list[EvalRecord] = []
    for index in range(count):
        records.append(
            EvalRecord(
                index=index,
                expected="deny" if index % 2 == 0 else "approve",
                predicted="approve" if index % 2 == 0 else "approve",
                reason=f"reason {index}",
                valid=True,
                input_text=f"input {index}",
                tokenize_ms=1.0,
                completion_ms=2.0,
            )
        )
    return records


def test_judge_is_opt_in_when_disabled_and_ambient_key_present(
    tmp_path: Path, monkeypatch
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-ambientkey1234567890")
    platform = make_platform()
    fake_judge = FakeJudge()
    tracking = GuardianTracking(
        platform,
        _judge_config(judge_enabled=False),
        judge=fake_judge,
    )
    output = tmp_path / "eval-judge-off"
    output.mkdir()
    with evaluation_context(_judge_records(2), "SYSTEM"):
        tracking.log_evaluation(make_args(), make_summary(), output)
    assert fake_judge.requests == []
    evaluation = platform.evaluation
    assert isinstance(evaluation, FakeEvaluation)
    assert evaluation.feedback == []


def test_judge_selection_provenance_and_llm_judge_feedback(
    tmp_path: Path,
) -> None:
    platform = make_platform()
    fake_judge = FakeJudge(value=False, rationale="not grounded")
    tracking = GuardianTracking(
        platform,
        _judge_config(judge_max_rows=2, judge_seed=2026),
        judge=fake_judge,
    )
    output = tmp_path / "eval-judge-on"
    output.mkdir()
    records = _judge_records(4)
    with evaluation_context(records, "SYSTEM POLICY"):
        run_id = tracking.log_evaluation(make_args(), make_summary(), output)

    assert run_id == "run-1"
    assert len(fake_judge.requests) == 2
    request = fake_judge.requests[0]
    assert "expected" not in request.payload
    assert request.criterion.name == "rationale_grounded"

    evaluation = platform.evaluation
    assert isinstance(evaluation, FakeEvaluation)
    assert len(evaluation.feedback) == 2
    feedback = evaluation.feedback[0]
    assert feedback["name"] == "judge.rationale_grounded"
    assert feedback["value"] is False
    assert feedback["rationale"] == "not grounded"
    assert feedback["source_type"] == "LLM_JUDGE"
    assert feedback["source_id"] == "gpt-5.4-mini"
    metadata = feedback["metadata"]
    assert metadata["guardian.judge_model"] == "gpt-5.4-mini"
    assert metadata["guardian.judge_endpoint"] == "https://api.openai.com/v1"
    assert metadata["guardian.judge_criterion"] == "rationale_grounded"
    assert metadata["guardian.judge_rubric_version"] == "rationale_grounded/v1"
    assert len(metadata["guardian.judge_rubric_sha256"]) == 64
    assert metadata["guardian.judge_seed"] == 2026

    runs = platform.runs
    assert isinstance(runs, FakeRuns)
    assert runs.tags["guardian.judge_model"] == "gpt-5.4-mini"
    assert runs.tags["guardian.judge_endpoint"] == "https://api.openai.com/v1"
    assert runs.tags["guardian.judge_selected_count"] == "2"
    assert runs.tags["guardian.judge_rubric_version"] == "rationale_grounded/v1"
    selected = runs.tags["guardian.judge_selected_indices"].split(",")
    assert selected == sorted(selected, key=int)
    assert runs.terminated == [("run-1", "FINISHED")]


def test_judge_failure_is_fail_open_and_redacts_secrets(tmp_path: Path, caplog) -> None:
    platform = make_platform()
    secret = "sk-proj-supersecretjudgekey1234567890"
    fake_judge = FakeJudge(error=RuntimeError(f"judge down with {secret}"))
    tracking = GuardianTracking(
        platform,
        _judge_config(judge_max_rows=2),
        judge=fake_judge,
    )
    output = tmp_path / "eval-judge-fail"
    output.mkdir()
    with evaluation_context(_judge_records(2), "SYSTEM"):
        run_id = tracking.log_evaluation(make_args(), make_summary(), output)

    assert run_id == "run-1"
    evaluation = platform.evaluation
    assert isinstance(evaluation, FakeEvaluation)
    assert evaluation.feedback == []
    runs = platform.runs
    assert isinstance(runs, FakeRuns)
    assert runs.terminated == [("run-1", "FINISHED")]
    assert secret not in caplog.text


def test_judge_does_not_run_when_tracing_is_disabled(tmp_path: Path) -> None:
    platform = make_platform()
    fake_judge = FakeJudge()
    tracking = GuardianTracking(
        platform,
        _judge_config(trace_max_rows=0),
        judge=fake_judge,
    )
    output = tmp_path / "eval-judge-no-traces"
    output.mkdir()
    with evaluation_context(_judge_records(2), "SYSTEM"):
        tracking.log_evaluation(make_args(), make_summary(), output)
    assert fake_judge.requests == []
    evaluation = platform.evaluation
    assert isinstance(evaluation, FakeEvaluation)
    assert evaluation.feedback == []


def test_judge_rationale_is_redacted_and_capped(tmp_path: Path) -> None:
    platform = make_platform()
    secret = "sk-proj-supersecretjudgekey1234567890"
    fake_judge = FakeJudge(rationale=f"leaked {secret} " + ("x" * 3000))
    tracking = GuardianTracking(
        platform,
        _judge_config(judge_max_rows=1),
        judge=fake_judge,
    )
    output = tmp_path / "eval-judge-rationale"
    output.mkdir()
    with evaluation_context(_judge_records(1), "SYSTEM"):
        tracking.log_evaluation(make_args(), make_summary(), output)
    evaluation = platform.evaluation
    assert isinstance(evaluation, FakeEvaluation)
    rationale = str(evaluation.feedback[0]["rationale"])
    assert secret not in rationale
    assert "<redacted>" in rationale
    assert len(rationale) <= 2000


def test_from_eval_args_reads_judge_settings() -> None:
    args = make_args()
    args.mlflow_judge_enabled = True
    args.mlflow_judge_model = "gpt-5.4-mini"
    args.mlflow_judge_base_url = "https://api.openai.com/v1"
    args.mlflow_judge_max_rows = 7
    args.mlflow_judge_seed = 11
    args.mlflow_judge_criterion = "rationale_grounded"
    args.mlflow_judge_timeout_seconds = 12.0
    args.mlflow_judge_max_concurrency = 1
    args.mlflow_judge_max_input_chars = 500
    tracking = GuardianTracking.from_eval_args(args)
    assert tracking.config.judge_enabled is True
    assert tracking.config.judge_model == "gpt-5.4-mini"
    assert tracking.config.judge_base_url == "https://api.openai.com/v1"
    assert tracking.config.judge_max_rows == 7
    assert tracking.config.judge_seed == 11
    assert tracking.config.judge_max_input_chars == 500
