"""Resolve external SCIP symbols to stub/source signatures — experimental.

``external_scip.py`` turns external *call* symbols into bare
``ExternalFunction`` nodes (name/module only). The repo ships stubs —
``typings/`` (per-dist ``.pyi``), a vendored typeshed under
``typings/jedi/third_party/typeshed``, and site-packages sources — so the
signatures those nodes lack are recoverable deterministically:

1. Parse each external symbol's ``scip-python python <dist> <ver> <module>/<rest>``
   envelope into module path + descriptor.
2. Locate the defining file by probing stub roots (``.pyi`` preferred over
   ``.py``; typeshed ``stdlib/`` and ``stubs/`` layouts handled).
3. ``ast.parse`` the file and extract the def's signature — params, defaults,
   kwonly, ``*args``/``**kwargs``, return annotation — then upsert
   ``ExternalFunction``/``ExternalClass`` nodes keyed on the same
   ``qualified_name`` dialect ``external_scip.py`` uses, so edges merge.

Module/variable/parameter descriptors (``:``, ``.``, ``().(x)``) are skipped.

    python -m cerberus_bench.reflex.stubresolve --scip index.scip --root bench --write
"""

from __future__ import annotations

import argparse
import ast
import os
import re
from collections import defaultdict
from functools import cache
from pathlib import Path
from typing import Any

from neo4j import GraphDatabase

from . import scip_pb2
from .indexcheck import require_consistent
from .paths import REPO


SCIP_PREFIX = "scip-python"

# descriptor suffix -> (node label, kind tag); order matters, check longest first
DESCRIPTORS = (
    ("().", "ExternalFunction", "function"),
    ("#", "ExternalClass", "class"),
)


def parse_symbol(symbol: str) -> tuple[str, str, str, str, str] | None:
    """Split a SCIP symbol into ``(dist, version, module, qual, kind)``.

    ``qual`` is the ``#``-joined member path with ``#`` preserved for the
    walker (``Class#method``); ``kind`` is ``function`` or ``class``.

    Args:
        symbol: Raw SCIP symbol string.

    Returns:
        The tuple, or ``None`` for non ``scip-python`` symbols, modules
        (``:``), terms (``.`), parameter refs and unknowns.
    """
    if not symbol.startswith(SCIP_PREFIX + " ") or "__unknown__" in symbol:
        return None
    parts = symbol.split(" ", 4)
    if len(parts) < 5:
        return None
    _, _, dist, version, tail = parts
    if "/" not in tail:
        return None
    module_raw, rest = tail.split("/", 1)
    module = module_raw.strip("`").replace("/", ".")
    for suffix, label, kind in DESCRIPTORS:
        if rest.endswith(suffix):
            body = rest[: -len(suffix)]
            if not body or body == "__init__":
                return None
            return dist, version, module, body, kind
    return None  # ':' module, '.' term, '().(x)' param — no node


def candidate_files(module: str, dist: str, roots: list[tuple[Path, bool]]) -> list[Path]:
    """Ordered candidate paths for a module across stub roots.

    Args:
        module: Dotted module path (``diskcache.core``).
        dist: Distribution name from the symbol (``diskcache``).
        roots: ``(path, dist_scoped)`` pairs; dist-scoped roots prepend the
            normalized distribution directory (``typings/<dist>/``,
            ``typeshed/stubs/<dist>/``).

    Returns:
        Existing candidate files, stubs before sources.
    """
    rel = module.replace(".", "/")
    dist_dir = re.sub(r"[-_.]+", "_", dist.lower())
    names = (rel + ".pyi", rel + "/__init__.pyi", rel + ".py", rel + "/__init__.py")
    out = []
    for root, scoped in roots:
        bases = [root / dist_dir, root] if scoped else [root]
        for base in bases:
            for name in names:
                p = base / name
                if p.is_file():
                    out.append(p)
    return out


def parse_file(path: Path):
    """Parse one stub or source file."""
    try:
        # pyrefly: ignore[missing-attribute]
        return ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError, ValueError):
        return None


# pyrefly: ignore[missing-attribute]
def find_def(tree: ast.AST, qual: str):
    """Walk ``Class#member``/``func`` segments to the defining AST node.

    Args:
        tree: Parsed module AST.
        qual: ``#``-separated member path from the symbol body.

    Returns:
        ``(node, is_method)`` or ``None``.
    """
    segments = [s for s in re.split(r"[#.]", qual) if s and s != "__init__"]  # pyrefly: ignore[internal-error]
    if not segments:
        return None
    # pyrefly: ignore[missing-attribute]
    current: list[ast.AST] = list(ast.iter_child_nodes(tree))
    node = None
    is_method = False
    for i, seg in enumerate(segments):  # pyrefly: ignore[internal-error]
        found = None
        for child in current:
            # pyrefly: ignore[missing-attribute]
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and child.name == seg:
                found = child
                break
        if found is None:
            return None
        node = found
        is_method = (
            # pyrefly: ignore[missing-attribute]
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and i > 0
        )
        # pyrefly: ignore[missing-attribute]
        current = list(ast.iter_child_nodes(node)) if i < len(segments) - 1 else []
    return (node, is_method) if node is not None else None


# pyrefly: ignore[missing-attribute]
def signature_of(
    # pyrefly: ignore[missing-attribute]
    node: ast.FunctionDef | ast.AsyncFunctionDef, is_method: bool
) -> dict[str, object]:
    """Extract signature properties from a function/method def node.

    Args:
        node: ``ast.FunctionDef``/``ast.AsyncFunctionDef``.
        is_method: Whether the def is a class member (receiver stripped,
            matching ``params.py`` convention).

    Returns:
        Property dict for the ExternalFunction node.
    """
    a = node.args  # pyrefly: ignore[missing-attribute]
    names = [x.arg for x in a.posonlyargs] + [x.arg for x in a.args]  # pyrefly: ignore[missing-attribute]
    if is_method and names:
        names = names[1:]
    return {
        "params": names,
        "arity": len(names),
        "n_defaults": len(a.defaults),  # pyrefly: ignore[missing-attribute]
        "kwonly": [x.arg for x in a.kwonlyargs],  # pyrefly: ignore[missing-attribute]
        "vararg": a.vararg is not None,  # pyrefly: ignore[missing-attribute]
        "varkw": a.kwarg is not None,  # pyrefly: ignore[missing-attribute]
        "posonly": len(a.posonlyargs),  # pyrefly: ignore[missing-attribute]
        "returns": ast.unparse(node.returns) if node.returns else None,  # pyrefly: ignore[missing-attribute]
    }


# pyrefly: ignore[missing-attribute]
def class_signature(node: ast.ClassDef) -> dict[str, object]:
    """Extract base classes from a ``ast.ClassDef``.

    Args:
        node: The class def node.

    Returns:
        Property dict for the ExternalClass node.
    """
    bases = []
    for b in node.bases:  # pyrefly: ignore[missing-attribute]
        try:
            bases.append(ast.unparse(b))  # pyrefly: ignore[missing-attribute]
        except Exception:
            pass
    return {"bases": bases}


def main(argv: list[str] | None = None, *, graph_driver: Any = None) -> int:
    """Resolve external symbols against stub roots and upsert signatured nodes."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--scip", type=Path, required=True)
    ap.add_argument("--root", type=Path, default=None)
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--site-packages", type=Path, default=None)
    ap.add_argument("--typeshed", type=Path, default=None)
    args = ap.parse_args(argv)
    read_stub = cache(parse_file)
    root = (REPO / (args.root or "bench")).resolve()

    typings = REPO / "typings"
    typeshed = args.typeshed or typings / "jedi" / "third_party" / "typeshed"
    site_packages = args.site_packages or (root / ".venv" / "Lib" / "site-packages")
    roots: list[tuple[Path, bool]] = [
        (typings, False),
        (site_packages, False),
        (typeshed / "stdlib", False),
        (typeshed / "stubs", True),
    ]

    # pyrefly: ignore[missing-attribute]
    index = scip_pb2.Index()
    index.ParseFromString(args.scip.read_bytes())
    require_consistent(index, str(args.scip))

    in_index = {
        occ.symbol
        for doc in index.documents
        for occ in doc.occurrences
        if occ.symbol_roles & 1
    }

    # unique external symbols -> parsed form
    parsed: dict[str, tuple[str, str, str, str, str]] = {}
    for doc in index.documents:
        for occ in doc.occurrences:
            sym = occ.symbol
            if sym in in_index or sym in parsed:
                continue
            p = parse_symbol(sym)
            if p is not None:
                parsed[sym] = p

    nodes: dict[str, dict[str, object]] = {}
    misses: dict[str, int] = defaultdict(int)
    for sym, (dist, version, module, qual, kind) in parsed.items():
        qual_name = f"{module}.{qual.replace('#', '.')}"
        name = qual.split("#")[-1].split(".")[-1]
        files = candidate_files(module, dist, roots)
        if not files:
            misses[module.split(".")[0]] += 1
            continue
        found = False
        for f in files:
            tree = read_stub(f)
            if tree is None:
                continue
            hit = find_def(tree, qual)
            if hit is None:
                continue
            node, is_method = hit
            props: dict[str, object] = {
                "qualified_name": qual_name,
                "name": name,
                "module": module,
                "lang": "python",
                "dist": dist,
                "version": version,
                "stub_path": f.as_posix(),
            }
            # Label follows the resolved def, not the descriptor — a `().`
            # symbol can land on a ClassDef (constructor-callable).
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):  # pyrefly: ignore[missing-attribute]
                props.update(signature_of(node, is_method))
                label = "ExternalFunction"
            else:
                props.update(class_signature(node))
                label = "ExternalClass"
            nodes.setdefault(qual_name, {"label": label, **props})
            found = True
            break
        if not found:
            misses[module.split(".")[0] + ":def"] += 1

    by_label: dict[str, int] = defaultdict(int)
    for n in nodes.values():
        by_label[str(n["label"])] += 1
    print(f"external symbols parsed: {len(parsed)}")
    print(f"nodes resolved: {len(nodes)}  {dict(by_label)}")
    top_misses = sorted(misses.items(), key=lambda x: -x[1])[:8]  # pyrefly: ignore[implicit-any-lambda]
    print(f"misses: {sum(misses.values())}  top: {top_misses}")
    if not args.write:
        for q in list(nodes)[:8]:
            print("  e.g.", q, nodes[q].get("signature") or nodes[q].get("bases"))
        return 0

    d = graph_driver if graph_driver is not None else GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with d.session(database="neo4j") as s:
        # ExternalFunction identity is qualified_name; ExternalClass identity
        # is bare `name` (external_class_identity constraint) — merging on name
        # enriches the existing LSP-created class nodes in place.
        for label, key in (("ExternalFunction", "qualified_name"), ("ExternalClass", "name")):
            rows = [n for n in nodes.values() if n["label"] == label]
            for i in range(0, len(rows), 500):
                s.run(
                    f"""
                    UNWIND $rows AS row
                    MERGE (e:{label} {{{key}: row.{key}}})
                    SET e.name = row.name, e.module = row.module, e.lang = 'python',
                        e.qualified_name = row.qualified_name,
                        e.dist = row.dist, e.version = row.version,
                        e.stub_path = row.stub_path,
                        e.params = row.params, e.arity = row.arity,
                        e.n_defaults = row.n_defaults, e.kwonly = row.kwonly,
                        e.vararg = row.vararg, e.varkw = row.varkw,
                        e.posonly = row.posonly, e.returns = row.returns,
                        e.bases = row.bases
                    """,
                    rows=rows[i : i + 500],
                ).consume()
        print("nodes upserted:", len(nodes))
    if graph_driver is None:
        d.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
