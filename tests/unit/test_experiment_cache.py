"""Tests for the content-addressed experiment cache."""

from __future__ import annotations

import array
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))

import experiment_cache as cache


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(cache, "DEFAULT_PATH", tmp_path / "cache.sqlite")
    return cache.connect()


def test_embedding_roundtrip(store) -> None:
    vector = array.array("f", [0.1, 0.2, 0.3])
    cache.put_embedding("text", "model", "document", 3, vector, context="ctx:0", conn=store)

    got = cache.get_embedding("text", "model", "document", 3, context="ctx:0", conn=store)

    assert got is not None
    assert list(got) == pytest.approx([0.1, 0.2, 0.3])


def test_context_and_position_change_the_key(store) -> None:
    vector = array.array("f", [0.5])
    cache.put_embedding("text", "model", "document", 1, vector, context="doc:0", conn=store)

    assert cache.get_embedding("text", "model", "document", 1, context="doc:1", conn=store) is None
    assert cache.key_hash("text", "model", "document", 1, "doc:0") != cache.key_hash(
        "text", "model", "document", 1, "doc:1"
    )


def test_model_and_dimensions_change_the_key() -> None:
    assert cache.key_hash("t", "a", "query", 1024) != cache.key_hash("t", "b", "query", 1024)
    assert cache.key_hash("t", "a", "query", 1024) != cache.key_hash("t", "a", "query", 2048)


def test_generation_and_judgment_roundtrip(tmp_path, monkeypatch, store) -> None:
    monkeypatch.setattr(cache, "DEFAULT_PATH", tmp_path / "cache.sqlite")

    cache.put_generation("q", "context", "gpt-6-luna", {"answer": "a"})
    assert cache.get_generation("q", "context", "gpt-6-luna") == {"answer": "a"}
    assert cache.get_generation("q", "other", "gpt-6-luna") is None

    cache.put_judgment("claim", {"1": "passage"}, "pplx-decider-v1.3", {"label": "supported"})
    assert cache.get_judgment("claim", {"1": "passage"}, "pplx-decider-v1.3") == {
        "label": "supported"
    }


def test_prune_keeps_newest_embeddings(tmp_path, monkeypatch, store) -> None:
    monkeypatch.setattr(cache, "DEFAULT_PATH", tmp_path / "cache.sqlite")
    for index in range(3):
        cache.put_embedding(
            f"text-{index}", "model", "document", 1, array.array("f", [index]), conn=store
        )

    cache.prune(keep_embeddings=1)

    assert cache.stats()["embeddings"] == 1
