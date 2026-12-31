"""Tests for GuardianSettings and CLI/env merging."""

import pytest
from pydantic import ValidationError

from cerberus_training.settings import GuardianSettings, merge_settings


def test_defaults_match_existing_cli() -> None:
    settings = GuardianSettings(_env_file=None)
    assert settings.dataset == "Janat96/guardian-dataset-english"
    assert settings.split == "validation"
    assert settings.base_url == "http://127.0.0.1:8080"
    assert settings.model_repo == "Janat96/guardian-qwen-latin-q4_0.gguf:Q4_0"
    assert settings.sample == 100
    assert settings.seed == 2026
    assert settings.max_context == 2048
    assert settings.workers == 1
    assert settings.top_k == 1
    assert settings.top_p == 1.0
    assert settings.repeat_penalty == 1.0
    assert settings.ngl is None
    assert settings.threads is None
    assert settings.mlflow_enabled is True
    assert settings.mlflow_tracking_uri is None
    assert settings.mlflow_experiment == "guardian-eval"
    assert settings.output == settings.output.parent / "guardian-results"


def test_env_overrides_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GUARDIAN_SAMPLE", "7")
    monkeypatch.setenv("GUARDIAN_WORKERS", "4")
    monkeypatch.setenv("GUARDIAN_MODEL_REPO", "example/model")
    monkeypatch.setenv("GUARDIAN_BASE_URL", "http://192.168.1.50:8080")
    monkeypatch.setenv("GUARDIAN_TOP_K", "20")
    monkeypatch.setenv("GUARDIAN_TOP_P", "0.8")
    monkeypatch.setenv("GUARDIAN_REPEAT_PENALTY", "1.1")
    monkeypatch.setenv("GUARDIAN_NGL", "0")
    monkeypatch.setenv("GUARDIAN_THREADS", "8")
    monkeypatch.setenv("GUARDIAN_MLFLOW_ENABLED", "false")
    monkeypatch.setenv("GUARDIAN_MLFLOW_TRACKING_URI", "http://mlflow.test")
    monkeypatch.setenv("GUARDIAN_MLFLOW_EXPERIMENT", "custom-eval")
    settings = GuardianSettings(_env_file=None)
    assert settings.sample == 7
    assert settings.workers == 4
    assert settings.model_repo == "example/model"
    assert settings.base_url == "http://192.168.1.50:8080"
    assert settings.top_k == 20
    assert settings.top_p == 0.8
    assert settings.repeat_penalty == 1.1
    assert settings.ngl == "0"
    assert settings.threads == 8
    assert settings.mlflow_enabled is False
    assert settings.mlflow_tracking_uri == "http://mlflow.test"
    assert settings.mlflow_experiment == "custom-eval"


def test_cli_overrides_beat_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GUARDIAN_SAMPLE", "7")
    base = GuardianSettings(_env_file=None)
    merged = merge_settings(base, {"sample": 3, "seed": None})
    assert merged.sample == 3
    assert merged.seed == base.seed


def test_invalid_workers_rejected() -> None:
    with pytest.raises(ValidationError):
        GuardianSettings(workers=0, _env_file=None)


def test_invalid_context_reserve_rejected() -> None:
    with pytest.raises(ValidationError):
        GuardianSettings(max_context=300, output_reserve=256, template_overhead=64, _env_file=None)


def test_mlflow_trace_and_revision_settings_defaults_and_env(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = GuardianSettings(_env_file=None)
    assert settings.model_revision is None
    assert settings.mlflow_traces is True
    assert settings.mlflow_trace_max_rows == 1000
    assert settings.mlflow_capture_io is True

    monkeypatch.setenv("GUARDIAN_MODEL_REVISION", "runs/test")
    monkeypatch.setenv("GUARDIAN_MLFLOW_TRACES", "false")
    monkeypatch.setenv("GUARDIAN_MLFLOW_TRACE_MAX_ROWS", "25")
    monkeypatch.setenv("GUARDIAN_MLFLOW_CAPTURE_IO", "false")
    overridden = GuardianSettings(_env_file=None)
    assert overridden.model_revision == "runs/test"
    assert overridden.mlflow_traces is False
    assert overridden.mlflow_trace_max_rows == 25
    assert overridden.mlflow_capture_io is False


def test_mlflow_judge_settings_defaults_are_off_and_bounded() -> None:
    settings = GuardianSettings(_env_file=None)
    assert settings.mlflow_judge_enabled is False
    assert settings.mlflow_judge_max_rows == 100
    assert settings.mlflow_judge_seed == 2026
    assert settings.mlflow_judge_model is None
    assert settings.mlflow_judge_base_url is None
    assert settings.mlflow_judge_criterion == "rationale_grounded"
    assert settings.mlflow_judge_timeout_seconds == 30.0
    assert settings.mlflow_judge_max_concurrency == 2
    assert settings.mlflow_judge_max_input_chars == 8000


def test_mlflow_judge_settings_load_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GUARDIAN_MLFLOW_JUDGE_ENABLED", "true")
    monkeypatch.setenv("GUARDIAN_MLFLOW_JUDGE_MAX_ROWS", "5")
    monkeypatch.setenv("GUARDIAN_MLFLOW_JUDGE_SEED", "7")
    monkeypatch.setenv("GUARDIAN_MLFLOW_JUDGE_MODEL", "gpt-5.4-mini")
    monkeypatch.setenv("GUARDIAN_MLFLOW_JUDGE_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setenv("GUARDIAN_MLFLOW_JUDGE_TIMEOUT_SECONDS", "12.5")
    monkeypatch.setenv("GUARDIAN_MLFLOW_JUDGE_MAX_CONCURRENCY", "3")
    monkeypatch.setenv("GUARDIAN_MLFLOW_JUDGE_MAX_INPUT_CHARS", "500")
    settings = GuardianSettings(_env_file=None)
    assert settings.mlflow_judge_enabled is True
    assert settings.mlflow_judge_max_rows == 5
    assert settings.mlflow_judge_seed == 7
    assert settings.mlflow_judge_model == "gpt-5.4-mini"
    assert settings.mlflow_judge_base_url == "https://api.openai.com/v1"
    assert settings.mlflow_judge_timeout_seconds == 12.5
    assert settings.mlflow_judge_max_concurrency == 3
    assert settings.mlflow_judge_max_input_chars == 500


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        (
            {"mlflow_judge_enabled": True, "mlflow_judge_base_url": "https://api.openai.com/v1"},
            "mlflow_judge_model is required",
        ),
        (
            {"mlflow_judge_enabled": True, "mlflow_judge_model": "gpt-5.4-mini"},
            "mlflow_judge_base_url is required",
        ),
        (
            {
                "mlflow_judge_enabled": True,
                "mlflow_judge_model": "gpt-5.4-mini",
                "mlflow_judge_base_url": "ftp://example.test/v1",
            },
            "must be an http",
        ),
        (
            {
                "mlflow_judge_enabled": True,
                "mlflow_judge_model": "gpt-5.4-mini",
                "mlflow_judge_base_url": "https://user:pass@api.openai.com/v1",
            },
            "must not contain credentials",
        ),
        (
            {
                "mlflow_judge_enabled": True,
                "mlflow_judge_model": "gpt-5.4-mini",
                "mlflow_judge_base_url": "http://127.0.0.1:8080",
            },
            "self-judging",
        ),
        (
            {
                "mlflow_judge_enabled": True,
                "mlflow_judge_model": "Janat96/guardian-qwen-latin-q4_0.gguf",
                "mlflow_judge_base_url": "https://api.openai.com/v1",
            },
            "self-judging",
        ),
        (
            {
                "mlflow_judge_enabled": True,
                "mlflow_judge_model": "guardian",
                "mlflow_judge_base_url": "https://api.openai.com/v1",
            },
            "self-judging",
        ),
    ],
)
def test_mlflow_judge_validation_rejects_bad_or_self_judge_config(
    overrides: dict[str, object], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        GuardianSettings(_env_file=None, **overrides)


def test_ambient_openai_key_does_not_enable_judges(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-proj-ambientkey1234567890")
    settings = GuardianSettings(_env_file=None)
    assert settings.mlflow_judge_enabled is False
    with pytest.raises(ValidationError, match="mlflow_judge_model is required"):
        GuardianSettings(_env_file=None, mlflow_judge_enabled=True)
