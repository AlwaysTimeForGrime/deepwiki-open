import pytest

from scripts.cost import (
    BudgetExceeded,
    UnknownModelError,
    budget_guard,
    estimate_tokens,
    format_quote,
    get_price,
    quote,
    quote_embedding_units,
    quote_texts,
)


def test_decider_cost_is_input_only() -> None:
    result = quote(
        "perplexity",
        "pplx-decider-v1.3",
        requests=1_000,
        input_tokens=1_000_000,
    )
    assert result.cost_usd == pytest.approx(0.02)
    assert result.output_tokens == 0


def test_flash_costs_half() -> None:
    result = quote(
        "perplexity",
        "pplx-decider-flash-v1.3",
        requests=1_000,
        input_tokens=1_000_000,
    )
    assert result.cost_usd == pytest.approx(0.01)


def test_cached_requests_are_not_billed() -> None:
    result = quote(
        "perplexity",
        "pplx-decider-v1.3",
        requests=100,
        input_tokens=100_000,
        cached_requests=900,
    )
    assert result.total_requests == 1_000
    assert result.cost_usd == pytest.approx(0.002)


def test_unknown_model_raises() -> None:
    with pytest.raises(UnknownModelError):
        get_price("perplexity", "missing-model")


def test_budget_guard_uses_upper_bound() -> None:
    result = quote(
        "perplexity",
        "pplx-decider-v1.3",
        requests=100,
        input_tokens=1_000_000,
    )
    assert result.upper_usd == pytest.approx(0.022)
    with pytest.raises(BudgetExceeded):
        budget_guard(result, 0.021)
    budget_guard(result, 0.03)


def test_estimate_tokens_is_exact_for_known_ratio() -> None:
    assert estimate_tokens("") == 0
    assert estimate_tokens("a" * 360, chars_per_token=3.6) == 100
    assert estimate_tokens("abcd") >= 1


def test_quote_texts_counts_new_requests_only() -> None:
    result = quote_texts(
        "perplexity",
        "pplx-decider-v1.3",
        ["a" * 360, "b" * 360],
        cached_requests=8,
        output_tokens_per_request=1,
    )
    assert result.requests == 2
    assert result.cached_requests == 8
    assert result.input_tokens == 200
    assert result.output_tokens == 2
    assert result.cost_usd == pytest.approx(200 / 1_000_000 * 0.02)


def test_format_quote_includes_model_cost_and_date() -> None:
    result = quote(
        "perplexity",
        "pplx-decider-v1.3",
        requests=1_000,
        input_tokens=1_000_000,
    )
    text = format_quote(result)
    assert "pplx-decider-v1.3" in text
    assert "$0.0200" in text
    assert "2026-11-26" in text


def test_rate_limit_floor_for_decider() -> None:
    result = quote(
        "perplexity",
        "pplx-decider-v1.3",
        requests=5_000,
        input_tokens=1,
    )
    assert result.rate_limit_floor_s == pytest.approx(500.0)


def test_local_model_is_free() -> None:
    result = quote(
        "local",
        "pplx-embed-v2-context-0.6b",
        requests=1,
        input_tokens=1_000_000,
    )
    assert result.cost_usd == 0.0


def test_voyage_context_cost() -> None:
    result = quote(
        "voyage",
        "voyage-context-4",
        requests=1,
        input_tokens=1_000_000,
    )
    assert result.cost_usd == pytest.approx(0.12)


def test_openai_small_cost() -> None:
    result = quote(
        "openai",
        "text-embedding-3-small",
        requests=1,
        input_tokens=1_000_000,
    )
    assert result.cost_usd == pytest.approx(0.02)


def test_quote_embedding_units_counts_query_once_and_cached_corpus() -> None:
    result = quote_embedding_units(
        "voyage",
        "voyage-context-4",
        query_texts=["q" * 36],
        corpus_texts={"naive": ["a" * 360, "b" * 360], "structured": ["c" * 360]},
        query_cached=False,
        corpus_cached={"naive": False, "structured": True},
    )
    assert result.requests == 3
    assert result.cached_requests == 1
    assert result.input_tokens == 210
    assert result.cached_input_tokens == 100
    assert result.cost_usd == pytest.approx(210 / 1_000_000 * 0.12)


def test_quote_embedding_units_all_cached_is_free() -> None:
    result = quote_embedding_units(
        "voyage",
        "voyage-context-4",
        query_texts=["q" * 36],
        corpus_texts={"naive": ["a" * 360]},
        query_cached=True,
        corpus_cached={"naive": True},
    )
    assert result.requests == 0
    assert result.cached_requests == 2
    assert result.input_tokens == 0
    assert result.cached_input_tokens == 110
    assert result.cost_usd == 0.0


def test_quote_embedding_units_accepts_token_estimator() -> None:
    result = quote_embedding_units(
        "voyage",
        "voyage-context-4",
        query_texts=["abcdefghij"],
        corpus_texts={"naive": ["abcdefghij"]},
        query_cached=False,
        corpus_cached={"naive": False},
        token_estimator=lambda text: 7,
    )
    assert result.input_tokens == 14
    assert result.requests == 2


def test_format_quote_shows_cached_input() -> None:
    result = quote_embedding_units(
        "voyage",
        "voyage-context-4",
        query_texts=["q" * 36],
        corpus_texts={"naive": ["a" * 360]},
        query_cached=True,
        corpus_cached={"naive": True},
    )
    text = format_quote(result)
    assert "cached input" in text
