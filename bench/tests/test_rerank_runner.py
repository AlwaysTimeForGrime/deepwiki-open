from collections.abc import Sequence
import json
from pathlib import Path
from typing import Any

import pytest

from cerberus_bench.config import RunSpec
from cerberus_bench.models import Chunk, CodeSpan, Query, RankedResult
from cerberus_bench.runners.rerank import RerankRunner
from cerberus_bench.runners.retrieval import RetrievalRunner


class FakeEmbeddingProvider:
    requests = 1
    input_tokens = 42

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [[float(len(text) % 17 + 1), 1.0, 0.5] for text in texts]

    def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
        return [[float(len(text) % 17 + 1), 0.5, 1.0] for text in texts]


class ReversingReranker:
    requests = 2
    input_tokens = 100

    def __init__(self) -> None:
        self.calls: list[tuple[str, list[str], int]] = []

    def rank(
        self, query: str, candidates: Sequence[str], *, top_k: int
    ) -> list[int]:
        self.calls.append((query, list(candidates), top_k))
        return list(reversed(range(len(candidates))))


class StaticReranker:
    def __init__(self, order: Any) -> None:
        self.order = order

    def rank(
        self, query: str, candidates: Sequence[str], *, top_k: int
    ) -> list[int]:
        return self.order


ALPHA = Chunk(text="alpha body", file="lib.rs", start_line=1, end_line=2, variant="word")
BETA = Chunk(text="beta body", file="lib.rs", start_line=4, end_line=5, variant="word")
GAMMA = Chunk(text="gamma body", file="lib.rs", start_line=7, end_line=8, variant="word")


def _write_parent(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    questions = tmp_path / "questions.json"
    questions.write_text("[]", encoding="utf-8")

    run_dir = tmp_path / "runs" / "parent"
    run_dir.mkdir(parents=True)
    queries = (
        Query(
            id="q-0001",
            text="where is alpha",
            target=CodeSpan(file="lib.rs", start_line=1, end_line=2),
            origin="legacy",
        ),
        Query(
            id="q-0002",
            text="where is beta",
            target=CodeSpan(file="lib.rs", start_line=4, end_line=5),
            origin="legacy",
        ),
    )
    ranked = (
        RankedResult(query_id="q-0001", chunk=ALPHA, score=0.9, rank=1, backend="cosine"),
        RankedResult(query_id="q-0001", chunk=BETA, score=0.8, rank=2, backend="cosine"),
        RankedResult(query_id="q-0001", chunk=GAMMA, score=0.7, rank=3, backend="cosine"),
        RankedResult(query_id="q-0002", chunk=BETA, score=0.9, rank=1, backend="cosine"),
        RankedResult(query_id="q-0002", chunk=GAMMA, score=0.8, rank=2, backend="cosine"),
        RankedResult(query_id="q-0002", chunk=ALPHA, score=0.7, rank=3, backend="cosine"),
    )
    parent_metrics = {
        "recall@1": 1.0,
        "recall@5": 1.0,
        "recall@10": 1.0,
        "mrr": 1.0,
        "first_line_recall@1": 1.0,
        "first_line_recall@5": 1.0,
        "first_line_recall@10": 1.0,
    }
    intervals: dict[str, object] = {}
    baseline: dict[str, object] = {}
    artifacts: list[dict[str, object]] = []
    errors: list[str] = []
    manifest = {
        "schema_version": 1,
        "run_id": "parent",
        "recipe": "retrieval",
        "created_at": "2026-11-26T00:00:00+00:00",
        "status": "succeeded",
        "parent_run_id": None,
        "repo": {"path": str(repo), "revision": None, "files": 1},
        "queries": {"path": str(questions), "count": 2, "digest": "parent-queries"},
        "chunking": {"strategy": "word", "budget": 10, "unit": "words", "chunks": 2},
        "provider": {"name": "voyage-context", "model": "voyage-context-4", "dimensions": 3},
        "config_digest": "parent-config",
        "package_version": "0.1.0",
        "python_version": "3.12.0",
        "usage": {"requests": 1, "input_tokens": 42, "output_tokens": 0, "cost_usd": 0.0},
        "metrics": parent_metrics,
        "intervals": intervals,
        "baseline": baseline,
        "artifacts": artifacts,
        "errors": errors,
    }

    (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (run_dir / "config.toml").write_text("# parent config\n[bench]\nrepo = \"repo\"\n", encoding="utf-8")
    (run_dir / "queries.jsonl").write_text(
        "\n".join(json.dumps(query.model_dump(mode="json")) for query in queries) + "\n",
        encoding="utf-8",
    )
    (run_dir / "ranked.jsonl").write_text(
        "\n".join(json.dumps(result.model_dump(mode="json")) for result in ranked) + "\n",
        encoding="utf-8",
    )
    return run_dir


def test_rerank_runner_writes_child_run(tmp_path: Path) -> None:
    parent_dir = _write_parent(tmp_path)
    reranker = ReversingReranker()

    result = RerankRunner().run(
        parent_dir,
        out_dir=tmp_path / "rerank-runs",
        top_k=2,
        reranker=reranker,
    )

    assert result.manifest["recipe"] == "rerank"
    assert result.manifest["status"] == "succeeded"
    assert result.manifest["parent_run_id"] == "parent"
    assert result.manifest["provider"] == {"name": "voyage", "model": "rerank-3", "dimensions": None}
    assert result.manifest["queries"]["digest"] == "parent-queries"
    assert result.manifest["chunking"]["chunks"] == 2
    assert result.manifest["usage"]["requests"] == 2
    assert result.manifest["usage"]["input_tokens"] == 100
    assert result.manifest["usage"]["cost_usd"] == pytest.approx(100 / 1_000_000 * 0.05)

    assert reranker.calls == [
        ("where is alpha", ["alpha body", "beta body"], 2),
        ("where is beta", ["beta body", "gamma body"], 2),
    ]

    by_query: dict[str, list[RankedResult]] = {}
    for ranked in result.ranked:
        by_query.setdefault(ranked.query_id, []).append(ranked)
    assert [(item.chunk.text, item.rank, item.backend) for item in by_query["q-0001"]] == [
        ("beta body", 1, "rerank"),
        ("alpha body", 2, "rerank"),
    ]
    assert [(item.chunk.text, item.rank, item.backend) for item in by_query["q-0002"]] == [
        ("gamma body", 1, "rerank"),
        ("beta body", 2, "rerank"),
    ]

    assert result.metrics == {
        "recall@1": 0.0,
        "recall@5": 1.0,
        "recall@10": 1.0,
        "mrr": 0.5,
        "first_line_recall@1": 0.0,
        "first_line_recall@5": 1.0,
        "first_line_recall@10": 1.0,
    }
    assert result.intervals["recall@1"] == (0.0, 0.0)
    assert result.intervals["recall@5"] == (1.0, 1.0)
    assert result.intervals["mrr"][0] <= 0.5 <= result.intervals["mrr"][1]

    artifact_names = {item["name"] for item in result.manifest["artifacts"]}
    assert artifact_names == {
        "config.toml",
        "ranked.jsonl",
        "metrics.json",
        "metrics.csv",
        "per_query.csv",
        "report.html",
    }
    for name in artifact_names | {"manifest.json"}:
        assert (result.child_dir / name).exists(), name
    assert not (result.child_dir / "chunks.jsonl").exists()
    assert not (result.child_dir / "queries.jsonl").exists()
    assert (result.child_dir / "config.toml").read_text(encoding="utf-8") == (
        parent_dir / "config.toml"
    ).read_text(encoding="utf-8")

    written_ranked = [
        json.loads(line)
        for line in (result.child_dir / "ranked.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    assert [(item["query_id"], item["rank"], item["chunk"]["text"], item["backend"]) for item in written_ranked] == [
        ("q-0001", 1, "beta body", "rerank"),
        ("q-0001", 2, "alpha body", "rerank"),
        ("q-0002", 1, "gamma body", "rerank"),
        ("q-0002", 2, "beta body", "rerank"),
    ]

    written_manifest = json.loads((result.child_dir / "manifest.json").read_text(encoding="utf-8"))
    assert written_manifest == result.manifest
    assert written_manifest["artifacts"] == result.manifest["artifacts"]


@pytest.mark.parametrize("kind", ["directory", "file"])
def test_rerank_runner_supports_baseline(tmp_path: Path, kind: str) -> None:
    parent_dir = _write_parent(tmp_path)
    baseline_dir = tmp_path / "baseline"
    baseline_dir.mkdir()
    metrics_path = baseline_dir / "metrics.json"
    metrics_path.write_text(
        json.dumps({"metrics": {"recall@1": 0.5, "recall@5": 1.0, "mrr": 0.75}}),
        encoding="utf-8",
    )
    baseline = baseline_dir if kind == "directory" else metrics_path

    result = RerankRunner().run(
        parent_dir,
        out_dir=tmp_path / "rerank-runs",
        top_k=2,
        reranker=ReversingReranker(),
        baseline=baseline,
    )

    assert result.manifest["baseline"]["metrics"] == {"recall@1": 0.5, "recall@5": 1.0, "mrr": 0.75}
    assert result.manifest["baseline"]["deltas"]["recall@1"] == -0.5
    assert result.manifest["baseline"]["deltas"]["recall@5"] == 0.0
    assert result.manifest["baseline"]["deltas"]["mrr"] == -0.25

    metrics_payload = json.loads((result.child_dir / "metrics.json").read_text(encoding="utf-8"))
    assert metrics_payload["baseline"]["recall@1"] == 0.5
    assert "0.5" in (result.child_dir / "metrics.csv").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    "order",
    [
        [0, 0],
        [0, 2],
        [-1],
        [0, "1"],
        [0, True],
        [0, 1, 2],
    ],
)
def test_rerank_runner_rejects_invalid_indices(tmp_path: Path, order: object) -> None:
    parent_dir = _write_parent(tmp_path)
    out_dir = tmp_path / "rerank-runs"

    with pytest.raises(ValueError):
        RerankRunner().run(parent_dir, out_dir=out_dir, top_k=2, reranker=StaticReranker(order))

    child_dir = next(out_dir.iterdir())
    manifest = json.loads((child_dir / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "failed"
    assert manifest["errors"][0]["code"] == "validation_error"


def test_rerank_runner_requires_injected_reranker(tmp_path: Path) -> None:
    parent_dir = _write_parent(tmp_path)
    with pytest.raises(ValueError):
        RerankRunner().run(parent_dir, out_dir=tmp_path / "rerank-runs")


def test_rerank_runner_accepts_retrieval_runner_parent(tmp_path: Path) -> None:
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
        out_dir=tmp_path / "retrieval-runs",
        parameters={"dimensions": 3},
    )
    parent = RetrievalRunner().run(spec, FakeEmbeddingProvider())

    result = RerankRunner().run(
        parent.run_dir,
        out_dir=tmp_path / "rerank-runs",
        reranker=ReversingReranker(),
    )

    assert result.manifest["parent_run_id"] == parent.manifest["run_id"]
    assert result.metrics["recall@1"] in (0.0, 1.0)
    assert result.ranked
    assert (result.child_dir / "config.toml").exists()
    assert (result.child_dir / "report.html").exists()
