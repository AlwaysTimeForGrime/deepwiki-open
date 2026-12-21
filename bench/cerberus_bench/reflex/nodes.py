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

from neo4j import GraphDatabase

from . import scip_pb2
from .indexcheck import require_consistent
from .paths import REPO

# `label_of` classifies from the SCIP symbol grammar, which only distinguishes
# these three for Python definitions; pyrefly emits UnspecifiedKind for the rest.
KIND_LABELS = {
    "Function": "Function",
    "Class": "Class",
    "Variable": "Variable",
}


def label_of(symbol: str) -> str | None:
    """Classify from SCIP's own symbol grammar.

    pyrefly emits UnspecifiedKind for every definition, so the encoding is the
    only deterministic signal available: `#` terminates a type, `().` a
    callable, a bare `.` a term, `/` a namespace.
    """
    if symbol.endswith("#"):
        return "Class"
    if symbol.endswith("()."):
        return "Function"
    if re.search(r"\.\(\$?[^)]*\)$", symbol):
        return None  # parameter descriptor
    if symbol.endswith("."):
        return "Variable"
    return None


def name_of(symbol: str) -> str:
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


# pyrefly: ignore[implicit-any-parameter]
def occ_range(occ) -> tuple[int, int, int]:
    r = list(occ.range)
    if len(r) == 3:
        return (r[0] + 1, r[1], r[0] + 1)
    return (r[0] + 1, r[1], r[2] + 1)


# pyrefly: ignore[implicit-any-parameter, implicit-any-type-argument]
def extract_nodes(index, root: Path) -> tuple[list[dict], dict[str, str]]:
    """SCIP index -> (symbol rows, file map).

    ``rows`` carry {label, name, path, line, end_line, occ}; ``files`` maps
    absolute posix path -> relative_path. Pure extraction: no driver, no I/O
    beyond the index object.
    """
    # pyrefly: ignore[implicit-any-empty-container]
    rows, files = [], {}
    seen = {}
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


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="bench")
    ap.add_argument("--scip", type=Path, required=True)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    root = REPO / args.root

    # pyrefly: ignore[missing-attribute]
    index = scip_pb2.Index()
    index.ParseFromString(args.scip.read_bytes())
    require_consistent(index, str(args.scip))

    rows, files = extract_nodes(index, root)

    from collections import Counter

    print("nodes by label:", dict(Counter(r["label"] for r in rows)))
    print("files:", len(files))
    if not args.write:
        return 0

    d = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with d.session(database="neo4j") as s:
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

        by_label = {}
        for r in rows:
            by_label.setdefault(r["label"], []).append(r)
        for label, chunk in by_label.items():
            s.run(
                # pyrefly: ignore[bad-argument-type]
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
                rows=chunk,
                root=root.as_posix(),
            ).consume()
            print(f"  {label}: {len(chunk)}")

        # pyrefly: ignore[unsupported-operation]
        total = s.run(
            "MATCH (n) WHERE n.path IS NOT NULL RETURN count(n) AS n"
        ).single()["n"]
        print("nodes now:", total)
    d.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
