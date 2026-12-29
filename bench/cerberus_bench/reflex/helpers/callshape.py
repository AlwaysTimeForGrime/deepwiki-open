"""AST call-shape extraction for DeriveCallShapes."""

from __future__ import annotations

import ast
from collections.abc import Sequence
from pathlib import Path
from typing import ReadOnly, TypedDict

from .positions import AstPosition, callee_token_pos
from .sources import is_fn_node, iter_python_files, parse_python_ast


def receiver_kind(func: ast.expr) -> str:
    """Classify the receiver expression of a call's func node."""
    if isinstance(func, ast.Attribute):
        inner = func.value
        if isinstance(inner, ast.Name):
            return "attribute:name"
        if isinstance(inner, ast.Attribute):
            return "attribute:attribute"
        if isinstance(inner, ast.Call):
            return "attribute:call"
        if isinstance(inner, ast.Subscript):
            return "attribute:subscript"
        return "attribute:other"
    if isinstance(func, ast.Name):
        return "name"
    if isinstance(func, ast.Subscript):
        return "subscript"
    if isinstance(func, ast.Call):
        return "call"
    return type(func).__name__.lower()


class CallShape(TypedDict):
    arg_count: ReadOnly[int]
    kw_count: ReadOnly[int]
    kw_names: ReadOnly[Sequence[str]]
    star_args: ReadOnly[bool]
    receiver_kind: ReadOnly[str]


class ShapeRow(CallShape):
    path: ReadOnly[str]
    caller_line: ReadOnly[int]
    call_line: ReadOnly[int]
    call_col: ReadOnly[int]


def call_shapes(tree: ast.AST) -> dict[AstPosition, CallShape]:
    """Map ``(line, callee-column)`` to call-shape facts for one file."""
    shapes: dict[AstPosition, CallShape] = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        key = callee_token_pos(func)
        if key is None:
            continue
        star = any(isinstance(a, ast.Starred) for a in node.args) or any(
            kw.arg is None for kw in node.keywords
        )
        shapes[key] = {
            "arg_count": len(node.args),
            "kw_count": len(node.keywords),
            "kw_names": sorted(kw.arg for kw in node.keywords if kw.arg),
            "star_args": star,
            "receiver_kind": receiver_kind(func),
        }
    return shapes


def shape_rows(root: Path) -> list[ShapeRow]:
    """Compute call-shape rows for every Python file under ``root``."""
    rows: list[ShapeRow] = []
    for py in iter_python_files(root):
        tree = parse_python_ast(py)
        if tree is None:
            continue
        spans: dict[int, int] = {}
        for node in ast.walk(tree):
            if is_fn_node(node):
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
                    "call_col": col,
                    "arg_count": shape["arg_count"],
                    "kw_count": shape["kw_count"],
                    "kw_names": shape["kw_names"],
                    "star_args": shape["star_args"],
                    "receiver_kind": shape["receiver_kind"],
                }
            )
    return rows


__all__ = ["CallShape", "ShapeRow", "call_shapes", "receiver_kind", "shape_rows"]
