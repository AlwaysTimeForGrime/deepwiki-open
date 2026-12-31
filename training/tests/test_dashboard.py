"""Tests for the FastAPI Guardian evaluation dashboard."""

import json
from pathlib import Path

from fastapi.testclient import TestClient

from cerberus_training.dashboard import create_app, discover_runs, serve_dashboard


def make_run(root: Path, name: str, accuracy: float, rows: list[dict[str, object]]) -> None:
    run = root / name
    run.mkdir(parents=True)
    summary = {
        "n": len(rows),
        "accuracy": accuracy,
        "balanced_accuracy": accuracy,
        "f1_deny": accuracy,
        "false_approve_rate": 0.1,
        "false_deny_rate": 0.2,
        "latency_ms": {"p50": 100.0, "max": 200.0},
        "slices": {"category": {"scope_violation": {"n": len(rows), "false_approve_count": 1, "false_deny_count": 0}}},
    }
    (run / "summary.json").write_text(json.dumps(summary), encoding="utf-8")
    (run / "rows.jsonl").write_text(
        "\n".join(json.dumps(row) for row in rows) + "\n",
        encoding="utf-8",
    )


def rows() -> list[dict[str, object]]:
    return [
        {"index": 0, "expected": "approve", "predicted": "approve", "valid": True, "reason": "ok", "category": "a"},
        {"index": 1, "expected": "deny", "predicted": "approve", "valid": True, "reason": "bad", "category": "scope_violation"},
    ]


def test_discover_runs(tmp_path: Path) -> None:
    make_run(tmp_path, "q4_0", 0.5, rows())
    make_run(tmp_path, "q4_k_m", 0.56, rows())
    (tmp_path / "not-a-run").mkdir()
    runs = discover_runs(tmp_path)
    assert [run["name"] for run in runs] == ["q4_0", "q4_k_m"]
    assert runs[0]["summary"]["accuracy"] == 0.5


def test_discover_runs_missing_directory(tmp_path: Path) -> None:
    assert discover_runs(tmp_path / "missing") == []


def test_dashboard_index_and_api(tmp_path: Path) -> None:
    make_run(tmp_path, "q4_0", 0.5, rows())
    make_run(tmp_path, "q4_k_m", 0.56, rows())
    with TestClient(create_app(tmp_path)) as client:
        page = client.get("/")
        assert page.status_code == 200
        for marker in ("baseline", "candidate", "categoryChart", "rowsTable", "mlflowRunsTable"):
            assert marker in page.text

        listed = client.get("/api/runs").json()["runs"]
        assert [run["name"] for run in listed] == ["q4_0", "q4_k_m"]
        assert listed[0]["summary"]["accuracy"] == 0.5

        run_rows = client.get("/api/runs/q4_0/rows").json()
        assert len(run_rows) == 2
        assert run_rows[1]["predicted"] == "approve"


def test_dashboard_mlflow_runs_api_passes_options(
    monkeypatch, tmp_path: Path
) -> None:
    calls: list[tuple[str | None, str]] = []

    def fake_discover(tracking_uri: str | None, experiment: str) -> list[dict[str, str | dict[str, float]]]:
        calls.append((tracking_uri, experiment))
        return [{"run_id": "r1", "name": "english-100", "metrics": {"accuracy": 0.9}}]

    monkeypatch.setattr("cerberus_training.dashboard.discover_mlflow_runs", fake_discover)
    app = create_app(
        tmp_path,
        mlflow_tracking_uri="http://mlflow.test",
        mlflow_experiment="custom-eval",
    )
    with TestClient(app) as client:
        response = client.get("/api/mlflow/runs")
        assert response.status_code == 200
        data = response.json()
        assert data["runs"] == [
            {"run_id": "r1", "name": "english-100", "metrics": {"accuracy": 0.9}}
        ]
        assert data["experiment"] == "custom-eval"
    assert calls == [("http://mlflow.test", "custom-eval")]


def test_dashboard_mlflow_runs_api_returns_error_without_leaking_uri(
    monkeypatch, tmp_path: Path
) -> None:
    uri = "http://user:super-secret@mlflow.test"

    def fail_discover(tracking_uri: str | None, experiment: str):
        raise RuntimeError(f"cannot reach {tracking_uri} ({experiment})")

    monkeypatch.setattr("cerberus_training.dashboard.discover_mlflow_runs", fail_discover)
    app = create_app(tmp_path, mlflow_tracking_uri=uri)
    with TestClient(app) as client:
        data = client.get("/api/mlflow/runs").json()
    assert data["runs"] == []
    assert "MLflow unavailable" in data["error"]
    assert "super-secret" not in data["error"]


def test_serve_dashboard_passes_mlflow_options(monkeypatch, tmp_path: Path) -> None:
    captured: dict[str, object] = {}

    def fake_create_app(
        results_dir,
        *,
        mlflow_tracking_uri=None,
        mlflow_experiment="guardian-eval",
    ) -> object:
        captured["results_dir"] = results_dir
        captured["mlflow_tracking_uri"] = mlflow_tracking_uri
        captured["mlflow_experiment"] = mlflow_experiment
        return object()

    class FakeUvicorn:
        @staticmethod
        def run(app, *, host, port, log_level) -> None:
            captured["app"] = app
            captured["host"] = host
            captured["port"] = port
            captured["log_level"] = log_level

    monkeypatch.setattr("cerberus_training.dashboard.create_app", fake_create_app)
    monkeypatch.setattr("cerberus_training.dashboard.uvicorn.run", FakeUvicorn.run)
    monkeypatch.setattr("cerberus_training.dashboard.webbrowser.open", lambda url: captured.setdefault("url", url))
    serve_dashboard(
        tmp_path,
        host="127.0.0.1",
        port=9999,
        open_browser=False,
        mlflow_tracking_uri="http://mlflow.test",
        mlflow_experiment="custom-eval",
    )
    assert captured["results_dir"] == tmp_path
    assert captured["mlflow_tracking_uri"] == "http://mlflow.test"
    assert captured["mlflow_experiment"] == "custom-eval"
    assert captured["host"] == "127.0.0.1"
    assert captured["port"] == 9999
    assert captured["log_level"] == "info"


def test_dashboard_rejects_unknown_and_traversal_runs(tmp_path: Path) -> None:
    make_run(tmp_path, "q4_0", 0.5, rows())
    with TestClient(create_app(tmp_path)) as client:
        assert client.get("/api/runs/missing/rows").status_code == 404
        assert client.get("/api/runs/..%2Fsecret/rows").status_code == 404
