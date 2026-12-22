"""Store method parameter names and arity so OVERRIDES can be matched on shape.

python fill_params.py --root bench --write
"""

from __future__ import annotations

import argparse
import ast
import json
import os
from pathlib import Path

from neo4j import GraphDatabase

from .paths import REPO

# Directories that never contain project source worth indexing.
_SKIP_DIRS = {".venv", "__pycache__", "_build", "data"}


def positional_params(
    # pyrefly: ignore[missing-attribute]
    node: ast.FunctionDef | ast.AsyncFunctionDef, is_method: bool
) -> list[str]:
    """Parameters the caller supplies, without the implicit receiver.

    The receiver is identified by position and binding, not by name: a method's
    first positional parameter is the instance whatever it is called
    (``self``/``cls`` is a convention, and ``__init_subclass__(subcls)`` is legal
    Python). Static methods and plain functions keep every parameter.

    This matters beyond tidiness: ``OVERRIDES`` matches on arity and parameter
    names, so an unstripped receiver makes an override look like a different
    signature.

    Args:
        node: The function or method definition to inspect.
        is_method: Whether ``node`` is bound as a method (i.e. defined directly
            inside a class and not decorated ``@staticmethod``).

    Returns:
        The ordered names of positional parameters, with the receiver removed
        for bound methods.
    """
    names = [a.arg for a in node.args.posonlyargs] + [a.arg for a in node.args.args]  # pyrefly: ignore[missing-attribute]
    if is_method and names:
        # Drop the implicit receiver regardless of what it is named.
        names = names[1:]
    return names


# pyrefly: ignore[missing-attribute]
def method_flags(tree: ast.AST) -> dict[int, bool]:
    """Map each method definition node to whether it is a bound method.

    Only direct members of a class body are considered; nested functions and
    functions inside methods are not methods. ``id(node)`` is used as the key
    because ``ast.walk`` yields the same objects later, and ``id`` avoids
    relying on ``ast`` nodes being hashable.

    Args:
        tree: A parsed module AST.

    Returns:
        Mapping from ``id(FunctionDef | AsyncFunctionDef)`` to ``True`` for
        bound methods and ``False`` for ``@staticmethod`` members.
    """
    flags: dict[int, bool] = {}
    # pyrefly: ignore[missing-attribute]
    for cls in ast.walk(tree):
        # pyrefly: ignore[missing-attribute]
        if not isinstance(cls, ast.ClassDef):
            continue
        for member in cls.body:
            # pyrefly: ignore[missing-attribute]
            if not isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            static = any(
                # pyrefly: ignore[missing-attribute]
                isinstance(dec, ast.Name) and dec.id == "staticmethod"
                for dec in member.decorator_list
            )
            flags[id(member)] = not static
    return flags


# pyrefly: ignore[missing-attribute]
def sig_spec(node, is_method: bool) -> str:  # pyrefly: ignore[implicit-any-parameter]
    """JSON list of ``{name, kind, default}`` for every parameter, in order.

    This is the lossless form the flat ``params``/``arity``/``kwonly`` props
    cannot express: ``inspect.Signature.bind`` needs each parameter's kind
    (positional-only vs positional-or-keyword vs keyword-only vs ``*``/``**``)
    and whether it has a default. The receiver is stripped for bound methods,
    matching ``positional_params``.
    """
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


# pyrefly: ignore[implicit-any-type-argument]
def rows_for(root: Path) -> list[dict]:
    """Collect parameter metadata for every function and method under ``root``.

    Each row carries the file path, definition line, the caller-supplied
    positional parameter names, and their count.

    Args:
        root: Project root directory to scan (e.g. ``bench`` or ``api``).

    Returns:
        Rows of the form ``{"path", "line", "params", "arity"}``.
    """
    rows = []
    for path in sorted(root.rglob("*.py")):
        if any(p in _SKIP_DIRS for p in path.parts):
            continue
        try:
            # pyrefly: ignore[missing-attribute]
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        methods = method_flags(tree)
        # pyrefly: ignore[missing-attribute]
        for node in ast.walk(tree):
            # pyrefly: ignore[missing-attribute]
            if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                continue
            names = positional_params(node, methods.get(id(node), False))
            n_posonly = len(node.args.posonlyargs)  # pyrefly: ignore[missing-attribute]
            # `names`/`arity` now include posonlyargs, so defaults align to the
            # tail of the full positional list — count them directly.
            n_defaults = len(node.args.defaults)  # pyrefly: ignore[missing-attribute]
            rows.append(
                {
                    "path": path.as_posix(),
                    "line": node.lineno,
                    "params": names,
                    "arity": len(names),
                    "n_defaults": n_defaults,
                    "kwonly": [a.arg for a in node.args.kwonlyargs],  # pyrefly: ignore[missing-attribute]
                    # kw_defaults is parallel to kwonlyargs; None = required.
                    "kwonly_required": [
                        a.arg
                        for a, d in zip(
                            node.args.kwonlyargs, node.args.kw_defaults  # pyrefly: ignore[missing-attribute]
                        )
                        if d is None
                    ],
                    "vararg": node.args.vararg is not None,  # pyrefly: ignore[missing-attribute]
                    "varkw": node.args.kwarg is not None,  # pyrefly: ignore[missing-attribute]
                    "posonly": n_posonly,  # pyrefly: ignore[missing-attribute]
                    "sig_spec": sig_spec(node, methods.get(id(node), False)),
                }
            )
    return rows


# Module-level so the graph-view stage and tests share the write shape.
PARAMS_UPDATE = """
UNWIND $rows AS row
MATCH (f:Function {path: row.path, line_number: row.line})
SET f.params = row.params, f.arity = row.arity,
    f.n_defaults = row.n_defaults, f.kwonly = row.kwonly,
    f.kwonly_required = row.kwonly_required,
    f.vararg = row.vararg, f.varkw = row.varkw, f.posonly = row.posonly,
    f.sig_spec = row.sig_spec
RETURN count(f) AS n
"""


def main() -> int:
    """Parse ``--root``/``--write`` args, extract parameter rows, and optionally
    persist them to Neo4j.

    Returns:
        Process exit code (``0`` on success).
    """
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="bench")
    ap.add_argument("--write", action="store_true")
    ap.add_argument(
        "--db",
        type=Path,
        help="embedded relate .rl target; default is the NEO4J_* driver",
    )
    args = ap.parse_args()
    rows = rows_for(REPO / args.root)
    print(f"functions with params: {len(rows)}")
    if not args.write:
        return 0
    if args.db:
        from .relate_session import connect

        driver = connect(args.db)
    else:
        driver = GraphDatabase.driver(
            os.environ["NEO4J_URI"],
            auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
        )
    with driver.session(database="neo4j") as s:
        total = 0
        for i in range(0, len(rows), 1000):
            # pyrefly: ignore[unsupported-operation]
            total += s.run(
                PARAMS_UPDATE,
                rows=rows[i : i + 1000],
            ).single()["n"]
        print("updated:", total)
    driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
