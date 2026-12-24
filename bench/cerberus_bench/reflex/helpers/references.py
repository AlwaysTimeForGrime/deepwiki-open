"""Provider-free helpers for non-call SCIP reference edges.

Shared by the legacy ``references`` writer and the graph-native
``DeriveReferences`` stage: definition indexing, call-site exclusion,
enclosing-function ownership, internal/external row collection, and skip
counters. No graph driver or SCIP decoder dependency.
"""

from __future__ import annotations

import ast
from collections import defaultdict
from pathlib import Path
from typing import Any

from ..calls import call_sites, enclosing, ranges
from ..indexcheck import canonical_symbol
from ..nodes import label_of, name_of
from ..positions import ast_col_to_scip
from .external_scip import PARAM_REF
from .stubresolve import parse_symbol


def reference_rows(
    index: Any, root: Path
) -> tuple[
    list[dict[str, Any]],
    list[dict[str, Any]],
    int,
    int,
    int,
]:
    """Collect internal REFERENCES and external REFERENCES_EXTERNAL rows.

    Definitions are restricted to symbols that classify as graph nodes
    (``label_of``); parameter, local, and namespace descriptors never
    become targets. Only occurrences inside a function body get a source
    edge; module- and class-level occurrences are left to
    IMPORTS/DECLARES/INHERITS.

    Args:
        index: Decoded SCIP domain index.
        root: Resolved project root that document paths are relative to.

    Returns:
        ``(rows, ext_rows, skipped_unknown, skipped_external,
        skipped_ambiguous)`` — internal rows carry ``src_*``/``dst_*``
        match fields plus ``ref_line``/``ref_col``; external rows carry
        ``src_*`` plus ``ref_line``/``ref_col``/``detail`` (qualified name).
    """
    # Definitions restricted to symbols that are graph nodes; parameter and
    # namespace descriptors never become REFERENCES targets.
    uniq: dict[str, list[tuple[str, str, str, int, int]]] = defaultdict(list)
    seen_occ: dict[tuple[str | int | None, ...], int] = {}
    for doc in index.documents:
        rel = doc.relative_path
        path = (root / rel).as_posix()
        for occ in doc.occurrences:
            if not (occ.symbol_roles & 1):
                continue
            label = label_of(occ.symbol)
            if label is None:
                continue
            line, _, _ = ranges(occ)
            name = name_of(occ.symbol)
            key = (label, name, path, line)
            seen_occ[key] = seen_occ.get(key, -1) + 1
            uniq[canonical_symbol(occ.symbol)].append(
                (label, name, path, line, seen_occ[key])
            )

    rows = []
    ext_rows = []
    skipped_unknown = 0
    skipped_external = 0
    skipped_ambiguous = 0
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
            line, col, _ = ranges(occ)
            if (line, col) in sites:
                continue  # call site — CALLS/CALLS_EXTERNAL owns it
            if not label_of(occ.symbol):
                continue  # parameter/local/namespace — not a node
            if PARAM_REF.search(occ.symbol):
                continue
            caller = owner(line, col)
            if not caller:
                continue  # module/class level, lambda body — not a function body
            targets = uniq.get(canonical_symbol(occ.symbol), [])
            if len(targets) != 1:
                if "__unknown__" in occ.symbol:
                    skipped_unknown += 1
                elif not targets:
                    ext = parse_symbol(occ.symbol)
                    if ext is not None:
                        _dist, _ver, module, qual, _kind = ext
                        ext_rows.append(
                            {
                                "src_path": str((root / rel).as_posix()),
                                "src_name": caller[0],
                                "src_line": caller[1],
                                "ref_line": line,
                                "ref_col": col,
                                "detail": f"{module}.{qual.replace('#', '.')}",
                            }
                        )
                    else:
                        skipped_external += 1
                else:
                    skipped_ambiguous += 1
                continue
            target_label, target_name, target_path, target_line, target_occ = targets[0]
            rows.append(
                {
                    "src_path": str((root / rel).as_posix()),
                    "src_name": caller[0],
                    "src_line": caller[1],
                    "dst_path": target_path,
                    "dst_name": target_name,
                    "dst_label": target_label,
                    "dst_line": target_line,
                    "dst_occ": target_occ,
                    "ref_line": line,
                    "ref_col": col,
                }
            )

    return rows, ext_rows, skipped_unknown, skipped_external, skipped_ambiguous


__all__ = ["reference_rows"]
