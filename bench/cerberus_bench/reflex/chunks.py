"""Write cAST chunks into the graph as Chunk nodes, then link them to functions.

Uses the bench's own CastChunker (bench/cerberus_bench/chunking.py) so the graph
carries exactly the chunks the retrieval experiments use. CHUNK_OF is span
overlap against Function.end_line, so ``spans`` must have run first.

    python -m cerberus_bench.reflex.chunks --root bench --write
"""

from __future__ import annotations

import argparse
import os

from typing import Any, ReadOnly, TypedDict

from ._neo4j import open_driver, single_int
from .ports.cypher.session import GraphDriver
from .helpers.sources import iter_python_files, read_python_source
from ..chunking import CastChunker
from ..models import SourceFile
from .paths import REPO

LINK = """
MATCH (c:Chunk), (f:Function)
WHERE c.path = f.path AND c.start_line <= f.end_line AND f.line_number <= c.end_line
WITH c, f,
     (CASE WHEN c.end_line < f.end_line THEN c.end_line ELSE f.end_line END)
   - (CASE WHEN c.start_line > f.line_number THEN c.start_line ELSE f.line_number END) + 1
     AS overlap
WHERE overlap > 0
MERGE (c)-[r:CHUNK_OF]->(f) SET r.overlap_lines = overlap
RETURN count(r) AS links
"""

# `purity` is coverage, not single-function purity: a line counts once no
# matter how many Function spans cover it. Nested definitions (a method inside
# a class, a closure inside a function) overlap, so summing per-edge
# overlap_lines double-counts — the union of clipped line intervals is the
# only correct aggregate. Computed in Python by `score_coverage` below.


class ChunkWriteRow(TypedDict):
    """UNWIND row for chunk creation (the ``rows`` write parameter)."""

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
    """Total distinct lines covered by ``intervals`` (inclusive, 1-based).

    Args:
        intervals: ``(start, end)`` line pairs, possibly overlapping or
            unsorted; empty or inverted pairs contribute nothing.

    Returns:
        Count of distinct covered lines.
    """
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
    """Compute ``function_lines``/``purity`` per chunk from CHUNK_OF spans.

    Each edge contributes the intersection of the chunk's line range with the
    function's ``[line_number, end_line]`` range; the per-chunk score is the
    union of those intersections divided by the chunk's line count.

    Args:
        chunks: Dicts with ``path``, ``index``, ``start``, ``end``.
        edges: Dicts with ``path``, ``index`` (chunk key) and ``fl``, ``fe``
            (function first/last lines).

    Returns:
        One dict per chunk with ``path``, ``index``, ``function_lines``,
        ``purity``.
    """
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


def main(argv: list[str] | None = None, *, graph_driver: Any = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="bench")
    ap.add_argument("--budget", type=int, default=800)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    root = REPO / args.root
    chunker = CastChunker(budget=args.budget)

    rows: list[ChunkWriteRow] = []
    files = 0
    paths = set()
    for path in iter_python_files(root):
        text = read_python_source(path)
        src = SourceFile(
            path=path.as_posix(),
            text=text,
            line_count=text.count("\n") + 1,
            language="python",
        )
        chunks = chunker.chunk(src)
        files += 1
        paths.add(path.as_posix())
        for i, c in enumerate(chunks):
            rows.append(
                {
                    "path": path.as_posix(),
                    "index": i,
                    "start": c.start_line,
                    "end": c.end_line,
                    "variant": c.variant,
                    "text": c.text,
                }
            )

    print(f"files {files}  chunks {len(rows)}")
    if not args.write:
        return 0

    with open_driver(graph_driver) as d:
        with d.session(database="neo4j") as s:
            known = {
                r["path"]
                for r in s.run(
                    "MATCH (f:File) WHERE f.path STARTS WITH $p RETURN f.path AS path",
                    p=root.as_posix() + "/",
                )
            }
            on_disk = paths
            skipped = sorted(on_disk - known)
            if skipped:
                print(
                    f"WARNING {len(skipped)} files have no File node and are not chunked:"
                )
                for p in skipped[:10]:
                    print("  ", p)
            total = 0
            for i in range(0, len(rows), 500):
                batch = rows[i : i + 500]
                total += single_int(
                    s.run(
                        """
                    UNWIND $rows AS row
                    MATCH (f:File {path: row.path})
                    MERGE (c:Chunk {path: row.path, chunk_index: row.index})
                      SET c.start_line = row.start, c.end_line = row.end,
                          c.variant = row.variant, c.text = row.text,
                          c.relative_path = substring(row.path, size($root) + 1)
                    MERGE (f)-[:CONTAINS]->(c)
                    RETURN count(c) AS n
                """,
                        rows=batch,
                        root=root.as_posix(),
                    )
                )
            print("chunks written:", total)

            # Reconcile chunk keys: MERGE upserts ordinals 0..n but never removes
            # the tail, so a file rechunked from 8 chunks to 2 would leave chunks
            # 2-7 in the graph — still embeddable and retrievable with stale text.
            # Delete this root's Chunk nodes absent from this run, scoped to files
            # actually rechunked (``paths``) so an unreadable file keeps its chunks.
            fresh_keys = {f"{r['path']}#{r['index']}" for r in rows}
            s.run(
                """
                MATCH (c:Chunk)
                WHERE c.path STARTS WITH $root
                  AND c.path IN $files
                  AND NOT (c.path + '#' + toString(c.chunk_index)) IN $keys
                DETACH DELETE c
                """,
                root=root.as_posix() + "/",
                files=sorted(paths),
                keys=sorted(fresh_keys),
            ).consume()

            # CHUNK_OF is span overlap, so it has to be recomputed after the spans
            # change. Linking here rather than in a separate pass keeps the chunk and
            # its function attribution in one step, which is what context depends on.
            # Delete this root's prior links first — MERGE alone would keep edges
            # for spans that no longer overlap.
            s.run(
                """
                MATCH (c:Chunk)-[r:CHUNK_OF]->()
                WHERE c.path STARTS WITH $root
                DELETE r
                """,
                root=root.as_posix() + "/",
            ).consume()
            links = single_int(s.run(LINK), key="links")

            # Coverage is a union of clipped spans, not a sum of per-edge overlaps:
            # nested definitions would otherwise be counted twice. Fetch the
            # chunk spans and CHUNK_OF endpoints, score in Python, write back.
            chunk_rows: list[ChunkSpanRow] = [
                {
                    "path": r["path"],
                    "index": r["index"],
                    "start": r["start"],
                    "end": r["end"],
                }
                for r in s.run(
                    """
                    MATCH (c:Chunk)
                    RETURN c.path AS path, c.chunk_index AS index,
                           c.start_line AS start, c.end_line AS end
                    """
                )
            ]
            edge_rows: list[ChunkEdgeRow] = [
                {
                    "path": r["path"],
                    "index": r["index"],
                    "fl": r["fl"],
                    "fe": r["fe"],
                }
                for r in s.run(
                    """
                    MATCH (c:Chunk)-[:CHUNK_OF]->(f:Function)
                    RETURN c.path AS path, c.chunk_index AS index,
                           f.line_number AS fl, f.end_line AS fe
                    """
                )
            ]
            scored = score_coverage(chunk_rows, edge_rows)
            for i in range(0, len(scored), 500):
                s.run(
                    """
                    UNWIND $rows AS row
                    MATCH (c:Chunk {path: row.path, chunk_index: row.index})
                    SET c.function_lines = row.function_lines,
                        c.purity = row.purity,
                        c.budget_unit = 'non_whitespace_chars'
                    """,
                    rows=scored[i : i + 500],
                ).consume()
            avg_purity = (
                sum(r["purity"] for r in scored) / len(scored) if scored else 0.0
            )
            print(
                f"CHUNK_OF {links}  chunks {len(scored)}  "
                f"purity {round(avg_purity * 100)}%"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
