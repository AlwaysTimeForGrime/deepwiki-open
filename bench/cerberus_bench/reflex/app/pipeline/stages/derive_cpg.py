"""Derive CPG containment and return-annotation edges.

Graph-native port of ``cpg.main --write``. Two derivations:

1. ``CONTAINS`` for def-in-def AST nesting. ``File -> CONTAINS -> def`` edges
   already exist; this adds ``(parent def)-[:CONTAINS]->(child def)`` for
   ``ClassDef``/``FunctionDef``/``AsyncFunctionDef`` bodies, matched to nodes
   by ``(label, path, line_number)``. The delete is root-scoped on the parent
   side (``Function``/``Class`` whose ``path`` starts with ``root + "/"``) so a
   build for one root cannot erase another root's def->def containment —
   while the file scan itself uses the unprefixed root, preserving the
   legacy prefix ambiguity exactly.

2. ``EVAL_TYPE`` edges from return annotations to the ``Class`` /
   ``ExternalClass`` nodes they name. ``Function.signature`` (written by the
   context stage) and ``returns`` on external nodes are parsed with the same
   helpers as the legacy writer; resolution is name-based with same-file
   preference and skips ambiguous names. The delete is graph-wide because
   the pass re-derives edges for every Function and external node in the
   database.
"""

from __future__ import annotations

import ast
from pathlib import Path
from typing import Any, override

from cerberus_bench.reflex.helpers.cpg import (
    ContainRow,
    EvalRow,
    TypeNodeRow,
    _def_line,
    _enclosing_def_parents,
    _label_of,
    _return_annotation,
    _type_refs,
    _unparse,
)
from cerberus_bench.reflex.helpers.sources import parse_python_ast
from cerberus_bench.reflex.model.graph.changes import (
    DeleteEdges,
    Op,
    UpsertEdge,
)
from cerberus_bench.reflex.model.graph.records import EdgeKey, NodeKey
from cerberus_bench.reflex.model.pipeline.stage import (
    StageContext,
    StageManifest,
    StageResult,
    WriteClaim,
)
from cerberus_bench.reflex.ports.graph.reader import GraphReader
from cerberus_bench.reflex.ports.pipeline.stage import Stage


class DeriveCpg(Stage):
    """Port of ``cpg.main --write`` as a graph-native stage."""

    manifest = StageManifest(
        name="cpg",
        needs=frozenset(
            {"seed", "context", "enrich", "external", "stubresolve", "structure"}
        ),
        produces=frozenset({"cpg"}),
        writes=frozenset(
            {
                WriteClaim.for_edge("CONTAINS"),
                WriteClaim.for_edge("EVAL_TYPE"),
            }
        ),
        meta_keys=frozenset({"cpg"}),
    )

    @override
    def run(self, graph: GraphReader, context: StageContext) -> StageResult:
        root_posix = context.root.as_posix()
        file_prefix = root_posix
        contains_prefix = root_posix + "/"

        nodes = graph.nodes()
        edges = graph.edges()

        # --- node inventories -------------------------------------------
        # File nodes under the (unprefixed) root, in graph order.
        file_paths: list[str] = []
        for node in nodes.values():
            if "File" not in node.labels:
                continue
            path = node.props.get("path")
            if (
                isinstance(path, str)
                and path.startswith(file_prefix)
                and path.endswith(".py")
            ):
                file_paths.append(path)

        # Def nodes indexed by (label, path, line_number) for CONTAINS
        # resolution; the legacy MATCH is prop-based, so every node carrying
        # the label and matching props is a candidate.
        def_nodes: dict[tuple[str, Any, Any], list[NodeKey]] = {}
        for key, node in nodes.items():
            for label in ("Function", "Class"):
                if label not in node.labels:
                    continue
                def_nodes.setdefault(
                    (
                        label,
                        node.props.get("path"),
                        node.props.get("line_number"),
                    ),
                    [],
                ).append(key)

        # Parent-side delete scope: Function/Class nodes under root + "/".
        root_def_keys = frozenset(
            key
            for key, node in nodes.items()
            if ("Function" in node.labels or "Class" in node.labels)
            and isinstance(node.props.get("path"), str)
            and node.props["path"].startswith(contains_prefix)
        )

        # Type candidates for EVAL_TYPE resolution (graph-wide).
        type_nodes: list[TypeNodeRow] = []
        for node in nodes.values():
            if "Class" not in node.labels and "ExternalClass" not in node.labels:
                continue
            type_nodes.append(
                {
                    "name": node.props.get("name"),
                    "labels": node.labels,
                    "path": node.props.get("path"),
                    "line": node.props.get("line_number"),
                }
            )
        by_name: dict[str, list[TypeNodeRow]] = {}
        for t in type_nodes:
            by_name.setdefault(str(t["name"]), []).append(t)

        def resolve(name: str, src_path: object) -> TypeNodeRow | None:
            cands = by_name.get(name, [])
            if not cands:
                return None
            same = [c for c in cands if c["path"] == src_path]
            if same:
                return same[0]
            classes = [
                c
                for c in cands
                if "Class" in c["labels"] and "ExternalClass" not in c["labels"]
            ]
            if len(classes) == 1:
                return classes[0]
            externals_only = [c for c in cands if "ExternalClass" in c["labels"]]
            if len(externals_only) == 1:
                return externals_only[0]
            return cands[0] if len(cands) == 1 else None

        # Source and target node indexes for the write phase. The legacy
        # writer re-MATCHes by props at write time, so these are prop
        # indexes, not identity keys.
        func_src: dict[tuple[Any, Any], list[NodeKey]] = {}
        extclass_src: dict[Any, list[NodeKey]] = {}
        extfunc_src: dict[Any, list[NodeKey]] = {}
        extclass_tgt: dict[Any, list[NodeKey]] = {}
        class_tgt: dict[tuple[Any, Any, Any], list[NodeKey]] = {}
        for key, node in nodes.items():
            labels = node.labels
            props = node.props
            if "Function" in labels:
                func_src.setdefault(
                    (props.get("path"), props.get("line_number")), []
                ).append(key)
            if "ExternalClass" in labels:
                extclass_src.setdefault(props.get("name"), []).append(key)
                extclass_tgt.setdefault(props.get("name"), []).append(key)
            if "ExternalFunction" in labels:
                extfunc_src.setdefault(props.get("qualified_name"), []).append(
                    key
                )
            if "Class" in labels:
                class_tgt.setdefault(
                    (
                        props.get("name"),
                        props.get("path"),
                        props.get("line_number"),
                    ),
                    [],
                ).append(key)

        # CONTAINS edges by (start, end) for MERGE-match semantics. Edges
        # whose start is in the delete scope do not survive, so pairs rooted
        # there always create fresh.
        contains_by_pair: dict[tuple[NodeKey, NodeKey], list[EdgeKey]] = {}
        for edge_key, edge in edges.items():
            if edge.type == "CONTAINS":
                contains_by_pair.setdefault((edge.start, edge.end), []).append(
                    edge_key
                )
        for edge_list in contains_by_pair.values():
            edge_list.sort(key=repr)

        # --- pass 1: AST containment ------------------------------------
        contain_rows: list[ContainRow] = []
        for raw_path in file_paths:
            path = Path(raw_path)
            tree = parse_python_ast(path)
            if tree is None:
                continue
            for parent, child in _enclosing_def_parents(tree):
                if parent is None:
                    continue
                pline, cline = _def_line(parent), _def_line(child)
                if pline is None or cline is None:
                    continue
                contain_rows.append(
                    {
                        "ppath": path.as_posix(),
                        "pline": pline,
                        "plabel": _label_of(parent),
                        "cpath": path.as_posix(),
                        "cline": cline,
                        "clabel": _label_of(child),
                    }
                )

        # --- pass 2: EVAL_TYPE from return annotations ------------------
        seen_edges: set[tuple[str, str]] = set()
        eval_rows: list[EvalRow] = []
        for node in nodes.values():
            if "Function" not in node.labels:
                continue
            sig = node.props.get("signature")
            if not sig:
                continue
            ann = _return_annotation(str(sig))
            if ann is None:
                continue
            fpath = node.props.get("path")
            fline = node.props.get("line_number")
            src_id = f"{fpath}:{fline}"
            for name, role in sorted(_type_refs(ann).items()):
                target = resolve(name, fpath if fpath else None)
                if target is None:
                    continue
                if (src_id, name) in seen_edges:
                    continue
                seen_edges.add((src_id, name))
                eval_rows.append(
                    {
                        "spath": fpath,
                        "sline": fline,
                        "sqn": None,
                        "slabel": "Function",
                        "sname": None,
                        "tname": name,
                        "tlabel": "ExternalClass"
                        if "ExternalClass" in target["labels"]
                        else "Class",
                        "tpath": target["path"],
                        "tline": target["line"],
                        "ann": _unparse(ann),
                        "role": role,
                    }
                )

        for node in nodes.values():
            if (
                "ExternalFunction" not in node.labels
                and "ExternalClass" not in node.labels
            ):
                continue
            ret = node.props.get("returns")
            if not ret:
                continue
            try:
                ann = ast.parse(str(ret), mode="eval")
            except (SyntaxError, ValueError):
                continue
            qn = node.props.get("qualified_name")
            ename = node.props.get("name")
            src_id = str(qn or ename)
            for name, role in sorted(_type_refs(ann).items()):
                target = resolve(name, None)
                if target is None:
                    continue
                if (src_id, name) in seen_edges:
                    continue
                seen_edges.add((src_id, name))
                eval_rows.append(
                    {
                        "spath": None,
                        "sline": None,
                        "sqn": qn,
                        "slabel": "ExternalClass"
                        if "ExternalClass" in node.labels
                        else "ExternalFunction",
                        "sname": ename,
                        "tname": name,
                        "tlabel": "ExternalClass"
                        if "ExternalClass" in target["labels"]
                        else "Class",
                        "tpath": target["path"],
                        "tline": target["line"],
                        "ann": ret,
                        "role": role,
                    }
                )

        # --- writes ------------------------------------------------------
        ops: list[Op] = [
            # EVAL_TYPE is owned entirely by this writer and pass 2
            # re-derives edges for every Function/external node in the
            # database, so a graph-wide clear is self-consistent.
            DeleteEdges("EVAL_TYPE"),
            # CONTAINS candidates come only from this root's files, so the
            # delete is root-scoped on Function/Class parents.
            DeleteEdges("CONTAINS", start_in=root_def_keys),
        ]

        contains_written = 0
        eval_written = 0
        for row in contain_rows:
            parents = def_nodes.get((row["plabel"], row["ppath"], row["pline"]), [])
            children = def_nodes.get(
                (row["clabel"], row["cpath"], row["cline"]), []
            )
            for p_key in parents:
                for c_key in children:
                    existing: list[EdgeKey] = (
                        []
                        if p_key in root_def_keys
                        else contains_by_pair.get((p_key, c_key), [])
                    )
                    contains_written += 1
                    if existing:
                        # MERGE matched a surviving edge: SET via only.
                        ops.append(
                            UpsertEdge(
                                existing[0],
                                "CONTAINS",
                                p_key,
                                c_key,
                                {"via": "ast-cpg"},
                            )
                        )
                    else:
                        ops.append(
                            UpsertEdge(
                                ("CONTAINS", p_key, c_key, 0),
                                "CONTAINS",
                                p_key,
                                c_key,
                                {"via": "ast-cpg"},
                            )
                        )

        def _source_keys(row: EvalRow) -> list[NodeKey]:
            if row["spath"] is not None:
                return func_src.get((row["spath"], row["sline"]), [])
            if row["slabel"] == "ExternalClass":
                return extclass_src.get(row["sname"], [])
            return extfunc_src.get(row["sqn"], [])

        def _target_keys(row: EvalRow) -> list[NodeKey]:
            if row["tlabel"] == "ExternalClass":
                return extclass_tgt.get(row["tname"], [])
            return class_tgt.get((row["tname"], row["tpath"], row["tline"]), [])

        for row in eval_rows:
            sources = _source_keys(row)
            targets = _target_keys(row)
            if not sources or not targets:
                continue
            for s_key in sources:
                for t_key in targets:
                    eval_written += 1
                    # Repeated (source, target) pairs collapse through the
                    # op log: later rows overwrite the same edge key's props,
                    # matching legacy MERGE+SET last-wins semantics.
                    ops.append(
                        UpsertEdge(
                            ("EVAL_TYPE", s_key, t_key, 0),
                            "EVAL_TYPE",
                            s_key,
                            t_key,
                            {
                                "via": "return-annotation",
                                "annotation": row["ann"],
                                "type_role": row["role"],
                                "resolution_tier": 1,
                            },
                        )
                    )

        return StageResult(
            ops=tuple(ops),
            meta={
                "cpg": {
                    "containment": len(contain_rows),
                    "eval_type": len(eval_rows),
                    "contains_edges": contains_written,
                    "eval_type_edges": eval_written,
                }
            },
        )


__all__ = ["DeriveCpg"]
