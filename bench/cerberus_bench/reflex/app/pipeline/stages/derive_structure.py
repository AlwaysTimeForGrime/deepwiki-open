"""Derive the structural layer: modules, decorators, raises, class edges.

Graph-native port of ``cerberus_bench.reflex.structure``. Emits Module nodes
and CONTAINS links, DECORATED_BY/RAISES edges resolved through SCIP
occurrences, and the graph-wide DECLARES/OVERRIDES recomputes plus the
self-registration REGISTERED_IN/DISPATCHES_TO derivation.
"""

from __future__ import annotations

import ast
from types import MappingProxyType
from typing import Any

from cerberus_bench.reflex import structure as structure_mod
from cerberus_bench.reflex.helpers.sources import iter_python_files, parse_python_ast
from cerberus_bench.reflex.indexcheck import require_consistent
from cerberus_bench.reflex.model.graph.changes import (
    DeleteEdges,
    Op,
    UpsertEdge,
    UpsertNode,
)
from cerberus_bench.reflex.model.graph.records import (
    Edge,
    EdgeKey,
    Node,
    NodeKey,
)
from cerberus_bench.reflex.model.pipeline.stage import (
    StageContext,
    StageManifest,
    StageResult,
    WriteClaim,
)
from cerberus_bench.reflex.paths import module_of
from cerberus_bench.reflex.ports.graph.reader import GraphReader
from cerberus_bench.reflex.ports.pipeline.stage import Stage

_MODULE = "Module"
_EXTERNAL_FUNCTION = "ExternalFunction"
_EXTERNAL_CLASS = "ExternalClass"


class _Working:
    """Fold emitted ops into concrete maps so later families read post-state.

    The legacy writer interleaves deletes and MERGEs in one session, so
    OVERRIDES sees the ExternalFunction nodes DECORATED_BY just created and
    DECLARES sees the graph with its prior edges cleared. ``ops`` is the
    stage's op list, appended in emission order; ``nodes``/``edges`` mirror
    what ``GraphView.materialize`` would produce at each point.
    """

    def __init__(
        self,
        nodes: dict[NodeKey, Node],
        edges: dict[EdgeKey, Edge],
        ops: list[Op],
    ) -> None:
        self.nodes = dict(nodes)
        self.edges = dict(edges)
        self.ops = ops
        self._pairs: dict[tuple[str, NodeKey, NodeKey], list[EdgeKey]] = {}
        for key, edge in edges.items():
            self._pairs.setdefault((edge.type, edge.start, edge.end), []).append(key)

    def upsert_node(
        self, key: NodeKey, labels: frozenset[str], props: dict[str, Any]
    ) -> None:
        self.ops.append(UpsertNode(key, labels, props))
        existing = self.nodes.get(key)
        merged = dict(existing.props) if existing else {}
        merged.update(props)
        all_labels = labels | (existing.labels if existing else frozenset())
        self.nodes[key] = Node(all_labels, MappingProxyType(merged))

    def upsert_edge(
        self, type_: str, start: NodeKey, end: NodeKey, props: dict[str, Any]
    ) -> EdgeKey:
        pair = (type_, start, end)
        keys = self._pairs.get(pair)
        if keys:
            key = keys[0]
        else:
            n = 0
            while (type_, start, end, n) in self.edges:
                n += 1
            key = (type_, start, end, n)
            self._pairs[pair] = [key]
        self.ops.append(UpsertEdge(key, type_, start, end, props))
        existing = self.edges.get(key)
        merged = dict(existing.props) if existing else {}
        merged.update(props)
        self.edges[key] = Edge(type_, start, end, MappingProxyType(merged))
        return key

    def delete_edges(
        self,
        type_: str,
        props: dict[str, Any] | None = None,
        *,
        start_in: frozenset[NodeKey] | None = None,
        end_in: frozenset[NodeKey] | None = None,
    ) -> None:
        props = props or {}
        doomed = [
            key
            for key, edge in self.edges.items()
            if edge.type == type_
            and all(edge.props.get(p) == v for p, v in props.items())
            and (start_in is None or edge.start in start_in)
            and (end_in is None or edge.end in end_in)
        ]
        for key in doomed:
            edge = self.edges.pop(key)
            pair = (edge.type, edge.start, edge.end)
            keys = self._pairs.get(pair)
            if keys is not None and key in keys:
                keys.remove(key)
                if not keys:
                    del self._pairs[pair]
        self.ops.append(
            DeleteEdges(
                type_,
                props,
                frozenset(start_in) if start_in is not None else None,
                frozenset(end_in) if end_in is not None else None,
            )
        )


def _collapse_rows(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One edge per (owner, target): repeated sites keep their lines list."""
    merged: dict[tuple[Any, ...], dict[str, Any]] = {}
    for row in rows:
        key = (row["path"], row["line"], row["target"], row.get("qualified_name"))
        item = merged.get(key)
        if item is None:
            item = dict(row)
            item["lines"] = [row["site"]]
            merged[key] = item
        else:
            item["lines"].append(row["site"])
    for item in merged.values():
        item["count"] = len(item["lines"])
    return list(merged.values())


def _eq3(a: Any, b: Any) -> bool | None:
    """Cypher ``=`` under three-valued logic: null when either side is null."""
    if a is None or b is None:
        return None
    return a == b


def _and3(x: bool | None, y: bool | None) -> bool | None:
    """Cypher ``AND``: false dominates, then null, then true."""
    if x is False or y is False:
        return False
    if x is None or y is None:
        return None
    return True


class DeriveStructure(Stage):
    manifest = StageManifest(
        name="structure",
        needs=frozenset(
            {
                "seed",
                "scip_index",
                "spans",
                "enrich",
                "params",
                "external",
                "external_scip",
                "stubresolve",
            }
        ),
        produces=frozenset({"structure"}),
        writes=frozenset(
            {
                WriteClaim.for_node("Module"),
                WriteClaim.for_node("ExternalFunction"),
                WriteClaim.for_node("ExternalClass"),
                WriteClaim.for_edge("CONTAINS"),
                WriteClaim.for_edge("DECORATED_BY"),
                WriteClaim.for_edge("RAISES"),
                WriteClaim.for_edge("DECLARES"),
                WriteClaim.for_edge("OVERRIDES"),
                WriteClaim.for_edge("REGISTERED_IN"),
                WriteClaim.for_edge("DISPATCHES_TO"),
            }
        ),
        meta_keys=frozenset({"structure"}),
    )

    def run(self, graph: GraphReader, context: StageContext) -> StageResult:
        if context.scip is None:
            raise ValueError("structure stage requires context.scip")
        index = context.scip
        require_consistent(index, "<scip-index>")
        root = context.root
        prefix = root.as_posix() + "/"

        ops: list[Op] = []
        work = _Working(dict(graph.nodes()), dict(graph.edges()), ops)
        nodes = work.nodes

        # -- SCIP symbol tables -------------------------------------------------
        defs: dict[str, tuple[str, int]] = {}
        refs: dict[str, dict[tuple[int, int], str]] = {}
        for doc in index.documents:
            local: dict[tuple[int, int], str] = {}
            for occ in doc.occurrences:
                r = list(occ.range)
                if not r:
                    continue
                if occ.symbol_roles & 1:
                    defs[occ.symbol] = (doc.relative_path, r[0] + 1)
                else:
                    local[(r[0] + 1, r[1])] = occ.symbol
            refs[doc.relative_path] = local

        # -- graph identity sets under this root --------------------------------
        classes: set[tuple[str, int]] = set()
        functions: set[tuple[str, int]] = set()
        for node in nodes.values():
            path = node.props.get("path")
            line = node.props.get("line_number")
            if not path or line is None:
                continue
            if not str(path).startswith(prefix):
                continue
            coord = (str(path), line)
            if "Class" in node.labels:
                classes.add(coord)
            if "Function" in node.labels:
                functions.add(coord)

        def resolve(
            symbol: str | None, require_class: bool = False
        ) -> tuple[Any, ...] | None:
            if not symbol:
                return None
            target = defs.get(symbol)
            if target is None:
                name = structure_mod.name_of(symbol)
                if require_class and not name[:1].isupper():
                    return None
                return ("external", name)
            rel_path, line = target
            path = (root / rel_path).as_posix()
            if (path, line) in classes:
                return ("class", path, line)
            if (path, line) in functions:
                return ("function", path, line)
            name = structure_mod.name_of(symbol)
            if require_class and not name[:1].isupper():
                return None
            return ("external", name)

        # -- per-document module/decorator/raise rows ----------------------------
        modules: list[dict[str, Any]] = []
        decorates: list[dict[str, Any]] = []
        raises_edges: list[dict[str, Any]] = []
        for doc in index.documents:
            path = root / doc.relative_path
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
                tree = ast.parse(text)
            except (OSError, SyntaxError):
                continue
            abs_path = path.as_posix()
            lines = text.splitlines()
            enc = doc.position_encoding
            name = module_of(path, root)
            parent = name.rsplit(".", 1)[0] if "." in name else None
            modules.append(
                {
                    "name": name,
                    "file": abs_path,
                    "parent": parent,
                    "is_package": path.name == "__init__.py",
                    "importable": all(
                        part.isidentifier() for part in name.split(".")
                    ),
                }
            )
            doc_refs = refs.get(doc.relative_path, {})
            for node in ast.walk(tree):
                if isinstance(
                    node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
                ) and node.decorator_list:
                    owner_label = (
                        "Function"
                        if isinstance(
                            node, (ast.FunctionDef, ast.AsyncFunctionDef)
                        )
                        else "Class"
                    )
                    owner_ok = (abs_path, node.lineno) in (
                        functions if owner_label == "Function" else classes
                    )
                    if not owner_ok:
                        continue
                    for deco in node.decorator_list:
                        pos = structure_mod.expr_position(deco)
                        symbol = (
                            doc_refs.get(
                                structure_mod.scip_key(pos, lines, enc)
                            )
                            if pos
                            else None
                        )
                        target = resolve(symbol)
                        if not target:
                            continue
                        decorates.append(
                            {
                                "owner_label": owner_label,
                                "path": abs_path,
                                "line": node.lineno,
                                "target": target,
                                "deco_line": deco.lineno,
                                "qualified_name": (
                                    structure_mod.qualified_name_of(symbol)
                                    if symbol and target[0] == "external"
                                    else None
                                ),
                            }
                        )
                if isinstance(node, ast.Raise) and node.exc is not None:
                    pos = structure_mod.expr_position(node.exc)
                    symbol = (
                        doc_refs.get(structure_mod.scip_key(pos, lines, enc))
                        if pos
                        else None
                    )
                    target = resolve(symbol, require_class=True)
                    if not target:
                        continue
                    enclosing = None
                    line = pos[0] if pos else 0
                    for cand in ast.walk(tree):
                        if (
                            isinstance(
                                cand, (ast.FunctionDef, ast.AsyncFunctionDef)
                            )
                            and cand.lineno <= line <= (cand.end_lineno or cand.lineno)
                            and (
                                enclosing is None
                                or cand.lineno > enclosing.lineno
                            )
                        ):
                            enclosing = cand
                    if enclosing is None:
                        continue
                    raises_edges.append(
                        {
                            "path": abs_path,
                            "line": enclosing.lineno,
                            "target": target,
                            "site": line,
                        }
                    )

        for row in decorates:
            row["site"] = row.pop("deco_line")
        deco_rows = _collapse_rows(decorates)
        raise_rows = _collapse_rows(raises_edges)

        # -- family 1: modules, decorators, raises -------------------------------
        decorated_owners = frozenset(
            key
            for key, node in nodes.items()
            if ("Function" in node.labels or "Class" in node.labels)
            and str(node.props.get("path") or "").startswith(prefix)
        )
        function_owners = frozenset(
            key
            for key, node in nodes.items()
            if "Function" in node.labels
            and str(node.props.get("path") or "").startswith(prefix)
        )
        file_keys_under_root = frozenset(
            key
            for key, node in nodes.items()
            if "File" in node.labels
            and str(node.props.get("path") or "").startswith(prefix)
        )
        module_keys = frozenset(
            key for key, node in nodes.items() if _MODULE in node.labels
        )
        work.delete_edges("DECORATED_BY", start_in=decorated_owners)
        work.delete_edges("RAISES", start_in=function_owners)
        # Module-[:CONTAINS]->File is re-derived for this root's files; scope
        # by the file endpoint's path and the Module start label so
        # Repository->File and File->Chunk CONTAINS edges survive.
        work.delete_edges(
            "CONTAINS", start_in=module_keys, end_in=file_keys_under_root
        )

        file_by_path = {
            str(node.props.get("path")): key
            for key, node in nodes.items()
            if "File" in node.labels and node.props.get("path")
        }
        for row in modules:
            module_key = (_MODULE, row["name"])
            work.upsert_node(
                module_key,
                frozenset({_MODULE}),
                {
                    "name": row["name"],
                    "is_package": row["is_package"],
                    "importable": row["importable"],
                },
            )
            file_key = file_by_path.get(row["file"])
            if file_key is not None:
                work.upsert_edge("CONTAINS", module_key, file_key, {})

        parents = sorted({row["parent"] for row in modules if row["parent"]})
        for name in parents:
            module_key = (_MODULE, name)
            existing = work.nodes.get(module_key)
            existing_props = existing.props if existing else {}
            is_package = existing_props.get("is_package")
            importable = existing_props.get("importable")
            work.upsert_node(
                module_key,
                frozenset({_MODULE}),
                {
                    "name": name,
                    "is_package": (
                        is_package if is_package is not None else True
                    ),
                    "importable": (
                        importable
                        if importable is not None
                        else all(
                            part.isidentifier() for part in name.split(".")
                        )
                    ),
                },
            )
        for row in modules:
            if row["parent"] is None:
                continue
            parent_key = (_MODULE, row["parent"])
            module_key = (_MODULE, row["name"])
            if parent_key in work.nodes and module_key in work.nodes:
                work.upsert_edge("CONTAINS", parent_key, module_key, {})

        def nodes_at(path: Any, line: Any, labels: frozenset[str] | None) -> list[NodeKey]:
            return [
                key
                for key, node in work.nodes.items()
                if (labels is None or bool(node.labels & labels))
                and node.props.get("path") == path
                and node.props.get("line_number") == line
            ]

        in_repo = [
            d for d in deco_rows if d["target"][0] in ("class", "function")
        ]
        external = [d for d in deco_rows if d["target"][0] == "external"]
        for label in ("Function", "Class"):
            label_set = frozenset({label})
            for row in [d for d in in_repo if d["owner_label"] == label]:
                owners = nodes_at(row["path"], row["line"], label_set)
                targets = nodes_at(
                    row["target"][1], row["target"][2], None
                )
                for owner in owners:
                    for target in targets:
                        work.upsert_edge(
                            "DECORATED_BY",
                            owner,
                            target,
                            {
                                "source": "pyrefly-scip+ast",
                                "count": row["count"],
                                "lines": row["lines"],
                            },
                        )
        external_qn = [d for d in external if d["qualified_name"]]
        external_bare = [d for d in external if not d["qualified_name"]]

        def external_function_for(
            qualified_name: str | None, name: str
        ) -> NodeKey:
            wanted = (
                {"qualified_name": qualified_name}
                if qualified_name
                else {"name": name}
            )
            for key, node in work.nodes.items():
                if _EXTERNAL_FUNCTION not in node.labels:
                    continue
                if all(node.props.get(p) == v for p, v in wanted.items()):
                    return key
            if qualified_name:
                key = (_EXTERNAL_FUNCTION, qualified_name)
                props = {"qualified_name": qualified_name, "name": name}
            else:
                key = (_EXTERNAL_FUNCTION, "name", name)
                props = {"name": name}
            work.upsert_node(key, frozenset({_EXTERNAL_FUNCTION}), props)
            return key

        for row in external_qn:
            target_key = external_function_for(
                row["qualified_name"], row["target"][1]
            )
            for owner in nodes_at(
                row["path"],
                row["line"],
                frozenset({"Function", "Class"}),
            ):
                work.upsert_edge(
                    "DECORATED_BY",
                    owner,
                    target_key,
                    {
                        "source": "pyrefly-scip+ast",
                        "count": row["count"],
                        "lines": row["lines"],
                    },
                )
        for row in external_bare:
            target_key = external_function_for(None, row["target"][1])
            for owner in nodes_at(
                row["path"],
                row["line"],
                frozenset({"Function", "Class"}),
            ):
                work.upsert_edge(
                    "DECORATED_BY",
                    owner,
                    target_key,
                    {
                        "source": "pyrefly-scip+ast",
                        "count": row["count"],
                        "lines": row["lines"],
                    },
                )

        in_repo_r = [r for r in raise_rows if r["target"][0] == "class"]
        ext_r = [r for r in raise_rows if r["target"][0] != "class"]
        for row in in_repo_r:
            for owner in nodes_at(
                row["path"], row["line"], frozenset({"Function"})
            ):
                for target in nodes_at(
                    row["target"][1],
                    row["target"][2],
                    frozenset({"Class"}),
                ):
                    work.upsert_edge(
                        "RAISES",
                        owner,
                        target,
                        {
                            "source": "pyrefly-scip+ast",
                            "count": row["count"],
                            "lines": row["lines"],
                        },
                    )

        def external_class_for(name: str) -> NodeKey:
            for key, node in work.nodes.items():
                if (
                    _EXTERNAL_CLASS in node.labels
                    and node.props.get("name") == name
                ):
                    return key
            key = (_EXTERNAL_CLASS, name)
            work.upsert_node(
                key, frozenset({_EXTERNAL_CLASS}), {"name": name}
            )
            return key

        for row in ext_r:
            target_key = external_class_for(row["target"][1])
            for owner in nodes_at(
                row["path"], row["line"], frozenset({"Function"})
            ):
                work.upsert_edge(
                    "RAISES",
                    owner,
                    target_key,
                    {
                        "source": "pyrefly-scip+ast",
                        "count": row["count"],
                        "lines": row["lines"],
                    },
                )

        # -- family 2: DECLARES (graph-wide recompute) ----------------------------
        class_nodes = [
            (key, node)
            for key, node in work.nodes.items()
            if "Class" in node.labels
        ]
        func_nodes = [
            (key, node)
            for key, node in work.nodes.items()
            if "Function" in node.labels
        ]
        funcs_by_path: dict[str, list[tuple[NodeKey, Node]]] = {}
        for key, node in func_nodes:
            path = node.props.get("path")
            if path:
                funcs_by_path.setdefault(str(path), []).append((key, node))

        def coord(node: Node) -> tuple[Any, Any]:
            return (node.props.get("path"), node.props.get("line_number"))

        def end_line(node: Node) -> Any:
            end = node.props.get("end_line")
            return end if end is not None else node.props.get("line_number")

        declares: list[tuple[NodeKey, NodeKey]] = []
        for f_key, f_node in func_nodes:
            f_path, f_line = coord(f_node)
            if f_path is None or f_line is None:
                continue
            candidates = []
            for k_key, k_node in class_nodes:
                k_path, k_line = coord(k_node)
                if k_path != f_path or k_line is None:
                    continue
                k_end = end_line(k_node)
                if k_end is None:
                    continue
                if f_line < k_line or f_line > k_end:
                    continue
                candidates.append((k_line, k_key))
            if not candidates:
                continue
            def _cand_key(item: tuple[int, NodeKey]) -> tuple[int, str]:
                return (-item[0], repr(item[1]))

            candidates.sort(key=_cand_key)
            class_key = candidates[0][1]
            nested = any(
                other_key != f_key
                and coord(other_node)[0] == f_path
                and (other_line := other_node.props.get("line_number"))
                is not None
                and other_line < f_line
                and (other_end := end_line(other_node)) is not None
                and other_end >= f_line
                for other_key, other_node in func_nodes
            )
            if nested:
                continue
            declares.append((class_key, f_key))

        work.delete_edges("DECLARES")
        for class_key, func_key in declares:
            work.upsert_edge(
                "DECLARES", class_key, func_key, {"source": "ast-span"}
            )

        # -- family 3: OVERRIDES (graph-wide recompute) ----------------------------
        declares_by_class: dict[NodeKey, list[NodeKey]] = {}
        for class_key, func_key in declares:
            declares_by_class.setdefault(class_key, []).append(func_key)

        inherits_out: dict[NodeKey, list[NodeKey]] = {}
        for edge in work.edges.values():
            if edge.type == "INHERITS":
                inherits_out.setdefault(edge.start, []).append(edge.end)
        inherits_in: dict[NodeKey, list[NodeKey]] = {}
        for edge in work.edges.values():
            if edge.type == "INHERITS":
                inherits_in.setdefault(edge.end, []).append(edge.start)

        def reachable_classes(
            start: NodeKey, adjacency: dict[NodeKey, list[NodeKey]]
        ) -> set[NodeKey]:
            """Class-labeled endpoints within 10 INHERITS hops (either direction)."""
            found: set[NodeKey] = set()
            visited = {start}
            frontier = {start}
            for _ in range(10):
                nxt: set[NodeKey] = set()
                for key in frontier:
                    for other in adjacency.get(key, ()):
                        if other in visited:
                            continue
                        visited.add(other)
                        node = work.nodes.get(other)
                        if node is not None and "Class" in node.labels:
                            found.add(other)
                        nxt.add(other)
                frontier = nxt
                if not frontier:
                    break
            return found

        def sig_compatible(m_key: NodeKey, p_key: NodeKey) -> bool | None:
            m = work.nodes[m_key].props
            p = work.nodes[p_key].props
            return _and3(_eq3(m.get("arity"), p.get("arity")), _eq3(m.get("params"), p.get("params")))

        ext_fn_by_qn: dict[str, list[NodeKey]] = {}
        for key, node in work.nodes.items():
            if _EXTERNAL_FUNCTION in node.labels:
                qn = node.props.get("qualified_name")
                if qn is not None:
                    ext_fn_by_qn.setdefault(str(qn), []).append(key)

        inherits_by_start: dict[NodeKey, list[Edge]] = {}
        for edge in work.edges.values():
            if edge.type == "INHERITS":
                inherits_by_start.setdefault(edge.start, []).append(edge)

        override_rows: list[tuple[NodeKey, NodeKey, dict[str, Any]]] = []
        for child_key, _child_node in class_nodes:
            for ancestor_key in reachable_classes(child_key, inherits_out):
                ancestor = work.nodes.get(ancestor_key)
                if ancestor is None or "Class" not in ancestor.labels:
                    continue
                for m_key in declares_by_class.get(child_key, ()):
                    m_name = work.nodes[m_key].props.get("name")
                    for p_key in declares_by_class.get(ancestor_key, ()):
                        p_name = work.nodes[p_key].props.get("name")
                        if m_name != p_name:
                            continue
                        props: dict[str, Any] = {
                            "source": "inherits+declares+signature"
                        }
                        sig = sig_compatible(m_key, p_key)
                        if sig is not None:
                            props["sig_compatible"] = sig
                        override_rows.append((m_key, p_key, props))
            # External ancestors: direct INHERITS to a qualified ExternalClass.
            for edge in inherits_by_start.get(child_key, ()):
                ext = work.nodes.get(edge.end)
                if ext is None or _EXTERNAL_CLASS not in ext.labels:
                    continue
                qn = ext.props.get("qualified_name")
                if qn is None:
                    continue
                for m_key in declares_by_class.get(child_key, ()):
                    m_name = work.nodes[m_key].props.get("name")
                    target_qn = f"{qn}.{m_name}"
                    for x_key in ext_fn_by_qn.get(target_qn, ()):
                        x_arity = work.nodes[x_key].props.get("arity")
                        m_arity = work.nodes[m_key].props.get("arity")
                        override_rows.append(
                            (
                                m_key,
                                x_key,
                                {
                                    "source": "inherits+external-signature",
                                    "sig_compatible": (
                                        x_arity if x_arity is not None else -1
                                    )
                                    == (
                                        m_arity if m_arity is not None else -2
                                    ),
                                },
                            )
                        )

        work.delete_edges("OVERRIDES")
        for start, end, props in override_rows:
            work.upsert_edge("OVERRIDES", start, end, props)

        # -- family 4: self-registration dispatch --------------------------------
        ast_classes: dict[tuple[str, int], ast.ClassDef] = {}
        ast_bases: list[tuple[Any, ...]] = []
        for path in iter_python_files(root):
            tree = parse_python_ast(path)
            if tree is None:
                continue
            for node in tree.body:
                if not isinstance(node, ast.ClassDef):
                    continue
                ast_classes[(path.as_posix(), node.lineno)] = node
                found = structure_mod.subclass_registry(node)
                if found:
                    factory_name, factory_line, attribute, registry = found
                    ast_bases.append(
                        (
                            path.as_posix(),
                            node.lineno,
                            node.name,
                            factory_name,
                            factory_line,
                            attribute,
                            registry,
                        )
                    )

        class_by_coord: dict[tuple[Any, Any], list[NodeKey]] = {}
        for key, node in work.nodes.items():
            if "Class" in node.labels:
                class_by_coord.setdefault(coord(node), []).append(key)
        func_by_coord: dict[tuple[Any, Any], list[NodeKey]] = {}
        for key, node in work.nodes.items():
            if "Function" in node.labels:
                func_by_coord.setdefault(coord(node), []).append(key)

        registered = 0
        dispatches = 0
        for (
            base_path,
            base_line,
            _name,
            factory_name,
            factory_line,
            attribute,
            registry,
        ) in ast_bases:
            base_coord = (base_path, base_line)
            base_keys = class_by_coord.get(base_coord, [])
            if not base_keys:
                continue
            impl_coords: set[tuple[Any, Any]] = set()
            for base_key in base_keys:
                for impl_key in reachable_classes(base_key, inherits_in):
                    impl = work.nodes.get(impl_key)
                    if impl is not None and "Class" in impl.labels:
                        impl_coords.add(coord(impl))
            factory_keys = func_by_coord.get((base_path, factory_line), [])
            if not factory_keys:
                continue
            for impl_coord in sorted(impl_coords, key=repr):
                cls = ast_classes.get(impl_coord)
                if cls is None:
                    continue
                value = (
                    structure_mod.class_literal(cls, attribute)
                    if attribute
                    else None
                )
                if attribute and value is None:
                    continue
                impl_keys = class_by_coord.get(impl_coord, [])
                registered += len(impl_keys) * len(base_keys)
                dispatches += len(impl_keys) * len(factory_keys)
                for impl_key in impl_keys:
                    for base_key in base_keys:
                        work.upsert_edge(
                            "REGISTERED_IN",
                            impl_key,
                            base_key,
                            {
                                "attribute": attribute,
                                "value": value or "",
                                "registry": registry,
                                "source": "ast",
                            },
                        )
                    for factory_key in factory_keys:
                        work.upsert_edge(
                            "DISPATCHES_TO",
                            factory_key,
                            impl_key,
                            {
                                "attribute": attribute,
                                "value": value or "",
                                "registry": registry,
                                "method": "self-registration",
                                "confidence": "over-approximation",
                                "source": "ast+inherits",
                            },
                        )

        return StageResult(
            ops=tuple(ops),
            meta={
                "structure": {
                    "modules": len(modules),
                    "decorates": len(deco_rows),
                    "raises": len(raise_rows),
                    "declares": len(declares),
                    "overrides": len(override_rows),
                    "registered_in": registered,
                    "dispatches_to": dispatches,
                }
            },
        )


__all__ = ["DeriveStructure"]
