"""Extract parameter names, arity, and serialized sig_spec from Python ASTs."""

from __future__ import annotations

import ast
import json
from pathlib import Path
from typing import Any

from .sources import FnNode, is_fn_node, iter_python_files, parse_python_ast


def positional_params(node: FnNode, is_method: bool) -> list[str]:
    """Parameters the caller supplies positionally, stripping the receiver."""
    names = [a.arg for a in node.args.posonlyargs] + [a.arg for a in node.args.args]
    if is_method and names:
        names = names[1:]
    return names


def method_flags(tree: ast.AST) -> dict[int, bool]:
    """Map ``id(fn_node)`` -> whether it is a bound method inside a class."""
    flags: dict[int, bool] = {}
    for cls in ast.walk(tree):
        if not isinstance(cls, ast.ClassDef):
            continue
        for member in cls.body:
            if not is_fn_node(member):
                continue
            static = any(
                isinstance(dec, ast.Name) and dec.id == "staticmethod"
                for dec in member.decorator_list
            )
            flags[id(member)] = not static
    return flags


def sig_spec(node: FnNode, is_method: bool) -> str:
    """JSON list of ``{name, kind, default}`` for every parameter, in order."""
    args = node.args
    pos = list(args.posonlyargs) + list(args.args)
    n_posonly = len(args.posonlyargs)
    n_defaults = len(args.defaults)
    entries = []
    for i, a in enumerate(pos):
        kind = "posonly" if i < n_posonly else "pos_or_kw"
        has_default = i >= len(pos) - n_defaults
        entries.append({"name": a.arg, "kind": kind, "default": has_default})
    if is_method and entries:
        entries = entries[1:]
    if args.vararg is not None:
        entries.append({"name": args.vararg.arg, "kind": "var_pos", "default": False})
    for a, d in zip(args.kwonlyargs, args.kw_defaults):
        entries.append({"name": a.arg, "kind": "kwonly", "default": d is not None})
    if args.kwarg is not None:
        entries.append({"name": args.kwarg.arg, "kind": "var_kw", "default": False})
    return json.dumps(entries)


def rows_for(root: Path) -> list[dict[str, Any]]:
    """Collect parameter metadata for every function and method under ``root``."""
    rows = []
    for path in iter_python_files(root):
        tree = parse_python_ast(path)
        if tree is None:
            continue
        methods = method_flags(tree)
        for node in ast.walk(tree):
            if not is_fn_node(node):
                continue
            names = positional_params(node, methods.get(id(node), False))
            n_posonly = len(node.args.posonlyargs)
            n_defaults = len(node.args.defaults)
            rows.append(
                {
                    "path": path.as_posix(),
                    "line": node.lineno,
                    "params": names,
                    "arity": len(names),
                    "n_defaults": n_defaults,
                    "kwonly": [a.arg for a in node.args.kwonlyargs],
                    "kwonly_required": [
                        a.arg
                        for a, d in zip(node.args.kwonlyargs, node.args.kw_defaults)
                        if d is None
                    ],
                    "vararg": node.args.vararg is not None,
                    "varkw": node.args.kwarg is not None,
                    "posonly": n_posonly,
                    "sig_spec": sig_spec(node, methods.get(id(node), False)),
                }
            )
    return rows


__all__ = ["method_flags", "positional_params", "rows_for", "sig_spec"]
