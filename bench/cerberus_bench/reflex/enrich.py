"""Round 4: structural edges the CALLS join drops — construction.

``Foo(...)`` resolves to a class definition, which the CALLS writer discards
because the callee is not a Function. This adds INSTANTIATES edges with the same
compiler-derived join, so the class graph stops being orphans. It also derives
INHERITS edges from SCIP ``is_implementation`` relationships, including stub
``ExternalClass`` nodes for bases that live outside the indexed tree.

    python -m cerberus_bench.reflex.enrich --root bench --write
"""

from __future__ import annotations

import argparse
import ast
import os
from pathlib import Path
from typing import Any

from .calls import call_sites, enclosing
from .indexcheck import InconsistentIndexError, require_consistent
from .nodes import name_of as parent_name_of
from .paths import REPO
from .positions import ast_col_to_scip


def ranges(occ: Any) -> tuple[int, int]:
    """Convert a SCIP occurrence range to a 1-based ``(line, col)`` pair.

    SCIP ranges are 0-based lines with 1-based inclusive end columns; the
    Neo4j graph stores 1-based line numbers, so the start line is shifted by
    one.

    Args:
        occ: A decoded SCIP occurrence record with a populated ``range``.

    Returns:
        The 1-based ``(start_line, start_col)`` of the occurrence.
    """
    r = list(occ.range)
    return (r[0] + 1, r[1])


def enrich_rows(
    index: Any, root: Path, classes: set[tuple[str, int]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Derive INSTANTIATES/INHERITS/external-base rows from a SCIP index.

    ``classes`` is the set of ``(path, line_number)`` pairs that have a
    ``Class`` node — the caller's graph read (Neo4j query or view scan).
    Returns ``(instantiate_rows, inherits_rows, external_base_rows)``.
    """
    # Map every defined symbol to its (relative path, 1-based line) so
    # references can be resolved to concrete definitions.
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
        # Resolve each position to its enclosing Function's def line so a
        # call site can be attributed to the function whose body evaluates it.
        owner = enclosing(tree, lines, enc)
        # Convert AST call positions to SCIP columns for this document's
        # encoding so they can be compared directly against occurrences.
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


# Module-level so the graph-view stage and tests share the write shape.
INSTANTIATES_DELETE = """
MATCH (f:Function)-[r:INSTANTIATES]->()
WHERE r.source = 'scip-enrich'
  AND f.path STARTS WITH $root
DELETE r
"""

INSTANTIATES_MERGE = """
UNWIND $rows AS row
MATCH (f:Function {path: row.caller_path, line_number: row.caller_line})
MATCH (k:Class {path: row.class_path, line_number: row.class_line})
MERGE (f)-[r:INSTANTIATES {source: 'scip-enrich'}]->(k)
SET r.source = 'scip-enrich'
"""

INHERITS_DELETE = """
MATCH (child:Class)-[r:INHERITS]->()
WHERE r.source = 'scip-enrich'
  AND child.path STARTS WITH $root
DELETE r
"""

INHERITS_MERGE = """
UNWIND $rows AS row
MATCH (child:Class {path: row.child_path, line_number: row.child_line})
MATCH (parent:Class {path: row.parent_path, line_number: row.parent_line})
MERGE (child)-[r:INHERITS {source: 'scip-enrich'}]->(parent)
SET r.source = 'scip-enrich'
"""

EXTERNAL_BASES_MERGE = """
UNWIND $rows AS row
MATCH (child:Class {path: row.child_path, line_number: row.child_line})
MERGE (ext:ExternalClass {name: row.parent_name})
MERGE (child)-[r:INHERITS {source: 'scip-enrich'}]->(ext)
SET r.source = 'scip-enrich'
"""


def main() -> int:
    """Extract INSTANTIATES and INHERITS edges and optionally write them.

    Returns:
        Process exit code (``0`` on success).
    """
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True)
    ap.add_argument("--scip", required=True)
    ap.add_argument("--write", action="store_true")
    ap.add_argument(
        "--db",
        type=Path,
        default=None,
        help="embedded relate .rl target; default is the NEO4J_* driver",
    )
    args = ap.parse_args()
    root = (REPO / args.root).resolve()

    from .adapters.scip.decode import PyreflyScipDecoder

    index = PyreflyScipDecoder().decode(Path(args.scip))
    try:
        require_consistent(index, args.scip)
    except InconsistentIndexError as exc:
        raise SystemExit(str(exc)) from exc

    if args.db:
        from .adapters.relate.session import connect_relate

        driver = connect_relate(args.db)
    else:
        from neo4j import GraphDatabase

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

    rows, inherits, external_bases = enrich_rows(index, root, classes)

    print(
        f"INSTANTIATES candidates: {len(rows)}   INHERITS candidates: {len(inherits)}   "
        f"external bases: {len(external_bases)}"
    )
    for row in rows[:3]:
        print(
            f"  {row['caller_path'].rsplit('/', 1)[-1]}:{row['call_line']} -> "
            f"{row['class_path'].rsplit('/', 1)[-1]}:{row['class_line']}"
        )

    if args.write:
        # Deletes run unconditionally so removing the last instantiation or
        # inheritance does not leave stale scip-enrich edges behind; the
        # merges still only run when there are replacement rows. Both
        # deletes stay root- and source-scoped, preserving peer-root and
        # other-provenance edges.
        with driver.session(database="neo4j") as s:
            s.run(INSTANTIATES_DELETE, root=root.as_posix() + "/").consume()
            s.run(INHERITS_DELETE, root=root.as_posix() + "/").consume()

        if rows:
            with driver.session(database="neo4j") as s:
                # Match the enclosing Function by path/line and the Class by
                # path/line and MERGE the edge.
                s.run(INSTANTIATES_MERGE, rows=rows).consume()

        if inherits:
            with driver.session(database="neo4j") as s:
                s.run(INHERITS_MERGE, rows=inherits).consume()

        if external_bases:
            with driver.session(database="neo4j") as s:
                s.run(EXTERNAL_BASES_MERGE, rows=external_bases).consume()

    driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
