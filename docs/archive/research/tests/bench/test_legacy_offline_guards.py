"""Phase 0 guards for legacy cache paths that must remain offline and isolated."""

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
    spec = importlib.util.spec_from_file_location(f"offline_guard_{name[:-3]}", path)
    if spec is None or spec.loader is None:
        raise AssertionError(f"could not load legacy script {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _cache_path(module, root: Path, query: str, documents: list[str], model: str) -> Path:
    module.ROOT = root
    digest = hashlib.sha1(
        (model + "\x00" + query + "\x00" + "\x00".join(documents)).encode("utf8")
    ).hexdigest()[:16]
    return root / "scripts" / ".cache" / f"rerank-{model}-{digest}.json"


def test_legacy_rerank_cache_hit_is_offline_and_reads_only_temporary_cache(
    monkeypatch, tmp_path
):
    """The legacy loader accepts a cache argument but actually keys off ROOT."""
    rerank = _load_script("eval_rerank.py")
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    query = fixture["queries"][0]["query"]
    documents = fixture["documents"]
    model = fixture["model"]
    cache_path = _cache_path(rerank, tmp_path, query, documents, model)
    cache_path.parent.mkdir(parents=True)
    cache_path.write_text(json.dumps(fixture["cached_order"]), encoding="utf-8")

    def fail(*args, **kwargs):
        raise AssertionError("cached legacy path must not use HTTP or sleep")

    monkeypatch.setattr(rerank.time, "sleep", fail)
    monkeypatch.setitem(sys.modules, "requests", type("Requests", (), {"post": fail})())

    assert rerank.rerank("unused", query, documents, model, tmp_path) == fixture["cached_order"]


def test_legacy_rerank_cache_miss_is_refused_without_http_or_repository_cache_mutation(
    monkeypatch, tmp_path
):
    """The legacy seam has no offline miss fallback, so HTTP is explicitly refused."""
    rerank = _load_script("eval_rerank.py")
    fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
    query = fixture["queries"][0]["query"]
    documents = fixture["documents"]
    model = fixture["model"]
    cache_path = _cache_path(rerank, tmp_path, query, documents, model)
    repository_cache = ROOT / "scripts" / ".cache"
    before = {
        path.relative_to(repository_cache): path.read_bytes()
        for path in repository_cache.rglob("*")
        if path.is_file()
    } if repository_cache.exists() else {}

    def fail(*args, **kwargs):
        raise AssertionError("legacy cache miss must not call HTTP in Phase 0")

    monkeypatch.setitem(sys.modules, "requests", type("Requests", (), {"post": fail})())

    with pytest.raises(AssertionError, match="must not call HTTP"):
        rerank.rerank("unused", query, documents, model, tmp_path)
    assert not cache_path.exists()
    after = {
        path.relative_to(repository_cache): path.read_bytes()
        for path in repository_cache.rglob("*")
        if path.is_file()
    } if repository_cache.exists() else {}
    assert after == before
