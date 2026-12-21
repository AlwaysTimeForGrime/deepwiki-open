"""Round 4: structural edges the CALLS join drops — construction.

`Foo(...)` resolves to a class definition, which the CALLS writer discards
because the callee is not a Function. This adds INSTANTIATES edges with the same
compiler-derived join, so the class graph stops being orphans.

    python -m cerberus_bench.reflex.enrich --root bench --write
"""

from __future__ import annotations

import argparse
import ast
import os
from pathlib import Path

from neo4j import GraphDatabase

from . import scip_pb2
from .indexcheck import require_consistent
from .nodes import name_of as parent_name_of
from .paths import REPO
from .positions import ast_col_to_scip


# pyrefly: ignore[implicit-any-parameter]
def ranges(occ) -> tuple[int, int]:
    r = list(occ.range)
    return (r[0] + 1, r[1])


# pyrefly: ignore[missing-attribute]
def call_positions(tree: ast.AST) -> set[tuple[int, int]]:
    sites: set[tuple[int, int]] = set()
    # pyrefly: ignore[missing-attribute]
    for node in ast.walk(tree):
        # pyrefly: ignore[missing-attribute]
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        # pyrefly: ignore[missing-attribute]
        if isinstance(func, ast.Attribute):
            sites.add((func.end_lineno, func.end_col_offset - len(func.attr)))
        else:
            sites.add((func.lineno, func.col_offset))
    return sites


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--scip", required=True)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    root = REPO / args.root

    # pyrefly: ignore[missing-attribute]
    index = scip_pb2.Index()
    index.ParseFromString(Path(args.scip).read_bytes())
    require_consistent(index, args.scip)

    defs: dict[str, tuple[str, int]] = {}
    for doc in index.documents:
        for occ in doc.occurrences:
            if occ.symbol_roles & 1:
                line, _ = ranges(occ)
                defs[occ.symbol] = (doc.relative_path, line)

    driver = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with driver.session(database="neo4j") as s:
        classes = {
            (r["path"], r["line"])
            for r in s.run(
                """
                MATCH (k:Class) WHERE k.path STARTS WITH $prefix
                RETURN k.path AS path, k.line_number AS line
            """,
                prefix=root.as_posix() + "/",
            )
        }

    rows = []
    for doc in index.documents:
        path = root / doc.relative_path
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            # pyrefly: ignore[missing-attribute]
            tree = ast.parse(text)
        except (OSError, SyntaxError):
            continue
        spans = {}
        # pyrefly: ignore[missing-attribute]
        for node in ast.walk(tree):
            # pyrefly: ignore[missing-attribute]
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for line in range(node.lineno, (node.end_lineno or node.lineno) + 1):
                    spans[line] = node.lineno
        lines = text.splitlines()
        enc = doc.position_encoding
        sites = {
            (
                line,
                ast_col_to_scip(lines[line - 1], col, enc)
                if line <= len(lines)
                else col,
            )
            for line, col in call_positions(tree)
        }
        for occ in doc.occurrences:
            if occ.symbol_roles & 1:
                continue
            line, col = ranges(occ)
            if (line, col) not in sites:
                continue
            caller = spans.get(line)
            if caller is None:
                continue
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

    inherits = []
    external_bases = []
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

    print(
        f"INSTANTIATES candidates: {len(rows)}   INHERITS candidates: {len(inherits)}   "
        f"external bases: {len(external_bases)}"
    )
    for row in rows[:3]:
        print(
            # pyrefly: ignore[missing-attribute]
            f"  {row['caller_path'].rsplit('/', 1)[-1]}:{row['call_line']} -> "
            f"{row['class_path'].rsplit('/', 1)[-1]}:{row['class_line']}"
        )

    if args.write and rows:
        with driver.session(database="neo4j") as s:
            total = 0
            for i in range(0, len(rows), 500):
                # pyrefly: ignore[unsupported-operation]
                total += s.run(
                    """
                    UNWIND $rows AS row
                    MATCH (f:Function {path: row.caller_path, line_number: row.caller_line})
                    MATCH (k:Class {path: row.class_path, line_number: row.class_line})
                    MERGE (f)-[r:INSTANTIATES {line_number: row.call_line}]->(k)
                    SET r.source = 'pyrefly-scip+ast'
                    RETURN count(r) AS n
                """,
                    rows=rows[i : i + 500],
                ).single()["n"]
            print("edges written:", total)
            total_inherits = 0
            for i in range(0, len(inherits), 500):
                # pyrefly: ignore[unsupported-operation]
                total_inherits += s.run(
                    """
                    UNWIND $rows AS row
                    MATCH (child:Class {path: row.child_path, line_number: row.child_line})
                    MATCH (parent:Class {path: row.parent_path, line_number: row.parent_line})
                    MERGE (child)-[r:INHERITS]->(parent)
                    SET r.source = 'pyrefly-scip'
                    RETURN count(r) AS n
                """,
                    rows=inherits[i : i + 500],
                ).single()["n"]
            print("inherits written:", total_inherits)
            total_ext = 0
            for i in range(0, len(external_bases), 500):
                # pyrefly: ignore[unsupported-operation]
                total_ext += s.run(
                    """
                    UNWIND $rows AS row
                    MATCH (child:Class {path: row.child_path, line_number: row.child_line})
                    MERGE (parent:ExternalClass {name: row.parent_name})
                    MERGE (child)-[r:INHERITS]->(parent)
                    SET r.source = 'pyrefly-scip'
                    RETURN count(r) AS n
                """,
                    rows=external_bases[i : i + 500],
                ).single()["n"]
            print("external inherits written:", total_ext)
    driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
