"""Validated Guardian CLI settings loaded from env/.env and CLI overrides."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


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


def merge_settings(
    base: GuardianSettings,
    overrides: Mapping[str, object | None],
) -> GuardianSettings:
    """Apply explicit CLI overrides (non-None) over settings from env/.env."""
    values = base.model_dump()
    values.update({key: value for key, value in overrides.items() if value is not None})
    return GuardianSettings(**values)
