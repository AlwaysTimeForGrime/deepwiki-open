"""Fill Function/Class end_line from the Python AST.

The SCIP definition range covers the symbol token, not the body, so every node
arrived with end_line == line_number. Python's own AST is the deterministic
source for the span.
"""

from __future__ import annotations

import argparse
import ast
import os
from pathlib import Path
from typing import Any

from neo4j import GraphDatabase

from .paths import REPO

# Matches Function/Class nodes by (path, line_number) and stamps end_line.
SPAN_UPDATE = """
UNWIND $rows AS row
MATCH (f) WHERE (f:Function OR f:Class) AND f.path = row.path
       AND f.line_number = row.line
SET f.end_line = row.end
RETURN count(f) AS n
"""


def span_rows(root: Path) -> list[dict[str, Any]]:
    """Compute ``{path, line, end}`` for every def/class under ``root``.

    Pure AST walk — no database access — shared by the CLI writer and the
    graph-view stage.
    """
    rows: list[dict[str, Any]] = []
    for path in sorted(root.rglob("*.py")):
        # Skip virtualenvs, caches, and generated build output.
        if any(p in {".venv", "__pycache__", "_build", "data"} for p in path.parts):
            continue
        try:
            # pyrefly: ignore[missing-attribute]
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            # Files that cannot be parsed simply contribute no spans.
            continue
        # pyrefly: ignore[missing-attribute]
        for node in ast.walk(tree):
            # pyrefly: ignore[missing-attribute]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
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

    if args.db:
        from .relate_session import connect

        d = connect(args.db)
    else:
        d = GraphDatabase.driver(
            os.environ["NEO4J_URI"],
            auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
        )
    with d.session(database="neo4j") as s:
        # Match nodes by (path, line_number) and stamp the computed end_line.
        total = 0
        for i in range(0, len(rows), 1000):
            # pyrefly: ignore[unsupported-operation]
            total += s.run(
                SPAN_UPDATE,
                rows=rows[i : i + 1000],
            ).single()["n"]
        print("nodes updated:", total)
        # Sanity check: a function spanning a single line is suspicious.
        # pyrefly: ignore[unsupported-operation]
        bad = s.run("""
            MATCH (f:Function) WHERE f.end_line <= f.line_number
            RETURN count(f) AS n
        """).single()["n"]
        print("functions still single-line:", bad)
    d.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
