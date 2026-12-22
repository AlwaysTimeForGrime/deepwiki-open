"""Write File->File IMPORTS edges from parsed imports.

pyrefly's `--dependency-graph` is a *transitive* closure (a test file is listed
as depending on modules whose importers it imports), so it cannot back an
"IMPORTS" edge. Direct imports come from the AST; module names come from the
project layout.
"""

from __future__ import annotations

import argparse
import ast
import os
from pathlib import Path

from neo4j import GraphDatabase

from .paths import REPO, module_of


# pyrefly: ignore[bad-assignment]
def _package_attrs(path: Path) -> tuple[set[str], bool] | None:
    """Top-level bound names of a package ``__init__.py``.

    Returns ``(names, has_star_import)`` or ``None`` when the file is not an
    ``__init__.py`` / cannot be parsed. Names cover assignments, defs,
    classes, and imported aliases — everything ``from pkg import name`` can
    resolve to without touching a submodule.
    """
    if path.name != "__init__.py":
        return None
    try:
        # pyrefly: ignore[missing-attribute]
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError):
        return set(), False
    names: set[str] = set()
    has_star = False
    # pyrefly: ignore[missing-attribute]
    for node in tree.body:
        # pyrefly: ignore[missing-attribute]
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        # pyrefly: ignore[missing-attribute]
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                # pyrefly: ignore[missing-attribute]
                if isinstance(target, ast.Name):
                    names.add(target.id)
                # pyrefly: ignore[missing-attribute]
                elif isinstance(target, ast.Name):
                    names.add(target.id)
                else:
                    for elt in getattr(target, "elts", []):
                        # pyrefly: ignore[missing-attribute]
                        if isinstance(elt, ast.Name):
                            names.add(elt.id)
        # pyrefly: ignore[missing-attribute]
        elif isinstance(node, ast.AnnAssign):
            # pyrefly: ignore[missing-attribute]
            if isinstance(node.target, ast.Name):
                names.add(node.target.id)
        # pyrefly: ignore[missing-attribute]
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                # pyrefly: ignore[missing-attribute]
                if alias.name == "*":
                    has_star = True
                else:
                    names.add(alias.asname or alias.name.split(".")[0])
    return names, has_star


# pyrefly: ignore[implicit-any-type-argument]
def find_import_edges(root: Path, files: list[Path]) -> list[dict]:
    """Resolve direct imports to ``[{src, dst}]`` absolute posix path rows.

    Each ``*.py`` file in ``files`` is parsed with :mod:`ast`; every
    ``import`` / ``from ... import`` statement is resolved to a dotted module
    name (relative imports against the file's package) and matched against
    ``by_module``, the dotted-name -> path map built from the caller's file
    set. A row is emitted per resolved in-tree target.

    ``from pkg import name`` emits an edge to ``pkg/name.py`` only when the
    submodule exists *and* ``name`` is not bound at the top level of
    ``pkg/__init__.py`` — Python resolves the attribute before falling back
    to the submodule, so a same-named ``__init__`` binding shadows the file.

    ``files`` is the caller's project file set (the Neo4j writer passes every
    ``*.py`` under ``root``; other consumers may restrict it, e.g. to the
    documents present in a SCIP index). Pure extraction: no driver, no I/O
    beyond reading the source files.
    """
    by_module = {module_of(p, root): p for p in files}
    attrs_cache: dict[str, tuple[set[str], bool] | None] = {}

    def package_attrs(module: str):
        if module not in attrs_cache:
            init = by_module.get(module)
            attrs_cache[module] = (
                _package_attrs(init) if init is not None else None
            )
        return attrs_cache[module]

    rows = []
    for path in files:
        try:
            # pyrefly: ignore[missing-attribute]
            tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        package = module_of(path, root)
        if path.name != "__init__.py":
            package = package.rsplit(".", 1)[0]
        found: set[str] = set()
        # pyrefly: ignore[missing-attribute]
        for node in ast.walk(tree):
            # pyrefly: ignore[missing-attribute]
            if isinstance(node, ast.Import):
                for alias in node.names:
                    found.add(alias.name)
            # pyrefly: ignore[missing-attribute]
            elif isinstance(node, ast.ImportFrom):
                base = node.module or ""
                if node.level:
                    parts = package.split(".") if package else []
                    keep = len(parts) - (node.level - 1)
                    prefix = ".".join(parts[: max(keep, 0)])
                    base = f"{prefix}.{base}" if base else prefix
                if base:
                    found.add(base)
                attrs = package_attrs(base)
                for alias in node.names:
                    # pyrefly: ignore[missing-attribute]
                    if alias.name == "*":
                        continue
                    dotted = f"{base}.{alias.name}" if base else alias.name
                    if dotted in by_module and not (
                        attrs is not None
                        and not attrs[1]
                        and alias.name in attrs[0]
                    ):
                        found.add(dotted)
        for module in found:
            target = by_module.get(module)
            if target is None:
                continue
            rows.append({"src": path.as_posix(), "dst": target.as_posix()})

    return rows


# Module-level so the graph-view stage and tests share the write shape.
IMPORTS_DELETE_SCIP = """
MATCH (a:File)-[r:IMPORTS]->() WHERE r.source = 'pyrefly-dependency-graph'
  AND a.path STARTS WITH $root
DELETE r
"""

IMPORTS_DELETE_AST = """
MATCH (a:File)-[r:IMPORTS]->() WHERE r.source = 'ast-imports'
  AND a.path STARTS WITH $root
DELETE r
"""

IMPORTS_MERGE = """
UNWIND $rows AS row
MATCH (a:File {path: row.src})
MATCH (b:File {path: row.dst})
MERGE (a)-[r:IMPORTS]->(b)
SET r.source = 'ast-imports'
RETURN count(r) AS n
"""


def main() -> int:
    """Extract and optionally persist import edges for a source tree."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True, help="project root (bench or api)")
    ap.add_argument("--write", action="store_true")
    ap.add_argument(
        "--db",
        type=Path,
        help="embedded relate .rl target; default is the NEO4J_* driver",
    )
    args = ap.parse_args()
    root = (REPO / args.root).resolve()

    files = [
        p
        for p in root.rglob("*.py")
        if not any(part in {".venv", "__pycache__", "_build", "data"} for part in p.parts)
    ]
    rows = find_import_edges(root, files)

    print(f"files {len(files)}  direct import edges {len(rows)}")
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
        s.run(IMPORTS_DELETE_SCIP, root=root.as_posix() + "/").consume()
        # ast-imports edges are fully re-derived each run; delete the prior
        # set so resolutions that no longer hold (e.g. a name shadowing a
        # submodule) do not leave stale edges behind. Scoped to this root —
        # a build must not delete facts that belong to another root.
        s.run(IMPORTS_DELETE_AST, root=root.as_posix() + "/").consume()
        total = 0
        for i in range(0, len(rows), 1000):
            # pyrefly: ignore[unsupported-operation]
            total += s.run(
                IMPORTS_MERGE,
                rows=rows[i : i + 1000],
            ).single()["n"]
        print("edges written:", total)
    driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
