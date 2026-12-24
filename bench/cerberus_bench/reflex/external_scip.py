"""Write CALLS_EXTERNAL edges from SCIP external symbols — experimental.

``calls.py`` drops every call-site occurrence whose symbol has no definition
in the index (~4k sites on bench). ``external.py`` recovers some of them via
pyrefly's LSP call hierarchy, but only ~277. This writer skips the LSP
entirely: pyrefly already resolved those symbols in the SCIP index, so we
route them straight to ``ExternalFunction`` nodes.

Symbol grammar (scip-python)::

    scip-python python <dist> <version> <module>/<rest><descriptor>

``<rest>`` uses ``#`` for class members and ``()`` for callables; a trailing
``.`` ends the descriptor. Only callable descriptors (``().``) become
ExternalFunction targets — classes and variables are out of scope here.

    python -m cerberus_bench.reflex.external_scip --scip index.scip --root bench --write
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
from typing import Any

from neo4j import GraphDatabase

from .helpers.external_scip import (
    LOCAL,
    PARAM_REF,
    SCIP_PREFIX,
    external_call_rows,
    qualified_name,
)
from ._neo4j import single_int
from .adapters.scip.decode import PyreflyScipDecoder
from .indexcheck import InconsistentIndexError, require_consistent
from .model.scip.index import ScipIndex
from .paths import REPO


# ``source`` is part of the merge identity: the LSP writer observes the same
# call sites, and without it in the key the second writer's SET would
# overwrite this edge's provenance — and a source-scoped delete would then
# remove the only copy of the observation.
EDGE_MERGE = """
UNWIND $rows AS row
MATCH (f:Function {path: row.path, line_number: row.line,
                   name: row.caller_name})
MATCH (e:ExternalFunction {qualified_name: row.detail})
MERGE (f)-[r:CALLS_EXTERNAL {line_number: row.call_line,
                             call_col: row.call_col,
                             source: 'pyrefly-scip-external'}]->(e)
RETURN count(r) AS n
"""


def main(
    argv: list[str] | None = None,
    *,
    graph_driver: Any = None,
    scip_index: ScipIndex | None = None,
) -> int:
    """Extract external call sites from SCIP and optionally persist them."""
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

    nodes, edges, skipped_ambiguous, skipped_noncall = external_call_rows(
        index, root
    )

    print(
        f"external symbols {len(nodes)}  call sites {len(edges)}  "
        f"skipped ambiguous {skipped_ambiguous} noncallable {skipped_noncall}"
    )
    if not args.write:
        for q in list(nodes)[:10]:
            print("  e.g.", q)
        return 0

    d = graph_driver if graph_driver is not None else GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with d.session(database="neo4j") as s:
        for i in range(0, len(nodes), 500):
            s.run(
                """
                UNWIND $rows AS row
                MERGE (e:ExternalFunction {qualified_name: row.qualified_name})
                SET e.name = row.name, e.module = row.module, e.lang = 'python'
            """,
                rows=list(nodes.values())[i : i + 500],
            ).consume()
        # CALLS_EXTERNAL is fully re-derived from the SCIP index; delete this
        # root's prior scip-sourced edges so changed resolutions leave nothing
        # stale. The LSP writer's edges carry a different source and are left
        # alone — each writer owns only its own provenance.
        s.run(
            """
            MATCH (f:Function)-[r:CALLS_EXTERNAL]->()
            WHERE f.path STARTS WITH $root AND r.source = 'pyrefly-scip-external'
            DELETE r
            """,
            root=root.as_posix() + "/",
        ).consume()
        written = 0
        for i in range(0, len(edges), 500):
            written += single_int(
                s.run(
                    EDGE_MERGE,
                    rows=edges[i : i + 500],
                )
            )
        print("edges written:", written)
    if graph_driver is None:
        d.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
