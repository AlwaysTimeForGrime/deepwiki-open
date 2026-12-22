"""Deterministic edge checks: IMPORTS against AST import text, CHUNK_OF against spans.

No model involved. Verdicts are written to the edge with method provenance.

    python -m cerberus_bench.reflex.verify --write

Typed-property checks use ``r.prop IS :: TYPE NOT NULL``: bare ``IS :: TYPE``
passes on null in both Neo4j and Relate (confirmed live: ``null IS :: INTEGER``
evaluates true on bolt://127.0.0.1:7688), so presence and type must be checked
together. ``CALLS_RUNTIME.run_id`` is deliberately absent from the required
set — pre-run-id legacy edges are identifiable by ``run_id IS NULL``.
"""

from __future__ import annotations

import argparse
import ast
import os
from pathlib import Path
from typing import Any

from neo4j import GraphDatabase

from .paths import REPO


def module_of(path: Path, root: Path | None = None) -> str:
    """Return the dotted module name for a file path under ``bench/`` or ``api/``.

    The import root is the project directory itself (``bench/`` or ``api/``),
    so module names start below it — ``cerberus_bench_cli.summary``, not
    ``bench.cerberus_bench_cli.summary``. Returns ``""`` for paths outside
    either root.

    Args:
        path: Absolute path to a Python source file.

    Returns:
        Dotted module name with a trailing ``__init__`` segment removed,
        or an empty string if the path is not under a known root.
    """
    rel = None
    roots = (root,) if root is not None else (REPO / "bench", REPO / "api")
    for project in roots:
        try:
            rel = path.relative_to(project)
            break
        except ValueError:
            continue
    if rel is None:
        return ""
    parts = list(rel.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


def imported_modules(source: str, package: str) -> set[str]:
    """Collect every module name referenced by import statements in ``source``.

    Handles both ``import x`` and ``from x import y`` forms, including
    relative imports resolved against ``package``.

    Args:
        source: Python source text to parse.
        package: Dotted package name of the containing module, used to
            resolve relative (``from .`` / ``from ..``) imports.

    Returns:
        Set of dotted module names imported by the source. Empty set if the
        source fails to parse.
    """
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
                # Resolve a relative import: climb ``node.level - 1`` levels
                # above the current package, then append the named module.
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
def check_imports(session, cache: dict[Path, set[str]], root: Path | None = None):
    """Verify each ``IMPORTS`` edge against the source file's AST imports.

    For every ``(File)-[IMPORTS]->(File)`` edge, parses the source file once
    (memoized in ``cache``) and checks whether the destination module name
    appears among — or is a prefix/extension of — the imported names.

    Args:
        session: Neo4j session used to fetch edges.
        cache: Mutable map from source path to its imported module names,
            reused across calls to avoid re-parsing files.

    Returns:
        List of dicts with ``src``, ``dst``, and ``ok`` keys, where ``ok``
        indicates the import is corroborated by the AST.
    """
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
                mod = module_of(src, root)
                package = mod if src.name == "__init__.py" else mod.rsplit(".", 1)[0]
                cache[src] = imported_modules(
                    src.read_text(encoding="utf-8", errors="replace"), package
                )
            except OSError:
                cache[src] = set()
        module = module_of(dst, root)
        ok = any(
            module == m
            or module.startswith(m + ".")
            or (m and m.startswith(module + "."))
            for m in cache[src]
        )
        results.append({"src": row["src"], "dst": row["dst"], "ok": ok})
    return results


# Edge properties every writer of that type sets unconditionally. Checked with
# ``IS :: TYPE NOT NULL`` — bare ``IS ::`` passes on null in Neo4j *and* Relate.
REQUIRED_EDGE_PROPS: dict[str, dict[str, str]] = {
    "CHUNK_OF": {"overlap_lines": "INTEGER"},
    "EVAL_TYPE": {"annotation": "STRING", "type_role": "STRING"},
    "IMPORTS": {"source": "STRING"},
    "CALLS": {"line_number": "INTEGER", "call_col": "INTEGER"},
    "CALLS_EXTERNAL": {"line_number": "INTEGER"},
    "REFERENCES": {"line_number": "INTEGER"},
    "REFERENCES_EXTERNAL": {"line_number": "INTEGER"},
}


# pyrefly: ignore[implicit-any-parameter]
def check_typed_props(session) -> list[dict[str, object]]:
    """Verify required edge properties are present and correctly typed.

    For each ``(rel type, prop, cypher type)`` triple, returns one row per
    violating edge: ``{rid, rel_type, prop, expected}``. Edges missing the
    property or holding the wrong type fail — ``IS :: T NOT NULL`` is false
    for both, which is exactly the check ``IS :: T`` alone cannot make.

    Args:
        session: Neo4j/Relate session.

    Returns:
        List of violation dicts; empty when every required prop holds.
    """
    violations: list[dict[str, object]] = []
    for rel_type, props in REQUIRED_EDGE_PROPS.items():
        for prop, cypher_type in props.items():
            # pyrefly: ignore[unsupported-operation]
            for r in session.run(
                f"""
                MATCH ()-[r:`{rel_type}`]->()
                WHERE NOT (r.{prop} IS :: {cypher_type} NOT NULL)
                RETURN elementId(r) AS rid LIMIT 100
                """
            ):
                violations.append(
                    {
                        "rid": r["rid"],
                        "rel_type": rel_type,
                        "prop": prop,
                        "expected": cypher_type,
                    }
                )
    return violations


# pyrefly: ignore[implicit-any-parameter]
def check_chunks(session):
    """Verify each ``CHUNK_OF`` edge by comparing chunk and function line spans.

    An edge passes if the chunk's line range overlaps the function's line
    range; it is flagged as fully containing when the function's range lies
    entirely within the chunk's range.

    Args:
        session: Neo4j session used to fetch edges.

    Returns:
        List of dicts with ``rid`` (relationship element id), ``ok`` (any
        overlap), and ``fully_contains`` (function span inside chunk span).
    """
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


def main(argv: list[str] | None = None, *, graph_driver: Any = None) -> int:
    """Run the deterministic edge checks and optionally persist verdicts.

    Parses ``--iter`` (iteration label written to edges) and ``--write``
    (persist verdicts to Neo4j). Prints a summary of IMPORTS and CHUNK_OF
    failure rates, then — when ``--write`` is given — sets
    ``reflex_verified``, ``reflex_method``, and ``reflex_iter`` on each
    checked relationship.

    Returns:
        Process exit code (``0`` on success).
    """
    ap = argparse.ArgumentParser()
    ap.add_argument("--iter", type=int, default=3)
    ap.add_argument("--root", type=Path)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args(argv)

    driver = graph_driver if graph_driver is not None else GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with driver.session(database="neo4j") as s:
        imports = check_imports(s, {}, args.root)
        chunks = check_chunks(s)
        typed_bad = check_typed_props(s)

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
    by_violation: dict[tuple[str, str], int] = {}
    for v in typed_bad:
        key = (str(v["rel_type"]), str(v["prop"]))
        by_violation[key] = by_violation.get(key, 0) + 1
    print(f"TYPED_PROPS violations (sampled, cap 100/type-prop): {len(typed_bad)}")
    for (rel_type, prop), count in sorted(by_violation.items()):
        print(f"   {rel_type}.{prop}: {count}")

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
            if typed_bad:
                s.run(
                    """
                    UNWIND $rows AS row
                    MATCH ()-[r]->() WHERE elementId(r) = row.rid
                    SET r.reflex_verified = false, r.reflex_method = 'typed-prop',
                        r.reflex_iter = $it,
                        r.reflex_violation = row.rel_type + '.' + row.prop
                        + ' expected ' + row.expected
                    """,
                    rows=typed_bad,
                    it=args.iter,
                ).consume()
        print("written")
    if graph_driver is None:
        driver.close()
    # A build that cannot verify its own edges is not done: failed checks
    # (broken IMPORTS targets, non-overlapping CHUNK_OF, missing or mistyped
    # required props) fail the build. Partially-covered chunks are
    # informational, not failures.
    return 1 if bad_imports or bad_chunks or typed_bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
