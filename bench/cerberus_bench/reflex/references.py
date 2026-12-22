"""Finish REFERENCES edges for non-call symbol uses from a pyrefly SCIP index.

``calls.py`` keeps only occurrences that coincide with an ``ast.Call`` site;
this writer keeps the rest — reads, writes, annotations, base-class mentions —
resolved through the same unique-definition rule. Targets are restricted to
symbols that classify as graph nodes via ``label_of`` (Function/Class/Variable);
parameters, locals and namespace symbols are not nodes and are skipped.

Only references inside a function body get a source edge (``Function``,
innermost enclosing def); module- and class-level occurrences are left to
IMPORTS/DECLARES/INHERITS. References whose symbol has no in-index definition
but parses as an external function/class descriptor are written as
``REFERENCES_EXTERNAL`` edges to the ``ExternalFunction``/``ExternalClass``
nodes minted by ``external_scip.py``/``stubresolve.py``.

Derivation (ADR 0008): SCIP supplies symbol identity, the Python AST decides
which occurrences are call sites.

    pyrefly check -c bench/pyrefly.toml --report-scip bench.scip
    python -m cerberus_bench.reflex.references --scip bench.scip --root bench --write
"""

from __future__ import annotations

import argparse
import ast
import os
import re
from collections import defaultdict
from pathlib import Path
from typing import Any

from neo4j import GraphDatabase

from . import scip_pb2
from .calls import call_sites, enclosing, ranges
from .indexcheck import canonical_symbol, require_consistent
from .nodes import label_of, name_of
from .paths import REPO
from .positions import ast_col_to_scip
from .stubresolve import parse_symbol


# pyrefly: ignore[missing-attribute]
def main(argv: list[str] | None = None, *, graph_driver: Any = None) -> int:
    """Parse args, resolve non-call SCIP references, and write REFERENCES edges."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--scip", type=Path, required=True)
    ap.add_argument("--root", type=Path, default=None)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    root = (REPO / (args.root or "bench")).resolve()

    # pyrefly: ignore[missing-attribute]
    index = scip_pb2.Index()
    index.ParseFromString(args.scip.read_bytes())
    require_consistent(index, str(args.scip))

    # Definitions restricted to symbols that are graph nodes; parameter and
    # namespace descriptors never become REFERENCES targets.
    uniq: dict[str, list[tuple[str, int, int]]] = defaultdict(list)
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
            key = (label, name_of(occ.symbol), path, line)
            seen_occ[key] = seen_occ.get(key, -1) + 1
            uniq[canonical_symbol(occ.symbol)].append(
                (rel, line, seen_occ[key])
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
            if re.search(r"\.\(\$?[^)]*\)$", occ.symbol):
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
            target_rel, target_line, target_occ = targets[0]
            rows.append(
                {
                    "src_path": str((root / rel).as_posix()),
                    "src_line": caller[1],
                    "dst_path": str((root / target_rel).as_posix()),
                    "dst_line": target_line,
                    "dst_occ": target_occ,
                    "ref_line": line,
                    "ref_col": col,
                }
            )

    print(
        f"reference edges: {len(rows)} + {len(ext_rows)} external   "
        f"skipped unknown: {skipped_unknown}  external-unparsed: {skipped_external}  "
        f"ambiguous: {skipped_ambiguous}"
    )
    if not args.write:
        return 0

    d = graph_driver if graph_driver is not None else GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    cypher = """
    UNWIND $rows AS row
    MATCH (a:Function {path: row.src_path, line_number: row.src_line})
    MATCH (b) WHERE b.path = row.dst_path AND b.line_number = row.dst_line
        AND b.occurrence_index = row.dst_occ
        AND any(l IN labels(b) WHERE l IN ['Function', 'Class', 'Variable'])
    MERGE (a)-[r:REFERENCES {line_number: row.ref_line, call_col: row.ref_col}]->(b)
    SET r.confidence_label = 'EXTRACTED', r.resolution_tier = 1,
        r.source = 'pyrefly-scip+ast'
    RETURN count(r) AS written
    """
    cypher_ext = """
    UNWIND $rows AS row
    MATCH (a:Function {path: row.src_path, line_number: row.src_line})
    MATCH (e) WHERE e.qualified_name = row.detail
        AND any(l IN labels(e) WHERE l IN ['ExternalFunction', 'ExternalClass'])
    MERGE (a)-[r:REFERENCES_EXTERNAL {line_number: row.ref_line, call_col: row.ref_col}]->(e)
    SET r.source = 'pyrefly-scip-external'
    RETURN count(r) AS written
    """
    total = 0
    ext_total = 0
    with d.session(database="neo4j") as s:
        # Both reference edge types are fully re-derived from the SCIP index;
        # delete this root's prior edges so changed resolutions cannot leave
        # stale ones behind. Scoped by caller path for multi-root databases.
        s.run(
            """
            MATCH (a:Function)-[r:REFERENCES]->()
            WHERE a.path STARTS WITH $root
            DELETE r
            """,
            root=root.as_posix() + "/",
        ).consume()
        s.run(
            """
            MATCH (a:Function)-[r:REFERENCES_EXTERNAL]->()
            WHERE a.path STARTS WITH $root
            DELETE r
            """,
            root=root.as_posix() + "/",
        ).consume()
        for i in range(0, len(rows), 1000):
            chunk = rows[i : i + 1000]
            # pyrefly: ignore[unsupported-operation]
            total += s.run(cypher, rows=chunk).single()["written"]
        for i in range(0, len(ext_rows), 1000):
            chunk = ext_rows[i : i + 1000]
            # pyrefly: ignore[unsupported-operation]
            ext_total += s.run(cypher_ext, rows=chunk).single()["written"]
        print(f"internal written: {total}/{len(rows)}  external written: {ext_total}/{len(ext_rows)}")
    print("done:", total + ext_total)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
