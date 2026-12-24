"""Tests for the purity pipeline stage."""

from __future__ import annotations

from collections.abc import Sequence
import json
from pathlib import Path

from cerberus_bench.pipeline import run_pipeline
from cerberus_bench.run_config import RunConfig


class FakeProvider:
    def __init__(self) -> None:
        self.calls = 0
        self.requests = 0
        self.input_tokens = 0

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        self.requests += 1
        return [[float(len(text) % 17 + 1), 1.0, 0.5] for text in texts]

    def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        self.requests += 1
        return [[float(len(text) % 17 + 1), 0.5, 1.0] for text in texts]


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


def test_pipeline_adds_purity_stage(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)
    config = RunConfig(
        repository=repo,
        questions=questions,
        stages=("retrieve", "purity"),
    )

    result = run_pipeline(
        config,
        workspace=tmp_path / "workspace",
        provider=FakeProvider(),
    )

    assert [stage.name for stage in result.stages] == ["retrieve", "purity"]
    assert "hit_line_purity@5" in result.stages[1].metrics
    assert "coverage@5" in result.stages[1].metrics
    assert [stage.name for stage in result.report.stages] == ["retrieve", "purity"]


def test_purity_does_not_call_the_embedding_provider(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)
    retrieval_provider = FakeProvider()
    purity_provider = FakeProvider()

    run_pipeline(
        RunConfig(repository=repo, questions=questions),
        workspace=tmp_path / "retrieval-only",
        provider=retrieval_provider,
    )
    run_pipeline(
        RunConfig(
            repository=repo,
            questions=questions,
            stages=("retrieve", "purity"),
        ),
        workspace=tmp_path / "with-purity",
        provider=purity_provider,
    )

    assert purity_provider.calls == retrieval_provider.calls
