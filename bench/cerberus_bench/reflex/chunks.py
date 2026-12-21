"""Write cAST chunks into the graph as Chunk nodes, then link them to functions.

Uses the bench's own CastChunker (bench/cerberus_bench/chunking.py) so the graph
carries exactly the chunks the retrieval experiments use. CHUNK_OF is span
overlap against Function.end_line, so ``spans`` must have run first.

    python -m cerberus_bench.reflex.chunks --root bench --write
"""

from __future__ import annotations

import argparse
import os

from neo4j import GraphDatabase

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

# `purity` is coverage, not single-function purity: overlap_lines is summed over
# every CHUNK_OF edge and capped at the chunk's line count, so a chunk tiled by
# two functions still scores 1.0. Renaming the property would break consumers;
# the semantics are documented here and in schema.md.
PURITY = """
MATCH (c:Chunk) OPTIONAL MATCH (c)-[r:CHUNK_OF]->(:Function)
WITH c, (c.end_line - c.start_line + 1) AS lines, coalesce(sum(r.overlap_lines), 0) AS in_fn
WITH c, lines, CASE WHEN in_fn > lines THEN lines ELSE in_fn END AS counted
SET c.function_lines = counted, c.purity = toFloat(counted) / lines,
    c.budget_unit = 'non_whitespace_chars'
RETURN count(c) AS chunks, round(avg(c.purity) * 100) AS purity
"""


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="bench")
    ap.add_argument("--budget", type=int, default=800)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    root = REPO / args.root
    chunker = CastChunker(budget=args.budget)

    rows = []
    files = 0
    paths = set()
    for path in sorted(root.rglob("*.py")):
        if any(p in {".venv", "__pycache__", "_build"} for p in path.parts):
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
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

    d = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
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
            # pyrefly: ignore[unsupported-operation]
            total += s.run(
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
            ).single()["n"]
        print("chunks written:", total)

        # CHUNK_OF is span overlap, so it has to be recomputed after the spans
        # change. Linking here rather than in a separate pass keeps the chunk and
        # its function attribution in one step, which is what context depends on.
        # pyrefly: ignore[unsupported-operation]
        links = s.run(LINK).single()["links"]
        purity = s.run(PURITY).single()
        print(
            # pyrefly: ignore[unsupported-operation]
            f"CHUNK_OF {links}  chunks {purity['chunks']}  purity {purity['purity']}%"
        )
    d.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
