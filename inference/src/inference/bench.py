"""Faithful port of ``rerank-bench.ps1``.

Same contract: the same flags, the same ``POST /tokenize`` and
``POST /v1/rerank`` calls, the same output lines. It measures the transport and
the server, nothing else.

Timings are client-side wall clock around each HTTP call: ``ttf doc`` is the
first group to return, ``total rtt`` the last, and ``runs`` lists the per-run
totals.

    uv run --project inference rerank-bench --tokens 160 --group-size 20
"""

from __future__ import annotations

import argparse
import asyncio
import glob
import statistics
import sys
import time
from collections.abc import Iterable
from pathlib import Path

import httpx

REPO = Path(__file__).resolve().parents[3]
DEFAULT_SOURCE = str(REPO / "bench" / "cerberus_bench" / "reflex" / "*.py")


async def token_count(client: httpx.AsyncClient, base: str, text: str) -> int:
    response = await client.post(
        f"{base}/tokenize", json={"content": text, "add_special": False}
    )
    response.raise_for_status()
    return len(response.json()["tokens"])


async def trim_document(
    client: httpx.AsyncClient, base: str, text: str, tokens: int
) -> str:
    if tokens <= 0:
        return text

    count = await token_count(client, base, text)
    if count <= tokens:
        return text

    cut = max(1, int(len(text) * tokens / count))
    while cut > 1:
        piece = text[:cut]
        if await token_count(client, base, piece) <= tokens:
            return piece
        cut = int(cut * 0.95)
    return text[:1]


async def split_document(
    client: httpx.AsyncClient, base: str, text: str, max_tokens: int, margin: int
) -> list[str]:
    limit = max_tokens - margin
    parts: list[str] = []
    rest = text

    while rest:
        count = await token_count(client, base, rest)
        if count <= limit:
            parts.append(rest)
            break

        cut = max(1, int(len(rest) * limit / count))
        while cut > 1:
            piece = rest[:cut]
            if await token_count(client, base, piece) <= limit:
                break
            cut = int(cut * 0.95)
        piece = rest[:cut]
        parts.append(piece)
        rest = rest[cut:]

    return parts


def group(documents: list[str], size: int) -> list[list[str]]:
    return [documents[i : i + size] for i in range(0, len(documents), size)]


async def send_group(client: httpx.AsyncClient, url: str, query: str, docs: Iterable[str]) -> None:
    response = await client.post(
        url, json={"model": "reranker", "query": query, "documents": list(docs)}
    )
    response.raise_for_status()


async def timed_group(
    client: httpx.AsyncClient, url: str, query: str, docs: list[str], origin: float
) -> float:
    await send_group(client, url, query, docs)
    return (time.perf_counter() - origin) * 1000


def percentile(sorted_values: list[float], fraction: float) -> float:
    index = min(len(sorted_values) - 1, int(round(fraction * (len(sorted_values) - 1))))
    return sorted_values[index]


async def run(args: argparse.Namespace) -> int:
    async with httpx.AsyncClient(timeout=600.0) as client:
        documents: list[str] = []
        tokens_per_doc: list[int] = []

        for path in sorted(glob.glob(args.source)):
            if len(documents) >= args.docs:
                break
            text = Path(path).read_text(encoding="utf-8", errors="replace")
            trimmed = await trim_document(client, args.base, text, args.tokens)
            for part in await split_document(
                client, args.base, trimmed, args.max_tokens, args.margin
            ):
                if len(documents) >= args.docs:
                    break
                documents.append(part)
                tokens_per_doc.append(await token_count(client, args.base, part))

        groups = group(documents, args.group_size)

        for _ in range(args.warmup):
            await send_group(client, args.url, args.query, groups[0])

        firsts: list[float] = []
        lasts: list[float] = []

        for _ in range(args.runs):
            origin = time.perf_counter()
            timings = await asyncio.gather(
                *(
                    timed_group(client, args.url, args.query, docs, origin)
                    for docs in groups
                )
            )
            firsts.append(min(timings))
            lasts.append(max(timings))

    firsts.sort()
    lasts.sort()
    average = statistics.fmean(tokens_per_doc) if tokens_per_doc else 0.0
    total_tokens = sum(tokens_per_doc)

    print(f"{'docs':<10}{len(documents)}")
    print(
        f"{'content':<10}{total_tokens:,} tokens "
        f"({average:,.0f}/doc avg, {max(tokens_per_doc, default=0):,}/doc max)"
    )
    print(f"{'padded':<10}{len(documents) * args.width:,} tokens ({args.width} width)")
    print(f"{'groups':<10}{len(groups)} of {args.group_size}")
    print(
        f"{'ttf doc':<10}min {firsts[0]:,.0f}  p50 {firsts[len(firsts) // 2]:,.0f}  "
        f"max {firsts[-1]:,.0f} ms"
    )
    print(
        f"{'total rtt':<10}min {lasts[0]:,.0f}  p50 {lasts[len(lasts) // 2]:,.0f}  "
        f"max {lasts[-1]:,.0f} ms"
    )
    print(f"{'runs':<10}" + " ".join(f"{value:,.0f}" for value in lasts))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://192.168.1.5:8080/v1/rerank")
    parser.add_argument("--base", default="http://192.168.1.5:8080")
    parser.add_argument("--query", default="Where is the chunk pooling computed?")
    parser.add_argument("--docs", type=int, default=20)
    parser.add_argument("--tokens", type=int, default=0)
    parser.add_argument("--max-tokens", type=int, default=8192)
    parser.add_argument("--margin", type=int, default=128)
    parser.add_argument("--group-size", type=int, default=1)
    parser.add_argument(
        "--width",
        type=int,
        default=192,
        help="server RERANK_WIDTH: padded sequence length the GPU computes",
    )
    parser.add_argument("--runs", type=int, default=30)
    parser.add_argument("--warmup", type=int, default=5)
    parser.add_argument("--source", default=DEFAULT_SOURCE)
    args = parser.parse_args(argv)

    return asyncio.run(run(args))


if __name__ == "__main__":
    sys.exit(main())
