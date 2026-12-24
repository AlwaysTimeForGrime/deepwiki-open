from collections.abc import Sequence
import json
from pathlib import Path

from cerberus_bench.config import RunSpec
from cerberus_bench.runners.retrieval import RetrievalRunner


class FakeProvider:
    requests = 1
    input_tokens = 42

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [[float(len(text) % 17 + 1), 1.0, 0.5] for text in texts]

    def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
        return [[float(len(text) % 17 + 1), 0.5, 1.0] for text in texts]


class GroupProvider:
    requests = 1
    input_tokens = 10

    def __init__(self) -> None:
        self.groups: list[list[str]] = []

    def _vector(self, text: str) -> list[float]:
        return [1.0, 0.0] if "zeta" in text or "where is zeta" in text else [0.0, 1.0]

    def embed_document_groups(
        self, groups: Sequence[Sequence[str]]
    ) -> list[list[float]]:
        self.groups = [list(group) for group in groups]
        return [self._vector(text) for group in groups for text in group]

    def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector(text) for text in texts]


def test_grouped_embeddings_are_mapped_back_to_chunk_order(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "z.rs").write_text("/// Z target.\nfn zeta() {}\n", encoding="utf-8")
    nested = repo / "a"
    nested.mkdir()
    (nested / "x.rs").write_text("/// X other.\nfn xray() {}\n", encoding="utf-8")
    questions = tmp_path / "questions.json"
    questions.write_text(
        json.dumps(
            [
                {
                    "query": "where is zeta",
                    "file": "z.rs",
                    "doc_start": 1,
                    "start": 2,
                    "end": 2,
                }
            ]
        ),
        encoding="utf-8",
    )
    spec = RunSpec(
        repository=repo,
        evaluator="retrieval",
        questions=questions,
        provider="voyage-context",
        model="voyage-context-4",
        out_dir=tmp_path / "runs",
        parameters={"dimensions": 2},
    )
    provider = GroupProvider()

    result = RetrievalRunner().run(spec, provider)

    assert result.manifest["status"] == "succeeded"
    assert provider.groups[0][0].startswith("/// Z target.")
    assert result.metrics["recall@1"] == 1.0
    top = result.ranked[0]
    assert top.chunk.file == "z.rs"


def test_retrieval_runner_writes_manifest_and_artifacts(tmp_path: Path) -> None:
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
    spec = RunSpec(
        repository=repo,
        evaluator="retrieval",
        questions=questions,
        provider="voyage-context",
        model="voyage-context-4",
        out_dir=tmp_path / "runs",
        report=True,
        parameters={"dimensions": 3},
    )

    result = RetrievalRunner().run(spec, FakeProvider())

    assert result.manifest["status"] == "succeeded"
    assert result.metrics["recall@1"] == 1.0
    for name in (
        "manifest.json",
        "config.toml",
        "chunks.jsonl",
        "queries.jsonl",
        "ranked.jsonl",
        "metrics.json",
        "metrics.csv",
        "per_query.csv",
        "report.html",
    ):
        assert (result.run_dir / name).exists(), name
