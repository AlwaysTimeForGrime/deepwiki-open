"""Pure structural AST and SCIP helpers for DeriveStructure."""

from __future__ import annotations

import ast
import re

from .positions import AstPosition, ScipPosition, ast_pos_to_scip, callee_token_pos
from .sources import is_fn_node


def _names_self(expr: ast.AST, cls_name: str, receiver: str | None) -> bool:
    """Return True when ``expr`` names either the class or its receiver."""
    return isinstance(expr, ast.Name) and expr.id in {cls_name, receiver}


def subclass_registry(cls: ast.ClassDef) -> tuple[str, int, str, str] | None:
    """Detect the ``__init_subclass__`` self-registration idiom on a class."""
    registry = None
    guard = None
    # pyrefly: ignore[internal-error]
    for node in cls.body:
        if not is_fn_node(node):
            continue
        if node.name != "__init_subclass__":
            continue
        cls_arg = node.args.args[0].arg if node.args.args else "cls"
        for inner in ast.walk(node):
            if (
                isinstance(inner, ast.Call)
                and isinstance(inner.func, ast.Name)
                and inner.func.id == "getattr"
                and len(inner.args) >= 2
                and isinstance(inner.args[1], ast.Constant)
                and isinstance(inner.args[1].value, str)
            ):
                guard = inner.args[1].value
        for inner in ast.walk(node):
            if isinstance(inner, ast.Assign):
                target, value = inner.targets[0], inner.value
            elif isinstance(inner, ast.AugAssign):
                target, value = inner.target, inner.value
            else:
                continue
            if not isinstance(value, ast.Name) or value.id != cls_arg:
                continue
            if not isinstance(target, ast.Subscript):
                continue
            container = target.value
            if isinstance(container, ast.Attribute) and _names_self(
                container.value, cls.name, cls_arg
            ):
                registry = container.attr
                break
    if registry is None:
        return None

    factory = None
    for node in cls.body:
        if not is_fn_node(node):
            continue
        if node.name == "__init_subclass__":
            continue
        receiver = node.args.args[0].arg if node.args.args else None
        for inner in ast.walk(node):
            reads = (
                isinstance(inner, ast.Subscript)
                and isinstance(inner.ctx, ast.Load)
                and isinstance(inner.value, ast.Attribute)
                and inner.value.attr == registry
                and _names_self(inner.value.value, cls.name, receiver)
            ) or (
                isinstance(inner, ast.Call)
                and isinstance(inner.func, ast.Attribute)
                and inner.func.attr == "get"
                and isinstance(inner.func.value, ast.Attribute)
                and inner.func.value.attr == registry
                and _names_self(inner.func.value.value, cls.name, receiver)
            )
            if reads:
                factory = node
                break
        if factory:
            break
    if factory is None:
        return None
    return factory.name, factory.lineno, guard or "", registry


def class_literal(cls: ast.ClassDef, attribute: str) -> str | None:
    """Return the string literal a class body assigns to ``attribute``."""
    for node in cls.body:
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
            and any(isinstance(t, ast.Name) and t.id == attribute for t in node.targets)
        ):
            return node.value.value
    return None


def expr_position(node: ast.AST) -> AstPosition | None:
    """Return the AST position of the resolvable name token in ``node``."""
    return callee_token_pos(node)


def scip_key(pos: AstPosition, lines: list[str], encoding: int) -> ScipPosition:
    """Convert an AST ``(line, byte-col)`` position to SCIP coordinates."""
    return ast_pos_to_scip(pos, lines, encoding)


def name_of(symbol: str) -> str:
    """Extract the bare name from a SCIP symbol string."""
    s = symbol.rstrip(".#")
    s = re.sub(r"\.\(\$?[^)]*\)", "", s)
    s = re.sub(r"\((?:\+\d+)?\)\.?$", "", s)
    part = re.split(r"[/#]", s)[-1]
    part = re.sub(r"^`([^`]+)`$", r"\1", part)
    if ")." in part:
        part = part.rsplit(").", 1)[1]
    return part or symbol


def qualified_name_of(symbol: str) -> str | None:
    """Return ``<module>.<name>`` from a SCIP symbol."""
    s = symbol.rstrip(".#")
    s = re.sub(r"\([^)]*\)\.?$", "", s)
    match = re.match(r"^.*`([^`]*)`/([^/`]+)$", s) or re.match(
        r"^.*?([\w.\-]+)/([^/`]+)$", s
    )
    if not match:
        return None
    module, name = match.group(1), match.group(2)
    if not module or not name:
        return None
    return f"{module}.{name}"


__all__ = [
    "class_literal",
    "expr_position",
    "name_of",
    "qualified_name_of",
    "scip_key",
    "subclass_registry",
]
