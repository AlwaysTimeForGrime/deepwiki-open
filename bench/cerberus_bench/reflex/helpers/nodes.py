"""Extract graph node rows and file maps from a decoded SCIP index."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from ..model.scip.index import ScipIndex, ScipOccurrence

KIND_LABELS = {
    "Function": "Function",
    "Class": "Class",
    "Variable": "Variable",
}


def label_of(symbol: str) -> str | None:
    """Classify a SCIP symbol string into a node label or ``None``."""
    if symbol.endswith("#"):
        return "Class"
    if symbol.endswith("()."):
        return "Function"
    if re.search(r"\.\(\$?[^)]*\)$", symbol):
        return None
    if symbol.endswith("."):
        return "Variable"
    return None


def name_of(symbol: str) -> str:
    """Extract a human-readable name from a SCIP symbol string."""
    s = symbol.rstrip(".#")
    s = re.sub(r"\([0-9a-fA-F]{4,}\)\.?$", "", s)
    s = re.sub(r"\.\(\$?[^)]*\)", "", s)
    s = re.sub(r"\((?:\+\d+)?\)\.?$", "", s)
    parts = re.split(r"[/#]", s)
    name = parts[-1] if parts else symbol
    name = re.sub(r"^`([^`]+)`$", r"\1", name)
    if ")." in name:
        name = name.rsplit(").", 1)[1]
    return name or symbol


def occ_range(occ: ScipOccurrence) -> tuple[int, int, int]:
    """Convert a SCIP occurrence range into 1-based ``(line, col, end_line)``."""
    r = list(occ.range)
    if len(r) == 3:
        return (r[0] + 1, r[1], r[0] + 1)
    return (r[0] + 1, r[1], r[2] + 1)


def extract_nodes(index: ScipIndex, root: Path) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Extract node rows and the file map from a parsed SCIP index."""
    rows: list[dict[str, Any]] = []
    files: dict[str, str] = {}
    seen: dict[tuple[str, str, str, int], int] = {}
    for doc in index.documents:
        rel = doc.relative_path
        path = (root / rel).as_posix()
        files[path] = rel
        for occ in doc.occurrences:
            if not (occ.symbol_roles & 1):
                continue
            label = label_of(occ.symbol)
            if label is None:
                continue
            line, _, end = occ_range(occ)
            name = name_of(occ.symbol)
            key = (label, name, path, line)
            seen[key] = seen.get(key, -1) + 1
            rows.append(
                {
                    "label": label,
                    "name": name,
                    "path": path,
                    "line": line,
                    "end_line": end,
                    "occ": seen[key],
                    "symbol": occ.symbol,
                }
            )
    return rows, files


__all__ = ["KIND_LABELS", "extract_nodes", "label_of", "name_of", "occ_range"]
