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
from .paths import REPO
from .positions import ast_col_to_scip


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

PARAM_REF = re.compile(r"\.\(\$?[^)]*\)$")
LOCAL = re.compile(r"^local \d+$")
SCIP_PREFIX = "scip-python"


def qualified_name(symbol: str) -> tuple[str, str, str] | None:
    """Map a SCIP symbol to ``(qualified_name, short_name, module)``.

    Returns ``None`` for non-callable descriptors (classes ``#``, variables
    ``.``, modules ``:``, locals, unknowns).

    Args:
        symbol: Raw SCIP symbol string.

    Returns:
        ``(qualified_name, name, module)`` or ``None``.
    """
    if not symbol.startswith(SCIP_PREFIX + " "):
        return None
    # scip-python python <dist> <version> <module>/<descriptor>
    parts = symbol.split(" ", 4)
    if len(parts) < 5:
        return None
    tail = parts[4]
    if "/" not in tail:
        return None
    module_raw, rest = tail.split("/", 1)
    module = module_raw.strip("`").replace("/", ".")
    if not rest.endswith("()."):
        return None  # not a callable descriptor
    body = rest[: -len("().")]
    # body is dotted-ish with '#' separators: Class#method or plain func
    qual = body.replace("#", ".")
    name = qual.rsplit(".", 1)[-1]
    if not name or name == "_":
        return None
    return f"{module}.{qual}", name, module


def main(argv: list[str] | None = None, *, graph_driver: Any = None) -> int:
    """Extract external call sites from SCIP and optionally persist them."""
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

    # In-index definitions, to distinguish external from unresolvable.
    defs: defaultdict[str, int] = defaultdict(int)
    for doc in index.documents:
        for occ in doc.occurrences:
            if occ.symbol_roles & 1:
                defs[canonical_symbol(occ.symbol)] += 1

    nodes: dict[str, dict[str, str]] = {}
    edges = []
    skipped_ambiguous = skipped_local = skipped_noncall = 0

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
            sym = occ.symbol
            if LOCAL.match(sym) or "__unknown__" in sym or PARAM_REF.search(sym):
                continue
            line, col, _ = ranges(occ)
            if (line, col) not in sites:
                continue
            caller = owner(line, col)
            if not caller:
                continue
            ndefs = defs.get(canonical_symbol(sym), 0)
            if ndefs > 0:
                if ndefs > 1:
                    skipped_ambiguous += 1
                continue  # resolves in-repo -> calls.py territory
            qn = qualified_name(sym)
            if qn is None:
                skipped_noncall += 1
                continue
            qual, name, module = qn
            nodes[qual] = {"qualified_name": qual, "name": name, "module": module}
            edges.append(
                {
                    "path": str(path.as_posix()),
                    "line": caller[1],
                    "caller_name": caller[0],
                    "call_line": line,
                    "call_col": col,
                    "detail": qual,
                }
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
            # pyrefly: ignore[unsupported-operation]
            written += s.run(
                EDGE_MERGE,
                rows=edges[i : i + 500],
            ).single()["n"]
        print("edges written:", written)
    if graph_driver is None:
        d.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
