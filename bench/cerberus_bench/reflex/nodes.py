"""Build graph nodes from a pyrefly SCIP index.

Symbols come from the index's definitions; nothing is inferred from source
text. Labels mirror the subset this project actually emits (Python only).

    python build_graph.py --root bench --scip bench-pyrefly.scip --write
"""

from __future__ import annotations

import argparse
import os
import re
from pathlib import Path
from typing import Any, LiteralString, cast

from ._neo4j import single_int
from .indexcheck import InconsistentIndexError, require_consistent
from .model.scip.index import ScipIndex, ScipOccurrence
from .paths import REPO

# `label_of` classifies from the SCIP symbol grammar, which only distinguishes
# these three for Python definitions; pyrefly emits UnspecifiedKind for the rest.
KIND_LABELS = {
    "Function": "Function",
    "Class": "Class",
    "Variable": "Variable",
}


def label_of(symbol: str) -> str | None:
    """Classify a SCIP symbol string into a node label.

    pyrefly emits UnspecifiedKind for every definition, so the encoding is the
    only deterministic signal available: `#` terminates a type, `().` a
    callable, a bare `.` a term, `/` a namespace.

    Args:
        symbol: Raw SCIP symbol string, e.g. ``module().func().``.

    Returns:
        The node label (``"Class"``, ``"Function"``, or ``"Variable"``), or
        ``None`` when the symbol does not map to one of those labels.
    """
    if symbol.endswith("#"):
        return "Class"
    if symbol.endswith("()."):
        return "Function"
    if re.search(r"\.\(\$?[^)]*\)$", symbol):
        # Parameter descriptor (e.g. ``func().($param)``), not a definition.
        return None
    if symbol.endswith("."):
        return "Variable"
    return None


def name_of(symbol: str) -> str:
    """Extract a human-readable name from a SCIP symbol string.

    Strips trailing terminators, hash suffixes, parameter descriptors, and
    overload signatures, then takes the last path segment so nested
    definitions resolve to their innermost name.

    Args:
        symbol: Raw SCIP symbol string.

    Returns:
        The best-effort display name for the symbol, falling back to the raw
        symbol when no name can be extracted.
    """
    s = symbol.rstrip(".#")
    s = re.sub(r"\([0-9a-fA-F]{4,}\)\.?$", "", s)
    s = re.sub(r"\.\(\$?[^)]*\)", "", s)
    s = re.sub(r"\((?:\+\d+)?\)\.?$", "", s)
    parts = re.split(r"[/#]", s)
    name = parts[-1] if parts else symbol
    name = re.sub(r"^`([^`]+)`$", r"\1", name)
    # A nested definition's symbol keeps its enclosing call: `outer().inner`.
    if ")." in name:
        name = name.rsplit(").", 1)[1]
    return name or symbol


def occ_range(occ: ScipOccurrence) -> tuple[int, int, int]:
    """Convert a SCIP occurrence range into 1-based (line, col, end_line).

    SCIP ranges are zero-based; when only three values are present the third
    is a column offset rather than a line, so the range is treated as a
    single-line span.

    Args:
        occ: A decoded SCIP occurrence record.

    Returns:
        Tuple of (line, column, end_line), all 1-based.
    """
    r = list(occ.range)
    if len(r) == 3:
        return (r[0] + 1, r[1], r[0] + 1)
    return (r[0] + 1, r[1], r[2] + 1)


def extract_nodes(index: ScipIndex, root: Path) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Extract node rows and the file map from a parsed SCIP index.

    Iterates every document's occurrences, keeps only definitions (symbol
    role bit 0 set) that classify to a known label, and deduplicates
    same-position symbols via an occurrence index.

    Args:
        index: A decoded SCIP domain index.
        root: Project root directory used to resolve relative paths to
            absolute posix paths.

    Returns:
        Tuple of (rows, files) where ``rows`` carry
        ``{label, name, path, line, end_line, occ, symbol}`` and ``files``
        maps absolute posix path -> relative_path. Pure extraction: no
        driver, no I/O beyond the index object.
    """
    rows: list[dict[str, Any]] = []
    files: dict[str, str] = {}
    seen: dict[tuple[str, str, str, int], int] = {}
    for doc in index.documents:
        rel = doc.relative_path
        path = (root / rel).as_posix()
        files[path] = rel
        for occ in doc.occurrences:
            # Skip non-definition occurrences (references, etc.).
            if not (occ.symbol_roles & 1):
                continue
            label = label_of(occ.symbol)
            if label is None:
                continue
            line, _, end = occ_range(occ)
            name = name_of(occ.symbol)
            # Multiple definitions can share (label, name, path, line);
            # occurrence_index keeps them distinct in the graph.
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


def main() -> int:
    """CLI entry point: parse args, extract nodes, optionally write to Neo4j.

    Returns:
        Process exit code (0 on success).
    """
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="bench")
    ap.add_argument("--scip", type=Path, required=True)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    root = (REPO / args.root).resolve()

    # Validate before any database session opens: an empty protobuf parses
    # cleanly with zero documents, and a valid index of the wrong project
    # parses with plenty — either would make reconciliation treat every live
    # definition as stale.
    from .adapters.scip.decode import PyreflyScipDecoder

    index = PyreflyScipDecoder().decode(args.scip, expected_root=root)
    try:
        require_consistent(index, str(args.scip))
    except InconsistentIndexError as exc:
        raise SystemExit(str(exc)) from exc

    rows, files = extract_nodes(index, root)

    from collections import Counter

    print("nodes by label:", dict(Counter(r["label"] for r in rows)))
    print("files:", len(files))
    if not args.write:
        return 0

    from neo4j import GraphDatabase

    d = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with d.session(database="neo4j") as s:
        # Create Repository and File nodes plus CONTAINS edges first so
        # node MERGEs below can match existing File nodes.
        s.run(
            """
            UNWIND $files AS row
            MERGE (r:Repository {path: row.root})
              SET r.name = row.root_name, r.is_dependency = false
            MERGE (f:File {path: row.path})
              SET f.name = row.name, f.relative_path = row.rel, f.language = 'python',
                  f.is_dependency = false
            MERGE (r)-[:CONTAINS]->(f)
        """,
            files=[
                {
                    "path": p,
                    "name": Path(p).name,
                    "rel": rel,
                    "root": root.as_posix(),
                    "root_name": root.name,
                }
                for p, rel in files.items()
            ],
        ).consume()

        # Write nodes grouped by label so the label can be interpolated
        # into the Cypher (labels cannot be parameterized).
        by_label = {}
        for r in rows:
            by_label.setdefault(r["label"], []).append(r)
        for label, chunk in by_label.items():
            s.run(
                cast(
                    LiteralString,
                    f"""
                UNWIND $rows AS row
                MERGE (n:`{label}` {{name: row.name, path: row.path,
                                     line_number: row.line, occurrence_index: row.occ}})
                  SET n.end_line = row.end_line, n.lang = 'python',
                      n.is_dependency = false,
                      n.relative_path = substring(row.path,
                          size($root) + 1)
                WITH n, row
                MATCH (f:File {{path: row.path}})
                MERGE (f)-[:CONTAINS]->(n)
            """,
                ),
                rows=chunk,
                root=root.as_posix(),
            ).consume()
            print(f"  {label}: {len(chunk)}")

        # Reconcile: node identity includes line_number, so a moved or deleted
        # definition leaves its old node behind forever (round 12 counted 62).
        # Diff the live symbol nodes against this index's rows and detach-
        # delete the stale ones — MERGE alone can only add, never remove.
        # The prefix carries a trailing separator: bare "bench" also matches
        # "bench-old", which would reconcile (and delete) a sibling root's
        # nodes. Node paths are built as ``root / rel`` so "root/" is the
        # exact subtree boundary.
        root_prefix = root.as_posix().rstrip("/") + "/"
        existing = [
            dict(r)
            for r in s.run(
                """
                MATCH (n) WHERE (n:Function OR n:Class OR n:Variable)
                  AND n.path STARTS WITH $root
                RETURN n.name AS name, n.path AS path,
                       n.line_number AS line, n.occurrence_index AS occ
                """,
                root=root_prefix,
            )
        ]
        fresh = {(r["name"], r["path"], r["line"], r["occ"]) for r in rows}
        stale = [
            e
            for e in existing
            if (e["name"], e["path"], e["line"], e["occ"]) not in fresh
        ]
        if stale:
            s.run(
                """
                UNWIND $rows AS row
                MATCH (n) WHERE (n:Function OR n:Class OR n:Variable)
                  AND n.name = row.name AND n.path = row.path
                  AND n.line_number = row.line
                  AND n.occurrence_index = row.occ
                  AND n.path STARTS WITH $root
                DETACH DELETE n
                """,
                rows=stale,
                root=root_prefix,
            ).consume()
            print(f"  reconciled: deleted {len(stale)} stale nodes")

        total = single_int(
            s.run("MATCH (n) WHERE n.path IS NOT NULL RETURN count(n) AS n")
        )
        print("nodes now:", total)
    d.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
