"""Derive INSTANTIATES and INHERITS rows from SCIP + AST call sites."""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any

from .calls import enclosing, scip_call_sites
from .nodes import name_of as parent_name_of
from .positions import LineNumber, ScipCol, ScipPosition


def ranges(occ: Any) -> ScipPosition:
    """Convert a SCIP occurrence range to a 1-based ``(line, col)`` pair."""
    r = list(occ.range)
    return LineNumber(r[0] + 1), ScipCol(r[1])


def enrich_rows(
    index: Any, root: Path, classes: set[tuple[str, int]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Derive INSTANTIATES/INHERITS/external-base rows from a SCIP index."""
    defs: dict[str, tuple[str, int]] = {}
    for doc in index.documents:
        for occ in doc.occurrences:
            if occ.symbol_roles & 1:
                line, _ = ranges(occ)
                defs[occ.symbol] = (doc.relative_path, line)

    rows: list[dict[str, Any]] = []
    for doc in index.documents:
        path = root / doc.relative_path
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            tree = ast.parse(text)
        except (OSError, SyntaxError):
            continue
        lines = text.splitlines()
        enc = doc.position_encoding
        owner = enclosing(tree, lines, enc)
        sites = scip_call_sites(tree, lines, enc)
        for occ in doc.occurrences:
            if occ.symbol_roles & 1:
                continue
            line, col = ranges(occ)
            if (line, col) not in sites:
                continue
            resolved = owner(line, col)
            if resolved is None:
                continue
            caller = resolved[1]
            target = defs.get(occ.symbol)
            if target is None:
                continue
            rel, target_line = target
            class_path = (root / rel).as_posix()
            if (class_path, target_line) not in classes:
                continue
            rows.append(
                {
                    "caller_path": path.as_posix(),
                    "caller_line": caller,
                    "class_path": class_path,
                    "class_line": target_line,
                    "call_line": line,
                }
            )

    inherits: list[dict[str, Any]] = []
    external_bases: list[dict[str, Any]] = []
    for doc in index.documents:
        for sym in doc.symbols:
            base = defs.get(sym.symbol)
            if base is None:
                continue
            child_path = (root / base[0]).as_posix()
            if (child_path, base[1]) not in classes:
                continue
            for rel in sym.relationships:
                if not rel.is_implementation:
                    continue
                parent = defs.get(rel.symbol)
                parent_path = (root / parent[0]).as_posix() if parent else None
                if (
                    parent is not None
                    and parent_path is not None
                    and (parent_path, parent[1]) in classes
                ):
                    inherits.append(
                        {
                            "child_path": child_path,
                            "child_line": base[1],
                            "parent_path": parent_path,
                            "parent_line": parent[1],
                        }
                    )
                else:
                    external_bases.append(
                        {
                            "child_path": child_path,
                            "child_line": base[1],
                            "parent_name": parent_name_of(rel.symbol),
                        }
                    )

    return rows, inherits, external_bases


__all__ = ["enrich_rows", "ranges"]
