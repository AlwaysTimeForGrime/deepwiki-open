from __future__ import annotations

import ast
from typing import assert_type

from cerberus_bench.reflex.helpers.sources import (
    DefNode,
    FnNode,
    is_def_node,
    is_fn_node,
)


def test_ast_predicates_runtime_classification() -> None:
    tree = ast.parse(
        "def sync_fn(): pass\n"
        "async def async_fn(): pass\n"
        "class Widget: pass\n"
        "anon = lambda x: x\n"
    )
    fn_def, async_def, cls_def, assign = tree.body
    assert isinstance(assign, ast.Assign)
    lam = assign.value

    assert is_fn_node(fn_def)
    assert is_fn_node(async_def)
    assert not is_fn_node(cls_def)
    assert not is_fn_node(assign)
    assert not is_fn_node(lam)

    assert is_def_node(fn_def)
    assert is_def_node(async_def)
    assert is_def_node(cls_def)
    assert not is_def_node(assign)
    assert not is_def_node(lam)


def test_ast_predicates_static_narrowing() -> None:
    tree = ast.parse("def f(): pass\nasync def af(): pass\nclass C: pass\n")
    labels: list[tuple[str, str]] = []
    for stmt in tree.body:
        if not is_def_node(stmt):
            continue
        assert_type(stmt, DefNode)
        if is_fn_node(stmt):
            assert_type(stmt, FnNode)
            labels.append(("Function", stmt.name))
        else:
            assert_type(stmt, ast.ClassDef)
            labels.append(("Class", stmt.name))
    assert labels == [("Function", "f"), ("Function", "af"), ("Class", "C")]
