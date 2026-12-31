"""Validated Guardian CLI settings loaded from env/.env and CLI overrides."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _normalized_host(host: str) -> str:
    lowered = host.lower()
    if lowered in {"localhost", "127.0.0.1", "::1"}:
        return "loopback"
    return lowered


def _endpoint_identity(uri: str) -> tuple[str, int] | None:
    parsed = urlparse(uri.strip())
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        return None
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return _normalized_host(parsed.hostname), port


def _same_endpoint(first: str, second: str) -> bool:
    left = _endpoint_identity(first)
    right = _endpoint_identity(second)
    return left is not None and left == right


class GuardianSettings(BaseSettings):
    """Runtime configuration for guardian-eval."""

    model_config = SettingsConfigDict(
        env_prefix="GUARDIAN_",
        env_file=".env",
        extra="ignore",
    )

    dataset: str = "Janat96/guardian-dataset-english"
    split: str = "validation"
    base_url: str = "http://127.0.0.1:8080"
    model_repo: str = "Janat96/guardian-qwen-latin-q4_0.gguf:Q4_0"
    model_revision: str | None = None
    llama_server: str = "llama-server"
    no_start_server: bool = False
    server_startup_timeout: float = Field(default=600.0, gt=0)
    model: str = "guardian"
    sample: int = Field(default=100, ge=0)
    seed: int = 2026
    sampling_seed: int = 42
    max_context: int = Field(default=2048, ge=1)
    output_reserve: int = Field(default=256, ge=1)
    template_overhead: int = Field(default=64, ge=0)
    temperature: float = 0.5
    top_k: int = Field(default=1, ge=0)
    top_p: float = Field(default=1.0, ge=0.0, le=1.0)
    repeat_penalty: float = Field(default=1.0, ge=0.0)
    ngl: str | None = None
    threads: int | None = Field(default=None, ge=1)
    timeout: float = Field(default=300.0, gt=0)
    mlflow_enabled: bool = True
    mlflow_tracking_uri: str | None = None
    mlflow_experiment: str = "guardian-eval"
    mlflow_traces: bool = True
    mlflow_trace_max_rows: int = Field(default=1000, ge=0)
    mlflow_capture_io: bool = True
    mlflow_judge_enabled: bool = False
    mlflow_judge_max_rows: int = Field(default=100, ge=0)
    mlflow_judge_seed: int = 2026
    mlflow_judge_model: str | None = None
    mlflow_judge_base_url: str | None = None
    mlflow_judge_criterion: Literal["rationale_grounded"] = "rationale_grounded"
    mlflow_judge_timeout_seconds: float = Field(default=30.0, gt=0)
    mlflow_judge_max_concurrency: int = Field(default=2, ge=1)
    mlflow_judge_max_input_chars: int = Field(default=8000, ge=1)
    output: Path = Path("guardian-results")
    workers: int = Field(default=1, ge=1)
    yes: bool = False
    no_input: bool = False

    @model_validator(mode="after")
    def validate_context_budget(self) -> GuardianSettings:
        """Ensure the context window can hold the reserved output/template tokens."""
        if self.max_context <= self.output_reserve + self.template_overhead:
            raise ValueError(
                "max_context must be greater than output_reserve + template_overhead"
            )
        return self

    @model_validator(mode="after")
    def validate_judge_config(self) -> GuardianSettings:
        """Enforce explicit, non-self judge configuration when judges are enabled."""
        if not self.mlflow_judge_enabled:
            return self
        model = (self.mlflow_judge_model or "").strip()
        if not model:
            raise ValueError(
                "mlflow_judge_model is required when mlflow_judge_enabled is true"
            )
        base_url = (self.mlflow_judge_base_url or "").strip()
        if not base_url:
            raise ValueError(
                "mlflow_judge_base_url is required when mlflow_judge_enabled is true"
            )
        parsed = urlparse(base_url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise ValueError(
                "mlflow_judge_base_url must be an http(s) URL with a host"
            )
        if parsed.username or parsed.password:
            raise ValueError(
                "mlflow_judge_base_url must not contain credentials; "
                "supply credentials via environment variables"
            )
        if _same_endpoint(self.base_url, base_url):
            raise ValueError(
                "mlflow_judge_base_url must differ from the evaluated base_url "
                "(self-judging rejected)"
            )
        evaluated_names = {
            self.model.strip().lower(),
            self.model_repo.strip().lower(),
            self.model_repo.split(":", 1)[0].strip().lower(),
        }
        if model.lower() in evaluated_names:
            raise ValueError(
                "mlflow_judge_model must differ from the evaluated model "
                "(self-judging rejected)"
            )
        return self


def merge_settings(
    base: GuardianSettings,
    overrides: Mapping[str, object | None],
) -> GuardianSettings:
    """Apply explicit CLI overrides (non-None) over settings from env/.env."""
    values = base.model_dump()
    values.update({key: value for key, value in overrides.items() if value is not None})
    return GuardianSettings(**values)
