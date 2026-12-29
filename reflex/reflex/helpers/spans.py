"""Extract Function/Class end_line spans from Python ASTs."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import ReadOnly, TypedDict

from .sources import is_def_node, iter_python_files, parse_python_ast


class SpanRow(TypedDict):
    path: ReadOnly[str]
    line: ReadOnly[int]
    end: ReadOnly[int]


def span_rows(root: Path) -> list[SpanRow]:
    """Compute ``{path, line, end}`` for every def/class under ``root``."""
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


__all__ = ["SpanRow", "span_rows"]
