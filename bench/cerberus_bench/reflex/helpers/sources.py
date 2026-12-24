"""Shared Python source discovery, reading, and AST parsing for Reflex."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, TypeIs

SKIP_DIRS: frozenset[str] = frozenset({".venv", "__pycache__", "_build", "data"})


def iter_python_files(
    root: Path,
    *,
    skip_dirs: frozenset[str] = SKIP_DIRS,
    include_tests: bool = True,
) -> list[Path]:
    """Return sorted ``*.py`` files under ``root``, skipping excluded dirs."""
    resolved = root.resolve()
    files: list[Path] = []
    for path in resolved.rglob("*.py"):
        rel = path.relative_to(resolved)
        if any(part in skip_dirs for part in rel.parts):
            continue
        if not include_tests and rel.name.startswith("test_"):
            continue
        files.append(path)

    def _rel_posix(path: Path) -> str:
        return path.relative_to(resolved).as_posix()

    files.sort(key=_rel_posix)
    return files


def read_python_source(path: Path) -> str:
    """Read a Python source file as UTF-8 with replacement on invalid bytes."""
    return path.read_text(encoding="utf-8", errors="replace")


def parse_python_ast(
    path: Path,
    *,
    diagnostics: list[str] | None = None,
) -> ast.Module | None:
    """Parse ``path`` into an ``ast.Module``, recording any IO/syntax error."""
    try:
        source = read_python_source(path)
        return ast.parse(source, filename=str(path))
    except (OSError, SyntaxError, ValueError) as exc:
        if diagnostics is not None:
            diagnostics.append(f"{path}: {type(exc).__name__}: {exc}")
        return None


FN_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef)
DEF_TYPES = (*FN_TYPES, ast.ClassDef)

type FnNode = ast.FunctionDef | ast.AsyncFunctionDef
type DefNode = FnNode | ast.ClassDef


def is_fn_node(node: ast.AST) -> TypeIs[FnNode]:
    """Return whether ``node`` is a function or async function definition."""
    return isinstance(node, FN_TYPES)


def is_def_node(node: ast.AST) -> TypeIs[DefNode]:
    """Return whether ``node`` is a class, function, or async function definition."""
    return isinstance(node, DEF_TYPES)


def signature_of(node: FnNode) -> str:
    """Return a ``name(args) -> return`` signature string for a function node.

    Args:
        node: An ``ast.FunctionDef`` or ``ast.AsyncFunctionDef`` node.

    Returns:
        The unparsed signature, including the return annotation when present.
    """
    args = ast.unparse(node.args)
    returns = (
        f" -> {ast.unparse(node.returns)}" if getattr(node, "returns", None) else ""
    )
    return f"{node.name}({args}){returns}"


def collect_signatures(root: Path) -> list[dict[str, Any]]:
    """Walk ``root`` for Python files and extract every function signature.

    Files under virtualenvs, ``__pycache__``, or ``_build`` directories are
    skipped, as are files that fail to parse. Docstrings are truncated to
    500 characters.

    Args:
        root: Directory tree to scan for ``*.py`` files.

    Returns:
        A list of row dicts with ``path``, ``line``, ``signature``, and
        ``docstring`` keys, one per function or async function definition.
    """
    rows = []
    for path in iter_python_files(root):
        tree = parse_python_ast(path)
        if tree is None:
            continue
        for node in ast.walk(tree):
            if is_fn_node(node):
                rows.append(
                    {
                        "path": path.as_posix(),
                        "line": node.lineno,
                        "signature": signature_of(node),
                        "docstring": (ast.get_docstring(node) or "")[:500],
                    }
                )
    return rows
