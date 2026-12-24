"""Fill Function/Class end_line from the Python AST.

The SCIP definition range covers the symbol token, not the body, so every node
arrived with end_line == line_number. Python's own AST is the deterministic
source for the span.
"""

from __future__ import annotations

import argparse
import ast
from pathlib import Path
from typing import LiteralString, ReadOnly, TypedDict

from ._neo4j import open_driver, single_int
from .helpers.sources import is_def_node, iter_python_files, parse_python_ast
from .paths import REPO

# Matches Function/Class nodes by (path, line_number) and stamps end_line.
SPAN_UPDATE: LiteralString = """
UNWIND $rows AS row
MATCH (f) WHERE (f:Function OR f:Class) AND f.path = row.path
       AND f.line_number = row.line
SET f.end_line = row.end
RETURN count(f) AS n
"""


class SpanRow(TypedDict):
    path: ReadOnly[str]
    line: ReadOnly[int]
    end: ReadOnly[int]


def span_rows(root: Path) -> list[SpanRow]:
    """Compute ``{path, line, end}`` for every def/class under ``root``.

    Pure AST walk — no database access — shared by the CLI writer and the
    graph-view stage.
    """
    rows: list[SpanRow] = []
    for path in iter_python_files(root):
        tree = parse_python_ast(path)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if is_def_node(node):
                rows.append(
                    {
                        "path": path.as_posix(),
                        "line": node.lineno,
                        "end": getattr(node, "end_lineno", node.lineno) or node.lineno,
                    }
                )
    return rows


def main() -> int:
    """Parse Python ASTs under ``--root`` to compute ``(line, end_line)`` spans
    for every function, async function, and class, then optionally write them
    back to matching Neo4j nodes.

    Returns:
        Process exit code (``0`` on success).
    """
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="bench")
    ap.add_argument("--write", action="store_true")
    ap.add_argument(
        "--db",
        type=Path,
        help="embedded relate .rl target; default is the NEO4J_* driver",
    )
    args = ap.parse_args()
    root = REPO / args.root

    rows = span_rows(root)
    print(f"spans parsed: {len(rows)}")
    if not args.write:
        return 0

    from .adapters.relate.session import connect_relate

    db_driver = connect_relate(args.db) if args.db else None
    try:
        with open_driver(db_driver) as d:
            with d.session(database="neo4j") as s:
                # Match nodes by (path, line_number) and stamp the computed end_line.
                total = 0
                for i in range(0, len(rows), 1000):
                    total += single_int(
                        s.run(
                            SPAN_UPDATE,
                            rows=rows[i : i + 1000],
                        )
                    )
                print("nodes updated:", total)
                # Sanity check: a function spanning a single line is suspicious.
                bad = single_int(
                    s.run("""
                        MATCH (f:Function) WHERE f.end_line <= f.line_number
                        RETURN count(f) AS n
                    """)
                )
                print("functions still single-line:", bad)
    finally:
        if db_driver is not None:
            db_driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
