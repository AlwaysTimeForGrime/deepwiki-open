"""Chunk coverage helpers and typed row contracts for DeriveChunks."""

from __future__ import annotations

from typing import ReadOnly, TypedDict


class ChunkWriteRow(TypedDict):
    """Chunk record produced before graph application."""

    path: ReadOnly[str]
    index: ReadOnly[int]
    start: ReadOnly[int]
    end: ReadOnly[int]
    variant: ReadOnly[str]
    text: ReadOnly[str]


class ChunkSpanRow(TypedDict):
    """Chunk span row consumed by :func:`score_coverage`."""

    path: ReadOnly[str]
    index: ReadOnly[int]
    start: ReadOnly[int]
    end: ReadOnly[int]


class ChunkEdgeRow(TypedDict):
    """CHUNK_OF endpoint row: chunk key plus function line range."""

    path: ReadOnly[str]
    index: ReadOnly[int]
    fl: ReadOnly[int]
    fe: ReadOnly[int | None]


class ChunkScoreRow(TypedDict):
    """Output row of :func:`score_coverage`, written back to Chunk nodes."""

    path: ReadOnly[str]
    index: ReadOnly[int]
    function_lines: ReadOnly[int]
    purity: ReadOnly[float]


def union_lines(intervals: list[tuple[int, int]]) -> int:
    """Total distinct lines covered by ``intervals`` (inclusive, 1-based)."""
    total = 0
    cur_start = cur_end = 0
    open_interval = False
    for start, end in sorted(intervals):
        if end < start:
            continue
        if not open_interval or start > cur_end + 1:
            if open_interval:
                total += cur_end - cur_start + 1
            cur_start, cur_end = start, end
            open_interval = True
        else:
            cur_end = max(cur_end, end)
    if open_interval:
        total += cur_end - cur_start + 1
    return total


def score_coverage(
    chunks: list[ChunkSpanRow], edges: list[ChunkEdgeRow]
) -> list[ChunkScoreRow]:
    """Compute ``function_lines``/``purity`` per chunk from CHUNK_OF spans."""
    by_chunk: dict[tuple[str, int], list[tuple[int, int]]] = {}
    chunk_lines: dict[tuple[str, int], int] = {}
    for c in chunks:
        key = (c["path"], c["index"])
        chunk_lines[key] = c["end"] - c["start"] + 1
        by_chunk.setdefault(key, [])
    spans: dict[tuple[str, int], tuple[int, int]] = {
        (c["path"], c["index"]): (c["start"], c["end"]) for c in chunks
    }
    for e in edges:
        key = (e["path"], e["index"])
        if key not in spans:
            continue
        cs, ce = spans[key]
        fend = e["fe"] or e["fl"]
        lo, hi = max(cs, e["fl"]), min(ce, fend)
        if lo <= hi:
            by_chunk[key].append((lo, hi))
    out: list[ChunkScoreRow] = []
    for key, lines in chunk_lines.items():
        covered = union_lines(by_chunk[key])
        out.append(
            {
                "path": key[0],
                "index": key[1],
                "function_lines": covered,
                "purity": covered / lines if lines else 0.0,
            }
        )
    return out


__all__ = [
    "ChunkEdgeRow",
    "ChunkScoreRow",
    "ChunkSpanRow",
    "ChunkWriteRow",
    "score_coverage",
    "union_lines",
]
