#!/usr/bin/env python
"""Preflight cost quotes for eval runs.

Prices are per million tokens unless noted, recorded as of PRICING_AS_OF.
Unknown models raise instead of guessing.

    python scripts/cost.py --provider perplexity --model pplx-decider-v1.3 \
        --requests 10000 --input-tokens 4910000

    python scripts/cost.py --list
"""

from __future__ import annotations

import argparse
import json
import math
from collections.abc import Callable
from dataclasses import asdict, dataclass

PRICING_AS_OF = "2026-11-26"
TOKEN_MARGIN = 0.10


class UnknownModelError(KeyError):
    """No recorded price for this provider/model."""


class BudgetExceeded(RuntimeError):
    """The upper-bound estimate is over the caller's budget."""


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


def _p(
    provider: str,
    model: str,
    input_per_million: float,
    *,
    output_per_million: float = 0.0,
    per_request: float = 0.0,
    qps: float | None = None,
    source: str = "",
    notes: str = "",
) -> tuple[tuple[str, str], Price]:
    return (
        (provider, model),
        Price(
            provider=provider,
            model=model,
            input_per_million=input_per_million,
            output_per_million=output_per_million,
            per_request=per_request,
            qps=qps,
            source=source,
            notes=notes,
        ),
    )


PRICING: dict[tuple[str, str], Price] = dict(
    [
        _p(
            "perplexity",
            "pplx-decider-v1.3",
            0.02,
            qps=10.0,
            source="https://docs.perplexity.ai/docs/getting-started/pricing",
            notes="Decisions API; output free; no per-request fee.",
        ),
        _p(
            "perplexity",
            "pplx-decider-flash-v1.3",
            0.01,
            qps=10.0,
            source="https://docs.perplexity.ai/docs/getting-started/pricing",
            notes="Decisions API; output free; no per-request fee.",
        ),
        _p(
            "perplexity",
            "pplx-embed-v2-context-0.6b",
            0.02,
            source="https://docs.perplexity.ai/docs/getting-started/pricing",
            notes="Embeddings API; input tokens only.",
        ),
        _p(
            "perplexity",
            "pplx-embed-v2-context-9b",
            0.12,
            source="https://docs.perplexity.ai/docs/getting-started/pricing",
            notes="Embeddings API; input tokens only.",
        ),
        _p(
            "voyage",
            "voyage-context-4",
            0.12,
            source="https://docs.voyageai.com/docs/pricing",
            notes="200M free tokens per account.",
        ),
        _p(
            "voyage",
            "voyage-4-large",
            0.12,
            source="https://docs.voyageai.com/docs/pricing",
        ),
        _p(
            "voyage",
            "voyage-4",
            0.06,
            source="https://docs.voyageai.com/docs/pricing",
        ),
        _p(
            "voyage",
            "voyage-4-lite",
            0.02,
            source="https://docs.voyageai.com/docs/pricing",
        ),
        _p(
            "voyage",
            "voyage-code-4",
            0.12,
            source="https://docs.voyageai.com/docs/pricing",
        ),
        _p(
            "voyage",
            "rerank-3",
            0.05,
            source="https://docs.voyageai.com/docs/pricing",
            notes="Bill as query_tokens*docs + sum(doc_tokens); pass that total.",
        ),
        _p(
            "voyage",
            "rerank-3-lite",
            0.02,
            source="https://docs.voyageai.com/docs/pricing",
            notes="Bill as query_tokens*docs + sum(doc_tokens); pass that total.",
        ),
        _p(
            "openai",
            "text-embedding-3-small",
            0.02,
            source="https://developers.openai.com/api/docs/pricing",
            notes="Embeddings API; input tokens only.",
        ),
        _p(
            "openai",
            "text-embedding-3-large",
            0.13,
            source="https://developers.openai.com/api/docs/pricing",
            notes="Embeddings API; input tokens only.",
        ),
        _p(
            "openai",
            "text-embedding-ada-002",
            0.10,
            source="https://developers.openai.com/api/docs/pricing",
            notes="Embeddings API; input tokens only.",
        ),
        _p(
            "local",
            "pplx-embed-v2-context-0.6b",
            0.0,
            source="local GPU",
            notes="API cost $0; wall-clock and VRAM are the constraints.",
        ),
    ]
)


def get_price(provider: str, model: str) -> Price:
    key = (provider.lower(), model)
    try:
        return PRICING[key]
    except KeyError as exc:
        raise UnknownModelError(
            f"no price recorded for {provider}/{model}; add it to scripts/cost.py"
        ) from exc


def estimate_tokens(text: str, chars_per_token: float = 3.6) -> int:
    """Conservative text-token estimate; 3.6 chars/token matches Decider runs."""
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
    if (
        requests < 0
        or input_tokens < 0
        or output_tokens < 0
        or cached_requests < 0
        or cached_input_tokens < 0
    ):
        raise ValueError("request and token counts must be non-negative")
    price = get_price(provider, model)
    return Quote(
        provider=price.provider,
        model=price.model,
        requests=requests,
        cached_requests=cached_requests,
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        price=price,
        cached_input_tokens=cached_input_tokens,
        unit=unit,
    )


def quote_texts(
    provider: str,
    model: str,
    texts: list[str],
    *,
    cached_requests: int = 0,
    output_tokens_per_request: int = 0,
    chars_per_token: float = 3.6,
) -> Quote:
    """Quote new requests from the exact texts that will be sent."""
    return quote(
        provider,
        model,
        requests=len(texts),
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
    """Quote an embedding run split into query and per-variant corpus texts.

    Embedding caches are all-or-nothing per text set, so a set is either fully
    billable or fully cached. Queries are counted once even when several
    variants share them; the second variant reuses the first variant's cache.
    Pass token_estimator to use a provider/tokenizer-specific count.
    """
    price = get_price(provider, model)

    def count(text: str) -> int:
        if token_estimator is not None:
            return token_estimator(text)
        return estimate_tokens(text, chars_per_token)

    query_tokens = sum(count(text) for text in query_texts)
    billable = 0
    cached = 0
    requests = 0
    cached_requests = 0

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

    return Quote(
        provider=price.provider,
        model=price.model,
        requests=requests,
        cached_requests=cached_requests,
        input_tokens=billable,
        output_tokens=0,
        price=price,
        cached_input_tokens=cached,
        unit="texts",
    )


def budget_guard(result: Quote, max_cost: float | None) -> None:
    if max_cost is not None and result.upper_usd > max_cost:
        raise BudgetExceeded(
            f"upper estimate ${result.upper_usd:.4f} exceeds max ${max_cost:.4f}"
        )


def format_quote(result: Quote) -> str:
    lines = [
        f"{result.provider}/{result.model}",
        f"  {result.unit}: {result.requests:,} new + {result.cached_requests:,} cached"
        f" = {result.total_requests:,}",
        f"  tokens:   {result.input_tokens:,} billable + "
        f"{result.cached_input_tokens:,} cached input, "
        f"{result.output_tokens:,} output",
        f"  estimate: ${result.cost_usd:.4f} (upper ${result.upper_usd:.4f} at +10%)",
    ]
    if result.rate_limit_floor_s is not None:
        lines.append(
            f"  rate floor: {result.rate_limit_floor_s:.0f}s at {result.price.qps:g} req/s"
        )
    lines.append(f"  pricing: {PRICING_AS_OF} | {result.price.source}")
    if result.price.notes:
        lines.append(f"  note: {result.price.notes}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider")
    parser.add_argument("--model")
    parser.add_argument("--requests", type=int, default=0)
    parser.add_argument("--input-tokens", type=int, default=0)
    parser.add_argument("--output-tokens", type=int, default=0)
    parser.add_argument("--cached-requests", type=int, default=0)
    parser.add_argument("--max-cost", type=float, default=None)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--list", action="store_true")
    args = parser.parse_args(argv)

    if args.list:
        for (provider, model), price in sorted(PRICING.items()):
            print(
                f"{provider:<11} {model:<34} "
                f"${price.input_per_million:>6.3f}/M input"
                + (f"  qps {price.qps:g}" if price.qps else "")
            )
        return 0

    if not args.provider or not args.model:
        parser.error("--provider and --model are required unless --list is used")

    result = quote(
        args.provider,
        args.model,
        requests=args.requests,
        input_tokens=args.input_tokens,
        output_tokens=args.output_tokens,
        cached_requests=args.cached_requests,
    )
    if args.json:
        payload = asdict(result)
        payload["cost_usd"] = result.cost_usd
        payload["upper_usd"] = result.upper_usd
        payload["rate_limit_floor_s"] = result.rate_limit_floor_s
        payload["pricing_as_of"] = PRICING_AS_OF
        print(json.dumps(payload, indent=2))
    else:
        print(format_quote(result))

    try:
        budget_guard(result, args.max_cost)
    except BudgetExceeded as exc:
        print(f"BUDGET: {exc}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
