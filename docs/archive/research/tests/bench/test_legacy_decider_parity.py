"""Offline parity tests for the legacy Decider entry points."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load_script(name: str):
    path = ROOT / "scripts" / name
    spec = importlib.util.spec_from_file_location(f"parity_{name[:-3]}", path)
    if spec is None or spec.loader is None:
        raise AssertionError(f"could not load legacy script {path}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_rerank_scores_use_package_compatibility_reader(monkeypatch, tmp_path):
    decider = _load_script("eval_decider_rerank.py")
    score_path = tmp_path / "scores.jsonl"
    score_path.write_text(
        json.dumps({"q": 0, "idx": 1, "score": 0.75, "tokens": 9}) + "\n",
        encoding="utf-8",
    )
    expected = {(0, 1): (0.75, 9)}
    calls: list[Path] = []

    def read_scores(source):
        calls.append(Path(source))
        return expected

    monkeypatch.setattr(decider, "read_decider_jsonl", read_scores)

    assert decider.load_scores(score_path) == expected
    assert calls == [score_path]


def test_packed_pointwise_scores_preserve_legacy_shape_through_reader(
    monkeypatch, tmp_path
):
    packed = _load_script("eval_decider_packed.py")
    score_path = tmp_path / "scores.jsonl"
    score_path.write_text(
        json.dumps({"q": 0, "idx": 1, "score": 0.75, "tokens": 9}) + "\n",
        encoding="utf-8",
    )
    calls: list[Path] = []

    def read_scores(source):
        calls.append(Path(source))
        return {(0, 1): (0.75, 9)}

    monkeypatch.setattr(packed, "read_decider_jsonl", read_scores)

    assert packed.load_scores(score_path) == {(0, 1): (0.75, 9)}
    assert calls == [score_path]


def test_offline_cache_miss_is_explicit_and_does_not_use_network(monkeypatch, tmp_path):
    decider = _load_script("eval_decider_rerank.py")
    packed = _load_script("eval_decider_packed.py")

    def forbidden(*args, **kwargs):
        raise AssertionError("offline cache miss must not use network")

    monkeypatch.setattr(decider.requests.Session, "post", forbidden)
    monkeypatch.setattr(packed.requests.Session, "post", forbidden)

    with pytest.raises(SystemExit, match="missing cached scores"):
        decider.require_cached_scores(tmp_path / "missing.jsonl", packed=False)
    with pytest.raises(SystemExit, match="missing cached packed scores"):
        packed.require_cached_scores(tmp_path / "missing.jsonl", packed=True)

    assert list(tmp_path.rglob("*")) == []
