from __future__ import annotations

import json

import pytest

from deepwiki_bench.evaluators import PurityEvaluator, RetrievalEvaluator
from deepwiki_bench.legacy import (
    OfflineOnlyError,
    Decider,
    evaluate_decider,
    evaluate_purity,
    evaluate_retrieval,
    evaluate_rerank,
    manifest_entry,
    wrapper_metadata,
)
from deepwiki_bench.models import Chunk, CodeSpan, Query, RankedResult


def _query() -> Query:
    return Query(id="q1", text="alpha", target=CodeSpan(file="a.rs", start_line=2, end_line=2))


def _ranked() -> dict[str, tuple[RankedResult, ...]]:
    return {
        "q1": (
            RankedResult(
                query_id="q1",
                chunk=Chunk(text="alpha", file="a.rs", start_line=2, end_line=2, variant="cached"),
                score=1.0,
                rank=1,
            ),
        )
    }


def test_retrieval_and_purity_wrappers_delegate_with_literal_k_values():
    queries = [_query()]
    ranked = _ranked()

    retrieval_result, retrieval_metadata = evaluate_retrieval(queries, ranked, k_values=(2,))
    purity_result, purity_metadata = evaluate_purity(queries, ranked, k_values=(2,))

    expected_retrieval, expected_retrieval_metadata = RetrievalEvaluator(k_values=(2,)).evaluate(queries, ranked)
    expected_purity, expected_purity_metadata = PurityEvaluator(k_values=(2,)).evaluate(queries, ranked)
    assert retrieval_result == expected_retrieval
    assert retrieval_metadata == expected_retrieval_metadata
    assert purity_result == expected_purity
    assert purity_metadata == expected_purity_metadata


def test_rerank_wrapper_is_offline_only_and_accepts_cached_ranked_results():
    result, metadata = evaluate_rerank([_query()], _ranked(), k_values=(1,))
    assert result.metrics["recall@1"] == 1.0
    assert metadata.evaluator == "retrieval"

    with pytest.raises(OfflineOnlyError, match="rerank"):
        evaluate_rerank([_query()])


def test_decider_wrapper_reads_cached_artifact_and_rejects_live_scoring():
    artifact = '{"q": 0, "idx": 1, "score": 0.5, "tokens": 3}\n'
    assert evaluate_decider(artifact) == {(0, 1): (0.5, 3)}

    with pytest.raises(OfflineOnlyError, match="Decider"):
        Decider().score("query", ["candidate"])


def test_manifest_lookup_and_metadata_are_deterministic_and_literal():
    entry = manifest_entry("eval_retrieval.py")
    assert entry["script"] == "scripts/eval_retrieval.py"
    assert entry["cli"]["options"][0]["default"] == 20
    assert wrapper_metadata("eval_retrieval.py") == wrapper_metadata("eval_retrieval.py")
    assert wrapper_metadata("eval_retrieval.py").entry_point == "eval_retrieval.py"


def test_manifest_lookup_rejects_unknown_entry_point():
    with pytest.raises(KeyError):
        manifest_entry("not-a-legacy-entry.py")
