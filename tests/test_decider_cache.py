from __future__ import annotations

from copy import deepcopy

import scripts.eval_decider_rerank as decider


CORPUS = [
    {"file": "src/a.rs", "start": 0, "end": 12, "text": "fn answer() {}"},
    {"file": "src/b.rs", "start": 0, "end": 8, "text": "fn other() {}"},
]
QUERIES = [{"query": "where is answer?", "target": "src/a.rs"}]
CANDIDATES = [[0, 1]]


def digest(**overrides: object) -> str:
    values = {
        "corpus": CORPUS,
        "queries": QUERIES,
        "candidate_orders": CANDIDATES,
        "arm": "pplx",
        "variant": "structured",
        "topk": 2,
        "stride": 20,
        "budget": 1400,
        "naive_overlap": 0,
    }
    values.update(overrides)
    return decider.run_digest(**values)


def test_run_digest_is_stable_for_same_inputs() -> None:
    assert digest() == digest()


def test_run_digest_changes_for_cache_identity_inputs(monkeypatch) -> None:
    assert digest(corpus=deepcopy(CORPUS[:1])) != digest()
    assert digest(queries=[{"query": "different", "target": "src/a.rs"}]) != digest()
    assert digest(topk=1) != digest()
    assert digest(candidate_orders=[[1, 0]]) != digest()

    baseline = digest()
    monkeypatch.setattr(decider, "QUESTION", {"changed": True})
    assert digest() != baseline


def test_structured_digest_ignores_naive_overlap() -> None:
    assert digest(naive_overlap=0) == digest(naive_overlap=100)
    assert digest(variant="naive", naive_overlap=0) != digest(
        variant="naive", naive_overlap=100
    )
