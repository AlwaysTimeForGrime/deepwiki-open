"""Provider-free helpers for stub-based external symbol enrichment.

Shared by the legacy ``stubresolve`` writer and the graph-native
``DeriveStubResolve`` stage: SCIP symbol parsing, stub-root candidate
lookup, AST def walking, signature extraction, and node resolution.
No graph driver or SCIP decoder dependency.
"""

from __future__ import annotations

import ast
import re
from collections import defaultdict
from functools import cache
from pathlib import Path
from typing import Any

from ..paths import REPO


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


def _venv_site_packages(root: Path) -> list[Path]:
    """Candidate ``.venv`` site-packages dirs across platform layouts.

    Windows venvs use ``Lib/site-packages``; POSIX venvs use
    ``lib/pythonX.Y/site-packages``. Both are returned (Windows layout
    first, preserving the historical precedence) so a project indexed on
    either platform resolves stubs; nonexistent dirs are harmless because
    :func:`candidate_files` only matches real files.
    """
    venv = root / ".venv"
    dirs = [venv / "Lib" / "site-packages"]
    dirs.extend(sorted(venv.glob("lib/python*/site-packages")))
    return dirs


def default_roots(
    root: Path,
    *,
    site_packages: Path | None = None,
    typeshed: Path | None = None,
) -> list[tuple[Path, bool]]:
    """Ordered ``(path, dist_scoped)`` stub roots for ``root``.

    Mirrors the standalone writer's defaults: repository ``typings/``,
    the project's ``.venv`` site-packages (both platform layouts),
    typeshed ``stdlib/``, and distribution-scoped typeshed ``stubs/``.
    """
    typings = REPO / "typings"
    typeshed = typeshed or typings / "jedi" / "third_party" / "typeshed"
    site_dirs = (
        [site_packages]
        if site_packages is not None
        else _venv_site_packages(root)
    )
    return [
        (typings, False),
        *((path, False) for path in site_dirs),
        (typeshed / "stdlib", False),
        (typeshed / "stubs", True),
    ]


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


def collect_parsed_symbols(index: Any) -> dict[str, tuple[str, str, str, str, str]]:
    """Unique external symbols -> parsed form, skipping in-index defs."""
    in_index = {
        occ.symbol
        for doc in index.documents
        for occ in doc.occurrences
        if occ.symbol_roles & 1
    }
    parsed: dict[str, tuple[str, str, str, str, str]] = {}
    for doc in index.documents:
        for occ in doc.occurrences:
            sym = occ.symbol
            if sym in in_index or sym in parsed:
                continue
            p = parse_symbol(sym)
            if p is not None:
                parsed[sym] = p
    return parsed


def resolve_stub_nodes(
    parsed: dict[str, tuple[str, str, str, str, str]],
    roots: list[tuple[Path, bool]],
) -> tuple[dict[str, dict[str, object]], dict[str, int]]:
    """Resolve parsed symbols to node props via stub files.

    Args:
        parsed: ``symbol -> (dist, version, module, qual, kind)`` from
            :func:`collect_parsed_symbols`.
        roots: Ordered ``(path, dist_scoped)`` stub roots.

    Returns:
        ``(nodes, misses)`` — ``nodes`` maps qualified name to
        ``{label, **props}``; ``misses`` counts unresolved top modules and
        ``module:def`` misses.
    """
    read_stub = cache(parse_file)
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

    return nodes, dict(misses)


__all__ = [
    "DESCRIPTORS",
    "SCIP_PREFIX",
    "candidate_files",
    "class_signature",
    "collect_parsed_symbols",
    "default_roots",
    "find_def",
    "parse_file",
    "parse_symbol",
    "resolve_stub_nodes",
    "signature_of",
]
