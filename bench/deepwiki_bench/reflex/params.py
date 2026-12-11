"""Store method parameter names and arity so OVERRIDES can be matched on shape.

python fill_params.py --root bench --write
"""

from __future__ import annotations

import argparse
import ast
import os
from pathlib import Path

from neo4j import GraphDatabase

from .paths import REPO


def rows_for(root: Path) -> list[dict]:
    rows = []
    for path in sorted(root.rglob("*.py")):
        if any(p in {".venv", "__pycache__", "_build"} for p in path.parts):
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            names = [a.arg for a in node.args.args]
            if names and names[0] in ("self", "cls"):
                names = names[1:]
            rows.append(
                {
                    "path": path.as_posix(),
                    "line": node.lineno,
                    "params": names,
                    "arity": len(names),
                }
            )
    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="bench")
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    rows = rows_for(REPO / args.root)
    print(f"functions with params: {len(rows)}")
    if not args.write:
        return 0
    driver = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with driver.session(database="neo4j") as s:
        total = 0
        for i in range(0, len(rows), 1000):
            total += s.run(
                """
                UNWIND $rows AS row
                MATCH (f:Function {path: row.path, line_number: row.line})
                SET f.params = row.params, f.arity = row.arity
                RETURN count(f) AS n
            """,
                rows=rows[i : i + 1000],
            ).single()["n"]
        print("updated:", total)
    driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
