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

from neo4j import GraphDatabase

from . import scip_pb2
from .indexcheck import require_consistent
from .paths import REPO
from .positions import ast_col_to_scip

ROOT = REPO / "bench"  # overridden by --root


# pyrefly: ignore[implicit-any-parameter]
def ranges(occ) -> tuple[int, int, int]:
    r = list(occ.range)
    return (r[0] + 1, r[1], r[2]) if len(r) == 3 else (r[0] + 1, r[1], r[3])


# pyrefly: ignore[missing-attribute]
def enclosing(tree: ast.AST) -> dict[int, tuple[str, int]]:
    """line -> (function name, def line) for every function definition."""
    spans: dict[int, tuple[str, int]] = {}
    # pyrefly: ignore[missing-attribute]
    for node in ast.walk(tree):
        # pyrefly: ignore[missing-attribute]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            end = getattr(node, "end_lineno", node.lineno) or node.lineno
            for line in range(node.lineno, end + 1):
                spans[line] = (node.name, node.lineno)
    return spans


# pyrefly: ignore[missing-attribute]
def call_sites(tree: ast.AST) -> set[tuple[int, int]]:
    """(line, column) of the callee's *name*, matching SCIP's occurrence.

    For ``self.rank(...)`` the attribute token is what SCIP resolves; using the
    start of the whole expression lands on the ``self`` parameter instead.
    """
    sites: set[tuple[int, int]] = set()
    # pyrefly: ignore[missing-attribute]
    for node in ast.walk(tree):
        # pyrefly: ignore[missing-attribute]
        if isinstance(node, ast.Call):
            func = node.func
            # pyrefly: ignore[missing-attribute]
            if isinstance(func, ast.Attribute):
                sites.add((func.end_lineno, func.end_col_offset - len(func.attr)))
            else:
                sites.add((func.lineno, func.col_offset))
    return sites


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
    args = ap.parse_args()
    if args.root:
        # pyrefly: ignore[bad-assignment]
        ROOT = args.root if args.root.is_absolute() else REPO / args.root

    # pyrefly: ignore[missing-attribute]
    index = scip_pb2.Index()
    index.ParseFromString(args.scip.read_bytes())
    require_consistent(index, str(args.scip))

    defs: dict[tuple[str, str], tuple[str, int]] = {}
    for doc in index.documents:
        for occ in doc.occurrences:
            if occ.symbol_roles & 1:  # Definition
                line, _, _ = ranges(occ)
                defs[(occ.symbol, doc.relative_path)] = (doc.relative_path, line)
    uniq: dict[str, list[tuple[str, int]]] = defaultdict(list)
    for (sym, _), loc in defs.items():
        uniq[sym].append(loc)

    rows = []
    skipped_unknown = 0
    for doc in index.documents:
        rel = doc.relative_path
        path = ROOT / rel
        try:
            text = path.read_text(encoding="utf-8")
            # pyrefly: ignore[missing-attribute]
            tree = ast.parse(text)
        except (OSError, SyntaxError):
            continue
        spans = enclosing(tree)
        lines = text.splitlines()
        enc = doc.position_encoding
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
            caller = spans.get(line)
            if not caller:
                continue
            targets = uniq.get(occ.symbol, [])
            if len(targets) != 1:
                if "__unknown__" in occ.symbol:
                    skipped_unknown += 1
                continue
            callee_rel, callee_line = targets[0]
            rows.append(
                {
                    "caller_path": str((ROOT / rel).as_posix()),
                    "caller_line": caller[1],
                    "callee_path": str((ROOT / callee_rel).as_posix()),
                    "callee_line": callee_line,
                    "call_line": line,
                }
            )

    print(f"call edges: {len(rows)}   skipped ambiguous/unknown: {skipped_unknown}")
    if not args.write:
        return 0

    d = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    cypher = """
    UNWIND $rows AS row
    MATCH (a:Function {path: row.caller_path, line_number: row.caller_line})
    MATCH (b:Function {path: row.callee_path, line_number: row.callee_line})
    MERGE (a)-[r:CALLS {line_number: row.call_line}]->(b)
    SET r.confidence_label = 'EXTRACTED', r.resolution_tier = 1, r.source = 'pyrefly-scip+ast'
    RETURN count(r) AS written
    """
    total = 0
    with d.session(database="neo4j") as s:
        for i in range(0, len(rows), 1000):
            chunk = rows[i : i + 1000]
            # pyrefly: ignore[unsupported-operation]
            total += s.run(cypher, rows=chunk).single()["written"]
            print(f"  wrote {total}/{len(rows)}")
    print("done:", total)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
