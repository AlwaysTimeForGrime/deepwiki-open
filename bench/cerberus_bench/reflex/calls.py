"""Finish CALLS edges for the bench repository from a pyrefly SCIP index.

Derivation (ADR 0008): the SCIP index supplies symbol identity; the Python AST
decides which references are call sites. Nothing is inferred by name matching.

The index is an input, not a committed artifact:

    pyrefly check -c bench/pyrefly.toml --report-scip bench.scip
    python -m cerberus_bench.reflex.calls --scip bench.scip --root bench --write
"""

from __future__ import annotations

import argparse
import ast
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from ._neo4j import open_driver, single_int
from ._sources import parse_python_ast

from .indexcheck import canonical_symbol, require_consistent
from .nodes import label_of, name_of
from .paths import REPO
from .positions import ast_col_to_scip, callee_token_pos

ROOT = REPO / "bench"  # overridden by --root


# pyrefly: ignore[implicit-any-parameter]
def ranges(occ) -> tuple[int, int, int]:
    r = list(occ.range)
    return (r[0] + 1, r[1], r[2]) if len(r) == 3 else (r[0] + 1, r[1], r[3])


# pyrefly: ignore[missing-attribute]
def enclosing(  # pyrefly: ignore[missing-attribute]
    tree: ast.AST, lines: list[str], enc: int  # pyrefly: ignore[missing-attribute]
):
    """Return ``owner(line, col) -> (function name, def line) | None``.

    Positions are SCIP ``(line, col)`` units. A function owns only its body:
    signature defaults, annotations and decorator expressions evaluate in the
    enclosing scope, so they resolve to the outer function — or ``None`` at
    module level — rather than to the function being defined. Positions inside
    a ``lambda`` body belong to the lambda, which has no graph node, so they
    resolve to ``None`` instead of the function that merely constructs it.
    Ordinary calls in a function body keep that function as caller.
    """
    funcs: list[tuple[tuple[int, int], tuple[int, int], str, int]] = []
    shadows: list[tuple[tuple[int, int], tuple[int, int]]] = []

    def conv(line: int, col: int) -> tuple[int, int]:
        if 1 <= line <= len(lines):
            return line, ast_col_to_scip(lines[line - 1], col, enc)
        return line, col

    # pyrefly: ignore[missing-attribute]
    for node in ast.walk(tree):
        # pyrefly: ignore[missing-attribute]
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
        # pyrefly: ignore[missing-attribute]
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else node
            funcs.append(
                (
                    conv(first.lineno, first.col_offset),
                    conv(
                        getattr(node, "end_lineno", None) or node.lineno,
                        getattr(node, "end_col_offset", None) or (1 << 30),
                    ),
                    node.name,
                    node.lineno,
                )
            )

    def owner(line: int, col: int) -> tuple[str, int] | None:
        pos = (line, col)
        for start, end in shadows:
            if start <= pos < end:
                return None
        best = None
        for start, end, name, def_line in funcs:
            if start <= pos < end and (best is None or start > best[0]):
                best = (start, end, name, def_line)
        # pyrefly: ignore[missing-attribute]
        return (best[2], best[3]) if best is not None else None

    return owner


# pyrefly: ignore[missing-attribute]
def call_sites(tree: ast.AST) -> set[tuple[int, int]]:
    """(line, column) of the callee's *name*, matching SCIP's occurrence.

    For ``self.rank(...)`` the attribute token is what SCIP resolves; using the
    start of the whole expression lands on the ``self`` parameter instead.
    Calls whose func has no name token — ``handlers[0]()``, ``(f if c else g)()``,
    ``(lambda: f)()`` — contribute no site: the position of the subscript or
    conditional base is a *reference* to that name, not a call target, and
    treating it as one would swallow the REFERENCES edge without producing a
    CALLS edge (the write query requires a Function callee).
    """
    sites: set[tuple[int, int]] = set()
    # pyrefly: ignore[missing-attribute]
    for node in ast.walk(tree):
        # pyrefly: ignore[missing-attribute]
        if isinstance(node, ast.Call):
            pos = callee_token_pos(node.func)
            if pos is not None:
                sites.add(pos)
    return sites


# Module-level so the graph-view stage and tests share the write shape.
CALLS_DELETE = """
MATCH (a:Function)-[r:CALLS]->()
WHERE a.path STARTS WITH $root
DELETE r
"""

CALLS_MERGE = """
UNWIND $rows AS row
MATCH (a:Function {path: row.caller_path, line_number: row.caller_line,
                   name: row.caller_name})
MATCH (b:Function {path: row.callee_path, line_number: row.callee_line,
                   occurrence_index: row.callee_occ})
MERGE (a)-[r:CALLS {line_number: row.call_line, call_col: row.call_col}]->(b)
SET r.confidence_label = 'EXTRACTED', r.resolution_tier = 1, r.source = 'pyrefly-scip+ast',
    r.call_col = row.call_col
RETURN count(r) AS written
"""


def call_rows(
    index: Any, root: Path
) -> tuple[list[dict[str, Any]], int]:
    """Derive ``{caller_*, callee_*, call_*}`` rows from a SCIP index + AST.

    Pure with respect to the graph: the index supplies symbol identity and
    the Python AST decides which references are call sites. Returns the rows
    and the count of references skipped as ambiguous or ``__unknown__``.
    """
    # Definition occurrences -> candidate callee nodes. ``occ`` replicates
    # nodes.py's occurrence_index (defs sharing label/name/path/line), and
    # keeping every occurrence — not deduplicating by (symbol, file) — means
    # same-file redefinitions (overloads, conditional defs) surface as
    # ambiguous instead of silently resolving to the last one.
    uniq: dict[str, list[tuple[str, int, int]]] = defaultdict(list)
    seen_occ: dict[tuple[str | int | None, ...], int] = {}
    for doc in index.documents:
        rel = doc.relative_path
        path = (root / rel).as_posix()
        for occ in doc.occurrences:
            if not (occ.symbol_roles & 1):  # Definition
                continue
            label = label_of(occ.symbol)
            if label is None:
                continue
            line, _, _ = ranges(occ)
            key = (label, name_of(occ.symbol), path, line)
            seen_occ[key] = seen_occ.get(key, -1) + 1
            uniq[canonical_symbol(occ.symbol)].append(
                (rel, line, seen_occ[key])
            )

    rows = []
    skipped_unknown = 0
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
            if (line, col) not in sites:
                continue
            if re.search(r"\.\(\$?[^)]*\)$", occ.symbol):
                continue  # parameter reference (`self`, `cls`), not a call target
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
                    "caller_path": str((root / rel).as_posix()),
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


def main() -> int:
    global ROOT
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--scip",
        type=Path,
        required=True,
        help="pyrefly check --report-scip output",
    )
    ap.add_argument(
        "--root",
        type=Path,
        default=None,
        help="repository subdirectory that the SCIP index covers",
    )
    ap.add_argument("--write", action="store_true")
    ap.add_argument(
        "--db",
        type=Path,
        help="embedded relate .rl target; default is the NEO4J_* driver",
    )
    args = ap.parse_args()
    if args.root:
        # pyrefly: ignore[bad-assignment]
        ROOT = args.root if args.root.is_absolute() else REPO / args.root

    from .adapters.scip.decode import PyreflyScipDecoder

    index = PyreflyScipDecoder().decode(args.scip)
    require_consistent(index, str(args.scip))

    rows, skipped_unknown = call_rows(index, ROOT)

    print(f"call edges: {len(rows)}   skipped ambiguous/unknown: {skipped_unknown}")
    if not args.write:
        return 0

    from ._neo4j import connect_relate

    db_driver = connect_relate(args.db) if args.db else None
    total = 0
    try:
        with open_driver(db_driver) as d:
            with d.session(database="neo4j") as s:
                # CALLS is fully re-derived from the SCIP index each run; delete this
                # root's prior edges so a changed call target cannot leave the old
                # edge behind. Scoped by caller path — other roots keep their facts.
                s.run(CALLS_DELETE, root=ROOT.as_posix() + "/").consume()
                for i in range(0, len(rows), 1000):
                    chunk = rows[i : i + 1000]
                    total += single_int(s.run(CALLS_MERGE, rows=chunk), "written")
                    print(f"  wrote {total}/{len(rows)}")
    finally:
        if db_driver is not None:
            db_driver.close()
    print("done:", total)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
