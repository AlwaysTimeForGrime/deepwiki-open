"""Offline compatibility checks for the legacy rerank and purity scripts."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "legacy" / "rerank-purity.json"


def _load_script(name: str):
    path = ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(f"legacy_{name[:-3]}", path)
    if spec is None or spec.loader is None:
        raise AssertionError(f"could not load legacy script {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _fixture() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _rerank_cache_path(module, tmp_path: Path, query: dict, documents: list[str], model: str) -> Path:
    module.ROOT = tmp_path
    cache = tmp_path / "scripts" / ".cache"
    cache.mkdir(parents=True)
    digest = hashlib.sha1(
        (model + "\x00" + query["query"] + "\x00" + "\x00".join(documents)).encode("utf8")
    ).hexdigest()[:16]
    return cache / f"rerank-{model}-{digest}.json"


def test_legacy_rerank_uses_cached_order_without_http_or_sleep(monkeypatch, tmp_path):
    rerank = _load_script("eval_rerank.py")
    fixture = _fixture()
    query = fixture["queries"][0]
    documents = fixture["documents"]
    model = fixture["model"]
    cache_path = _rerank_cache_path(rerank, tmp_path, query, documents, model)
    cache_path.write_text(json.dumps(fixture["cached_order"]), encoding="utf-8")

    def fail(*args, **kwargs):
        raise AssertionError("offline cached path must not call an HTTP or time seam")

    monkeypatch.setattr(rerank.time, "sleep", fail)
    monkeypatch.setitem(sys.modules, "requests", type("Requests", (), {"post": fail})())

    assert rerank.rerank("unused", query["query"], documents, model, tmp_path) == [1, 2, 0]


def test_legacy_rerank_strict_and_opening_line_semantics():
    rerank = _load_script("eval_rerank.py")
    fixture = _fixture()
    corpus = fixture["corpus"]
    query = fixture["queries"][0]

    boundary_only = {"file": "rust_boundary.rs", "start": 13, "end": 15}
    assert rerank.hit_strict(boundary_only, query) is True
    assert rerank.hit_first_line(boundary_only, query) is False
    assert rerank.hit_strict(corpus[1], query) is False
    assert rerank.hit_strict(corpus[2], query) is True
    assert rerank.hit_first_line(corpus[1], query) is False
    assert rerank.hit_first_line(corpus[2], query) is True
    assert rerank.evaluate(
        [fixture["cached_order"]], corpus, [query], rerank.hit_strict
    )["ranks"] == [2]


def test_legacy_purity_rerank_missing_cache_falls_back_to_candidates(monkeypatch, tmp_path):
    purity = _load_script("eval_purity.py")
    fixture = _fixture()
    query = fixture["queries"][0]
    candidates = fixture["candidates"]
    purity.ROOT = tmp_path
    (tmp_path / "scripts" / ".cache").mkdir(parents=True)

    assert purity.rerank_order(query, candidates, fixture["corpus"], fixture["model"]) is None
    fallback = purity.rerank_order(
        query, candidates, fixture["corpus"], fixture["model"]
    ) or candidates
    assert fallback == candidates


def test_legacy_purity_measure_has_stable_output_shape_and_no_http_or_time(monkeypatch):
    purity = _load_script("eval_purity.py")
    fixture = _fixture()

    monkeypatch.setattr(purity, "ENC", type("Encoder", (), {"encode": lambda self, text: text.split()})())
    monkeypatch.setattr(purity, "glob", type("Glob", (), {"glob": lambda *args: pytest.fail("unexpected cache glob")})())
    monkeypatch.setattr(purity, "hashlib", type("Hashlib", (), {"sha1": lambda *args: pytest.fail("unexpected hash")})())

    result = purity.measure(
        fixture["corpus"], fixture["queries"], [fixture["cached_order"]], 3
    )

    assert set(result) == {
        "line_purity",
        "token_purity",
        "spill_rate",
        "tokens",
        "hits",
        "hit_line_purity",
        "hit_token_purity",
        "hit_spill",
        "coverage",
    }
    assert result["hits"] == 1
    assert result["coverage"] == 1.0
