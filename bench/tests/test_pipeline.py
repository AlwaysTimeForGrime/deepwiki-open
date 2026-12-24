from collections.abc import Sequence
import json
from pathlib import Path

import pytest
from cerberus_bench.pipeline import run_pipeline
from cerberus_bench.run_config import RunConfig
from cerberus_bench.runners.retrieval import RetrievalRunner


class FakeProvider:
    requests = 1
    input_tokens = 42

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [[float(len(text) % 17 + 1), 1.0, 0.5] for text in texts]

    def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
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


def test_run_config_rejects_unknown_stage(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)
    try:
        RunConfig(repository=repo, questions=questions, stages=("retrieve", "bogus"))
    except ValueError as exc:
        assert "bogus" in str(exc)
    else:
        raise AssertionError("unknown stage must be rejected")


def test_run_config_rejects_duplicate_stages(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)

    with pytest.raises(ValueError, match="duplicates"):
        RunConfig(
            repository=repo,
            questions=questions,
            stages=("retrieve", "retrieve"),
        )


def test_run_config_rejects_out_of_order_stages(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)

    with pytest.raises(ValueError, match="canonical order"):
        RunConfig(
            repository=repo,
            questions=questions,
            stages=("retrieve", "generate", "rerank"),
        )


def test_pipeline_retrieval_builds_report(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)
    config = RunConfig(repository=repo, questions=questions)

    result = run_pipeline(
        config,
        workspace=tmp_path / "workspace",
        provider=FakeProvider(),
    )

    assert result.report.stages[0].name == "retrieve"
    assert result.report.stages[0].metrics["recall@1"] == 1.0
    assert result.report.provenance.repo_path == str(repo.resolve())


def test_pipeline_matches_retrieval_runner_metrics(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)
    config = RunConfig(repository=repo, questions=questions)
    expected = RetrievalRunner().run(
        config.to_spec(tmp_path / "direct"),
        FakeProvider(),
    )

    result = run_pipeline(
        config,
        workspace=tmp_path / "workspace",
        provider=FakeProvider(),
    )

    assert result.report.stages[0].metrics == expected.metrics


def test_run_config_requires_retrieve_first(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)
    try:
        RunConfig(repository=repo, questions=questions, stages=("purity",))
    except ValueError as exc:
        assert "retrieve" in str(exc)
    else:
        raise AssertionError("retrieve must be the first stage")


def test_run_config_requires_questions_for_retrieve(tmp_path: Path) -> None:
    repo, _ = _fixture(tmp_path)
    try:
        RunConfig(repository=repo, questions=None)
    except ValueError as exc:
        assert "questions" in str(exc)
    else:
        raise AssertionError("retrieve must require questions")


def test_run_config_to_spec_disables_report_and_uses_workspace(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)
    config = RunConfig(repository=repo, questions=questions)
    out_dir = tmp_path / "direct"

    spec = config.to_spec(out_dir)

    assert spec.out_dir == out_dir
    assert spec.report is False
    assert spec.provider == "openai"
    assert spec.model == "text-embedding-3-small"
    assert spec.questions == questions


def test_pipeline_limitations_cover_scope(tmp_path: Path) -> None:
    repo, questions = _fixture(tmp_path)
    config = RunConfig(repository=repo, questions=questions)

    result = run_pipeline(
        config,
        workspace=tmp_path / "workspace",
        provider=FakeProvider(),
    )

    limitations = " ".join(result.report.limitations)
    assert "1 query" in limitations
    assert "95%" in limitations
    assert "1 file" in limitations
    assert "1 chunk" in limitations
    assert "one repository; synthetic queries" in limitations
