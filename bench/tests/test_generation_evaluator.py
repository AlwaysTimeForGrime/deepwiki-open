from cerberus_bench.evaluators.generation import (
    GenerationEvaluator,
    cited_symbol_coverage,
    extract_citations,
    unsupported_citation_count,
)
from cerberus_bench.models import MetricResult


def test_extracts_citations_and_scores_presence_and_validity_against_plain_records() -> None:
    answer = "Uses `Widget` ([src/lib.rs:2-3]) and helper ([src/lib.rs:99])."
    citations = (
        {"file": "src/lib.rs", "start": 2, "end": 3},
        {"file": "src/lib.rs", "start": 4, "end": 6},
    )

    assert extract_citations(answer) == (
        {"file": "src/lib.rs", "start": 2, "end": 3},
        {"file": "src/lib.rs", "start": 99, "end": 99},
    )
    result = GenerationEvaluator().evaluate(
        answer,
        expected_symbols=({"name": "NoSymbol"},),
        expected_citations=citations,
        cached_context={"src/lib.rs": {"line_count": 10}},
    )

    assert result.per_query["generation"] == {
        "citation_presence": 1.0,
        "citation_validity": 0.5,
        "unsupported_citations": 1.0,
        "cited_symbol_coverage": 0.0,
    }


def test_evaluation_reuses_one_shot_context_for_citations_and_symbols() -> None:
    result = GenerationEvaluator().evaluate(
        "Widget is defined at src/lib.rs:1",
        expected_symbols=({"name": "Widget"},),
        expected_citations=({"file": "src/lib.rs", "start": 1, "end": 1},),
        cached_context=iter(
            ({"file": "src/lib.rs", "start": 1, "end": 1, "text": "struct Widget;"},)
        ),
    )

    assert result.metrics == {
        "citation_presence": 1.0,
        "citation_validity": 1.0,
        "unsupported_citations": 0.0,
        "cited_symbol_coverage": 1.0,
    }


def test_cited_symbol_coverage_requires_symbol_in_context_and_answer() -> None:
    symbols = (
        {"name": "Widget"},
        {"name": "MissingFromContext"},
        {"name": "ContextOnly"},
    )
    coverage = cited_symbol_coverage(
        "Widget is described here.",
        "pub struct Widget; fn ContextOnly() {}",
        symbols,
    )

    assert coverage == {
        "covered": 1,
        "expected": 3,
        "coverage": 1 / 3,
        "context_only": 1,
        "missing_context": 1,
    }


def test_unsupported_citations_counts_only_citations_outside_cached_context() -> None:
    answer = "[src/lib.rs:2-3] [src/other.rs:1] [src/lib.rs:20]"
    context = {
        "src/lib.rs": {"line_count": 10},
        "src/other.rs": {"line_count": 1},
    }

    assert unsupported_citation_count(answer, context) == 1


def test_generation_aggregate_metrics_are_stable_and_empty_inputs_are_defined() -> None:
    evaluator = GenerationEvaluator()
    empty_context: dict[str, object] = {}
    rows = [
        {
            "answer": "Widget [src/lib.rs:2]",
            "expected_symbols": [{"name": "Widget"}],
            "expected_citations": [{"file": "src/lib.rs", "start": 2, "end": 2}],
            "cached_context": {"src/lib.rs": {"line_count": 2, "text": "pub struct Widget;"}},
        },
        {
            "answer": "No evidence.",
            "expected_symbols": [{"name": "Other"}],
            "expected_citations": [{"file": "src/other.rs", "start": 1, "end": 1}],
            "cached_context": empty_context,
        },
    ]

    result = evaluator.evaluate_many(rows)

    assert isinstance(result, MetricResult)
    assert result.metrics == {
        "citation_presence": 0.5,
        "citation_validity": 0.5,
        "unsupported_citations": 0.0,
        "cited_symbol_coverage": 0.5,
    }
    assert result.per_query == {
        "0": {
            "citation_presence": 1.0,
            "citation_validity": 1.0,
            "unsupported_citations": 0.0,
            "cited_symbol_coverage": 1.0,
        },
        "1": {
            "citation_presence": 0.0,
            "citation_validity": 0.0,
            "unsupported_citations": 0.0,
            "cited_symbol_coverage": 0.0,
        },
    }
    assert evaluator.evaluate_many([]) == MetricResult(metrics={}, per_query={})
