"""CPG copypasta: lift two Code Property Graph semantics onto reflex nodes.

The CPG spec (cpg.joern.io) organizes code as a property graph where syntax
containment is explicit (``AST`` parent edges) and every expression carries a
type (``EVAL_TYPE``). Reflex already has the node inventory; this writer adds
the two cheapest CPG semantics that are missing:

1. ``CONTAINS`` for def-in-def nesting. Today every Function/Class hangs off
   its File, so "methods of class C" requires line-range arithmetic. The AST
   knows the real parent: a ``ClassDef`` body owns its methods, a
   ``FunctionDef`` body owns nested functions. Emits ``(parent)-[:CONTAINS]->
   (child)`` for Class/Function parents (module-level defs already have
   ``File-[:CONTAINS]``).

2. ``EVAL_TYPE`` edges from ``->`` return annotations to the Class /
   ExternalClass nodes they name. ``signature`` on Function nodes and
   ``returns`` on external nodes carry the annotation text; resolution is
   name-based with same-file preference — tier-1 provenance, ambiguous names
   are skipped rather than guessed. Each edge carries ``type_role``:
   ``direct`` (the annotation names the type itself), ``union`` (a member of
   ``X | Y``), or ``type_arg`` (a parameter of a generic — ``list[Foo]`` names
   ``Foo`` as an *element* type, so the edge must not read as "returns Foo").

    python -m cerberus_bench.reflex.cpg --root bench --write
"""

from __future__ import annotations

import argparse
import ast
import os
from pathlib import Path
from typing import Any

from neo4j import GraphDatabase

from .paths import REPO

# pyrefly: ignore[bad-assignment]

# pyrefly: ignore[missing-attribute]
DEF_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


# pyrefly: ignore[missing-attribute, implicit-any-parameter]
def _enclosing_def_parents(tree: ast.Module):
    """Yield (parent_node, child_node) for def-in-def AST nesting."""

    # pyrefly: ignore[missing-attribute, implicit-any-parameter]
    def visit(node, parent):
        # pyrefly: ignore[missing-attribute]
        for child in ast.iter_child_nodes(node):
            # pyrefly: ignore[missing-attribute]
            if isinstance(child, DEF_TYPES):
                yield parent, child
                yield from visit(child, child)
            else:
                yield from visit(child, parent)

    yield from visit(tree, None)


def _return_annotation(signature: str):
    """Parse ``name(args) -> ret`` signature text into its return annotation."""
    try:
        # signatures are stored without the ``def`` keyword
        # pyrefly: ignore[missing-attribute]
        tree = ast.parse(f"def {signature}:\n    pass")
    except (SyntaxError, ValueError):
        return None
    # pyrefly: ignore[missing-attribute]
    fn = tree.body[0]
    # pyrefly: ignore[missing-attribute]
    return getattr(fn, "returns", None)


def _type_refs(expr) -> dict[str, str]:  # pyrefly: ignore[implicit-any-parameter]
    """Type names referenced by an annotation, mapped to their role.

    Roles distinguish what an edge may claim: ``direct`` — the annotation is
    (or resolves through) the type itself; ``union`` — a member of ``X | Y``;
    ``type_arg`` — nested inside a generic subscript, i.e. an element/parameter
    type rather than the returned type. ``ast.Attribute`` chains resolve to
    their terminal name only — ``other.Foo`` yields ``Foo``, not ``other``.
    Quoted forward references are parsed and recursed.
    """
    refs: dict[str, str] = {}

    def rank(role: str) -> int:
        return {"direct": 0, "union": 1, "type_arg": 2}[role]

    def add(name: str, role: str) -> None:
        if name not in refs or rank(role) < rank(refs[name]):
            refs[name] = role

    # pyrefly: ignore[missing-attribute, implicit-any-parameter]
    def collect(node, in_type_arg: bool, in_union: bool) -> None:
        role = "type_arg" if in_type_arg else ("union" if in_union else "direct")
        # pyrefly: ignore[missing-attribute]
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            try:
                # pyrefly: ignore[missing-attribute]
                inner = ast.parse(node.value, mode="eval")
            except (SyntaxError, ValueError):
                return
            collect(inner.body, in_type_arg, in_union)
            return
        # pyrefly: ignore[missing-attribute]
        if isinstance(node, ast.Name):
            add(node.id, role)
            return
        # pyrefly: ignore[missing-attribute]
        if isinstance(node, ast.Attribute):
            add(node.attr, role)
            return
        # pyrefly: ignore[missing-attribute]
        if isinstance(node, ast.Subscript):
            # pyrefly: ignore[missing-attribute]
            head = _type_refs_shallow(node.value)
            special = set(head) & {"Annotated", "Literal"}
            if special == {"Annotated"}:
                # first arg is the type at *this* position; metadata is not
                # pyrefly: ignore[missing-attribute]
                sl = node.slice
                elts = getattr(sl, "elts", None)
                first = elts[0] if elts else sl
                collect(first, in_type_arg, in_union)
                return
            if special == {"Literal"}:
                return  # Literal args are values, never types
            for name in head:
                add(name, role)
            # Optional[X]/Union[X, Y] are unions in generic clothing: their
            # arguments are alternative types, not element types.
            if set(head) & {"Optional", "Union"}:
                collect(node.slice, in_type_arg, True)
            else:
                collect(node.slice, True, in_union)
            return
        # pyrefly: ignore[missing-attribute]
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            collect(node.left, in_type_arg, True)
            collect(node.right, in_type_arg, True)
            return
        # Tuple/List displays (and anything else with .elts) recurse per item
        # pyrefly: ignore[missing-attribute]
        elts = getattr(node, "elts", None)
        if elts:
            for elt in elts:
                collect(elt, in_type_arg, in_union)

    collect(expr, False, False)
    return refs


def _type_refs_shallow(expr) -> set[str]:  # pyrefly: ignore[implicit-any-parameter]
    """Terminal names of a subscript head only (``list`` in ``list[Foo]``)."""
    # pyrefly: ignore[missing-attribute]
    if isinstance(expr, ast.Name):
        return {expr.id}
    # pyrefly: ignore[missing-attribute]
    if isinstance(expr, ast.Attribute):
        return {expr.attr}
    return set()


def _label_of(node) -> str:  # pyrefly: ignore[implicit-any-parameter]
    # pyrefly: ignore[missing-attribute]
    if isinstance(node, ast.ClassDef):
        return "Class"
    return "Function"


def _def_line(node) -> int | None:  # pyrefly: ignore[implicit-any-parameter]
    """Line number matching the SCIP def occurrence (the ``def``/``class`` line)."""
    # pyrefly: ignore[missing-attribute]
    return getattr(node, "lineno", None)


def _type_match(row: dict[str, Any]) -> str:
    """MATCH clause for the type target, keyed on its label."""
    if row["tlabel"] == "ExternalClass":
        return "MATCH (t:ExternalClass {name: $tname})"
    return "MATCH (t:Class {name: $tname, path: $tpath, line_number: $tline})"


def main(argv: list[str] | None = None, *, graph_driver: Any = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", default="bench")
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)
    root = (REPO / args.root).resolve()

    driver = graph_driver if graph_driver is not None else GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )

    contain_rows: list[dict[str, Any]] = []
    eval_rows: list[dict[str, Any]] = []

    with driver.session() as session:
        files = [
            r["path"]
            for r in session.run(
                "MATCH (f:File) WHERE f.path STARTS WITH $root RETURN f.path AS path",
                root=root.as_posix(),
            )
        ]
        type_nodes: list[dict[str, Any]] = [
            dict(r)
            for r in session.run(
                """
                MATCH (t) WHERE t:Class OR t:ExternalClass
                RETURN t.name AS name, labels(t) AS labels, t.path AS path,
                       t.line_number AS line
                """
            )
        ]
        functions = [
            dict(r)
            for r in session.run(
                """
                MATCH (f:Function)
                RETURN f.path AS path, f.line_number AS line, f.signature AS sig
                """
            )
        ]
        externals = [
            dict(r)
            for r in session.run(
                """
                MATCH (e) WHERE e:ExternalFunction OR e:ExternalClass
                RETURN e.name AS name, e.qualified_name AS qn,
                       e.returns AS returns, labels(e) AS labels
                """
            )
        ]

    # --- pass 1: AST containment -------------------------------------
    py_files = [Path(p) for p in files if p.endswith(".py")]
    for path in py_files:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"))  # pyrefly: ignore[missing-attribute]
        except (OSError, SyntaxError):
            continue
        for parent, child in _enclosing_def_parents(tree):
            pline, cline = _def_line(parent), _def_line(child)
            if parent is None or pline is None or cline is None:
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

    # --- pass 2: EVAL_TYPE from return annotations -------------------
    by_name: dict[str, list[dict[str, Any]]] = {}
    for t in type_nodes:
        by_name.setdefault(str(t["name"]), []).append(t)

    def resolve(name: str, src_path: str | None) -> dict[str, Any] | None:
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

    seen_edges: set[tuple[str, str]] = set()
    for f in functions:
        sig = f["sig"]
        if not sig:
            continue
        ann = _return_annotation(str(sig))
        if ann is None:
            continue
        for name, role in sorted(_type_refs(ann).items()):
            target = resolve(name, f["path"] if f["path"] else None)
            if target is None:
                continue
            src_id = f"{f['path']}:{f['line']}"
            if (src_id, name) in seen_edges:
                continue
            seen_edges.add((src_id, name))
            eval_rows.append(
                {
                    "spath": f["path"],
                    "sline": f["line"],
                    "sqn": None,
                    "slabel": "Function",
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

    for e in externals:
        ret = e["returns"]
        if not ret:
            continue
        try:
            # pyrefly: ignore[missing-attribute]
            ann = ast.parse(str(ret), mode="eval")
        except (SyntaxError, ValueError):
            continue
        for name, role in sorted(_type_refs(ann).items()):
            target = resolve(name, None)
            if target is None:
                continue
            src_id = str(e["qn"] or e["name"])
            if (src_id, name) in seen_edges:
                continue
            seen_edges.add((src_id, name))
            eval_rows.append(
                {
                    "spath": None,
                    "sline": None,
                    "sqn": e["qn"],
                    "slabel": "ExternalClass"
                    if "ExternalClass" in e["labels"]
                    else "ExternalFunction",
                    "sname": e["name"],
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

    print(f"containment candidates: {len(contain_rows)}")
    print(f"eval_type candidates:   {len(eval_rows)}")

    if args.write:
        with driver.session() as session:
            # EVAL_TYPE is owned entirely by this writer, and pass 2 below
            # re-derives edges for *every* Function and external node in the
            # database (the queries are not root-scoped), so a full clear is
            # self-consistent. CONTAINS candidates come only from this root's
            # files, so its delete must be root-scoped or a build for one
            # root would erase def->def containment belonging to another.
            session.run(
                "MATCH ()-[r:EVAL_TYPE]->() DELETE r"
            ).consume()
            session.run(
                """
                MATCH (p)-[r:CONTAINS]->()
                WHERE (p:Function OR p:Class)
                  AND p.path STARTS WITH $root
                DELETE r
                """,
                root=root.as_posix() + "/",
            ).consume()
            for row in contain_rows:
                session.run(
                    f"""
                    MATCH (p:`{row['plabel']}` {{path: $ppath, line_number: $pline}})
                    MATCH (c:`{row['clabel']}` {{path: $cpath, line_number: $cline}})
                    MERGE (p)-[e:CONTAINS]->(c)
                    SET e.via = 'ast-cpg'
                    """,
                    **row,
                )
            for row in eval_rows:
                if row["spath"] is not None:
                    session.run(
                        """
                        MATCH (s:Function {path: $spath, line_number: $sline})
                        """
                        + _type_match(row)
                        + """
                        MERGE (s)-[e:EVAL_TYPE {via: 'return-annotation'}]->(t)
                        SET e.annotation = $ann, e.type_role = $role,
                            e.resolution_tier = 1
                        """,
                        **row,
                    )
                elif row["slabel"] == "ExternalClass":
                    session.run(
                        """
                        MATCH (s:ExternalClass {name: $sname})
                        """
                        + _type_match(row)
                        + """
                        MERGE (s)-[e:EVAL_TYPE {via: 'return-annotation'}]->(t)
                        SET e.annotation = $ann, e.type_role = $role,
                            e.resolution_tier = 1
                        """,
                        **row,
                    )
                else:
                    session.run(
                        """
                        MATCH (s:ExternalFunction {qualified_name: $sqn})
                        """
                        + _type_match(row)
                        + """
                        MERGE (s)-[e:EVAL_TYPE {via: 'return-annotation'}]->(t)
                        SET e.annotation = $ann, e.type_role = $role,
                            e.resolution_tier = 1
                        """,
                        **row,
                    )
        print("written")
    if graph_driver is None:
        driver.close()
    return 0


def _unparse(expr) -> str:  # pyrefly: ignore[implicit-any-parameter]
    try:
        # pyrefly: ignore[missing-attribute]
        return ast.unparse(expr)
    except Exception:
        return ""


if __name__ == "__main__":
    raise SystemExit(main())
