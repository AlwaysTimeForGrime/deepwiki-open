"""Provider-free AST helpers for CPG derivation.

Shared by the legacy ``cpg`` writer and the graph-native ``DeriveCpg`` stage:
def-in-def nesting, return-annotation parsing, and type-reference roles.
"""

from __future__ import annotations

import ast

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


def _unparse(expr) -> str:  # pyrefly: ignore[implicit-any-parameter]
    try:
        # pyrefly: ignore[missing-attribute]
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
