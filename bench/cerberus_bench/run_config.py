"""Validated, runner-agnostic configuration for one benchmark run."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .config import RunSpec

__all__ = ["KNOWN_STAGES", "RunConfig"]

KNOWN_STAGES: tuple[str, ...] = ("retrieve", "rerank", "decider", "purity", "generate")


@dataclass(frozen=True)
class RunConfig:
    """Resolved inputs for one linear benchmark run."""

    repository: Path
    questions: Path | None = None
    stages: tuple[str, ...] = ("retrieve",)
    provider: str = "openai"
    model: str = "text-embedding-3-small"
    dimensions: int | None = None
    chunker: str = "cast"
    budget: int = 1400
    word_budget: int = 350
    word_overlap: int = 100
    top_k: int = 10
    k_values: tuple[int, ...] = (1, 5, 10)
    stride: int = 1
    max_files: int | None = None
    extensions: tuple[str, ...] = (".rs",)
    exclude: tuple[str, ...] = ()
    max_cost: float = 5.0
    rerank_model: str = "rerank-3"
    rerank_top_n: int = 20
    context_file: Path | None = None
    decider_model: str = "pplx-decider-v1.3"
    decider_mode: str = "pointwise"
    decider_top_k: int = 100
    decider_pack_size: int = 25
    generate_model: str = "gpt-5.4-mini"
    generate_modules: int = 10

    def __post_init__(self) -> None:
        unknown = [stage for stage in self.stages if stage not in KNOWN_STAGES]
        if unknown:
            raise ValueError(
                f"unknown stage {unknown[0]!r}; known stages are {', '.join(KNOWN_STAGES)}"
            )
        if not self.stages or self.stages[0] != "retrieve":
            raise ValueError("stages must start with 'retrieve'")
        if len(set(self.stages)) != len(self.stages):
            raise ValueError("stages must not contain duplicates")
        ordered = tuple(stage for stage in KNOWN_STAGES if stage in self.stages)
        if ordered != self.stages:
            raise ValueError(
                "stages must follow the canonical order: retrieve, rerank, purity, generate"
            )
        if "retrieve" in self.stages and self.questions is None:
            raise ValueError("retrieve requires a questions file")
        if self.budget < 1 or self.word_budget < 1:
            raise ValueError("chunk budgets must be positive")
        if self.top_k < 1:
            raise ValueError("top_k must be positive")
        if self.rerank_top_n < 1:
            raise ValueError("rerank_top_n must be positive")
        if self.decider_mode not in ("pointwise", "packed"):
            raise ValueError("decider_mode must be 'pointwise' or 'packed'")
        if self.decider_top_k < 1:
            raise ValueError("decider_top_k must be positive")
        if self.decider_pack_size < 1:
            raise ValueError("decider_pack_size must be positive")
        if self.generate_modules < 1:
            raise ValueError("generate_modules must be positive")
        if not self.k_values or any(k < 1 for k in self.k_values):
            raise ValueError("k values must be positive")

    def to_spec(self, out_dir: Path) -> RunSpec:
        """Translate the run configuration to the runners' legacy ``RunSpec``."""
        return RunSpec(
            repository=self.repository,
            evaluator="retrieval",
            questions=self.questions,
            provider=self.provider,
            model=self.model,
            chunker=self.chunker,
            budget=self.budget,
            word_budget=self.word_budget,
            word_overlap=self.word_overlap,
            top_k=self.top_k,
            k_values=self.k_values,
            stride=self.stride,
            out_dir=out_dir,
            max_cost=self.max_cost,
            report=False,
            parameters={
                "dimensions": self.dimensions,
                "extensions": self.extensions,
                "exclude": self.exclude,
                "max_files": self.max_files,
            },
        )
