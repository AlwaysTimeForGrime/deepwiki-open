"""Provider-free helpers for SCIP-derived external call edges.

Shared by the legacy ``external_scip`` writer and the graph-native
``DeriveExternalScip`` stage: symbol grammar, call-site classification, and
row collection. No graph driver or SCIP decoder dependency.
"""

from __future__ import annotations

import ast
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from ..calls import call_sites, enclosing, ranges
from ..indexcheck import canonical_symbol
from ..positions import ast_col_to_scip


PARAM_REF = re.compile(r"\.\(\$?[^)]*\)$")
LOCAL = re.compile(r"^local \d+$")
SCIP_PREFIX = "scip-python"


def qualified_name(symbol: str) -> tuple[str, str, str] | None:
    """Map a SCIP symbol to ``(qualified_name, short_name, module)``.

    Returns ``None`` for non-callable descriptors (classes ``#``, variables
    ``.``, modules ``:``, locals, unknowns).

    Args:
        symbol: Raw SCIP symbol string.

    Returns:
        ``(qualified_name, name, module)`` or ``None``.
    """
    if not symbol.startswith(SCIP_PREFIX + " "):
        return None
    # scip-python python <dist> <version> <module>/<descriptor>
    parts = symbol.split(" ", 4)
    if len(parts) < 5:
        return None
    tail = parts[4]
    if "/" not in tail:
        return None
    module_raw, rest = tail.split("/", 1)
    module = module_raw.strip("`").replace("/", ".")
    if not rest.endswith("()."):
        return None  # not a callable descriptor
    body = rest[: -len("().")]
    # body is dotted-ish with '#' separators: Class#method or plain func
    qual = body.replace("#", ".")
    name = qual.rsplit(".", 1)[-1]
    if not name or name == "_":
        return None
    return f"{module}.{qual}", name, module


def external_call_rows(
    index: Any, root: Path
) -> tuple[
    dict[str, dict[str, str]],
    list[dict[str, Any]],
    int,
    int,
]:
    """Collect ExternalFunction nodes and CALLS_EXTERNAL edge rows.

    Pure with respect to the graph: the index supplies symbol identity and
    occurrence positions; the Python AST decides which references are call
    sites and which function owns them.

    Args:
        index: Decoded SCIP domain index.
        root: Resolved project root that document paths are relative to.

    Returns:
        ``(nodes, edges, skipped_ambiguous, skipped_noncall)`` where ``nodes``
        maps qualified name to ``{qualified_name, name, module}`` props and
        ``edges`` carries the legacy row dicts (``path``, ``line``,
        ``caller_name``, ``call_line``, ``call_col``, ``detail``).
    """
    # In-index definitions, to distinguish external from unresolvable.
    defs: defaultdict[str, int] = defaultdict(int)
    for doc in index.documents:
        for occ in doc.occurrences:
            if occ.symbol_roles & 1:
                defs[canonical_symbol(occ.symbol)] += 1

    nodes: dict[str, dict[str, str]] = {}
    edges = []
    skipped_ambiguous = skipped_local = skipped_noncall = 0

    for doc in index.documents:
        rel = doc.relative_path
        path = root / rel
        try:
            text = path.read_text(encoding="utf-8")
            # pyrefly: ignore[missing-attribute]
            tree = ast.parse(text)
        except (OSError, SyntaxError):
            continue
        lines = text.splitlines()
        enc = doc.position_encoding
        owner = enclosing(tree, lines, enc)
        sites = {
            (
                line,
                ast_col_to_scip(lines[line - 1], col, enc)
                if line <= len(lines)
                else col,
            )
            for line, col in call_sites(tree)
        }
        for occ in doc.occurrences:
            if occ.symbol_roles & 1:
                continue
            sym = occ.symbol
            if LOCAL.match(sym) or "__unknown__" in sym or PARAM_REF.search(sym):
                continue
            line, col, _ = ranges(occ)
            if (line, col) not in sites:
                continue
            caller = owner(line, col)
            if not caller:
                continue
            ndefs = defs.get(canonical_symbol(sym), 0)
            if ndefs > 0:
                if ndefs > 1:
                    skipped_ambiguous += 1
                continue  # resolves in-repo -> calls.py territory
            qn = qualified_name(sym)
            if qn is None:
                skipped_noncall += 1
                continue
            qual, name, module = qn
            nodes[qual] = {"qualified_name": qual, "name": name, "module": module}
            edges.append(
                {
                    "path": str(path.as_posix()),
                    "line": caller[1],
                    "caller_name": caller[0],
                    "call_line": line,
                    "call_col": col,
                    "detail": qual,
                }
            )

    return nodes, edges, skipped_ambiguous, skipped_noncall


__all__ = [
    "LOCAL",
    "PARAM_REF",
    "SCIP_PREFIX",
    "external_call_rows",
    "qualified_name",
]
