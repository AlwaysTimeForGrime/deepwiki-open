"""Reranker behaviour: ordering, fail-open, and configuration."""

from __future__ import annotations

from types import SimpleNamespace

import requests

from api.rag.reranker import VoyageReranker, get_reranker


def doc(text: str) -> SimpleNamespace:
    return SimpleNamespace(text=text)


class FakeResponse:
    status_code = 200
    headers: dict = {}

    def __init__(self, scores: dict[int, float]) -> None:
        self._scores = scores

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {
            "data": [
                {"index": index, "relevance_score": score}
                for index, score in self._scores.items()
            ]
        }


def test_reorder_sorts_by_score_and_keeps_the_tail(monkeypatch) -> None:
    monkeypatch.setattr(
        requests, "post", lambda *a, **k: FakeResponse({0: 0.1, 1: 0.9, 2: 0.4})
    )
    reranker = VoyageReranker(candidates=3, top_n=2, api_key="test")

    order = reranker.reorder("q", [doc("a"), doc("b"), doc("c"), doc("d")])

    assert order == [1, 2, 0, 3]
    assert reranker.last_call_ok is True


def test_failed_reorder_is_marked(monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise requests.ConnectionError("offline")

    monkeypatch.setattr(requests, "post", boom)
    monkeypatch.setattr("api.rag.reranker.time.sleep", lambda _seconds: None)
    reranker = VoyageReranker(api_key="test")

    reranker.reorder("q", [doc("a"), doc("b")])

    assert reranker.last_call_ok is False


def test_reorder_fails_open(monkeypatch) -> None:
    def boom(*args, **kwargs):
        raise requests.ConnectionError("offline")

    monkeypatch.setattr(requests, "post", boom)
    monkeypatch.setattr("api.rag.reranker.time.sleep", lambda _seconds: None)
    reranker = VoyageReranker(candidates=3, top_n=2, api_key="test")

    order = reranker.reorder("q", [doc("a"), doc("b"), doc("c")])

    assert order == [0, 1, 2]


def test_single_document_needs_no_request(monkeypatch) -> None:
    def fail(*args, **kwargs):
        raise AssertionError("should not call the API for one document")

    monkeypatch.setattr(requests, "post", fail)
    reranker = VoyageReranker(api_key="test")

    assert reranker.reorder("q", [doc("only")]) == [0]


def test_disabled_by_default() -> None:
    assert get_reranker() is None


def test_enabled_without_api_key_is_disabled(monkeypatch) -> None:
    monkeypatch.setenv("DEEPWIKI_RERANK_ENABLED", "1")
    monkeypatch.delenv("VOYAGE_API_KEY", raising=False)

    assert get_reranker() is None


def test_enabled_with_api_key_uses_configured_defaults(monkeypatch) -> None:
    monkeypatch.setenv("DEEPWIKI_RERANK_ENABLED", "1")
    monkeypatch.setenv("VOYAGE_API_KEY", "test")

    reranker = get_reranker()

    assert reranker is not None
    assert reranker.model == "rerank-3-lite"
    assert reranker.top_n == 8
