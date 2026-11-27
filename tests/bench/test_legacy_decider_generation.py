"""Offline compatibility checks for Decider and generation helper contracts."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURE = ROOT / "tests" / "fixtures" / "legacy" / "decider-generation.json"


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


def test_decider_jsonl_scores_load_with_legacy_fields_and_reconstruct_order(tmp_path: Path):
    decider = _load_script("eval_decider_rerank.py")
    fixture = _fixture()
    score_path = tmp_path / "scores.jsonl"
    score_path.write_text(
        "".join(json.dumps(row) + "\n" for row in fixture["score_rows"]),
        encoding="utf-8",
    )

    scores = decider.load_scores(score_path)

    assert scores == {
        (0, 0): (0.21, 23),
        (0, 1): (0.91, 24),
        (0, 2): (0.91, 25),
    }
    assert decider.rerank_orders(fixture["cosine_orders"], scores, 3) == [
        [1, 2, 0, 3]
    ]


def test_decider_run_digest_is_stable_and_candidate_order_sensitive():
    decider = _load_script("eval_decider_rerank.py")
    fixture = _fixture()
    kwargs = {
        "candidate_orders": fixture["cosine_orders"],
        "arm": "pplx",
        "variant": "structured",
        "topk": 3,
        "stride": 20,
        "budget": 1400,
        "naive_overlap": 0,
    }

    first = decider.run_digest(fixture["corpus"], fixture["queries"], **kwargs)
    second = decider.run_digest(fixture["corpus"], fixture["queries"], **kwargs)
    changed = decider.run_digest(
        fixture["corpus"], fixture["queries"], **{**kwargs, "candidate_orders": [[1, 0, 2, 3]]}
    )

    assert first == second
    assert len(first) == 12
    assert changed != first


def test_generation_symbol_and_citation_contracts_are_structured_and_inclusive():
    generation = _load_script("eval_generation.py")
    fixture = _fixture()

    coverage = generation.symbol_coverage(
        fixture["symbols"], fixture["context"], fixture["page"]
    )
    assert coverage == fixture["expected_symbol_coverage"]
    assert {row["status"] for row in coverage} == {
        "covered",
        "bad_synthesis",
        "missing_context",
    }

    valid, total = generation.groundedness(
        ROOT / "tests" / "fixtures" / "legacy", fixture["citation_text"]
    )
    assert [valid, total] == [2, 3]


def test_generation_reranker_falls_back_without_provider_calls():
    generation = _load_script("eval_generation.py")
    fixture = _fixture()

    class FailingReranker:
        last_call_ok = True

        def reorder(self, query, documents):
            raise AssertionError("reranker provider boundary was used")

    kept, used = generation.apply_rerank(
        "query", fixture["chunks"], fixture["cosine_order"], FailingReranker(), keep=2
    )

    assert [chunk["id"] for chunk in kept] == ["a", "b"]
    assert used is False

    kept, used = generation.apply_rerank(
        "query", fixture["chunks"], fixture["cosine_order"], None, keep=2
    )
    assert [chunk["id"] for chunk in kept] == ["a", "b"]
    assert used is False


def test_offline_helpers_do_not_cross_provider_or_network_boundaries(monkeypatch):
    decider = _load_script("eval_decider_rerank.py")
    packed = _load_script("eval_decider_packed.py")
    generation = _load_script("eval_generation.py")
    fixture = _fixture()

    def forbidden(*args, **kwargs):
        raise AssertionError("provider or network boundary was used")

    monkeypatch.setattr(decider.requests.Session, "post", forbidden)
    monkeypatch.setattr(packed.requests.Session, "post", forbidden)
    monkeypatch.setattr(generation, "generate", forbidden)

    assert decider.rerank_orders(fixture["cosine_orders"], {(0, 1): (0.9, 1)}, 3)
    assert packed.orders_from_scores(
        fixture["cosine_orders"], {(0, 1): 0.9, (0, 0): 0.2}, 3
    ) == [[1, 0, 2, 3]]
    assert generation.assemble_context(fixture["chunks"], 100)[0]
    assert generation.model_cache_suffix("voyage-context-4") == ""
    assert generation.model_cache_suffix("offline-test-model") == "-offline-test-model"
