"""Tests for GuardianSettings and CLI/env merging."""

import pytest
from pydantic import ValidationError

from guardian.settings import GuardianSettings, merge_settings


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
