"""Provider-free helpers for deterministic edge verification.

Shared by the legacy ``verify`` writer and the graph-native ``DeriveVerify``
stage: module-name resolution, import-statement collection, and the required
edge-property table.
"""

from __future__ import annotations

import ast
from pathlib import Path

from ..paths import REPO


def module_of(path: Path, root: Path | None = None) -> str:
    """Return the dotted module name for a file path under ``bench/`` or ``api/``.

    The import root is the project directory itself (``bench/`` or ``api/``),
    so module names start below it — ``cerberus_bench_cli.summary``, not
    ``bench.cerberus_bench_cli.summary``. Returns ``""`` for paths outside
    either root.

    Args:
        path: Absolute path to a Python source file.

    Returns:
        Dotted module name with a trailing ``__init__`` segment removed,
        or an empty string if the path is not under a known root.
    """
    rel = None
    roots = (root,) if root is not None else (REPO / "bench", REPO / "api")
    for project in roots:
        try:
            rel = path.relative_to(project)
            break
        except ValueError:
            continue
    if rel is None:
        return ""
    parts = list(rel.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def package_of(path: Path, root: Path | None = None) -> str:
    """Dotted package owning ``path`` for relative-import resolution.

    ``pkg/mod.py`` -> ``"pkg"``; ``pkg/__init__.py`` -> ``"pkg"`` (the
    package itself); top-level ``mod.py`` -> ``""`` — a module is not its
    own package, so ``from . import x`` there names ``x``, not
    ``mod.x``.
    """
    mod = module_of(path, root)
    if path.name == "__init__.py":
        return mod
    return mod.rpartition(".")[0]


def imported_modules(source: str, package: str) -> set[str]:
    """Collect every module name referenced by import statements in ``source``.

    Handles both ``import x`` and ``from x import y`` forms, including
    relative imports resolved against ``package``.

    Args:
        source: Python source text to parse.
        package: Dotted package name of the containing module, used to
            resolve relative (``from .`` / ``from ..``) imports.

    Returns:
        Set of dotted module names imported by the source. Empty set if the
        source fails to parse.
    """
    try:
        # pyrefly: ignore[missing-attribute]
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    found: set[str] = set()
    # pyrefly: ignore[missing-attribute]
    for node in ast.walk(tree):
        # pyrefly: ignore[missing-attribute]
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
        # pyrefly: ignore[missing-attribute]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                # Resolve a relative import: climb ``node.level - 1`` levels
                # above the current package, then append the named module.
                parts = package.split(".") if package else []
                keep = len(parts) - (node.level - 1)
                prefix = ".".join(parts[: max(keep, 0)])
                base = f"{prefix}.{base}" if base else prefix
            if base:
                found.add(base)
            for alias in node.names:
                found.add(f"{base}.{alias.name}" if base else alias.name)
    return found


# Edge properties every writer of that type sets unconditionally. Checked with
# ``IS :: TYPE NOT NULL`` — bare ``IS ::`` passes on null in Neo4j *and* Relate.
REQUIRED_EDGE_PROPS: dict[str, dict[str, str]] = {
    "CHUNK_OF": {"overlap_lines": "INTEGER"},
    "EVAL_TYPE": {"annotation": "STRING", "type_role": "STRING"},
    "IMPORTS": {"source": "STRING"},
    "CALLS": {"line_number": "INTEGER", "call_col": "INTEGER"},
    "CALLS_EXTERNAL": {"line_number": "INTEGER"},
    "REFERENCES": {"line_number": "INTEGER"},
    "REFERENCES_EXTERNAL": {"line_number": "INTEGER"},
}


__all__ = [
    "REQUIRED_EDGE_PROPS",
    "imported_modules",
    "module_of",
    "package_of",
]
