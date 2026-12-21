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


def positional_params(
    # pyrefly: ignore[missing-attribute]
    node: ast.FunctionDef | ast.AsyncFunctionDef, is_method: bool
) -> list[str]:
    """Parameters the caller supplies, without the implicit receiver.

    The receiver is identified by position and binding, not by name: a method's
    first positional parameter is the instance whatever it is called
    (``self``/``cls`` is a convention, and ``__init_subclass__(subcls)`` is legal
    Python). Static methods and plain functions keep every parameter.

    This matters beyond tidiness: ``OVERRIDES`` matches on arity and parameter
    names, so an unstripped receiver makes an override look like a different
    signature.
    """
    names = [a.arg for a in node.args.args]
    if is_method and names:
        names = names[1:]
    return names


# pyrefly: ignore[missing-attribute]
def method_flags(tree: ast.AST) -> dict[int, bool]:
    """id(FunctionDef) -> whether it is a bound method (not static)."""
    flags: dict[int, bool] = {}
    # pyrefly: ignore[missing-attribute]
    for cls in ast.walk(tree):
        # pyrefly: ignore[missing-attribute]
        if not isinstance(cls, ast.ClassDef):
            continue
        for member in cls.body:
            # pyrefly: ignore[missing-attribute]
            if not isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            static = any(
                # pyrefly: ignore[missing-attribute]
                isinstance(dec, ast.Name) and dec.id == "staticmethod"
                for dec in member.decorator_list
            )
            flags[id(member)] = not static
    return flags


# pyrefly: ignore[implicit-any-type-argument]
def rows_for(root: Path) -> list[dict]:
    rows = []
    for path in sorted(root.rglob("*.py")):
        if any(p in {".venv", "__pycache__", "_build"} for p in path.parts):
            continue
        try:
            # pyrefly: ignore[missing-attribute]
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        methods = method_flags(tree)
        # pyrefly: ignore[missing-attribute]
        for node in ast.walk(tree):
            # pyrefly: ignore[missing-attribute]
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            names = positional_params(node, methods.get(id(node), False))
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
            # pyrefly: ignore[unsupported-operation]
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
