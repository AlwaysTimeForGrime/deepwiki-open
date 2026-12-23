"""Shared Python source discovery, reading, and AST parsing for Reflex."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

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
    files.sort(key=lambda p: p.relative_to(resolved).as_posix())
    return files


def read_python_source(path: Path) -> str:
    """Read a Python source file as UTF-8 with replacement on invalid bytes."""
    return path.read_text(encoding="utf-8", errors="replace")


def parse_python_ast(
    path: Path,
    *,
    diagnostics: list[str] | None = None,
    # pyrefly: ignore[missing-attribute]
) -> ast.Module | None:
    """Parse ``path`` into an ``ast.Module``, recording any IO/syntax error."""
    try:
        source = read_python_source(path)
        # pyrefly: ignore[missing-attribute]
        return ast.parse(source, filename=str(path))
    except (OSError, SyntaxError, ValueError) as exc:
        if diagnostics is not None:
            diagnostics.append(f"{path}: {type(exc).__name__}: {exc}")
        return None


# pyrefly: ignore[missing-attribute]
def signature_of(node: ast.AST) -> str:
    """Return a ``name(args) -> return`` signature string for a function node.

    Args:
        node: An ``ast.FunctionDef`` or ``ast.AsyncFunctionDef`` node.

    Returns:
        The unparsed signature, including the return annotation when present.
    """
    # pyrefly: ignore[missing-attribute]
    args = ast.unparse(node.args)
    returns = (
        # pyrefly: ignore[missing-attribute]
        f" -> {ast.unparse(node.returns)}" if getattr(node, "returns", None) else ""
    )
    # pyrefly: ignore[missing-attribute]
    return f"{node.name}({args}){returns}"


# pyrefly: ignore[implicit-any-type-argument]
def collect_signatures(root: Path) -> list[dict]:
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
        # pyrefly: ignore[missing-attribute]
        for node in ast.walk(tree):
            # pyrefly: ignore[missing-attribute]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                rows.append(
                    {
                        "path": path.as_posix(),
                        "line": node.lineno,
                        "signature": signature_of(node),
                        # pyrefly: ignore[missing-attribute]
                        "docstring": (ast.get_docstring(node) or "")[:500],
                    }
                )
    return rows
