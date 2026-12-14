"""Typed domain models shared by evaluation-bench components."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class BenchModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class SourceFile(BenchModel):
    path: str
    text: str
    line_count: int
    language: str
    repository: str | None = None
    revision: str | None = None

    @field_validator("path")
    @classmethod
    def path_must_not_be_empty(cls, value: str) -> str:
        if not value:
            raise ValueError("path must not be empty")
        return value

    @field_validator("line_count")
    @classmethod
    def line_count_must_be_non_negative(cls, value: int) -> int:
        if value < 0:
            raise ValueError("line_count must be non-negative")
        return value


class CodeSpan(BenchModel):
    file: str
    start_line: int
    end_line: int
    kind: str | None = None
    symbol: str | None = None

    @model_validator(mode="after")
    def validate_range(self) -> "CodeSpan":
        if self.start_line < 1 or self.end_line < self.start_line:
            raise ValueError("code span must use an inclusive, positive line range")
        return self

    def overlaps(self, other: "CodeSpan") -> bool:
        return self.file == other.file and max(self.start_line, other.start_line) <= min(
            self.end_line, other.end_line
        )


class Chunk(BenchModel):
    text: str
    file: str
    start_line: int
    end_line: int
    variant: str
    budget: int | None = None
    budget_unit: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

    @property
    def span(self) -> CodeSpan:
        return CodeSpan(file=self.file, start_line=self.start_line, end_line=self.end_line, kind="chunk")

    @model_validator(mode="after")
    def validate_chunk(self) -> "Chunk":
        CodeSpan(file=self.file, start_line=self.start_line, end_line=self.end_line)
        if not self.variant:
            raise ValueError("variant must not be empty")
        if self.budget is not None and self.budget < 1:
            raise ValueError("budget must be positive when provided")
        return self


class Query(BenchModel):
    id: str
    text: str
    target: CodeSpan
    origin: str = "unknown"


class RankedResult(BenchModel):
    query_id: str
    chunk: Chunk
    score: float
    rank: int
    backend: str | None = None


class MetricResult(BenchModel):
    metrics: dict[str, float]
    per_query: dict[str, dict[str, float]] = Field(default_factory=dict)


class Corpus(BenchModel):
    files: tuple[SourceFile, ...]
    chunks: tuple[Chunk, ...]


class Usage(BenchModel):
    requests: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


class ArtifactRef(BenchModel):
    name: str
    path: str
    sha256: str
    bytes: int
