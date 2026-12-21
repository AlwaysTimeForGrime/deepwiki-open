"""Deterministic edge checks: IMPORTS against AST import text, CHUNK_OF against spans.

No model involved. Verdicts are written to the edge with method provenance.

    python -m cerberus_bench.reflex.verify --write
"""

from __future__ import annotations

import argparse
import ast
import os
from pathlib import Path

from neo4j import GraphDatabase

from .paths import REPO


def module_of(path: Path) -> str:
    rel = None
    for root in ("bench", "api"):
        try:
            rel = path.relative_to(REPO / root)
            break
        except ValueError:
            continue
    if rel is None:
        return ""
    parts = list(rel.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    # The import root is the project directory itself (bench/ or api/), so
    # module names start below it — `cerberus_bench_cli.summary`, not
    # `bench.cerberus_bench_cli.summary`.
    return ".".join(parts)


def imported_modules(source: str, package: str) -> set[str]:
    try:
        # pyrefly: ignore[missing-attribute]
        tree = ast.parse(source)
    except SyntaxError:
        return set()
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
    return found


# pyrefly: ignore[implicit-any-parameter]
def check_imports(session, cache: dict[Path, set[str]]):
    rows = [
        dict(r)
        for r in session.run("""
        MATCH (a:File)-[r:IMPORTS]->(b:File)
        RETURN a.path AS src, b.path AS dst
    """)
    ]
    results = []
    for row in rows:
        src, dst = Path(row["src"]), Path(row["dst"])
        if src not in cache:
            try:
                mod = module_of(src)
                package = mod if src.name == "__init__.py" else mod.rsplit(".", 1)[0]
                cache[src] = imported_modules(
                    src.read_text(encoding="utf-8", errors="replace"), package
                )
            except OSError:
                cache[src] = set()
        module = module_of(dst)
        ok = any(
            module == m
            or module.startswith(m + ".")
            or (m and m.startswith(module + "."))
            for m in cache[src]
        )
        results.append({"src": row["src"], "dst": row["dst"], "ok": ok})
    return results


# pyrefly: ignore[implicit-any-parameter]
def check_chunks(session):
    rows = [
        dict(r)
        for r in session.run("""
        MATCH (c:Chunk)-[r:CHUNK_OF]->(f:Function)
        RETURN elementId(r) AS rid, c.path AS path, c.start_line AS cs, c.end_line AS ce,
               f.line_number AS fl, f.end_line AS fe
    """)
    ]
    results = []
    for row in rows:
        fend = row["fe"] or row["fl"]
        contained = row["cs"] <= row["fl"] and fend <= row["ce"]
        overlapping = row["cs"] <= fend and row["fl"] <= row["ce"]
        results.append(
            {
                "rid": row["rid"],
                "ok": bool(overlapping),
                "fully_contains": bool(contained),
            }
        )
    return results


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--iter", type=int, default=3)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()

    driver = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with driver.session(database="neo4j") as s:
        imports = check_imports(s, {})
        chunks = check_chunks(s)

    bad_imports = [r for r in imports if not r["ok"]]
    bad_chunks = [r for r in chunks if not r["ok"]]
    partial = [r for r in chunks if r["ok"] and not r["fully_contains"]]
    print(
        f"IMPORTS  {len(imports)} edges  failures {len(bad_imports)} "
        f"({len(bad_imports) / max(len(imports), 1) * 100:.1f}%)"
    )
    for r in bad_imports[:5]:
        # pyrefly: ignore[bad-argument-type]
        print(f"   {Path(r['src']).name} -> {Path(r['dst']).name}")
    print(
        f"CHUNK_OF {len(chunks)} edges  not overlapping {len(bad_chunks)} "
        f"({len(bad_chunks) / max(len(chunks), 1) * 100:.1f}%)  "
        f"partially covered {len(partial)} "
        f"({len(partial) / max(len(chunks), 1) * 100:.1f}%)"
    )

    if args.write:
        with driver.session(database="neo4j") as s:
            s.run(
                """
                UNWIND $rows AS row
                MATCH (a:File {path: row.src})-[r:IMPORTS]->(b:File {path: row.dst})
                SET r.reflex_verified = row.ok, r.reflex_method = 'ast-import',
                    r.reflex_iter = $it
            """,
                rows=imports,
                it=args.iter,
            ).consume()
            s.run(
                """
                UNWIND $rows AS row
                MATCH ()-[r:CHUNK_OF]->() WHERE elementId(r) = row.rid
                SET r.reflex_verified = row.ok, r.reflex_method = 'span',
                    r.reflex_iter = $it
            """,
                rows=chunks,
                it=args.iter,
            ).consume()
        print("written")
    driver.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
