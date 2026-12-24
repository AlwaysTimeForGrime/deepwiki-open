"""Derive Function signatures and Chunk context fields.

Graph-native port of ``context.main --write``. Signatures and docstrings are
extracted from the Python AST exactly like the legacy writer, then matched to
``Function`` nodes by ``(path, line_number)``. Chunk context is computed from
graph facts — ``CHUNK_OF`` for function attribution, ``Class`` spans for
enclosing scope, and ``CALLS``/``CALLS_EXTERNAL`` for callees — with the
signatures collected in this same run visible through an in-memory overlay,
matching the legacy two-session ordering without exposing partial writes.
"""

from __future__ import annotations

from typing import Any, override

from cerberus_bench.reflex.helpers.sources import collect_signatures
from cerberus_bench.reflex.model.graph.changes import Op, SetProp
from cerberus_bench.reflex.model.graph.records import NodeKey
from cerberus_bench.reflex.model.pipeline.stage import (
    StageContext,
    StageManifest,
    StageResult,
    WriteClaim,
)
from cerberus_bench.reflex.ports.graph.reader import GraphReader
from cerberus_bench.reflex.ports.pipeline.stage import Stage

_DUNDER_SUFFIXES = (
    ".__init__",
    ".__new__",
    ".__call__",
    ".__enter__",
    ".__exit__",
    ".__repr__",
    ".__eq__",
    ".__hash__",
)

_CONTEXT_PROPS = (
    "context",
    "contextual_text",
    "defines",
    "uses",
    "scope",
    "after_names",
    "before_names",
)


def _fn_sort_key(item: dict[str, Any]) -> tuple[Any, Any]:
    return (item["line"], item["name"])


def _line_sort_key(item: dict[str, Any]) -> Any:
    return item["line"]


class DeriveContext(Stage):
    """Port of ``context.main --write`` as a graph-native stage."""

    manifest = StageManifest(
        name="context",
        needs=frozenset(
            {"seed", "chunks", "calls", "external", "external_scip", "spans"}
        ),
        produces=frozenset({"context"}),
        writes=frozenset(
            {
                WriteClaim.for_prop(frozenset({"Function"}), "signature"),
                WriteClaim.for_prop(frozenset({"Function"}), "docstring"),
                *(
                    WriteClaim.for_prop(frozenset({"Chunk"}), prop)
                    for prop in _CONTEXT_PROPS
                ),
            }
        ),
        meta_keys=frozenset({"context"}),
    )

    def __init__(self, *, siblings: int = 1) -> None:
        self._siblings = siblings

    @override
    def run(self, graph: GraphReader, context: StageContext) -> StageResult:
        # StageContext normalizes root once at application entry.
        root = context.root
        root_prefix = root.as_posix().rstrip("/") + "/"
        siblings = self._siblings

        sig_rows = collect_signatures(root)
        sig_by_key = {(row["path"], row["line"]): row for row in sig_rows}

        nodes = graph.nodes()
        edges = graph.edges()
        ops: list[Op] = []

        # Function nodes plus the signature overlay: a collected row wins over
        # any previously stored prop, exactly like the legacy write-then-read.
        sig_override: dict[NodeKey, str] = {}

        def effective_sig(key: NodeKey, node: Any) -> Any:
            if key in sig_override:
                return sig_override[key]
            return node.props.get("signature")

        for key, node in nodes.items():
            if "Function" not in node.labels:
                continue
            row = sig_by_key.get(
                (node.props.get("path"), node.props.get("line_number"))
            )
            if row is None:
                continue
            sig_override[key] = row["signature"]
            ops.append(SetProp(key, "signature", row["signature"]))
            ops.append(SetProp(key, "docstring", row["docstring"]))

        # Root-scoped chunks, keyed by the legacy ``path#chunk_index`` string.
        chunks: dict[str, dict[str, Any]] = {}
        chunk_node: dict[str, NodeKey] = {}
        for key, node in nodes.items():
            if "Chunk" not in node.labels:
                continue
            path = node.props.get("path")
            if not isinstance(path, str) or not path.startswith(root_prefix):
                continue
            skey = f"{path}#{node.props.get('chunk_index')}"
            chunks[skey] = {
                "path": path,
                "idx": node.props.get("chunk_index"),
                "start": node.props.get("start_line"),
                "end": node.props.get("end_line"),
                "rel": node.props.get("relative_path"),
                "text": node.props.get("text"),
            }
            chunk_node[skey] = key

        # CHUNK_OF attribution is graph-wide like the legacy query; only
        # root-scoped chunk keys are ever looked up below.
        linked: dict[str, list[dict[str, Any]]] = {}
        for edge in edges.values():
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
            cpath = chunk.props.get("path")
            if cpath is None:
                continue
            skey = f"{cpath}#{chunk.props.get('chunk_index')}"
            linked.setdefault(skey, []).append(
                {
                    "name": func.props.get("name"),
                    "line": func.props.get("line_number"),
                    "sig": effective_sig(edge.end, func),
                }
            )
        for items in linked.values():
            items.sort(key=_fn_sort_key)

        # Enclosing classes: graph-wide, grouped by file path.
        classes: dict[Any, list[dict[str, Any]]] = {}
        for node in nodes.values():
            if "Class" not in node.labels:
                continue
            classes.setdefault(node.props.get("path"), []).append(
                {
                    "name": node.props.get("name"),
                    "line": node.props.get("line_number"),
                    "end": node.props.get("end_line"),
                }
            )

        # Non-dunder callee names per caller (path, line_number).
        callees: dict[tuple[Any, Any], list[str]] = {}
        for edge in edges.values():
            caller = nodes.get(edge.start)
            if caller is None or "Function" not in caller.labels:
                continue
            if edge.type == "CALLS":
                callee = nodes.get(edge.end)
                if callee is None or "Function" not in callee.labels:
                    continue
                name = callee.props.get("name")
            elif edge.type == "CALLS_EXTERNAL":
                callee = nodes.get(edge.end)
                if callee is None or "ExternalFunction" not in callee.labels:
                    continue
                name = callee.props.get("qualified_name")
            else:
                continue
            if not isinstance(name, str) or name.endswith(_DUNDER_SUFFIXES):
                continue
            callees.setdefault(
                (caller.props.get("path"), caller.props.get("line_number")), []
            ).append(name)
        for names in callees.values():
            names.sort()

        by_path: dict[str, list[tuple[Any, str]]] = {}
        for skey, c in chunks.items():
            by_path.setdefault(c["path"], []).append((c["idx"], skey))
        for path_items in by_path.values():
            path_items.sort()

        updates: list[tuple[NodeKey, dict[str, Any]]] = []
        for path, path_items in by_path.items():
            for pos, (_idx, skey) in enumerate(path_items):
                c = chunks[skey]
                fns = linked.get(skey, [])
                defines = [
                    f for f in fns if c["start"] <= f["line"] <= c["end"]
                ]
                outer = [f for f in fns if f["line"] < c["start"]]
                outer.sort(key=_line_sort_key)

                cls = [
                    k
                    for k in classes.get(path, [])
                    if k["line"] <= c["start"] and k["end"] >= c["end"]
                ]
                cls.sort(key=_line_sort_key)

                scope = ""
                if cls:
                    scope = cls[-1]["name"]
                    if outer:
                        scope += " > " + outer[-1]["name"]
                elif outer:
                    scope = outer[-1]["name"]

                defined = [f["name"] for f in defines]
                uses: list[str] = []
                for f in defines:
                    for name in callees.get((path, f["line"]), []):
                        if name not in defined and name not in uses:
                            uses.append(name)

                before = [
                    n
                    for _i, k in path_items[max(0, pos - siblings) : pos]
                    for n in [f["name"] for f in linked.get(k, [])]
                ]
                after = [
                    n
                    for _i, k in path_items[pos + 1 : pos + 1 + siblings]
                    for n in [f["name"] for f in linked.get(k, [])]
                ]

                signature_text = [f["sig"] or f["name"] for f in defines]
                text = "# " + c["rel"]
                if scope:
                    text += "\n# Scope: " + scope
                if signature_text:
                    text += "\n# Defines: " + ", ".join(signature_text)
                if uses:
                    text += "\n# Uses: " + ", ".join(uses[:10])
                if after:
                    text += "\n# After: " + ", ".join(after)
                if before:
                    text += "\n# Before: " + ", ".join(before)

                updates.append(
                    (
                        chunk_node[skey],
                        {
                            "context": text,
                            "contextual_text": text + "\n\n" + (c["text"] or ""),
                            "defines": signature_text,
                            "uses": uses[:10],
                            "scope": scope,
                            "after_names": after,
                            "before_names": before,
                        },
                    )
                )

        for key, props in updates:
            for prop, value in props.items():
                ops.append(SetProp(key, prop, value))

        with_def = sum(1 for _, p in updates if p["defines"])
        with_scope = sum(1 for _, p in updates if p["scope"])
        with_uses = sum(1 for _, p in updates if p["uses"])
        with_sib = sum(
            1 for _, p in updates if p["after_names"] or p["before_names"]
        )
        return StageResult(
            ops=tuple(ops),
            meta={
                "context": {
                    "signatures": len(sig_rows),
                    "chunks": len(updates),
                    "defines": with_def,
                    "scope": with_scope,
                    "uses": with_uses,
                    "siblings": with_sib,
                }
            },
        )


__all__ = ["DeriveContext"]
