"""Tests for the generate pipeline stage."""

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


def fake_generator(prompt: str) -> str:
    return "lib.rs:1"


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


def test_pipeline_adds_generate_stage(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)
    config = RunConfig(
        repository=repo,
        questions=questions,
        stages=("retrieve", "generate"),
    )

    result = run_pipeline(
        config,
        workspace=tmp_path / "workspace",
        provider=FakeProvider(),
        generator=fake_generator,
    )

    assert [stage.name for stage in result.stages] == ["retrieve", "generate"]
    assert "citation_validity" in result.stages[1].metrics
    assert "citation_presence" in result.stages[1].metrics
    assert [stage.name for stage in result.report.stages] == ["retrieve", "generate"]


def test_run_config_rejects_zero_generate_modules(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)

    with pytest.raises(ValueError, match="generate_modules"):
        RunConfig(
            repository=repo,
            questions=questions,
            stages=("retrieve", "generate"),
            generate_modules=0,
        )
