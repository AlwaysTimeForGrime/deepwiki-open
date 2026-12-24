"""Tests for the rerank pipeline stage."""

from __future__ import annotations

from collections.abc import Sequence
import json
from pathlib import Path

import pytest
from cerberus_bench.pipeline import run_pipeline
from cerberus_bench.run_config import RunConfig


class FakeProvider:
    requests = 1
    input_tokens = 42

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [[float(len(text) % 17 + 1), 1.0, 0.5] for text in texts]

    def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
        return [[float(len(text) % 17 + 1), 0.5, 1.0] for text in texts]


class FakeReranker:
    requests = 1
    input_tokens = 10

    def rank(
        self, query: str, candidates: Sequence[str], *, top_k: int
    ) -> list[int]:
        return list(reversed(range(min(top_k, len(candidates)))))


def _fixture(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "lib.rs").write_text("/// Alpha.\nfn alpha() {}\n", encoding="utf-8")
    questions = tmp_path / "questions.json"
    questions.write_text(
        json.dumps(
            [
                {
                    "query": "where is alpha",
                    "file": "lib.rs",
                    "doc_start": 1,
                    "start": 2,
                    "end": 2,
                }
            ]
        ),
        encoding="utf-8",
    )
    return repo, questions


def test_pipeline_adds_rerank_stage(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)
    config = RunConfig(
        repository=repo,
        questions=questions,
        stages=("retrieve", "rerank"),
    )

    result = run_pipeline(
        config,
        workspace=tmp_path / "workspace",
        provider=FakeProvider(),
        reranker=FakeReranker(),
    )

    assert [stage.name for stage in result.stages] == ["retrieve", "rerank"]
    assert "recall@5" in result.stages[1].metrics
    assert result.stages[1].details["baseline"]["recall@5"] == (
        result.stages[0].metrics["recall@5"]
    )
    assert [stage.name for stage in result.report.stages] == ["retrieve", "rerank"]


def test_run_config_rejects_zero_rerank_top_n(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)

    with pytest.raises(ValueError, match="rerank_top_n"):
        RunConfig(
            repository=repo,
            questions=questions,
            stages=("retrieve", "rerank"),
            rerank_top_n=0,
        )


def test_rerank_then_purity_uses_reranked_run(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)
    config = RunConfig(
        repository=repo,
        questions=questions,
        stages=("retrieve", "rerank", "purity"),
    )

    result = run_pipeline(
        config,
        workspace=tmp_path / "workspace",
        provider=FakeProvider(),
        reranker=FakeReranker(),
    )

    assert [stage.name for stage in result.stages] == ["retrieve", "rerank", "purity"]
    assert "hit_line_purity@5" in result.stages[2].metrics


def test_rerank_without_recall5_omits_baseline(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)
    config = RunConfig(
        repository=repo,
        questions=questions,
        stages=("retrieve", "rerank"),
        k_values=(1,),
    )

    result = run_pipeline(
        config,
        workspace=tmp_path / "workspace",
        provider=FakeProvider(),
        reranker=FakeReranker(),
    )

    assert "baseline" not in result.stages[1].details
