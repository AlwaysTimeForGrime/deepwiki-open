from cerberus_bench.metrics import (
    evaluate_ranked_results,
    evaluate_ranked_results_with_first_line,
    first_line_hit,
    strict_hit,
)
from cerberus_bench.models import Chunk, CodeSpan, Query, RankedResult
from cerberus_bench.ranking import order_by_score


def _chunk(file: str, start: int, end: int) -> Chunk:
    return Chunk(text="code", file=file, start_line=start, end_line=end, variant="test")


def test_order_by_score_is_descending_and_stable_on_ties() -> None:
    results = order_by_score([("a", 0.5), ("b", 0.9), ("c", 0.9)])

    assert results == [("b", 0.9), ("c", 0.9), ("a", 0.5)]


def test_hit_predicates_use_inclusive_source_spans() -> None:
    query = Query(
        id="q1",
        text="where is alpha",
        target=CodeSpan(file="src/lib.rs", start_line=4, end_line=6),
    )
    chunk = _chunk("src/lib.rs", 6, 8)

    assert strict_hit(chunk, query)
    assert first_line_hit(_chunk("src/lib.rs", 4, 4), query)
    assert not first_line_hit(_chunk("src/lib.rs", 3, 3), query)


def test_evaluate_ranked_results_returns_recall_and_mrr() -> None:
    query = Query(
        id="q1",
        text="where is alpha",
        target=CodeSpan(file="src/lib.rs", start_line=4, end_line=6),
    )
    ranked = [
        RankedResult(query_id="q1", chunk=_chunk("src/other.rs", 1, 2), score=0.9, rank=1),
        RankedResult(query_id="q1", chunk=_chunk("src/lib.rs", 4, 6), score=0.8, rank=2),
    ]

    result = evaluate_ranked_results([query], {"q1": ranked}, k_values=(1, 2))

    assert result.metrics["recall@1"] == 0.0
    assert result.metrics["recall@2"] == 1.0
    assert result.metrics["mrr"] == 0.5


def test_evaluate_ranked_results_with_first_line_handles_empty_queries() -> None:
    result = evaluate_ranked_results_with_first_line((), ())

    assert result.metrics == {}
    assert result.per_query == {}
