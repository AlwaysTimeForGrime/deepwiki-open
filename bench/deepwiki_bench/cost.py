"""Deterministic offline cost quotes for benchmark preflight."""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

PRICING_AS_OF = "2026-11-26"
TOKEN_MARGIN = 0.10


class UnknownModelError(KeyError):
    """No recorded price exists for a provider/model pair."""


class BudgetExceeded(RuntimeError):
    """A quote's upper-bound estimate exceeds the configured budget."""


@dataclass(frozen=True)
class Price:
    provider: str
    model: str
    input_per_million: float
    output_per_million: float = 0.0
    per_request: float = 0.0
    qps: float | None = None
    source: str = ""
    notes: str = ""


@dataclass(frozen=True)
class Quote:
    provider: str
    model: str
    requests: int
    cached_requests: int
    input_tokens: int
    output_tokens: int
    price: Price
    cached_input_tokens: int = 0
    unit: str = "requests"

    @property
    def total_requests(self) -> int:
        return self.requests + self.cached_requests

    @property
    def cost_usd(self) -> float:
        return (
            self.requests * self.price.per_request
            + self.input_tokens / 1_000_000 * self.price.input_per_million
            + self.output_tokens / 1_000_000 * self.price.output_per_million
        )

    @property
    def upper_usd(self) -> float:
        return self.cost_usd * (1.0 + TOKEN_MARGIN)

    @property
    def rate_limit_floor_s(self) -> float | None:
        if not self.price.qps:
            return None
        return self.requests / self.price.qps


def _price(
    provider: str,
    model: str,
    input_per_million: float,
    *,
    output_per_million: float = 0.0,
    per_request: float = 0.0,
    qps: float | None = None,
    source: str = "",
    notes: str = "",
) -> Price:
    return Price(provider, model, input_per_million, output_per_million, per_request, qps, source, notes)


PRICING: dict[tuple[str, str], Price] = {
    ("perplexity", "pplx-decider-v1.3"): _price(
        "perplexity", "pplx-decider-v1.3", 0.02, qps=10.0,
        source="offline benchmark pricing", notes="Decisions API; output free.",
    ),
    ("perplexity", "pplx-decider-flash-v1.3"): _price(
        "perplexity", "pplx-decider-flash-v1.3", 0.01, qps=10.0,
        source="offline benchmark pricing", notes="Decisions API; output free.",
    ),
    ("perplexity", "pplx-embed-v2-context-0.6b"): _price(
        "perplexity", "pplx-embed-v2-context-0.6b", 0.02,
        source="offline benchmark pricing", notes="Input tokens only.",
    ),
    ("perplexity", "pplx-embed-v2-context-9b"): _price(
        "perplexity", "pplx-embed-v2-context-9b", 0.12,
        source="offline benchmark pricing", notes="Input tokens only.",
    ),
    ("voyage", "voyage-context-4"): _price("voyage", "voyage-context-4", 0.12, source="offline benchmark pricing"),
    ("voyage", "voyage-4-large"): _price("voyage", "voyage-4-large", 0.12, source="offline benchmark pricing"),
    ("voyage", "voyage-4"): _price("voyage", "voyage-4", 0.06, source="offline benchmark pricing"),
    ("voyage", "voyage-4-lite"): _price("voyage", "voyage-4-lite", 0.02, source="offline benchmark pricing"),
    ("voyage", "voyage-code-4"): _price("voyage", "voyage-code-4", 0.12, source="offline benchmark pricing"),
    ("voyage", "rerank-3"): _price("voyage", "rerank-3", 0.05, source="offline benchmark pricing"),
    ("voyage", "rerank-3-lite"): _price("voyage", "rerank-3-lite", 0.02, source="offline benchmark pricing"),
    ("openai", "text-embedding-3-small"): _price("openai", "text-embedding-3-small", 0.02, source="offline benchmark pricing"),
    ("openai", "text-embedding-3-large"): _price("openai", "text-embedding-3-large", 0.13, source="offline benchmark pricing"),
    ("openai", "text-embedding-ada-002"): _price("openai", "text-embedding-ada-002", 0.10, source="offline benchmark pricing"),
    ("local", "pplx-embed-v2-context-0.6b"): _price(
        "local", "pplx-embed-v2-context-0.6b", 0.0,
        source="offline local pricing", notes="API cost $0.",
    ),
    ("local", "pplx-decider-v1.3"): _price(
        "local", "pplx-decider-v1.3", 0.0,
        source="offline local pricing",
        notes="Local GPU inference; API cost $0.",
    ),
    ("local", "pplx-decider-flash-v1.3"): _price(
        "local", "pplx-decider-flash-v1.3", 0.0,
        source="offline local pricing",
        notes="Local GPU inference; API cost $0.",
    ),
}


def get_price(provider: str, model: str) -> Price:
    candidates = [(provider.lower(), model)]
    if provider.lower() == "voyage-context":
        candidates.append(("voyage", model))
    for key in candidates:
        if key in PRICING:
            return PRICING[key]
    raise UnknownModelError(f"no price recorded for {provider}/{model}")


def estimate_tokens(text: str, chars_per_token: float = 3.6) -> int:
    if not text:
        return 0
    return max(1, math.ceil(len(text) / max(chars_per_token, 0.1)))


def quote(
    provider: str,
    model: str,
    *,
    requests: int,
    input_tokens: int,
    output_tokens: int = 0,
    cached_requests: int = 0,
    cached_input_tokens: int = 0,
    unit: str = "requests",
) -> Quote:
    counts = (requests, input_tokens, output_tokens, cached_requests, cached_input_tokens)
    if any(count < 0 for count in counts):
        raise ValueError("request and token counts must be non-negative")
    price = get_price(provider, model)
    return Quote(price.provider, price.model, requests, cached_requests, input_tokens, output_tokens, price, cached_input_tokens, unit)


def quote_texts(
    provider: str,
    model: str,
    texts: list[str],
    *,
    cached_requests: int = 0,
    output_tokens_per_request: int = 0,
    chars_per_token: float = 3.6,
) -> Quote:
    return quote(
        provider, model, requests=len(texts),
        input_tokens=sum(estimate_tokens(text, chars_per_token) for text in texts),
        output_tokens=len(texts) * output_tokens_per_request,
        cached_requests=cached_requests,
    )


def quote_embedding_units(
    provider: str,
    model: str,
    *,
    query_texts: list[str],
    corpus_texts: dict[str, list[str]],
    query_cached: bool,
    corpus_cached: dict[str, bool],
    chars_per_token: float = 3.6,
    token_estimator: Callable[[str], int] | None = None,
) -> Quote:
    price = get_price(provider, model)
    count = token_estimator or (lambda text: estimate_tokens(text, chars_per_token))
    billable = cached = requests = cached_requests = 0

    query_tokens = sum(count(text) for text in query_texts)
    if query_cached:
        cached += query_tokens
        cached_requests += len(query_texts)
    else:
        billable += query_tokens
        requests += len(query_texts)

    for variant, texts in corpus_texts.items():
        tokens = sum(count(text) for text in texts)
        if corpus_cached.get(variant, False):
            cached += tokens
            cached_requests += len(texts)
        else:
            billable += tokens
            requests += len(texts)

    return Quote(price.provider, price.model, requests, cached_requests, billable, 0, price, cached, "texts")


def budget_guard(result: Quote, max_cost: float | None) -> None:
    if max_cost is not None and result.upper_usd > max_cost:
        raise BudgetExceeded(f"upper estimate ${result.upper_usd:.4f} exceeds max ${max_cost:.4f}")


def format_quote(result: Quote) -> str:
    lines = [
        f"{result.provider}/{result.model}",
        f"  {result.unit}: {result.requests:,} new + {result.cached_requests:,} cached = {result.total_requests:,}",
        f"  tokens:   {result.input_tokens:,} billable + {result.cached_input_tokens:,} cached input, {result.output_tokens:,} output",
        f"  estimate: ${result.cost_usd:.4f} (upper ${result.upper_usd:.4f} at +10%)",
    ]
    if result.rate_limit_floor_s is not None:
        lines.append(f"  rate floor: {result.rate_limit_floor_s:.0f}s at {result.price.qps:g} req/s")
    lines.append(f"  pricing: {PRICING_AS_OF} | {result.price.source}")
    if result.price.notes:
        lines.append(f"  note: {result.price.notes}")
    return "\n".join(lines)
