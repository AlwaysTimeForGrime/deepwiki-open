"""Parameter extraction: the receiver is positional, not named.

``OVERRIDES`` matches on arity and parameter names, so a method whose first
parameter is not called ``self`` or ``cls`` would look like a different
signature if the receiver were identified by name.
"""

from __future__ import annotations

import ast

from cerberus_bench.reflex.helpers.params import method_flags, positional_params


def _function(source: str, name: str = "f") -> ast.FunctionDef:
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(name)


def test_receiver_is_stripped_whatever_it_is_called() -> None:
    fn = _function("class K:\n    def f(subcls, value):\n        pass\n")

    assert positional_params(fn, is_method=True) == ["value"]


def test_plain_function_keeps_every_parameter() -> None:
    fn = _function("def f(self, value):\n    pass\n")

    assert positional_params(fn, is_method=False) == ["self", "value"]


def test_static_method_is_not_a_bound_method() -> None:
    tree = ast.parse("class K:\n    @staticmethod\n    def f(value):\n        pass\n")
    flags = method_flags(tree)
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef))

    assert flags[id(fn)] is False
    assert positional_params(fn, is_method=flags[id(fn)]) == ["value"]


def test_method_flags_only_mark_class_body_members() -> None:
    tree = ast.parse(
        "def outer():\n    def inner(self):\n        pass\n\n"
        "class K:\n    def method(self):\n        pass\n"
    )
    flags = method_flags(tree)

    assert len(flags) == 1
    assert next(iter(flags.values())) is True
