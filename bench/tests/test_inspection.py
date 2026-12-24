from collections.abc import Sequence
import json
from pathlib import Path
from typing import Any

import pytest

import pytest

from cerberus_bench.config import RunSpec
from cerberus_bench.inspection import (
    ChunkInspection,
    QueryInspection,
    RunBundle,
    inspect_chunk,
    inspect_query,
    load_run_bundle,
    source_excerpt,
)
from cerberus_bench.models import Chunk, CodeSpan, Query, RankedResult
from cerberus_bench.runners.retrieval import RetrievalRunner
from cerberus_bench.runio import write_json, write_jsonl

SOURCE_TEXT = (
    "fn alpha() {\n"
    "    let x = 1;\n"
    "}\n"
    "\n"
    "fn beta() {\n"
    "    let y = 2;\n"
    "}\n"
)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "lib.rs").write_text(SOURCE_TEXT, encoding="utf-8")
    return root


def _chunk(
    start: int,
    end: int,
    text: str,
    *,
    file: str = "lib.rs",
    variant: str = "cast",
) -> Chunk:
    return Chunk(
        text=text,
        file=file,
        start_line=start,
        end_line=end,
        variant=variant,
        budget=1400,
        budget_unit="chars",
    )


def _query(
    query_id: str,
    text: str,
    start: int,
    end: int,
    *,
    file: str = "lib.rs",
) -> Query:
    return Query(
        id=query_id,
        text=text,
        target=CodeSpan(file=file, start_line=start, end_line=end),
        origin="legacy",
    )


def _default_chunks() -> tuple[Chunk, ...]:
    return (
        _chunk(1, 3, "fn alpha() {\n    let x = 1;\n}"),
        _chunk(4, 5, "\nfn beta() {"),
        _chunk(6, 7, "    let y = 2;\n}"),
    )


def _default_queries() -> tuple[Query, ...]:
    return (
        _query("q-0001", "where is alpha", 1, 3),
        _query("q-0002", "where is beta", 6, 7),
    )


def _default_ranked(chunks: tuple[Chunk, ...]) -> tuple[RankedResult, ...]:
    return (
        RankedResult(query_id="q-0001", chunk=chunks[1], score=0.9, rank=1, backend="cosine"),
        RankedResult(query_id="q-0001", chunk=chunks[0], score=0.8, rank=2, backend="cosine"),
        RankedResult(query_id="q-0002", chunk=chunks[2], score=0.95, rank=1, backend="cosine"),
        RankedResult(query_id="q-0002", chunk=chunks[1], score=0.5, rank=2, backend="cosine"),
    )


def _write_run(
    tmp_path: Path,
    repo: Path,
    *,
    chunks: tuple[Chunk, ...] | None = None,
    queries: tuple[Query, ...] | None = None,
    ranked: tuple[RankedResult, ...] | None = None,
) -> Path:
    chunks = _default_chunks() if chunks is None else tuple(chunks)
    queries = _default_queries() if queries is None else tuple(queries)
    ranked = _default_ranked(chunks) if ranked is None else tuple(ranked)

    run_dir = tmp_path / "runs" / "20261126T000000Z-retrieval-repo"
    run_dir.mkdir(parents=True)
    empty_dict: dict[str, object] = {}
    empty_artifacts: list[dict[str, object]] = []
    empty_errors: list[str] = []
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "run_id": run_dir.name,
        "recipe": "retrieval",
        "created_at": "2026-11-26T00:00:00+00:00",
        "status": "succeeded",
        "parent_run_id": None,
        "repo": {"path": str(repo), "revision": None, "files": 1},
        "queries": {
            "path": "questions.json",
            "count": len(queries),
            "digest": "0" * 64,
        },
        "chunking": {
            "strategy": "cast",
            "budget": 1400,
            "unit": "chars",
            "chunks": len(chunks),
        },
        "provider": {"name": "fake", "model": "fake", "dimensions": None},
        "config_digest": "0" * 64,
        "package_version": "0.1.0",
        "python_version": "3.14.9",
        "usage": dict(empty_dict),
        "metrics": dict(empty_dict),
        "intervals": dict(empty_dict),
        "artifacts": empty_artifacts,
        "errors": empty_errors,
    }
    write_json(run_dir / "manifest.json", manifest)
    write_jsonl(run_dir / "queries.jsonl", (query.model_dump(mode="json") for query in queries))
    write_jsonl(run_dir / "ranked.jsonl", (result.model_dump(mode="json") for result in ranked))
    write_jsonl(run_dir / "chunks.jsonl", (chunk.model_dump(mode="json") for chunk in chunks))
    return run_dir


@pytest.fixture
def run_dir(tmp_path: Path, repo: Path) -> Path:
    return _write_run(tmp_path, repo)


def test_load_run_bundle_reads_artifacts(run_dir: Path) -> None:
    bundle = load_run_bundle(run_dir)

    assert isinstance(bundle, RunBundle)
    assert bundle.run_dir == run_dir
    assert bundle.manifest["run_id"] == run_dir.name
    assert [query.id for query in bundle.queries] == ["q-0001", "q-0002"]
    assert [chunk.start_line for chunk in bundle.chunks] == [1, 4, 6]
    assert set(bundle.ranked_by_query) == {"q-0001", "q-0002"}
    assert [result.rank for result in bundle.ranked_by_query["q-0001"]] == [1, 2]
    assert all(isinstance(result, RankedResult) for result in bundle.ranked_by_query["q-0002"])


def test_load_run_bundle_orders_ranked_by_rank(tmp_path: Path, repo: Path) -> None:
    chunks = _default_chunks()
    ranked = tuple(reversed(_default_ranked(chunks)))
    run_dir = _write_run(tmp_path, repo, chunks=chunks, ranked=ranked)

    bundle = load_run_bundle(run_dir)

    assert [result.rank for result in bundle.ranked_by_query["q-0001"]] == [1, 2]
    assert [result.score for result in bundle.ranked_by_query["q-0001"]] == [0.9, 0.8]


def test_load_run_bundle_includes_queries_without_results(tmp_path: Path, repo: Path) -> None:
    queries = _default_queries()
    run_dir = _write_run(tmp_path, repo, queries=queries, ranked=())

    bundle = load_run_bundle(run_dir)

    assert bundle.ranked_by_query["q-0002"] == ()
    assert inspect_query(run_dir, "q-0002").total_hits == 0


def test_inspect_query_returns_exact_query_and_hit_flags(run_dir: Path) -> None:
    inspection = inspect_query(run_dir, "q-0001", top=2)

    assert isinstance(inspection, QueryInspection)
    assert inspection.query.text == "where is alpha"
    assert inspection.query.target == CodeSpan(file="lib.rs", start_line=1, end_line=3)
    assert inspection.total_hits == 2
    assert [hit.rank for hit in inspection.hits] == [1, 2]
    assert [hit.strict_hit for hit in inspection.hits] == [False, True]
    assert [hit.first_line_hit for hit in inspection.hits] == [False, True]

    miss, hit = inspection.hits
    assert miss.score == pytest.approx(0.9)
    assert miss.chunk.start_line == 4
    assert hit.score == pytest.approx(0.8)
    assert hit.chunk.start_line == 1


def test_inspect_query_top_limits_hits_but_not_total(run_dir: Path) -> None:
    inspection = inspect_query(run_dir, "q-0002", top=1)

    assert len(inspection.hits) == 1
    assert inspection.total_hits == 2
    assert inspection.hits[0].rank == 1
    assert inspection.hits[0].strict_hit is True
    assert inspection.hits[0].first_line_hit is True


def test_inspect_query_default_top_returns_every_hit(run_dir: Path) -> None:
    inspection = inspect_query(run_dir, "q-0001")

    assert len(inspection.hits) == inspection.total_hits == 2


def test_inspect_query_rejects_unknown_query(run_dir: Path) -> None:
    with pytest.raises(ValueError, match="unknown query 'q-9999'"):
        inspect_query(run_dir, "q-9999")


@pytest.mark.parametrize("top", [0, -1])
def test_inspect_query_rejects_non_positive_top(run_dir: Path, top: int) -> None:
    with pytest.raises(ValueError, match="top must be at least 1"):
        inspect_query(run_dir, "q-0001", top=top)


@pytest.mark.parametrize("chunk_ref", ["chunk-0002", "2"])
def test_inspect_chunk_by_index(run_dir: Path, repo: Path, chunk_ref: str) -> None:
    inspection = inspect_chunk(run_dir, chunk_ref)

    assert isinstance(inspection, ChunkInspection)
    assert inspection.chunk_index == 2
    assert inspection.chunk == load_run_bundle(run_dir).chunks[1]
    assert inspection.source_path == (repo / "lib.rs").resolve()
    assert (inspection.start_line, inspection.end_line) == (4, 5)
    assert inspection.source_excerpt == "\nfn beta() {"


def test_inspect_chunk_by_span(run_dir: Path) -> None:
    inspection = inspect_chunk(run_dir, "lib.rs:6-7")

    assert inspection.chunk_index == 3
    assert inspection.chunk.start_line == 6
    assert inspection.chunk.end_line == 7
    assert inspection.source_excerpt == "    let y = 2;\n}"


def test_inspect_chunk_prefers_explicit_repo(tmp_path: Path, repo: Path) -> None:
    run_dir = _write_run(tmp_path, repo)
    empty_repo = tmp_path / "empty-repo"
    empty_repo.mkdir()
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    manifest["repo"]["path"] = str(empty_repo)
    write_json(run_dir / "manifest.json", manifest)

    with pytest.raises(ValueError, match="source file not found"):
        inspect_chunk(run_dir, "chunk-0001")

    inspection = inspect_chunk(run_dir, "chunk-0001", repo=repo)
    assert inspection.source_excerpt == "fn alpha() {\n    let x = 1;\n}"


def test_inspect_chunk_reports_missing_and_invalid_references(run_dir: Path) -> None:
    with pytest.raises(ValueError, match="out of range"):
        inspect_chunk(run_dir, "chunk-0009")
    with pytest.raises(ValueError, match="no chunk matches"):
        inspect_chunk(run_dir, "lib.rs:2-3")
    with pytest.raises(ValueError, match="invalid chunk reference"):
        inspect_chunk(run_dir, "not-a-chunk")
    with pytest.raises(ValueError, match="spans are 1-based"):
        inspect_chunk(run_dir, "lib.rs:0-3")


def test_inspect_chunk_rejects_ambiguous_spans(tmp_path: Path, repo: Path) -> None:
    chunks = (
        _chunk(1, 3, "first copy"),
        _chunk(1, 3, "second copy", variant="word"),
        _chunk(4, 7, "rest"),
    )
    run_dir = _write_run(tmp_path, repo, chunks=chunks)

    with pytest.raises(ValueError, match="ambiguous"):
        inspect_chunk(run_dir, "lib.rs:1-3")


def test_source_excerpt_is_one_based_and_inclusive(repo: Path) -> None:
    assert source_excerpt(repo, "lib.rs", 2, 3) == "    let x = 1;\n}"
    assert source_excerpt(repo, "lib.rs", 1, 1) == "fn alpha() {"


def test_source_excerpt_adds_and_clamps_context(repo: Path) -> None:
    assert source_excerpt(repo, "lib.rs", 2, 2, context=1) == (
        "fn alpha() {\n    let x = 1;\n}"
    )
    assert source_excerpt(repo, "lib.rs", 1, 1, context=99) == SOURCE_TEXT.rstrip("\n")


def test_source_excerpt_preserves_blank_lines(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "blank.txt").write_text("one\n\nthree\n", encoding="utf-8")

    assert source_excerpt(repo, "blank.txt", 2, 2) == ""


def test_source_excerpt_accepts_crlf_and_absolute_paths(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    target = repo / "crlf.txt"
    target.write_bytes(b"one\r\ntwo\r\nthree\r\n")

    assert source_excerpt(repo, "crlf.txt", 2, 3) == "two\nthree"
    assert source_excerpt(repo, str(target), 1, 1) == "one"


@pytest.mark.parametrize(
    ("start", "end", "context", "message"),
    [
        (0, 1, 0, "start line must be at least 1"),
        (3, 2, 0, "must not precede"),
        (9, 9, 0, "out of range"),
        (1, 8, 0, "out of range"),
        (2, 2, -1, "context must be non-negative"),
    ],
)
def test_source_excerpt_rejects_out_of_range(
    repo: Path, start: int, end: int, context: int, message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        source_excerpt(repo, "lib.rs", start, end, context=context)


def test_source_excerpt_reports_missing_files(repo: Path) -> None:
    with pytest.raises(ValueError, match="source file not found"):
        source_excerpt(repo, "missing.rs", 1, 1)


def test_load_run_bundle_rejects_missing_run_directory(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="run directory does not exist"):
        load_run_bundle(tmp_path / "missing-run")


def test_load_run_bundle_rejects_missing_manifest(run_dir: Path) -> None:
    (run_dir / "manifest.json").unlink()

    with pytest.raises(ValueError, match="manifest.json"):
        load_run_bundle(run_dir)


@pytest.mark.parametrize("name", ["queries.jsonl", "ranked.jsonl", "chunks.jsonl"])
def test_load_run_bundle_rejects_missing_jsonl(run_dir: Path, name: str) -> None:
    (run_dir / name).unlink()

    with pytest.raises(ValueError, match=name.replace(".", r"\.")):
        load_run_bundle(run_dir)


def test_load_run_bundle_rejects_malformed_manifest(run_dir: Path) -> None:
    (run_dir / "manifest.json").write_text("{not json", encoding="utf-8")

    with pytest.raises(ValueError, match="malformed manifest.json"):
        load_run_bundle(run_dir)


def test_load_run_bundle_rejects_non_object_manifest(run_dir: Path) -> None:
    (run_dir / "manifest.json").write_text("[]", encoding="utf-8")

    with pytest.raises(ValueError, match="expected a JSON object"):
        load_run_bundle(run_dir)


def test_load_run_bundle_rejects_malformed_jsonl_line(run_dir: Path) -> None:
    path = run_dir / "ranked.jsonl"
    lines = path.read_text(encoding="utf-8").splitlines()
    path.write_text("\n".join(lines + ["{not json"]) + "\n", encoding="utf-8")

    with pytest.raises(ValueError, match=rf"ranked\.jsonl line {len(lines) + 1}"):
        load_run_bundle(run_dir)


def test_load_run_bundle_rejects_invalid_records(run_dir: Path) -> None:
    (run_dir / "chunks.jsonl").write_text('{"text": "missing fields"}\n', encoding="utf-8")

    with pytest.raises(ValueError, match=r"chunks\.jsonl line 1: invalid chunk record"):
        load_run_bundle(run_dir)


class FakeProvider:
    requests = 1
    input_tokens = 42

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [[float(len(text) % 17 + 1), 1.0, 0.5] for text in texts]

    def embed_queries(self, texts: Sequence[str]) -> list[list[float]]:
        return [[float(len(text) % 17 + 1), 0.5, 1.0] for text in texts]


def test_retrieval_runner_output_is_inspectable(tmp_path: Path) -> None:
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
        report=False,
        parameters={"dimensions": 3},
    )

    result = RetrievalRunner().run(spec, FakeProvider())

    bundle = load_run_bundle(result.run_dir)
    assert [query.id for query in bundle.queries] == ["q-0001"]
    assert bundle.chunks
    assert bundle.ranked_by_query["q-0001"]

    inspection = inspect_query(result.run_dir, "q-0001")
    assert inspection.total_hits >= 1
    assert inspection.hits[0].rank == 1
    assert inspection.hits[0].strict_hit is True

    chunk = inspect_chunk(result.run_dir, "chunk-0001")
    assert chunk.chunk_index == 1
    assert chunk.source_path == (repo / "lib.rs").resolve()
    assert chunk.source_excerpt == "/// Alpha.\nfn alpha() {}"

    by_span = inspect_chunk(
        result.run_dir,
        f"{chunk.chunk.file}:{chunk.chunk.start_line}-{chunk.chunk.end_line}",
    )
    assert by_span.chunk == chunk.chunk
