"""Pure AST and SCIP helpers for deriving CALLS edges."""

from __future__ import annotations

import ast
import re
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .indexcheck import canonical_symbol
from .nodes import label_of, name_of
from .positions import (
    AstByteCol,
    AstPosition,
    LineNumber,
    ScipCol,
    ScipPosition,
    ast_pos_to_scip,
    callee_token_pos,
)
from .sources import RelPosixPath, abs_posix, is_fn_node


def ranges(occ: Any) -> tuple[LineNumber, ScipCol, ScipCol]:
    r = list(occ.range)
    end = r[2] if len(r) == 3 else r[3]
    return LineNumber(r[0] + 1), ScipCol(r[1]), ScipCol(end)


def enclosing(
    tree: ast.AST, lines: list[str], enc: int
) -> Callable[[LineNumber, ScipCol], tuple[str, LineNumber] | None]:
    """Return ``owner(line, col) -> (function name, def line) | None``."""
    funcs: list[tuple[ScipPosition, ScipPosition, str, LineNumber]] = []
    shadows: list[tuple[ScipPosition, ScipPosition]] = []

    def conv(line: int, col: int) -> ScipPosition:
        if line >= 1:
            return ast_pos_to_scip((LineNumber(line), AstByteCol(col)), lines, enc)
        return LineNumber(line), ScipCol(col)

    for node in ast.walk(tree):
        if isinstance(node, ast.Lambda):
            b = node.body
            shadows.append(
                (
                    conv(b.lineno, b.col_offset),
                    conv(
                        getattr(b, "end_lineno", None) or b.lineno,
                        getattr(b, "end_col_offset", None) or b.col_offset,
                    ),
                )
            )
        elif is_fn_node(node):
            first = node.body[0] if node.body else node
            funcs.append(
                (
                    conv(first.lineno, first.col_offset),
                    conv(
                        getattr(node, "end_lineno", None) or node.lineno,
                        getattr(node, "end_col_offset", None) or (1 << 30),
                    ),
                    node.name,
                    LineNumber(node.lineno),
                )
            )

    def owner(line: LineNumber, col: ScipCol) -> tuple[str, LineNumber] | None:
        pos = (line, col)
        for start, end in shadows:
            if start <= pos < end:
                return None
        best = None
        for start, end, name, def_line in funcs:
            if start <= pos < end and (best is None or start > best[0]):
                best = (start, end, name, def_line)
        return (best[2], best[3]) if best is not None else None

    return owner


def call_sites(tree: ast.AST) -> set[AstPosition]:
    """AST positions of callee tokens corresponding to SCIP occurrences."""
    sites: set[AstPosition] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            pos = callee_token_pos(node.func)
            if pos is not None:
                sites.add(pos)
    return sites


def scip_call_sites(tree: ast.AST, lines: list[str], encoding: int) -> set[ScipPosition]:
    """Return the callee positions in the document's SCIP encoding."""
    return {ast_pos_to_scip(pos, lines, encoding) for pos in call_sites(tree)}


def call_rows(index: Any, root: Path) -> tuple[list[dict[str, Any]], int]:
    """Derive ``{caller_*, callee_*, call_*}`` rows from a SCIP index + AST."""
    uniq: dict[str, list[tuple[RelPosixPath, LineNumber, int]]] = defaultdict(list)
    seen_occ: dict[tuple[str | int | None, ...], int] = {}
    for doc in index.documents:
        rel = RelPosixPath(doc.relative_path)
        source_path = root / rel
        path = (
            abs_posix(source_path) if source_path.is_absolute() else source_path.as_posix()
        )
        for occ in doc.occurrences:
            if not (occ.symbol_roles & 1):
                continue
            label = label_of(occ.symbol)
            if label is None:
                continue
            line, _, _ = ranges(occ)
            key = (label, name_of(occ.symbol), path, line)
            seen_occ[key] = seen_occ.get(key, -1) + 1
            uniq[canonical_symbol(occ.symbol)].append((rel, line, seen_occ[key]))

    rows = []
    skipped_unknown = 0
    for doc in index.documents:
        rel = RelPosixPath(doc.relative_path)
        path = root / rel
        try:
            text = path.read_text(encoding="utf-8")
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
            line, col, _ = ranges(occ)
            if (line, col) not in sites:
                continue
            if re.search(r"\.\(\$?[^)]*\)$", occ.symbol):
                continue
            caller = owner(line, col)
            if not caller:
                continue
            targets = uniq.get(canonical_symbol(occ.symbol), [])
            if len(targets) != 1:
                if "__unknown__" in occ.symbol:
                    skipped_unknown += 1
                continue
            callee_rel, callee_line, callee_occ = targets[0]
            rows.append(
                {
                    "caller_path": path.as_posix(),
                    "caller_name": caller[0],
                    "caller_line": caller[1],
                    "callee_path": (root / callee_rel).as_posix(),
                    "callee_line": callee_line,
                    "callee_occ": callee_occ,
                    "call_line": line,
                    "call_col": col,
                }
            )
    return rows, skipped_unknown


__all__ = ["call_rows", "call_sites", "enclosing", "ranges", "scip_call_sites"]
