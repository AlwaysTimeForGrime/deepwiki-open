"""Resolve direct File->File import edges from Python ASTs."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from .paths import module_of
from .sources import is_def_node, parse_python_ast


def _package_attrs(path: Path) -> tuple[set[str], bool] | None:
    """Top-level bound names of a package ``__init__.py``."""
    if path.name != "__init__.py":
        return None
    tree = parse_python_ast(path)
    if tree is None:
        return set(), False
    names: set[str] = set()
    has_star = False
    for node in tree.body:
        if is_def_node(node):
            names.add(node.name)
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    names.add(target.id)
                else:
                    for elt in getattr(target, "elts", []):
                        if isinstance(elt, ast.Name):
                            names.add(elt.id)
        elif isinstance(node, ast.AnnAssign):
            if isinstance(node.target, ast.Name):
                names.add(node.target.id)
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                if alias.name == "*":
                    has_star = True
                else:
                    names.add(alias.asname or alias.name.split(".")[0])
    return names, has_star


def find_import_edges(root: Path, files: list[Path]) -> list[dict[str, Any]]:
    """Resolve direct imports to ``[{src, dst}]`` absolute posix path rows."""
    by_module = {module_of(p, root): p for p in files}
    attrs_cache: dict[str, tuple[set[str], bool] | None] = {}

    def package_attrs(module: str) -> tuple[set[str], bool] | None:
        if module not in attrs_cache:
            init = by_module.get(module)
            attrs_cache[module] = (
                _package_attrs(init) if init is not None else None
            )
        return attrs_cache[module]

    rows: list[dict[str, Any]] = []
    for path in files:
        tree = parse_python_ast(path)
        if tree is None:
            continue
        package = module_of(path, root)
        if path.name != "__init__.py":
            package = package.rsplit(".", 1)[0]
        found: set[str] = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    found.add(alias.name)
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    parts = package.split(".") if package else []
                    keep = len(parts) - (node.level - 1)
                    prefix = ".".join(parts[: max(keep, 0)])
                    base = f"{prefix}.{base}" if base else prefix
                if base:
                    found.add(base)
                attrs = package_attrs(base)
                for alias in node.names:
                    if alias.name == "*":
                        continue
                    dotted = f"{base}.{alias.name}" if base else alias.name
                    if dotted in by_module and not (
                        attrs is not None
                        and not attrs[1]
                        and alias.name in attrs[0]
                    ):
                        found.add(dotted)
        for module in found:
            target = by_module.get(module)
            if target is None:
                continue
            rows.append({"src": path.as_posix(), "dst": target.as_posix()})

    return rows


__all__ = ["find_import_edges"]
