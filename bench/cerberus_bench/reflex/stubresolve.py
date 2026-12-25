"""Resolve external SCIP symbols to stub/source signatures — experimental.

``external_scip.py`` turns external *call* symbols into bare
``ExternalFunction`` nodes (name/module only). The repo ships stubs —
``typings/`` (per-dist ``.pyi``), a vendored typeshed under
``typings/jedi/third_party/typeshed``, and site-packages sources — so the
signatures those nodes lack are recoverable deterministically:

1. Parse each external symbol's ``scip-python python <dist> <ver> <module>/<rest>``
   envelope into module path + descriptor.
2. Locate the defining file by probing stub roots (``.pyi`` preferred over
   ``.py``; typeshed ``stdlib/`` and ``stubs/`` layouts handled).
3. ``ast.parse`` the file and extract the def's signature — params, defaults,
   kwonly, ``*args``/``**kwargs``, return annotation — then upsert
   ``ExternalFunction``/``ExternalClass`` nodes keyed on the same
   ``qualified_name`` dialect ``external_scip.py`` uses, so edges merge.

Module/variable/parameter descriptors (``:``, ``.``, ``().(x)``) are skipped.

    python -m cerberus_bench.reflex.stubresolve --scip index.scip --root bench --write
"""

from __future__ import annotations

import argparse
import os
from collections import defaultdict
from pathlib import Path
from typing import Any

from neo4j import GraphDatabase

from .helpers.stubresolve import (
    DESCRIPTORS,
    SCIP_PREFIX,
    candidate_files,
    class_signature,
    collect_parsed_symbols,
    default_roots,
    find_def,
    parse_file,
    parse_symbol,
    resolve_stub_nodes,
    signature_of,
)
from .adapters.scip.decode import PyreflyScipDecoder
from .indexcheck import InconsistentIndexError, require_consistent
from .model.scip.index import ScipIndex
from .paths import REPO
from .ports.cypher.session import GraphDriver


def main(
    argv: list[str] | None = None,
    *,
    graph_driver: GraphDriver | None = None,
    scip_index: ScipIndex | None = None,
) -> int:
    """Resolve external symbols against stub roots and upsert signatured nodes."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--scip", type=Path, default=None)
    ap.add_argument("--root", type=Path, default=None)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--site-packages", type=Path, default=None)
    ap.add_argument("--typeshed", type=Path, default=None)
    args = ap.parse_args(argv)
    root = (REPO / (args.root or "bench")).resolve()

    roots = default_roots(
        root,
        site_packages=args.site_packages,
        typeshed=args.typeshed,
    )

    index = scip_index
    if index is None:
        if args.scip is None:
            ap.error("--scip is required without a decoded index")
        index = PyreflyScipDecoder().decode(args.scip)
    try:
        require_consistent(index, str(args.scip or "<scip-index>"))
    except InconsistentIndexError as exc:
        raise SystemExit(str(exc)) from exc

    parsed = collect_parsed_symbols(index)
    nodes, misses = resolve_stub_nodes(parsed, roots)

    by_label: dict[str, int] = defaultdict(int)
    for n in nodes.values():
        by_label[str(n["label"])] += 1
    print(f"external symbols parsed: {len(parsed)}")
    print(f"nodes resolved: {len(nodes)}  {dict(by_label)}")
    def _miss_count(item: tuple[str, int]) -> int:
        return -item[1]

    top_misses = sorted(misses.items(), key=_miss_count)[:8]
    print(f"misses: {sum(misses.values())}  top: {top_misses}")
    if not args.write:
        for q in list(nodes)[:8]:
            print("  e.g.", q, nodes[q].get("signature") or nodes[q].get("bases"))
        return 0

    d = graph_driver if graph_driver is not None else GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with d.session(database="neo4j") as s:
        # ExternalFunction identity is qualified_name; ExternalClass identity
        # is bare `name` (external_class_identity constraint) — merging on name
        # enriches the existing LSP-created class nodes in place.
        for label, key in (("ExternalFunction", "qualified_name"), ("ExternalClass", "name")):
            rows = [n for n in nodes.values() if n["label"] == label]
            for i in range(0, len(rows), 500):
                s.run(
                    f"""
                    UNWIND $rows AS row
                    MERGE (e:{label} {{{key}: row.{key}}})
                    SET e.name = row.name, e.module = row.module, e.lang = 'python',
                        e.qualified_name = row.qualified_name,
                        e.dist = row.dist, e.version = row.version,
                        e.stub_path = row.stub_path,
                        e.params = row.params, e.arity = row.arity,
                        e.n_defaults = row.n_defaults, e.kwonly = row.kwonly,
                        e.vararg = row.vararg, e.varkw = row.varkw,
                        e.posonly = row.posonly, e.returns = row.returns,
                        e.bases = row.bases
                    """,
                    rows=rows[i : i + 500],
                ).consume()
        print("nodes upserted:", len(nodes))
    if graph_driver is None:
        d.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
