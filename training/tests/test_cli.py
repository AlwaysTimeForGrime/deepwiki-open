"""Tests for the Typer CLI, settings merging, and prompt behavior."""

import contextlib
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from cerberus_training.cli import app, confirm_server_start
from cerberus_training.settings import GuardianSettings
from cerberus_training.ui import make_console

runner = CliRunner()


def fake_summary() -> dict[str, object]:
    return {
        "n": 1,
        "excluded_too_long": 0,
        "excluded_invalid": 0,
        "invalid": 0,
        "accuracy": 1.0,
        "balanced_accuracy": 1.0,
        "f1_deny": 1.0,
        "false_approve_rate": 0.0,
        "false_deny_rate": 0.0,
        "latency_ms": {"p50": 10.0, "max": 10.0},
    }


@contextlib.contextmanager
def fake_server(*args, **kwargs):
    del args, kwargs
    yield


@pytest.fixture
def cli_patches(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> tuple[list[GuardianSettings], Path]:
    captured: list[GuardianSettings] = []

    def fake_run(settings, *, dataset=None, on_row=None) -> dict[str, object]:
        del dataset, on_row
        captured.append(settings)
        return fake_summary()

    monkeypatch.setattr("cerberus_training.cli.confirm_server_start", lambda settings, console: True)
    monkeypatch.setattr("cerberus_training.cli.ensure_llama_server", fake_server)
    monkeypatch.setattr("cerberus_training.cli.load_eval_dataset", lambda dataset, split: object())
    monkeypatch.setattr("cerberus_training.cli.run", fake_run)
    return captured, tmp_path


def test_help_lists_new_options() -> None:
    """Typer help exposes the new options and examples."""
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "--workers" in result.output
    assert "--yes" in result.output
    assert "Examples" in result.output
    assert "guardian-eval" in result.output
    assert "ui" in result.output


@pytest.mark.parametrize("args", [["-h"], ["--help"], ["ui", "-h"], ["ui", "--help"]])
def test_help_aliases(args: list[str]) -> None:
    """Both -h and --help work for the root command and ui."""
    result = runner.invoke(app, args)
    assert result.exit_code == 0, result.output
    assert "Usage:" in result.output


def test_ui_help_includes_examples() -> None:
    """The ui subcommand help includes runnable examples and MLflow options."""
    result = runner.invoke(app, ["ui", "-h"])
    assert result.exit_code == 0
    assert "Examples" in result.output
    assert "--results-dir results" in result.output
    assert "--mlflow-tracking-uri" in result.output
    assert "--mlflow-experiment" in result.output


def test_env_settings_reach_run(monkeypatch: pytest.MonkeyPatch, cli_patches) -> None:
    """GUARDIAN_* env values become settings when flags are absent."""
    captured, tmp_path = cli_patches
    monkeypatch.setenv("GUARDIAN_SAMPLE", "7")
    result = runner.invoke(app, ["--output", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert captured[0].sample == 7


class FakeExportDataset:
    """Minimal dataset for export-sft CLI tests."""

    def __init__(self) -> None:
        self.rows = [
            {
                "label": "approve",
                "text": "USER TEXT",
                "rationale": "Routine requested work.",
            }
        ]

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, index: int) -> dict[str, object]:
        return self.rows[index]


def test_export_sft_command(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """export-sft writes a JSONL training file and reports a summary."""
    output = tmp_path / "sft.jsonl"
    monkeypatch.setattr(
        "cerberus_training.cli.load_training_dataset",
        lambda dataset, split: FakeExportDataset(),
    )
    result = runner.invoke(app, ["export-sft", "--output", str(output)])
    assert result.exit_code == 0, result.output
    line = output.read_text(encoding="utf-8").splitlines()[0]
    record = json.loads(line)
    assert [msg["role"] for msg in record["messages"]] == [
        "system",
        "user",
        "assistant",
    ]
    assert "Training dataset export" in result.output


def test_export_sft_refuses_validation_split(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """export-sft rejects --split validation before loading."""
    def fail_load(*args, **kwargs):
        raise AssertionError("should not load validation split")

    monkeypatch.setattr("cerberus_training.cli.load_training_dataset", fail_load)
    result = runner.invoke(
        app,
        ["export-sft", "--split", "validation", "--output", str(tmp_path / "bad.jsonl")],
    )
    assert result.exit_code == 2
    assert "validation" in result.output.lower()


def test_ui_subcommand_invokes_dashboard(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """`guardian-eval ui` serves the dashboard with the given options."""
    calls: list[tuple[Path, str, int, bool, str | None, str]] = []

    def fake_serve(
        results_dir,
        *,
        host,
        port,
        open_browser,
        mlflow_tracking_uri=None,
        mlflow_experiment="guardian-eval",
    ) -> None:
        calls.append(
            (
                results_dir,
                host,
                port,
                open_browser,
                mlflow_tracking_uri,
                mlflow_experiment,
            )
        )

    monkeypatch.setattr("cerberus_training.cli.serve_dashboard", fake_serve)
    result = runner.invoke(
        app,
        ["ui", "--results-dir", str(tmp_path), "--host", "127.0.0.1", "--port", "9000", "--no-open"],
    )
    assert result.exit_code == 0, result.output
    assert calls == [(tmp_path, "127.0.0.1", 9000, False, None, "guardian-eval")]


def test_ui_subcommand_forwards_mlflow_options(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[str | None, str]] = []

    def fake_serve(
        results_dir,
        *,
        host,
        port,
        open_browser,
        mlflow_tracking_uri=None,
        mlflow_experiment="guardian-eval",
    ) -> None:
        del results_dir, host, port, open_browser
        calls.append((mlflow_tracking_uri, mlflow_experiment))

    monkeypatch.setattr("cerberus_training.cli.serve_dashboard", fake_serve)
    result = runner.invoke(
        app,
        [
            "ui",
            "--results-dir",
            str(tmp_path),
            "--no-open",
            "--mlflow-tracking-uri",
            "http://mlflow.test",
            "--mlflow-experiment",
            "custom-eval",
        ],
    )
    assert result.exit_code == 0, result.output
    assert calls == [("http://mlflow.test", "custom-eval")]


def test_mlflow_cli_options_reach_settings(
    cli_patches, tmp_path: Path
) -> None:
    captured, _ = cli_patches
    result = runner.invoke(
        app,
        [
            "--output",
            str(tmp_path),
            "--no-mlflow",
            "--mlflow-tracking-uri",
            "http://mlflow.test",
            "--mlflow-experiment",
            "custom-eval",
        ],
    )
    assert result.exit_code == 0, result.output
    assert captured[0].mlflow_enabled is False
    assert captured[0].mlflow_tracking_uri == "http://mlflow.test"
    assert captured[0].mlflow_experiment == "custom-eval"


def test_mlflow_trace_and_revision_cli_options_reach_settings(
    cli_patches, tmp_path: Path
) -> None:
    captured, _ = cli_patches
    result = runner.invoke(
        app,
        [
            "--output",
            str(tmp_path),
            "--model-revision",
            "runs/test",
            "--no-mlflow-trace",
            "--mlflow-trace-max-rows",
            "5",
            "--no-mlflow-capture-io",
        ],
    )
    assert result.exit_code == 0, result.output
    assert captured[0].model_revision == "runs/test"
    assert captured[0].mlflow_traces is False
    assert captured[0].mlflow_trace_max_rows == 5
    assert captured[0].mlflow_capture_io is False


def test_mlflow_judge_cli_options_reach_settings(
    cli_patches, tmp_path: Path
) -> None:
    captured, _ = cli_patches
    result = runner.invoke(
        app,
        [
            "--output",
            str(tmp_path),
            "--mlflow-judge",
            "--mlflow-judge-max-rows",
            "3",
            "--mlflow-judge-seed",
            "7",
            "--mlflow-judge-model",
            "gpt-5.4-mini",
            "--mlflow-judge-base-url",
            "https://api.openai.com/v1",
            "--mlflow-judge-criterion",
            "rationale_grounded",
            "--mlflow-judge-timeout-seconds",
            "12.5",
            "--mlflow-judge-max-concurrency",
            "3",
            "--mlflow-judge-max-input-chars",
            "500",
        ],
    )
    assert result.exit_code == 0, result.output
    settings = captured[0]
    assert settings.mlflow_judge_enabled is True
    assert settings.mlflow_judge_max_rows == 3
    assert settings.mlflow_judge_seed == 7
    assert settings.mlflow_judge_model == "gpt-5.4-mini"
    assert settings.mlflow_judge_base_url == "https://api.openai.com/v1"
    assert settings.mlflow_judge_criterion == "rationale_grounded"
    assert settings.mlflow_judge_timeout_seconds == 12.5
    assert settings.mlflow_judge_max_concurrency == 3
    assert settings.mlflow_judge_max_input_chars == 500


def test_cli_flag_overrides_env(monkeypatch: pytest.MonkeyPatch, cli_patches) -> None:
    """Explicit CLI flags override env settings."""
    captured, tmp_path = cli_patches
    monkeypatch.setenv("GUARDIAN_SAMPLE", "7")
    result = runner.invoke(app, ["--sample", "3", "--output", str(tmp_path)])
    assert result.exit_code == 0, result.output
    assert captured[0].sample == 3


def test_cli_short_flags(cli_patches) -> None:
    """Short aliases map to sample, workers, and output options."""
    captured, tmp_path = cli_patches
    result = runner.invoke(
        app,
        [
            "-n",
            "2",
            "-w",
            "3",
            "-o",
            str(tmp_path),
            "--top-k",
            "20",
            "--top-p",
            "0.8",
            "--repeat-penalty",
            "1.1",
            "--ngl",
            "0",
            "-t",
            "8",
        ],
    )
    assert result.exit_code == 0, result.output
    assert captured[0].sample == 2
    assert captured[0].workers == 3
    assert captured[0].output == tmp_path
    assert captured[0].top_k == 20
    assert captured[0].top_p == 0.8
    assert captured[0].repeat_penalty == 1.1
    assert captured[0].ngl == "0"
    assert captured[0].threads == 8


def test_help_shows_defaults_groups_and_metavars(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Help is grouped and includes defaults and descriptive metavars."""
    monkeypatch.setenv("COLUMNS", "120")
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    for expected in (
        "Dataset & model",
        "Server",
        "Sampling",
        "Evaluation",
        "MLflow",
        "Output",
        "Interaction",
        "default:",
        "REPO_ID",
        "TOKENS",
        "guardian-results",
        "--top-k",
        "--top-p",
        "--repeat-penalty",
        "--ngl",
        "--threads",
        "--mlflow-tracking-uri",
        "--mlflow-experiment",
    ):
        assert expected in result.output


def test_remote_url_skips_questionary(monkeypatch, cli_patches) -> None:
    """Remote endpoints skip local startup confirmation."""
    captured, tmp_path = cli_patches
    monkeypatch.setattr("cerberus_training.cli.confirm_server_start", confirm_server_start)
    monkeypatch.setattr("cerberus_training.cli.is_server_ready", lambda *a, **k: False)
    monkeypatch.setattr(
        "cerberus_training.cli.questionary.confirm",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("should not prompt")),
    )
    result = runner.invoke(
        app,
        [
            "--base-url",
            "http://192.168.1.50:8080",
            "--output",
            str(tmp_path),
        ],
    )
    assert result.exit_code == 0, result.output
    assert captured[0].base_url == "http://192.168.1.50:8080"


def test_invalid_settings_exit_nonzero(monkeypatch, tmp_path) -> None:
    """Validation errors exit non-zero with readable output."""
    monkeypatch.setattr("cerberus_training.cli.confirm_server_start", lambda settings, console: True)
    result = runner.invoke(app, ["--workers", "0", "--output", str(tmp_path)])
    assert result.exit_code != 0
    assert "workers" in result.output.lower() or "validation" in result.output.lower()


def test_questionary_prompt_local_tty(monkeypatch) -> None:
    """A local missing server prompts once in an interactive TTY."""
    prompts: list[str] = []

    class Answer:
        def ask(self) -> bool:
            return True

    def fake_confirm(message, default: bool=True) -> Answer:
        del default
        prompts.append(message)
        return Answer()

    monkeypatch.setattr("cerberus_training.cli.is_server_ready", lambda *a, **k: False)
    monkeypatch.setattr("cerberus_training.cli.questionary.confirm", fake_confirm)
    monkeypatch.setattr("cerberus_training.cli.sys.stdin", SimpleNamespace(isatty=lambda: True))
    settings = GuardianSettings(_env_file=None)
    assert confirm_server_start(settings, make_console(stderr=True))
    assert len(prompts) == 1
    assert settings.model_repo in prompts[0]


@pytest.mark.parametrize(
    ("settings_kwargs", "is_tty", "ready"),
    [
        ({"yes": True}, True, False),
        ({"no_input": True}, True, False),
        ({}, False, False),
        ({}, True, True),
        ({"base_url": "http://192.168.1.50:8080"}, True, False),
    ],
)
def test_questionary_skips_when_not_needed(monkeypatch, settings_kwargs, is_tty, ready) -> None:
    """Prompts are skipped for --yes, non-TTY, ready, or remote servers."""
    def fail_confirm(*args, **kwargs):
        raise AssertionError("should not prompt")

    monkeypatch.setattr("cerberus_training.cli.is_server_ready", lambda *a, **k: ready)
    monkeypatch.setattr("cerberus_training.cli.questionary.confirm", fail_confirm)
    monkeypatch.setattr("cerberus_training.cli.sys.stdin", SimpleNamespace(isatty=lambda: is_tty))
    settings = GuardianSettings(_env_file=None, **settings_kwargs)
    assert confirm_server_start(settings, make_console(stderr=True))


def test_questionary_decline_returns_false(monkeypatch) -> None:
    """Declining the prompt cancels startup."""
    class Answer:
        def ask(self) -> bool:
            return False

    monkeypatch.setattr("cerberus_training.cli.is_server_ready", lambda *a, **k: False)
    monkeypatch.setattr("cerberus_training.cli.questionary.confirm", lambda *a, **k: Answer())
    monkeypatch.setattr("cerberus_training.cli.sys.stdin", SimpleNamespace(isatty=lambda: True))
    settings = GuardianSettings(_env_file=None)
    assert not confirm_server_start(settings, make_console(stderr=True))
