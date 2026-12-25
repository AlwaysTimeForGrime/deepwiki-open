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
import os
from pathlib import Path
from typing import Any

from neo4j import GraphDatabase

from ._neo4j import single_int
from .helpers.references import reference_rows
from .adapters.scip.decode import PyreflyScipDecoder
from .model.scip.index import ScipIndex
from .indexcheck import InconsistentIndexError, require_consistent
from .paths import REPO
from .ports.cypher.session import GraphDriver


def main(
    argv: list[str] | None = None,
    *,
    graph_driver: GraphDriver | None = None,
    scip_index: ScipIndex | None = None,
) -> int:
    """Parse args, resolve non-call SCIP references, and write REFERENCES edges."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--scip", type=Path, default=None)
    ap.add_argument("--root", type=Path, default=None)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    root = (REPO / (args.root or "bench")).resolve()

    index = scip_index
    if index is None:
        if args.scip is None:
            ap.error("--scip is required without a decoded index")
        index = PyreflyScipDecoder().decode(args.scip)
    try:
        require_consistent(index, str(args.scip or "<scip-index>"))
    except InconsistentIndexError as exc:
        raise SystemExit(str(exc)) from exc

    rows, ext_rows, skipped_unknown, skipped_external, skipped_ambiguous = (
        reference_rows(index, root)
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
    MATCH (a:Function {path: row.src_path, line_number: row.src_line, name: row.src_name})
    MATCH (b) WHERE b.path = row.dst_path AND b.line_number = row.dst_line
        AND b.occurrence_index = row.dst_occ AND b.name = row.dst_name
        AND row.dst_label IN labels(b)
    MERGE (a)-[r:REFERENCES {line_number: row.ref_line, call_col: row.ref_col}]->(b)
    SET r.confidence_label = 'EXTRACTED', r.resolution_tier = 1,
        r.source = 'pyrefly-scip+ast'
    RETURN count(r) AS written
    """
    cypher_ext = """
    UNWIND $rows AS row
    MATCH (a:Function {path: row.src_path, line_number: row.src_line, name: row.src_name})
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
            total += single_int(s.run(cypher, rows=chunk), key="written")
        for i in range(0, len(ext_rows), 1000):
            chunk = ext_rows[i : i + 1000]
            ext_total += single_int(s.run(cypher_ext, rows=chunk), key="written")
        print(f"internal written: {total}/{len(rows)}  external written: {ext_total}/{len(ext_rows)}")
    print("done:", total + ext_total)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
