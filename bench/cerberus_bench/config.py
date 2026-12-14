"""Run configuration and stable identity for benchmark executions."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class RunSpec(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    repository: Path
    evaluator: str = "retrieval"
    questions: Path | None = None
    revision: str | None = None
    dataset: str | None = None
    provider: str | None = None
    model: str | None = None
    chunker: str = "cast"
    budget: int = 1400
    word_budget: int = 350
    word_overlap: int = 100
    top_k: int = 10
    k_values: tuple[int, ...] = (1, 5, 10)
    stride: int = 1
    out_dir: Path | None = None
    name: str | None = None
    max_cost: float | None = None
    report: bool = True
    baseline: Path | None = None
    parameters: dict[str, Any] = Field(default_factory=dict)

    @field_validator("chunker")
    @classmethod
    def validate_chunker(cls, value: str) -> str:
        if value not in {"cast", "word"}:
            raise ValueError("chunker must be 'cast' or 'word'")
        return value

    @field_validator("k_values")
    @classmethod
    def validate_k_values(cls, value: tuple[int, ...]) -> tuple[int, ...]:
        if not value or any(k < 1 for k in value):
            raise ValueError("k values must be positive")
        return tuple(sorted(set(value)))

    @model_validator(mode="after")
    def validate_modes_and_paths(self) -> "RunSpec":
        repository = self.repository.resolve()
        object.__setattr__(self, "repository", repository)
        if not self.evaluator:
            raise ValueError("evaluator must not be empty")
        if self.top_k < 1:
            raise ValueError("top_k must be positive")
        if self.stride < 1:
            raise ValueError("stride must be positive")
        if self.budget < 1 or self.word_budget < 1:
            raise ValueError("chunk budgets must be positive")
        if self.word_overlap < 0 or self.word_overlap >= self.word_budget:
            raise ValueError("word_overlap must be in [0, word_budget)")
        return self

    def identity_payload(self) -> dict[str, Any]:
        return {
            "repository": self.repository.name,
            "revision": self.revision,
            "evaluator": self.evaluator,
            "questions": self.questions.name if self.questions else None,
            "dataset": self.dataset,
            "provider": self.provider,
            "model": self.model,
            "chunker": self.chunker,
            "budget": self.budget,
            "word_budget": self.word_budget,
            "word_overlap": self.word_overlap,
            "top_k": self.top_k,
            "k_values": list(self.k_values),
            "stride": self.stride,
            "parameters": self.parameters,
        }

    def identity_digest(self) -> str:
        encoded = json.dumps(self.identity_payload(), sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(encoded).hexdigest()
