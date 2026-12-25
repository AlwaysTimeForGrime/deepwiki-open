"""Deterministic edge verification as a graph-native stage.

Port of ``verify.main --write`` run against the working graph. Three check
families plus required-property typing:

1. ``IMPORTS`` edges are checked against the source file's AST imports
   (``ast-import`` method), with per-source parse memoization, explicit
   project roots, ``__init__`` package handling, relative imports, and
   unreadable/unparseable sources resolving to an empty import set.
2. ``CHUNK_OF`` edges are checked by same-file inclusive line spans with a
   positive computed overlap equal to the recorded ``overlap_lines``
   (``span`` method). Valid partial overlaps stay informational.
3. Required edge properties (``REQUIRED_EDGE_PROPS``) must be present,
   non-null, and exactly typed — ``INTEGER`` excludes booleans and floats,
   ``STRING`` requires ``str``. Up to 100 violations per
   ``(rel_type, prop)`` pair are sampled in the legacy ``ORDER BY`` sequence
   with a stable edge-key tie-break, and stamped ``typed-prop`` — the
   precedence legacy gets from writing that family last.

Verdicts are stamped with ``reflex_verified``, ``reflex_method``, and
``reflex_iter`` via ``UpsertEdge`` merges, preserving unrelated properties
and parallel edges — unconditionally, exactly like ``verify --write``, so a
failing report still produces the same stamped graph the legacy writer
would. The report's ``ok`` flag is what the build rejects on: ``rebuild``
raises before revision stamping or publication, so the stamped working view
is discarded and nothing reaches the target. The standalone command keeps
its own report-then-stamp exit behavior.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import TypedDict, override

from cerberus_bench.reflex.helpers.sources import read_python_source
from cerberus_bench.reflex.helpers.verify import (
    REQUIRED_EDGE_PROPS,
    imported_modules,
    module_of,
    package_of,
)
from cerberus_bench.reflex.model.graph.changes import Op, UpsertEdge
from cerberus_bench.reflex.model.graph.records import Edge, EdgeKey, Node, NodeKey
from cerberus_bench.reflex.model.pipeline.stage import (
    StageContext,
    StageManifest,
    StageResult,
    WriteClaim,
)
from cerberus_bench.reflex.ports.pipeline.stage import GraphReadProtocol, Stage

_PROPS = REQUIRED_EDGE_PROPS


class _TypedViolation(TypedDict):
    edge: EdgeKey
    rel_type: str
    prop: str
    expected: str


def _is_typed(cypher_type: str, value: object) -> bool:
    """Exact-type check mirroring ``value IS :: TYPE NOT NULL``."""
    if cypher_type == "INTEGER":
        return type(value) is int
    if cypher_type == "STRING":
        return type(value) is str
    return False


def _coalesce_str(props: Mapping[str, object], *names: str) -> str:
    """First non-null property as text, mirroring ``coalesce(a.x, ..., '')``."""
    for name in names:
        value = props.get(name)
        if value is not None:
            return value if isinstance(value, str) else str(value)
    return ""


def _coalesce_int(props: Mapping[str, object], name: str) -> int:
    """Property value for ORDER BY, mirroring ``coalesce(r.x, 0)``."""
    value = props.get(name)
    return value if type(value) is int else 0


def _order_key(
    edge_key: EdgeKey, edge: Edge, nodes: Mapping[NodeKey, Node]
) -> tuple[str | int, ...]:
    """Legacy ``ORDER BY`` key plus a stable graph-key tie-break."""
    start = nodes.get(edge.start)
    end = nodes.get(edge.end)
    a_props = start.props if start is not None else {}
    b_props = end.props if end is not None else {}
    e_props = edge.props
    return (
        _coalesce_str(a_props, "path", "qualified_name", "name"),
        _coalesce_int(a_props, "line_number"),
        _coalesce_int(a_props, "occurrence_index"),
        _coalesce_str(b_props, "path", "qualified_name", "name"),
        _coalesce_int(b_props, "line_number"),
        _coalesce_int(b_props, "occurrence_index"),
        _coalesce_int(e_props, "line_number"),
        _coalesce_int(e_props, "call_col"),
        _coalesce_str(e_props, "source"),
        repr(edge_key),
    )


class DeriveVerify(Stage):
    """Port of ``verify.main --write`` as a graph-native stage."""

    manifest = StageManifest(
        name="verify",
        needs=frozenset(
            {
                "seed",
                "imports",
                "chunks",
                "calls",
                "external",
                "external_scip",
                "references",
                "cpg",
            }
        ),
        produces=frozenset({"verify"}),
        writes=frozenset({WriteClaim.for_edge(rel) for rel in _PROPS}),
        meta_keys=frozenset({"verify"}),
    )

    def __init__(self, *, iteration: int = 3) -> None:
        self._iteration = iteration

    @override
    def run(self, graph: GraphReadProtocol, context: StageContext) -> StageResult:
        nodes = graph.nodes()
        edges = graph.edges()
        # The legacy writer resolves ``--root`` as given; the pipeline passes
        # the same resolved root through StageContext.
        root = context.root

        # --- IMPORTS: AST import text vs File -> IMPORTS -> File ---------
        import_rows: list[tuple[EdgeKey, str, str, bool]] = []
        import_cache: dict[str, set[str]] = {}
        for edge_key in sorted(edges, key=repr):
            edge = edges[edge_key]
            if edge.type != "IMPORTS":
                continue
            start = nodes.get(edge.start)
            end = nodes.get(edge.end)
            if (
                start is None
                or end is None
                or "File" not in start.labels
                or "File" not in end.labels
            ):
                continue
            src, dst = start.props.get("path"), end.props.get("path")
            # Path(None) raising TypeError mirrors the legacy writer.
            if not isinstance(src, str) or not isinstance(dst, str):
                raise TypeError("expected string path on File node")
            src_path = Path(src)
            dst_path = Path(dst)
            src_key = src
            if src_key not in import_cache:
                try:
                    import_cache[src_key] = imported_modules(
                        read_python_source(src_path), package_of(src_path, root)
                    )
                except OSError:
                    import_cache[src_key] = set()
            module = module_of(dst_path, root)
            ok = any(
                module == m
                or module.startswith(m + ".")
                or (m and m.startswith(module + "."))
                for m in import_cache[src_key]
            )
            import_rows.append((edge_key, src, dst, ok))

        bad_imports = [row for row in import_rows if not row[3]]

        # --- CHUNK_OF: same-file span overlap -----------------------------
        chunk_rows: list[tuple[EdgeKey, bool, bool]] = []
        for edge_key in sorted(edges, key=repr):
            edge = edges[edge_key]
            if edge.type != "CHUNK_OF":
                continue
            chunk = nodes.get(edge.start)
            func = nodes.get(edge.end)
            if (
                chunk is None
                or func is None
                or "Chunk" not in chunk.labels
                or "Function" not in func.labels
            ):
                continue
            c_props, f_props = chunk.props, func.props
            start, end = c_props.get("start_line"), c_props.get("end_line")
            fstart = f_props.get("line_number")
            fend = f_props.get("end_line")
            cpath = c_props.get("path")
            fpath = f_props.get("path")
            recorded = edge.props.get("overlap_lines")
            valid = False
            contained = False
            if (
                cpath
                and cpath == fpath
                and type(start) is int
                and type(end) is int
                and type(fstart) is int
                and type(fend) is int
            ):
                overlap = min(end, fend) - max(start, fstart) + 1
                valid = (
                    overlap > 0
                    and type(recorded) is int
                    and recorded == overlap
                )
                contained = valid and start <= fstart and fend <= end
            chunk_rows.append((edge_key, valid, contained))

        bad_chunks = [row for row in chunk_rows if not row[1]]
        partial_chunks = [row for row in chunk_rows if row[1] and not row[2]]

        # --- typed props: required properties present and correctly typed -
        typed_totals: dict[tuple[str, str], int] = {}
        typed_bad: list[_TypedViolation] = []
        for rel_type, props in _PROPS.items():
            for prop, cypher_type in props.items():
                candidates: list[
                    tuple[tuple[str | int, ...], EdgeKey]
                ] = []
                total = 0
                for edge_key, edge in edges.items():
                    if edge.type != rel_type:
                        continue
                    value = edge.props.get(prop)
                    if value is None or not _is_typed(cypher_type, value):
                        total += 1
                        candidates.append((_order_key(edge_key, edge, nodes), edge_key))
                if total:
                    typed_totals[(rel_type, prop)] = total
                def _cand_item_key(
                    item: tuple[tuple[str | int, ...], EdgeKey],
                ) -> tuple[str | int, ...]:
                    return item[0]

                candidates.sort(key=_cand_item_key)
                for _key, edge_key in candidates[:100]:
                    typed_bad.append(
                        {
                            "edge": edge_key,
                            "rel_type": rel_type,
                            "prop": prop,
                            "expected": cypher_type,
                        }
                    )

        total_violations = sum(typed_totals.values())
        failing = bool(bad_imports or bad_chunks or typed_bad)

        # Legacy stamp order: IMPORTS, then CHUNK_OF, then typed-prop —
        # the last family wins prop conflicts, preserving precedence. Ops
        # are emitted even on a failing report, matching ``verify --write``.
        ops: list[Op] = []
        def _edge_repr_key(row: tuple[object, ...]) -> str:
            return repr(row[0])

        for edge_key, _src, _dst, ok in sorted(
            import_rows, key=_edge_repr_key
        ):
            edge = edges[edge_key]
            ops.append(
                UpsertEdge(
                    edge_key,
                    edge.type,
                    edge.start,
                    edge.end,
                    {
                        "reflex_verified": ok,
                        "reflex_method": "ast-import",
                        "reflex_iter": self._iteration,
                    },
                )
            )
        for edge_key, ok, _contained in sorted(
            chunk_rows, key=_edge_repr_key
        ):
            edge = edges[edge_key]
            ops.append(
                UpsertEdge(
                    edge_key,
                    edge.type,
                    edge.start,
                    edge.end,
                    {
                        "reflex_verified": ok,
                        "reflex_method": "span",
                        "reflex_iter": self._iteration,
                    },
                )
            )
        for violation in typed_bad:
            edge_key = violation["edge"]
            edge = edges[edge_key]
            ops.append(
                UpsertEdge(
                    edge_key,
                    edge.type,
                    edge.start,
                    edge.end,
                    {
                        "reflex_verified": False,
                        "reflex_method": "typed-prop",
                        "reflex_iter": self._iteration,
                        "reflex_violation": (
                            f"{violation['rel_type']}.{violation['prop']}"
                            f" expected {violation['expected']}"
                        ),
                    },
                )
            )

        return StageResult(
            ops=tuple(ops),
            meta={
                "verify": {
                    "ok": not failing,
                    "iteration": self._iteration,
                    "imports": {
                        "edges": len(import_rows),
                        "failures": len(bad_imports),
                    },
                    "chunks": {
                        "edges": len(chunk_rows),
                        "invalid": len(bad_chunks),
                        "partial": len(partial_chunks),
                    },
                    "typed_props": {
                        "violations": total_violations,
                        "sampled": len(typed_bad),
                    },
                    "bad_imports": [
                        {"src": src, "dst": dst} for _k, src, dst, _ok in bad_imports
                    ],
                    "bad_chunks": [repr(row[0]) for row in bad_chunks],
                    "typed_violations": [
                        {
                            "rel_type": v["rel_type"],
                            "prop": v["prop"],
                            "expected": v["expected"],
                            "edge": repr(v["edge"]),
                        }
                        for v in typed_bad
                    ],
                }
            },
        )


__all__ = ["DeriveVerify"]
