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


# pyrefly: ignore[implicit-any-type-argument]
def find_import_edges(root: Path, files: list[Path]) -> list[dict]:
    """AST direct imports -> [{src, dst}] absolute posix paths.

    ``files`` is the caller's project file set (the Neo4j writer passes every
    ``*.py`` under ``root``; other consumers may restrict it, e.g. to the
    documents present in a SCIP index). Pure extraction: no driver.
    """
    by_module = {module_of(p, root): p for p in files}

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
                for alias in node.names:
                    found.add(f"{base}.{alias.name}" if base else alias.name)
        for module in found:
            target = by_module.get(module)
            if target is None:
                # `from pkg import name` where name is a module inside pkg
                continue
            rows.append({"src": path.as_posix(), "dst": target.as_posix()})

    return rows


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", required=True, help="project root (bench or api)")
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    root = (REPO / args.root).resolve()

    files = [
        p
        for p in root.rglob("*.py")
        if not any(part in {".venv", "__pycache__", "_build"} for part in p.parts)
    ]
    rows = find_import_edges(root, files)

    print(f"files {len(files)}  direct import edges {len(rows)}")
    if not args.write:
        return 0

    driver = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with driver.session(database="neo4j") as s:
        s.run(
            "MATCH ()-[r:IMPORTS]->() WHERE r.source = 'pyrefly-dependency-graph' DELETE r"
        ).consume()
        total = 0
        for i in range(0, len(rows), 1000):
            # pyrefly: ignore[unsupported-operation]
            total += s.run(
                """
                UNWIND $rows AS row
                MATCH (a:File {path: row.src})
                MATCH (b:File {path: row.dst})
                MERGE (a)-[r:IMPORTS]->(b)
                SET r.source = 'ast-imports'
                RETURN count(r) AS n
            """,
                rows=rows[i : i + 1000],
            ).single()["n"]
        print("edges written:", total)
    driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
