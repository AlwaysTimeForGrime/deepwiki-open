from cerberus_bench.evaluators import RetrievalEvaluator, RetrievalRunMetadata
from cerberus_bench.models import Chunk, CodeSpan, MetricResult, Query, RankedResult


def _chunk(file: str, start: int, end: int) -> Chunk:
    return Chunk(text="code", file=file, start_line=start, end_line=end, variant="test")


def test_retrieval_evaluator_scores_existing_ranked_results_and_reports_run_metadata() -> None:
    query = Query(
        id="q1",
        text="where is alpha",
        target=CodeSpan(file="src/lib.rs", start_line=4, end_line=6),
    )
    ranked = {
        "q1": (
            RankedResult(query_id="q1", chunk=_chunk("src/other.rs", 1, 2), score=0.9, rank=1),
            RankedResult(query_id="q1", chunk=_chunk("src/lib.rs", 4, 6), score=0.8, rank=2),
        )
    }

    metrics, metadata = RetrievalEvaluator(k_values=(1, 2)).evaluate([query], ranked)

    assert isinstance(metrics, MetricResult)
    assert metrics.metrics == {"recall@1": 0.0, "recall@2": 1.0, "mrr": 0.5}
    assert metadata == RetrievalRunMetadata(
        evaluator="retrieval",
        query_count=1,
        k_values=(1, 2),
    )


def test_retrieval_evaluator_is_offline_and_does_not_need_a_provider() -> None:
    query = Query(
        id="q1",
        text="where is alpha",
        target=CodeSpan(file="src/lib.rs", start_line=1, end_line=1),
    )

    metrics, metadata = RetrievalEvaluator(k_values=(1,)).evaluate([query], {})

    assert metrics.metrics == {"recall@1": 0.0, "mrr": 0.0}
    assert metadata.evaluator == "retrieval"
    assert metadata.query_count == 1
