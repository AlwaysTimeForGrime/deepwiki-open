"""Parity and offline-boundary tests for legacy retrieval/rerank scripts."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

from deepwiki_bench.legacy import OfflineOnlyError
from deepwiki_bench.models import Chunk, Query, CodeSpan, RankedResult

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests" / "fixtures" / "legacy"


def _load_script(name: str):
    path = ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(f"parity_{name[:-3]}", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _query() -> Query:
    return Query(
        id="q1",
        text="Return the record after a multiline body.",
        target=CodeSpan(file="rust_boundary.rs", start_line=12, end_line=14),
    )


def _ranked() -> dict[str, list[RankedResult]]:
    def result(rank: int, start: int, end: int) -> RankedResult:
        return RankedResult(
            query_id="q1",
            chunk=Chunk(
                text=f"chunk {rank}",
                file="rust_boundary.rs",
                start_line=start,
                end_line=end,
                variant="legacy",
            ),
            score=float(10 - rank),
            rank=rank,
        )

    return {"q1": [result(1, 1, 4), result(2, 10, 14)]}


def test_retrieval_rank_metrics_uses_package_wrapper(monkeypatch):
    retrieval = _load_script("eval_retrieval.py")
    calls = []

    def wrapped(queries, ranked, *, k_values):
        calls.append((queries, ranked, tuple(k_values)))
        return retrieval._legacy_retrieval_result(queries, ranked, k_values=k_values)

    monkeypatch.setattr(retrieval, "evaluate_retrieval", wrapped)
    result = retrieval.rank_metrics(
        [{"file": "rust_boundary.rs", "start": 1, "end": 4, "text": "a"},
         {"file": "rust_boundary.rs", "start": 10, "end": 14, "text": "b"}],
        [
            {"file": "rust_boundary.rs", "start": 12, "end": 14, "query": "q"},
        ],
        retrieval.np.asarray([[0.1, 0.9]], dtype=retrieval.np.float32),
    )

    assert calls
    assert result["strict"]["recall@1"] == 1.0
    assert result["strict"]["mrr"] == 1.0


def test_retrieval_cache_miss_is_rejected_without_live_opt_in(monkeypatch, tmp_path):
    retrieval = _load_script("eval_retrieval.py")
    monkeypatch.setattr(retrieval, "ROOT", tmp_path)
    monkeypatch.setattr(retrieval, "embed", pytest.fail)

    with pytest.raises(OfflineOnlyError):
        retrieval.embed_cached(
            "queries", ["query"], "text-embedding-3-small", 256, 600000
        )


def test_rerank_cache_miss_is_rejected_without_live_opt_in(monkeypatch, tmp_path):
    rerank = _load_script("eval_rerank.py")
    monkeypatch.setattr(rerank, "ROOT", tmp_path)
    monkeypatch.setitem(sys.modules, "requests", type("Requests", (), {"post": pytest.fail})())

    with pytest.raises(OfflineOnlyError):
        rerank.rerank("unused", "query", ["document"], "rerank-test", tmp_path)


def test_rerank_cached_order_preserves_legacy_shape(tmp_path):
    rerank = _load_script("eval_rerank.py")
    fixture = json.loads((FIXTURES / "rerank-purity.json").read_text(encoding="utf-8"))
    rerank.ROOT = tmp_path
    cache = tmp_path / "scripts" / ".cache"
    cache.mkdir(parents=True)
    digest = rerank.hashlib.sha1(
        (fixture["model"] + "\x00" + fixture["queries"][0]["query"] + "\x00" + "\x00".join(fixture["documents"])).encode("utf8")
    ).hexdigest()[:16]
    (cache / f"rerank-{fixture['model']}-{digest}.json").write_text(
        json.dumps(fixture["cached_order"]), encoding="utf-8"
    )

    assert rerank.rerank("unused", fixture["queries"][0]["query"], fixture["documents"], fixture["model"], cache) == [1, 2, 0]
