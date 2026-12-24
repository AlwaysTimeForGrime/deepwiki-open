"""Provider-free AST helpers for CPG derivation.

Shared by the legacy ``cpg`` writer and the graph-native ``DeriveCpg`` stage:
def-in-def nesting, return-annotation parsing, and type-reference roles.
"""

from __future__ import annotations

import ast
from collections.abc import Iterator
from typing import Literal

from .sources import DEF_TYPES, DefNode, is_def_node


def _enclosing_def_parents(
    tree: ast.Module,
) -> Iterator[tuple[DefNode | None, DefNode]]:
    """Yield (parent_node, child_node) for def-in-def AST nesting."""

    def visit(
        node: ast.AST, parent: DefNode | None
    ) -> Iterator[tuple[DefNode | None, DefNode]]:
        for child in ast.iter_child_nodes(node):
            if is_def_node(child):
                yield parent, child
                yield from visit(child, child)
            else:
                yield from visit(child, parent)

    yield from visit(tree, None)


def _return_annotation(signature: str) -> ast.expr | None:
    """Parse ``name(args) -> ret`` signature text into its return annotation."""
    try:
        # signatures are stored without the ``def`` keyword
        tree = ast.parse(f"def {signature}:\n    pass")
    except (SyntaxError, ValueError):
        return None
    fn = tree.body[0]
    return getattr(fn, "returns", None)


def _type_refs(expr: ast.AST) -> dict[str, str]:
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

    def collect(node: ast.AST, in_type_arg: bool, in_union: bool) -> None:
        role = "type_arg" if in_type_arg else ("union" if in_union else "direct")
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            try:
                inner = ast.parse(node.value, mode="eval")
            except (SyntaxError, ValueError):
                return
            collect(inner.body, in_type_arg, in_union)
            return
        if isinstance(node, ast.Name):
            add(node.id, role)
            return
        if isinstance(node, ast.Attribute):
            add(node.attr, role)
            return
        if isinstance(node, ast.Subscript):
            head = _type_refs_shallow(node.value)
            special = set(head) & {"Annotated", "Literal"}
            if special == {"Annotated"}:
                # first arg is the type at *this* position; metadata is not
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
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
            collect(node.left, in_type_arg, True)
            collect(node.right, in_type_arg, True)
            return
        # Tuple/List displays (and anything else with .elts) recurse per item
        elts = getattr(node, "elts", None)
        if elts:
            for elt in elts:
                collect(elt, in_type_arg, in_union)

    collect(expr, False, False)
    return refs


def _type_refs_shallow(expr: ast.AST) -> set[str]:
    """Terminal names of a subscript head only (``list`` in ``list[Foo]``)."""
    if isinstance(expr, ast.Name):
        return {expr.id}
    if isinstance(expr, ast.Attribute):
        return {expr.attr}
    return set()


def _label_of(node: DefNode) -> Literal["Class", "Function"]:
    if isinstance(node, ast.ClassDef):
        return "Class"
    return "Function"


def _def_line(node: DefNode) -> int | None:
    """Line number matching the SCIP def occurrence (the ``def``/``class`` line)."""
    return getattr(node, "lineno", None)


def _unparse(expr: ast.AST) -> str:
    try:
        return ast.unparse(expr)
    except Exception:
        return ""


__all__ = [
    "DEF_TYPES",
    "_def_line",
    "_enclosing_def_parents",
    "_label_of",
    "_return_annotation",
    "_type_refs",
    "_type_refs_shallow",
    "_unparse",
]
