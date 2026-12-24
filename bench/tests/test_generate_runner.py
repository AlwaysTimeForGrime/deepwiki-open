import csv
import json
from pathlib import Path
from typing import Any

import pytest

from cerberus_bench.models import Usage
from cerberus_bench.runners.generate import GENERATION_METRICS, GenerateRunner


def _chunk(file: str, start: int, end: int, text: str, symbols: list[str]) -> dict[str, object]:
    return {
        "text": text,
        "file": file,
        "start_line": start,
        "end_line": end,
        "variant": "cast",
        "budget": 1400,
        "budget_unit": "chars",
        "metadata": {"node_count": 1, "symbols": symbols},
    }


def _query(
    query_id: str, text: str, start: int, end: int, file: str = "lib.rs"
) -> dict[str, object]:
    return {
        "id": query_id,
        "text": text,
        "target": {"file": file, "start_line": start, "end_line": end},
        "origin": "legacy",
    }


def _write_jsonl(path: Path, records: list[dict[str, object]]) -> None:
    path.write_text(
        "\n".join(json.dumps(record) for record in records) + "\n",
        encoding="utf-8",
    )


def _parent_run(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "lib.rs").write_text("fn alpha() {}\nstruct Beta;\n", encoding="utf-8")

    parent = tmp_path / "runs" / "20261126T000000Z-retrieval-repo"
    parent.mkdir(parents=True)
    artifacts: list[dict[str, object]] = []
    errors: list[str] = []
    manifest: dict[str, Any] = {
        "schema_version": 1,
        "run_id": "parent-run",
        "recipe": "retrieval",
        "created_at": "2026-11-26T00:00:00+00:00",
        "status": "succeeded",
        "parent_run_id": None,
        "repo": {"path": str(repo), "revision": "abc123", "files": 1},
        "queries": {"path": str(tmp_path / "questions.json"), "count": 2, "digest": "query-digest"},
        "chunking": {"strategy": "cast", "budget": 1400, "unit": "chars", "chunks": 3},
        "provider": {"name": "voyage-context", "model": "voyage-context-4", "dimensions": 3},
        "config_digest": "parent-digest",
        "package_version": "0.1.0",
        "python_version": "3.14.0",
        "usage": {"requests": 2, "input_tokens": 10, "output_tokens": 0, "cost_usd": 0.0},
        "metrics": {"recall@1": 1.0},
        "intervals": {"recall@1": [1.0, 1.0]},
        "artifacts": artifacts,
        "errors": errors,
    }
    (parent / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    (parent / "config.toml").write_text("[bench]\nrepo = \"repo\"\n", encoding="utf-8")
    _write_jsonl(
        parent / "queries.jsonl",
        [
            _query("q-0001", "How does alpha work?", 2, 3),
            _query("q-0002", "What is Beta?", 6, 6),
        ],
    )
    _write_jsonl(
        parent / "ranked.jsonl",
        [
            {
                "query_id": "q-0001",
                "chunk": _chunk("lib.rs", 2, 3, "fn alpha() {}\n// alpha docs", ["alpha"]),
                "score": 0.9,
                "rank": 1,
                "backend": "cosine",
            },
            {
                "query_id": "q-0001",
                "chunk": _chunk("lib.rs", 4, 5, "struct Gamma;", ["alpha", "Beta"]),
                "score": 0.8,
                "rank": 2,
                "backend": "cosine",
            },
            {
                "query_id": "q-0002",
                "chunk": _chunk("lib.rs", 6, 6, "struct Beta;", ["Beta"]),
                "score": 0.9,
                "rank": 1,
                "backend": "cosine",
            },
        ],
    )
    return parent, repo


def _answer(prompt: str) -> str:
    if "How does alpha work?" in prompt:
        return "`alpha` is defined at lib.rs:2-3."
    return "Beta is declared at lib.rs:6-6."


class FakeGenerator:
    provider = "openai"
    model = "gpt-5.4-mini"

    def __init__(self) -> None:
        self.requests = 0
        self.input_tokens = 0
        self.output_tokens = 0
        self.prompts: list[str] = []

    def __call__(self, prompt: str) -> str:
        self.prompts.append(prompt)
        self.requests += 1
        self.input_tokens += 100
        self.output_tokens += 25
        return _answer(prompt)


def test_generate_runner_writes_scored_child_run(tmp_path: Path) -> None:
    parent, repo = _parent_run(tmp_path)
    generator = FakeGenerator()

    result = GenerateRunner().run(
        parent,
        out_dir=tmp_path / "runs",
        generator=generator,
        modules=1,
        name="demo",
    )

    assert result.child_dir.is_dir()
    assert result.child_dir.parent == tmp_path / "runs"
    assert "-generate-" in result.child_dir.name
    assert result.manifest["recipe"] == "generate"
    assert result.manifest["status"] == "succeeded"
    assert result.manifest["run_id"] == result.child_dir.name
    assert result.manifest["parent_run_id"] == "parent-run"
    assert result.manifest["repo"]["path"] == str(repo)
    assert result.manifest["repo"]["revision"] == "abc123"
    assert result.manifest["queries"] == {
        "path": str(tmp_path / "questions.json"),
        "count": 2,
        "digest": "query-digest",
    }
    assert result.manifest["chunking"] == {
        "strategy": "cast",
        "budget": 1400,
        "unit": "chars",
        "chunks": 3,
    }
    assert result.manifest["config_digest"] == "parent-digest"
    assert result.manifest["provider"] == {
        "name": "openai",
        "model": "gpt-5.4-mini",
        "dimensions": None,
    }

    rows = [
        json.loads(line)
        for line in (result.child_dir / "answers.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert len(rows) == 1
    record = rows[0]
    assert set(record) == {"query_id", "prompt", "answer", "metrics"}
    assert record["query_id"] == "q-0001"
    assert "How does alpha work?" in record["prompt"]
    assert "lib.rs:2-3" in record["prompt"]
    assert "file:start-line-end" in record["prompt"]
    assert record["answer"] == "`alpha` is defined at lib.rs:2-3."
    assert record["metrics"] == {
        "citation_presence": 1.0,
        "citation_validity": 1.0,
        "unsupported_citations": 0.0,
        "cited_symbol_coverage": pytest.approx(0.5),
    }
    assert result.per_query == {"q-0001": record["metrics"]}
    assert result.metrics == record["metrics"]
    assert result.answers == tuple(rows)

    payload = json.loads((result.child_dir / "metrics.json").read_text(encoding="utf-8"))
    assert payload["metrics"] == result.metrics
    assert set(payload["intervals"]) == set(GENERATION_METRICS)
    for metric, values in payload["intervals"].items():
        assert values[0] <= result.metrics[metric] <= values[1], metric

    artifact_names = {artifact["name"] for artifact in result.manifest["artifacts"]}
    assert artifact_names == {
        "config.toml",
        "answers.jsonl",
        "metrics.json",
        "metrics.csv",
        "per_query.csv",
        "report.html",
    }
    for artifact in result.manifest["artifacts"]:
        assert (result.child_dir / artifact["path"]).is_file()
    assert not (result.child_dir / "chunks.jsonl").exists()
    assert not (result.child_dir / "queries.jsonl").exists()
    assert (result.child_dir / "config.toml").read_text(encoding="utf-8") == (
        parent / "config.toml"
    ).read_text(encoding="utf-8")

    assert result.usage.requests == 1
    assert result.usage.input_tokens == 100
    assert result.usage.output_tokens == 25
    assert result.usage.cost_usd == 0.0  # gpt-5.4-mini has no recorded price
    assert result.manifest["usage"] == {
        "requests": 1,
        "input_tokens": 100,
        "output_tokens": 25,
        "cost_usd": 0.0,
    }


def test_generate_runner_uses_first_modules_and_is_deterministic(tmp_path: Path) -> None:
    parent, _ = _parent_run(tmp_path)
    baseline = tmp_path / "baseline.json"
    baseline.write_text(
        json.dumps({"metrics": {"citation_presence": 0.25, "citation_validity": 0.5}}),
        encoding="utf-8",
    )

    first_prompts: list[str] = []
    second_prompts: list[str] = []

    def first_generator(prompt: str) -> str:
        first_prompts.append(prompt)
        return _answer(prompt)

    def second_generator(prompt: str) -> str:
        second_prompts.append(prompt)
        return _answer(prompt)

    result = GenerateRunner().run(
        parent,
        out_dir=tmp_path / "runs-a",
        generator=first_generator,
        modules=2,
        baseline=baseline,
    )

    assert [row["query_id"] for row in result.answers] == ["q-0001", "q-0002"]
    assert len(first_prompts) == 2
    assert "How does alpha work?" in first_prompts[0]
    assert "What is Beta?" in first_prompts[1]
    assert "lib.rs:2-3" in first_prompts[0]
    assert "lib.rs:6-6" in first_prompts[1]

    assert result.metrics["citation_presence"] == 1.0
    assert result.metrics["citation_validity"] == 1.0
    assert result.metrics["unsupported_citations"] == 0.0
    assert result.metrics["cited_symbol_coverage"] == pytest.approx(0.75)
    assert result.manifest["provider"] == {
        "name": "injected",
        "model": "injected",
        "dimensions": None,
    }
    assert result.usage == Usage()
    assert result.manifest["usage"] == Usage().model_dump(mode="json")

    assert result.manifest["baseline"]["metrics"] == {
        "citation_presence": 0.25,
        "citation_validity": 0.5,
    }
    assert result.manifest["baseline"]["deltas"]["citation_presence"] == pytest.approx(0.75)
    with (result.child_dir / "metrics.csv").open(encoding="utf-8", newline="") as handle:
        metric_rows = {row["metric"]: row for row in csv.DictReader(handle)}
    assert metric_rows["citation_presence"]["baseline"] == "0.25"
    assert metric_rows["citation_presence"]["value"] == "1.0"

    other = GenerateRunner().run(
        parent,
        out_dir=tmp_path / "runs-b",
        generator=second_generator,
        modules=2,
    )
    assert other.child_dir != result.child_dir
    assert second_prompts == first_prompts


def test_generate_runner_prices_known_generators(tmp_path: Path) -> None:
    parent, _ = _parent_run(tmp_path)

    class PricedGenerator:
        provider = "voyage"
        model = "voyage-context-4"
        requests = 3
        input_tokens = 1_000_000
        output_tokens = 0

        def __call__(self, prompt: str) -> str:
            return _answer(prompt)

    result = GenerateRunner().run(
        parent,
        out_dir=tmp_path / "runs",
        generator=PricedGenerator(),
        modules=1,
    )

    assert result.usage.requests == 3
    assert result.usage.input_tokens == 1_000_000
    assert result.usage.cost_usd == pytest.approx(0.12)
    assert result.manifest["usage"]["cost_usd"] == pytest.approx(0.12)
