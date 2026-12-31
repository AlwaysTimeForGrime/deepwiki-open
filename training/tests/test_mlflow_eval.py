"""Offline tests for MLflow evaluation-run logging and discovery."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from cerberus_training import mlflow_eval
from cerberus_training.mlflow_eval import discover_mlflow_runs, log_evaluation_run


class FakeExperiment:
    def __init__(self, experiment_id: str) -> None:
        self.experiment_id = experiment_id


class FakeRun:
    def __init__(self, run_id: str = "run-123") -> None:
        self.info = SimpleNamespace(run_id=run_id)


class FakeClient:
    def __init__(self, *, experiments: dict[str, FakeExperiment] | None = None) -> None:
        self.experiments = experiments if experiments is not None else {}
        self.created_experiment_names: list[str] = []
        self.created_runs: list[tuple[str, str | None]] = []
        self.params: dict[str, str] = {}
        self.metrics: dict[str, float] = {}
        self.tags: dict[str, str] = {}
        self.artifacts: list[str] = []
        self.terminated: list[tuple[str, str | None]] = []
        self.search_calls: list[dict[str, object]] = []
        self.search_results: list[object] = []
        self.fail_log_param = False

    def get_experiment_by_name(self, name: str) -> FakeExperiment | None:
        return self.experiments.get(name)

    def create_experiment(self, name: str) -> str:
        self.created_experiment_names.append(name)
        experiment = FakeExperiment(f"exp-{len(self.experiments) + 1}")
        self.experiments[name] = experiment
        return experiment.experiment_id

    def create_run(self, experiment_id: str, run_name: str | None = None) -> FakeRun:
        self.created_runs.append((experiment_id, run_name))
        return FakeRun()

    def log_param(self, run_id: str, key: str, value: str) -> None:
        if self.fail_log_param:
            raise RuntimeError("logging failed")
        self.params[key] = value

    def log_metric(self, run_id: str, key: str, value: float) -> None:
        self.metrics[key] = value

    def set_tag(self, run_id: str, key: str, value: str) -> None:
        self.tags[key] = value

    def log_artifact(self, run_id: str, local_path: str) -> None:
        self.artifacts.append(local_path)

    def set_terminated(self, run_id: str, status: str | None = None) -> None:
        self.terminated.append((run_id, status))

    def search_runs(
        self,
        experiment_ids,
        filter_string: str | None = None,
        order_by=None,
        max_results: int | None = None,
    ) -> list[object]:
        self.search_calls.append(
            {
                "experiment_ids": list(experiment_ids),
                "filter_string": filter_string,
                "order_by": order_by,
                "max_results": max_results,
            }
        )
        return self.search_results


def make_args(**overrides) -> SimpleNamespace:
    values = {
        "dataset": "Janat96/guardian-dataset-english",
        "split": "validation",
        "model_repo": "Janat96/guardian-qwen-latin-q4_0.gguf:Q4_0",
        "model": "guardian",
        "base_url": "http://127.0.0.1:8080",
        "sample": 100,
        "seed": 2026,
        "max_context": 2048,
        "output_reserve": 256,
        "template_overhead": 64,
        "temperature": 0.5,
        "top_k": 1,
        "top_p": 1.0,
        "repeat_penalty": 1.0,
        "sampling_seed": 42,
        "timeout": 300.0,
        "workers": 1,
        "mlflow_enabled": True,
        "mlflow_tracking_uri": "http://mlflow.test",
        "mlflow_experiment": "guardian-eval",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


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
        "excluded_too_long": 1,
        "excluded_invalid": 0,
        "total_rows": 4,
        "budget_tokens": 100,
        "latency_ms": {"min": 5.0, "p50": 10.0, "mean": 9.0, "max": 15.0},
        "slices": {"category": {"routine": {"n": 2}}},
    }


def make_output_dir(tmp_path: Path) -> Path:
    output = tmp_path / "run-a"
    output.mkdir()
    (output / "summary.json").write_text(json.dumps(make_summary()), encoding="utf-8")
    (output / "rows.jsonl").write_text('{"index": 0}\n', encoding="utf-8")
    return output


def test_log_evaluation_run_logs_params_metrics_tags_and_artifacts(tmp_path: Path) -> None:
    client = FakeClient()
    client.experiments["guardian-eval"] = FakeExperiment("exp-1")
    output = make_output_dir(tmp_path)
    run_id = log_evaluation_run(make_args(), make_summary(), output, client=client)
    assert run_id == "run-123"
    assert client.created_experiment_names == []
    assert client.created_runs == [("exp-1", "run-a")]
    assert client.params["dataset"] == "Janat96/guardian-dataset-english"
    assert client.params["split"] == "validation"
    assert client.params["model_repo"] == "Janat96/guardian-qwen-latin-q4_0.gguf:Q4_0"
    assert client.params["sample"] == "100"
    assert client.metrics["accuracy"] == 0.5
    assert client.metrics["false_approve_rate"] == 0.5
    assert client.metrics["latency_ms_p50"] == 10.0
    assert client.metrics["excluded_too_long"] == 1.0
    assert client.tags[mlflow_eval.RUN_TYPE_TAG] == mlflow_eval.EVAL_RUN_TYPE
    assert client.tags[mlflow_eval.OUTPUT_DIR_TAG] == str(output)
    assert client.artifacts == [
        str(output / "summary.json"),
        str(output / "rows.jsonl"),
    ]
    assert client.terminated == [("run-123", "FINISHED")]


def test_log_evaluation_run_creates_missing_experiment(tmp_path: Path) -> None:
    client = FakeClient(experiments={})
    output = make_output_dir(tmp_path)
    log_evaluation_run(
        make_args(mlflow_experiment="new-experiment"),
        make_summary(),
        output,
        client=client,
    )
    assert client.created_experiment_names == ["new-experiment"]
    assert client.created_runs == [("exp-1", "run-a")]


def test_log_evaluation_run_disabled_noops(tmp_path: Path) -> None:
    client = FakeClient()
    output = make_output_dir(tmp_path)
    assert log_evaluation_run(make_args(mlflow_enabled=False), make_summary(), output, client=client) is None
    assert client.created_runs == []
    assert client.terminated == []


def test_log_evaluation_run_marks_failed_on_error(tmp_path: Path) -> None:
    client = FakeClient(experiments={"guardian-eval": FakeExperiment("exp-1")})
    client.fail_log_param = True
    output = make_output_dir(tmp_path)
    with pytest.raises(RuntimeError, match="logging failed"):
        log_evaluation_run(make_args(), make_summary(), output, client=client)
    assert client.terminated == [("run-123", "FAILED")]


def test_discover_mlflow_runs_maps_runs_and_filters_eval_tag() -> None:
    client = FakeClient(experiments={"guardian-eval": FakeExperiment("exp-7")})
    client.search_results = [
        SimpleNamespace(
            info=SimpleNamespace(run_id="run-1", status="FINISHED", start_time=123456),
            data=SimpleNamespace(
                metrics={"accuracy": 0.9, "latency_ms_p50": 12.5},
                params={"model_repo": "example/model", "split": "validation"},
                tags={
                    "mlflow.runName": "english-100",
                    mlflow_eval.RUN_TYPE_TAG: mlflow_eval.EVAL_RUN_TYPE,
                },
            ),
        )
    ]
    runs = discover_mlflow_runs("http://mlflow.test", "guardian-eval", client=client)
    assert len(runs) == 1
    assert runs[0] == {
        "run_id": "run-1",
        "name": "english-100",
        "experiment": "guardian-eval",
        "experiment_id": "exp-7",
        "status": "FINISHED",
        "start_time": 123456,
        "metrics": {"accuracy": 0.9, "latency_ms_p50": 12.5},
        "params": {"model_repo": "example/model", "split": "validation"},
        "tags": {
            "mlflow.runName": "english-100",
            mlflow_eval.RUN_TYPE_TAG: mlflow_eval.EVAL_RUN_TYPE,
        },
        "mlflow_url": "http://mlflow.test/#/experiments/exp-7/runs/run-1",
    }
    assert client.search_calls == [
        {
            "experiment_ids": ["exp-7"],
            "filter_string": "tags.guardian.run_type = 'evaluation'",
            "order_by": ["attributes.start_time DESC"],
            "max_results": 200,
        }
    ]


def test_discover_mlflow_runs_missing_experiment_or_local_uri() -> None:
    client = FakeClient(experiments={})
    assert discover_mlflow_runs("http://mlflow.test", "missing", client=client) == []
    assert client.search_calls == []

    client = FakeClient(experiments={"guardian-eval": FakeExperiment("exp-1")})
    client.search_results = []
    assert discover_mlflow_runs(None, "guardian-eval", client=client) == []
