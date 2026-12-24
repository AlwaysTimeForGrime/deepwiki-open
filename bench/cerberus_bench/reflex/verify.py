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
from pathlib import Path
from typing import Any, LiteralString

from ._neo4j import open_driver
from .cypher.idents import CypherIdent, safe_cypher_ident
from .ports.cypher.session import GraphDriver, GraphSession
from .helpers.sources import read_python_source
from .helpers.verify import (
    REQUIRED_EDGE_PROPS,
    imported_modules,
    module_of,
    package_of,
)


_IMPORTS_QUERY: LiteralString = """
        MATCH (a:File)-[r:IMPORTS]->(b:File)
        RETURN a.path AS src, b.path AS dst
    """

_CHUNKS_QUERY: LiteralString = """
        MATCH (c:Chunk)-[r:CHUNK_OF]->(f:Function)
        RETURN elementId(r) AS rid, c.path AS path, c.start_line AS cs, c.end_line AS ce,
               f.path AS function_path, f.line_number AS fl, f.end_line AS fe,
               r.overlap_lines AS recorded_overlap
    """

_STAMP_IMPORTS: LiteralString = """
                    UNWIND $rows AS row
                    MATCH (a:File {path: row.src})-[r:IMPORTS]->(b:File {path: row.dst})
                    SET r.reflex_verified = row.ok, r.reflex_method = 'ast-import',
                        r.reflex_iter = $it
                """

_STAMP_CHUNKS: LiteralString = """
                    UNWIND $rows AS row
                    MATCH ()-[r:CHUNK_OF]->() WHERE elementId(r) = row.rid
                    SET r.reflex_verified = row.ok, r.reflex_method = 'span',
                        r.reflex_iter = $it
                """

_STAMP_TYPED_PROPS: LiteralString = """
                        UNWIND $rows AS row
                        MATCH ()-[r]->() WHERE elementId(r) = row.rid
                        SET r.reflex_verified = false, r.reflex_method = 'typed-prop',
                            r.reflex_iter = $it,
                            r.reflex_violation = row.rel_type + '.' + row.prop
                            + ' expected ' + row.expected
                        """


def check_imports(
    session: GraphSession, cache: dict[Path, set[str]], root: Path | None = None
) -> list[dict[str, Any]]:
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
    rows = [dict(r) for r in session.run(_IMPORTS_QUERY)]
    results = []
    for row in rows:
        src, dst = Path(row["src"]), Path(row["dst"])
        if src not in cache:
            try:
                cache[src] = imported_modules(
                    read_python_source(src), package_of(src, root)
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


def _typed_prop_violation_query(
    safe_rel: CypherIdent, safe_prop: CypherIdent, cypher_type: str, *, sample: bool = False
) -> str:
    where = f"WHERE NOT (r.{safe_prop} IS :: {cypher_type} NOT NULL)"
    if not sample:
        return f"""
                MATCH ()-[r:`{safe_rel}`]->()
                {where}
                RETURN count(r) AS total
                """
    return f"""
                MATCH (a)-[r:`{safe_rel}`]->(b)
                {where}
                RETURN elementId(r) AS rid
                ORDER BY coalesce(a.path, a.qualified_name, a.name, ''),
                         coalesce(a.line_number, 0),
                         coalesce(a.occurrence_index, 0),
                         coalesce(b.path, b.qualified_name, b.name, ''),
                         coalesce(b.line_number, 0),
                         coalesce(b.occurrence_index, 0),
                         coalesce(r.line_number, 0),
                         coalesce(r.call_col, 0),
                         coalesce(r.source, '')
                LIMIT 100
                """


def count_typed_props(session: GraphSession) -> dict[tuple[str, str], int]:
    """Return total required-property violation counts per ``(rel_type, prop)``."""
    totals: dict[tuple[str, str], int] = {}
    for rel_type, props in REQUIRED_EDGE_PROPS.items():
        safe_rel = safe_cypher_ident(rel_type)
        for prop, cypher_type in props.items():
            safe_prop = safe_cypher_ident(prop)
            rec = session.run(
                _typed_prop_violation_query(safe_rel, safe_prop, cypher_type)
            ).single()
            count = int(rec["total"]) if rec is not None and rec["total"] is not None else 0
            if count:
                totals[(rel_type, prop)] = count
    return totals


def check_typed_props(session: GraphSession) -> list[dict[str, object]]:
    """Verify required edge properties are present and correctly typed.

    For each ``(rel type, prop, cypher type)`` triple, returns up to 100
    violating edges ordered deterministically by endpoint identities and
    call-site properties: ``{rid, rel_type, prop, expected}``. Edges missing
    the property or holding the wrong type fail — ``IS :: T NOT NULL`` is
    false for both, which is exactly the check ``IS :: T`` alone cannot make.

    Args:
        session: Neo4j/Relate session.

    Returns:
        List of violation dicts; empty when every required prop holds.
    """
    violations: list[dict[str, object]] = []
    for rel_type, props in REQUIRED_EDGE_PROPS.items():
        safe_rel = safe_cypher_ident(rel_type)
        for prop, cypher_type in props.items():
            safe_prop = safe_cypher_ident(prop)
            for r in session.run(
                _typed_prop_violation_query(safe_rel, safe_prop, cypher_type, sample=True)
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


def check_chunks(session: GraphSession) -> list[dict[str, Any]]:
    """Verify each ``CHUNK_OF`` edge by comparing chunk and function line spans.

    An edge passes when both endpoints are in the same file and the recorded
    overlap equals the intersection of their line ranges.

    Args:
        session: Neo4j session used to fetch edges.

    Returns:
        List of dicts with ``rid`` (relationship element id), ``ok`` (valid
        overlap), and ``fully_contains`` (function span inside chunk span).
    """
    rows = [dict(r) for r in session.run(_CHUNKS_QUERY)]
    results = []
    for row in rows:
        start, end = row["cs"], row["ce"]
        fstart, fend = row["fl"], row["fe"]
        valid = False
        contained = False
        if row["path"] and row["path"] == row["function_path"] and all(
            type(line) is int for line in (start, end, fstart, fend)
        ):
            overlap = min(end, fend) - max(start, fstart) + 1
            recorded = row["recorded_overlap"]
            valid = overlap > 0 and type(recorded) is int and recorded == overlap
            contained = valid and start <= fstart and fend <= end
        results.append(
            {
                "rid": row["rid"],
                "ok": valid,
                "fully_contains": contained,
            }
        )
    return results


def main(argv: list[str] | None = None, *, graph_driver: GraphDriver | None = None) -> int:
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

    with open_driver(graph_driver) as driver:
        with driver.session(database="neo4j") as s:
            imports = check_imports(s, {}, args.root)
            chunks = check_chunks(s)
            typed_totals = count_typed_props(s)
            typed_bad = check_typed_props(s)

        bad_imports = [r for r in imports if not r["ok"]]
        bad_chunks = [r for r in chunks if not r["ok"]]
        partial = [r for r in chunks if r["ok"] and not r["fully_contains"]]
        print(
            f"IMPORTS  {len(imports)} edges  failures {len(bad_imports)} "
            f"({len(bad_imports) / max(len(imports), 1) * 100:.1f}%)"
        )
        for r in bad_imports[:5]:
            print(f"   {Path(r['src']).name} -> {Path(r['dst']).name}")
        print(
            f"CHUNK_OF {len(chunks)} edges  invalid {len(bad_chunks)} "
            f"({len(bad_chunks) / max(len(chunks), 1) * 100:.1f}%)  "
            f"partially covered {len(partial)} "
            f"({len(partial) / max(len(chunks), 1) * 100:.1f}%)"
        )
        total_violations = sum(typed_totals.values())
        print(f"TYPED_PROPS violations: {total_violations} total ({len(typed_bad)} sampled, cap 100/type-prop)")
        for (rel_type, prop), count in sorted(typed_totals.items()):
            print(f"   {rel_type}.{prop}: {count}")

        if args.write:
            with driver.session(database="neo4j") as s:
                s.run(
                    _STAMP_IMPORTS,
                    rows=imports,
                    it=args.iter,
                ).consume()
                s.run(
                    _STAMP_CHUNKS,
                    rows=chunks,
                    it=args.iter,
                ).consume()
                if typed_bad:
                    s.run(
                        _STAMP_TYPED_PROPS,
                        rows=typed_bad,
                        it=args.iter,
                    ).consume()
            print("written")
    # A build that cannot verify its own edges is not done: failed checks
    # (broken IMPORTS targets, non-overlapping CHUNK_OF, missing or mistyped
    # required props) fail the build. Partially-covered chunks are
    # informational, not failures.
    return 1 if bad_imports or bad_chunks or typed_bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
