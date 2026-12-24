from cerberus_bench.evaluators import PurityEvaluator, PurityRunMetadata
from cerberus_bench.models import Chunk, CodeSpan, MetricResult, Query, RankedResult


def _chunk(file: str, start: int, end: int, text: str) -> Chunk:
    return Chunk(text=text, file=file, start_line=start, end_line=end, variant="test")


def _query() -> Query:
    return Query(
        id="q1",
        text="where is alpha",
        target=CodeSpan(file="src/lib.rs", start_line=2, end_line=3),
    )


def test_purity_evaluator_separates_unconditional_top_k_from_first_hit_metrics() -> None:
    query = _query()
    ranked = {
        "q1": (
            RankedResult(query_id="q1", chunk=_chunk("src/lib.rs", 1, 4, "a b c d"), score=0.9, rank=1),
            RankedResult(query_id="q1", chunk=_chunk("src/other.rs", 1, 2, "noise here"), score=0.8, rank=2),
        )
    }

    result, metadata = PurityEvaluator(k_values=(2,)).evaluate([query], ranked)

    assert isinstance(result, MetricResult)
    assert result.per_query["q1"] == {
        "line_purity@2": 1 / 3,
        "token_purity@2": 1 / 3,
        "spill_rate@2": 1.0,
        "coverage@2": 1.0,
        "hit_line_purity@2": 0.5,
        "hit_token_purity@2": 0.5,
        "hit_spill@2": 1.0,
    }
    assert result.metrics == result.per_query["q1"]
    assert metadata == PurityRunMetadata(evaluator="purity", query_count=1, k_values=(2,))


def test_purity_coverage_unions_target_lines_and_first_hit_is_rank_ordered() -> None:
    query = _query()
    ranked = {
        "q1": (
            RankedResult(query_id="q1", chunk=_chunk("src/lib.rs", 3, 4, "late hit"), score=0.9, rank=1),
            RankedResult(query_id="q1", chunk=_chunk("src/lib.rs", 1, 2, "early hit"), score=0.8, rank=2),
        )
    }

    result, _ = PurityEvaluator(k_values=(2,)).evaluate([query], ranked)

    values = result.per_query["q1"]
    assert values["coverage@2"] == 1.0
    assert values["hit_line_purity@2"] == 0.5
    assert values["hit_token_purity@2"] == 0.5


def test_purity_uses_whitespace_tokens_and_zeroes_conditional_metrics_without_a_hit() -> None:
    query = _query()
    ranked = {
        "q1": (
            RankedResult(query_id="q1", chunk=_chunk("src/other.rs", 1, 1, "one   two\nthree"), score=0.9, rank=1),
        )
    }

    result, _ = PurityEvaluator(k_values=(1,)).evaluate([query], ranked)

    assert result.per_query["q1"] == {
        "line_purity@1": 0.0,
        "token_purity@1": 0.0,
        "spill_rate@1": 1.0,
        "coverage@1": 0.0,
        "hit_line_purity@1": 0.0,
        "hit_token_purity@1": 0.0,
        "hit_spill@1": 0.0,
    }


def test_purity_evaluator_is_offline_and_supports_a_custom_tokenizer() -> None:
    query = _query()
    ranked = {
        "q1": (
            RankedResult(query_id="q1", chunk=_chunk("src/lib.rs", 2, 3, "alpha beta"), score=0.9, rank=1),
        )
    }

    def _pipe_split(text: str) -> list[str]:
        return text.split("|")

    result, _ = PurityEvaluator(k_values=(1,), tokenizer=_pipe_split).evaluate([query], ranked)

    assert result.metrics["token_purity@1"] == 1.0
