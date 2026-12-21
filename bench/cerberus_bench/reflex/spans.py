"""Fill Function/Class end_line from the Python AST.

The SCIP definition range covers the symbol token, not the body, so every node
arrived with end_line == line_number. python's own AST is the deterministic
source for the span.
"""

from __future__ import annotations

import argparse
import ast
import os

from neo4j import GraphDatabase

from .paths import REPO


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="bench")
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    root = REPO / args.root

    rows = []
    for path in sorted(root.rglob("*.py")):
        if any(p in {".venv", "__pycache__", "_build"} for p in path.parts):
            continue
        try:
            # pyrefly: ignore[missing-attribute]
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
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

    print(f"spans parsed: {len(rows)}")
    if not args.write:
        return 0

    d = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with d.session(database="neo4j") as s:
        total = 0
        for i in range(0, len(rows), 1000):
            # pyrefly: ignore[unsupported-operation]
            total += s.run(
                """
                UNWIND $rows AS row
                MATCH (f) WHERE (f:Function OR f:Class) AND f.path = row.path
                       AND f.line_number = row.line
                SET f.end_line = row.end
                RETURN count(f) AS n
            """,
                rows=rows[i : i + 1000],
            ).single()["n"]
        print("nodes updated:", total)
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
