"""Stamp call-shape properties onto existing CALLS/CALLS_EXTERNAL edges.

``calls.py``/``external_scip.py`` record *that* a call happens; this writer
records *how* it was invoked, using only the ast.AST (no new resolution, no
new edges), stamping both ``CALLS`` and ``CALLS_EXTERNAL`` edges.

- ``arg_count``   positional arguments at the call site
- ``kw_count``    keyword arguments
- ``kw_names``    keyword argument names (``**`` unpacking excluded)
- ``star_args``   presence of ``*``/``**`` unpacking
- ``receiver_kind``  ast.AST class of the call's receiver expression
  (``ast.Name`` for ``f()``, ``ast.Attribute`` for ``a.f()``, ``ast.Call`` for
  ``factory()()``, ``ast.Subscript`` for ``registry[k]()`` — the dynamic
  dispatch shapes CPG calls out explicitly)

    python -m cerberus_bench.reflex.callshape --root bench --write
"""

from __future__ import annotations

import argparse
import ast
import os
from pathlib import Path
from typing import Any

from neo4j import GraphDatabase

from .paths import REPO
from .positions import callee_token_pos

ROOT = REPO / "bench"  # overridden by --root


# pyrefly: ignore[missing-attribute]
def receiver_kind(func: ast.expr) -> str:
    """Classify the receiver expression of a call's func node.

    For ``a.b.c()`` the func is an ``ast.Attribute`` whose value is ``a.b``;
    we report the *innermost* receiver shape — ``ast.Attribute`` means method
    call on an object, ``ast.Name`` a bare function, ``ast.Subscript`` a dynamic
    lookup like ``registry[key]()``.

    Args:
        func: The ``ast.expr`` in ``ast.Call.func`` position.

    Returns:
        Short kind string for the edge property.
    """
    # pyrefly: ignore[missing-attribute]
    if isinstance(func, ast.Attribute):
        inner = func.value
        # pyrefly: ignore[missing-attribute]
        if isinstance(inner, ast.Name):
            return "attribute:name"
        # pyrefly: ignore[missing-attribute]
        if isinstance(inner, ast.Attribute):
            return "attribute:attribute"
        # pyrefly: ignore[missing-attribute]
        if isinstance(inner, ast.Call):
            return "attribute:call"
        # pyrefly: ignore[missing-attribute]
        if isinstance(inner, ast.Subscript):
            return "attribute:subscript"
        return "attribute:other"
    # pyrefly: ignore[missing-attribute]
    if isinstance(func, ast.Name):
        return "name"
    # pyrefly: ignore[missing-attribute]
    if isinstance(func, ast.Subscript):
        return "subscript"
    # pyrefly: ignore[missing-attribute]
    if isinstance(func, ast.Call):
        return "call"
    return type(func).__name__.lower()


# pyrefly: ignore[missing-attribute]
def call_shapes(tree: ast.AST) -> dict[tuple[int, int], dict[str, object]]:
    """Map ``(line, callee-column)`` to call-shape facts for one file.

    The column convention matches ``calls.py``: for attribute calls the
    column of the attribute name, otherwise the func node's own column.

    Args:
        tree: Parsed module ast.AST.

    Returns:
        Dict keyed by ``(lineno, col)`` of the callee token.
    """
    shapes: dict[tuple[int, int], dict[str, object]] = {}
    # pyrefly: ignore[missing-attribute]
    for node in ast.walk(tree):
        # pyrefly: ignore[missing-attribute]
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        key = callee_token_pos(func)
        if key is None:
            continue  # subscript/conditional/lambda callable — no CALLS edge
        star = any(
            # pyrefly: ignore[missing-attribute]
            isinstance(a, ast.Starred) for a in node.args
        ) or any(kw.arg is None for kw in node.keywords)
        shapes[key] = {
            "arg_count": len(node.args),
            "kw_count": len(node.keywords),
            "kw_names": sorted(kw.arg for kw in node.keywords if kw.arg),  # pyrefly: ignore[missing-attribute]
            "star_args": star,
            "receiver_kind": receiver_kind(func),
        }
    return shapes


def main(argv: list[str] | None = None, *, graph_driver: Any = None) -> int:
    """Walk the tree, compute call shapes, and stamp them on CALLS edges."""
    global ROOT
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", type=Path, default=None)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    if args.root:
        # pyrefly: ignore[bad-assignment]
        ROOT = args.root if args.root.is_absolute() else REPO / args.root

    # caller def line per source line, same convention as calls.py
    rows = []
    for py in sorted(ROOT.rglob("*.py")):
        if any(p in {".venv", "__pycache__", "_build", "data"} for p in py.parts):
            continue
        try:
            text = py.read_text(encoding="utf-8")
            # pyrefly: ignore[missing-attribute]
            tree = ast.parse(text)
        except (OSError, SyntaxError):
            continue
        spans: dict[int, int] = {}
        # pyrefly: ignore[missing-attribute]
        for node in ast.walk(tree):
            # pyrefly: ignore[missing-attribute]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                end = getattr(node, "end_lineno", node.lineno) or node.lineno
                for line in range(node.lineno, end + 1):
                    spans[line] = node.lineno
        shapes = call_shapes(tree)
        for (line, col), shape in shapes.items():
            caller_line = spans.get(line)
            if caller_line is None:
                continue
            rows.append(
                {
                    "path": py.as_posix(),
                    "caller_line": caller_line,
                    "call_line": line,
                    # AST byte col == SCIP col under the index's UTF-8
                    # position encoding (see positions.py); edges store the
                    # SCIP-side value, which coincides here.
                    "call_col": col,
                    **shape,
                }
            )
    print(f"call sites with shapes: {len(rows)}")
    if not args.write:
        return 0

    d = graph_driver if graph_driver is not None else GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    stamped = 0
    with d.session(database="neo4j") as s:
        for i in range(0, len(rows), 500):
            # pyrefly: ignore[unsupported-operation]
            stamped += s.run(
                """
                UNWIND $rows AS row
                MATCH (f:Function {path: row.path, line_number: row.caller_line})
                MATCH (f)-[r]->()
                WHERE type(r) IN ['CALLS', 'CALLS_EXTERNAL']
                    AND r.line_number = row.call_line AND r.call_col = row.call_col
                SET r.arg_count = row.arg_count, r.kw_count = row.kw_count,
                    r.kw_names = row.kw_names,
                    r.star_args = row.star_args, r.receiver_kind = row.receiver_kind
                RETURN count(r) AS n
            """,
                rows=rows[i : i + 500],
            ).single()["n"]
    print("edges stamped:", stamped)
    if graph_driver is None:
        d.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
