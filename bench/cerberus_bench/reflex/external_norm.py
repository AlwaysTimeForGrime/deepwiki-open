"""Normalize ExternalFunction identity across the two resolver dialects.

``external.py`` (LSP) names nodes ``module.function`` — flat, class dropped.
``external_scip.py`` names them ``module.Class.method`` — SCIP-precise.
Zero exact overlap means every cross-resolver call site carries two edges to
two nodes for the same real function.

Merge rule: an LSP node merges into an SCIP node when the leaf name matches
and the SCIP module path equals or extends the LSP module path
(``diskcache.core.set`` → ``diskcache.core.Cache.set``). Ambiguous candidates
(>1) are left alone — a wrong merge is worse than a duplicate.

    python -m cerberus_bench.reflex.external_norm --write
"""

from __future__ import annotations

import argparse
import os
from collections import defaultdict

from neo4j import GraphDatabase

from ._neo4j import single_int


def split_qual(q: str) -> tuple[str, str]:
    """Split a qualified name into ``(module_path, leaf_name)``.

    Args:
        q: Dotted qualified name.

    Returns:
        ``(module, leaf)`` — module may be empty for bare names.
    """
    module, _, leaf = q.rpartition(".")
    return module, leaf


def candidates(lsp_q: str, scip_nodes: dict[str, str]) -> list[str]:
    """SCIP nodes plausibly identical to an LSP-qualified name.

    Args:
        lsp_q: LSP-style ``module.function`` qualified name.
        scip_nodes: Mapping ``qualified_name -> module`` for SCIP nodes.

    Returns:
        List of candidate SCIP qualified names (0, 1, or many).
    """
    lsp_module, leaf = split_qual(lsp_q)
    out = []
    for sq, smodule in scip_nodes.items():
        _, sleaf = split_qual(sq)
        if sleaf != leaf:
            continue
        if smodule == lsp_module or smodule.startswith(lsp_module + "."):
            out.append(sq)
    return out


def main() -> int:
    """Merge LSP-named ExternalFunction nodes into SCIP-named twins."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()

    d = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with d.session(database="neo4j") as s:
        lsp_nodes = {
            r["q"]: r["m"]
            for r in s.run(
                "MATCH (e:ExternalFunction) WHERE e.uri IS NOT NULL "
                "RETURN e.qualified_name AS q, e.module AS m"
            )
        }
        scip_nodes = {
            r["q"]: r["m"] or ""
            for r in s.run(
                "MATCH (e:ExternalFunction) WHERE e.uri IS NULL "
                "RETURN e.qualified_name AS q, e.module AS m"
            )
        }

    merges: dict[str, str] = {}
    ambiguous = 0
    for q in lsp_nodes:
        cand = candidates(q, scip_nodes)
        if len(cand) == 1:
            merges[q] = cand[0]
        elif len(cand) > 1:
            ambiguous += 1
    print(
        f"lsp nodes {len(lsp_nodes)}  scip nodes {len(scip_nodes)}  "
        f"unique merges {len(merges)}  ambiguous {ambiguous}"
    )
    if not args.write:
        for a, b in list(merges.items())[:10]:
            print(f"  {a}  ->  {b}")
        return 0

    moved = 0
    with d.session(database="neo4j") as s:
        for old, new in merges.items():
            moved += single_int(
                s.run(
                    """
                MATCH (old:ExternalFunction {qualified_name: $old})
                MATCH (new:ExternalFunction {qualified_name: $new})
                MATCH (f:Function)-[r:CALLS_EXTERNAL]->(old)
                MERGE (f)-[r2:CALLS_EXTERNAL {line_number: r.line_number,
                                              call_col: r.call_col,
                                              source: r.source}]->(new)
                SET r2 += properties(r)
                DELETE r
                RETURN count(*) AS n
            """,
                    old=old,
                    new=new,
                )
            )
            s.run(
                "MATCH (e:ExternalFunction {qualified_name: $old}) DETACH DELETE e",
                old=old,
            ).consume()
    print("edges moved:", moved, " nodes merged:", len(merges))
    d.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
