"""Read-parity evaluation across invocation-local workspace ports."""

from __future__ import annotations

import time
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import TypedDict

from ...model.graph.canonical import canonical_rows, normalize_view
from ...model.graph.revision import GraphRecordsSource
from ...model.graph.snapshot import GraphSnapshot
from ...ports.evaluation.workspace import (
    QueryOutcome,
    ReadQueryFamily,
    WorkspaceDiagnostic,
    WorkspaceFactory,
)
from .memory_probe import EDGE_LOOKUP_FAMILY, edge_lookup_probe, measure_isolated


class EngineReadReport(TypedDict):
    """Per-engine metrics and isolated memory report for read parity."""

    engine: str
    memory_measurement: str
    baseline_peak_rss_bytes: int
    peak_rss_bytes: int
    peak_rss_delta_bytes: int
    memory_probe_error: str | None
    seed_seconds: float
    query_seconds: float
    query_timings: dict[str, float]
    snapshot_seconds: float
    seed_diagnostic: str | None
    snapshot_diagnostic: str | None


class ReadParityReport(TypedDict):
    """Top-level report returned by :func:`evaluate_read_parity`."""

    engines: dict[str, EngineReadReport]
    families: dict[str, dict[str, object]]
    snapshot_equal: bool
    capability_failures: dict[str, list[str]]


def reflex_read_query_families(root: Path) -> tuple[ReadQueryFamily, ...]:
    """Representative authored reads from Reflex's production query families."""
    prefix = root.resolve().as_posix() + "/"
    return (
        ReadQueryFamily(
            "caller-lookup",
            """
            MATCH (a:Function)-[r:CALLS]->(b:Function)
            WHERE a.path STARTS WITH $prefix AND b.path STARTS WITH $prefix
            RETURN a.path AS apath, a.line_number AS aline, a.end_line AS aend,
                   a.name AS aname, b.name AS bname, b.path AS bpath,
                   b.line_number AS bline, r.line_number AS call_line
            """,
            {"prefix": prefix},
        ),
        ReadQueryFamily(
            "reference-lookup",
            """
            MATCH (a:Function)-[r]->(target)
            WHERE type(r) IN ['REFERENCES', 'REFERENCES_EXTERNAL']
              AND a.path STARTS WITH $prefix
            RETURN a.path AS apath, a.line_number AS aline, a.end_line AS aend,
                   a.name AS aname, type(r) AS relation,
                   coalesce(target.qualified_name, target.name) AS target,
                   target.path AS target_path, target.line_number AS target_line,
                   target.occurrence_index AS target_occurrence, labels(target) AS target_labels,
                   r.line_number AS reference_line, r.call_col AS reference_col,
                   r.source AS source
            """,
            {"prefix": prefix},
            unordered_columns=frozenset({"target_labels"}),
        ),
        ReadQueryFamily(
            "cpg-file-read",
            "MATCH (f:File) WHERE f.path STARTS WITH $root RETURN f.path AS path",
            {"root": prefix},
        ),
        ReadQueryFamily(
            "cpg-type-read",
            """
            MATCH (t) WHERE t:Class OR t:ExternalClass
            RETURN t.name AS name, labels(t) AS labels, t.path AS path,
                   t.line_number AS line
            """,
            unordered_columns=frozenset({"labels"}),
        ),
        ReadQueryFamily(
            "cpg-function-read",
            """
            MATCH (f:Function)
            RETURN f.path AS path, f.line_number AS line, f.signature AS sig
            """,
        ),
        ReadQueryFamily(
            "cpg-external-read",
            """
            MATCH (e) WHERE e:ExternalFunction OR e:ExternalClass
            RETURN e.name AS name, e.qualified_name AS qn,
                   e.returns AS returns, labels(e) AS labels
            """,
            unordered_columns=frozenset({"labels"}),
        ),
        ReadQueryFamily(
            "containment-read",
            """
            MATCH (f:File)-[r:CONTAINS]->(n)
            WHERE f.path STARTS WITH $prefix
            RETURN f.path AS path, labels(n) AS labels, n.name AS name,
                   n.line_number AS line
            """,
            {"prefix": prefix},
            unordered_columns=frozenset({"labels"}),
        ),
        ReadQueryFamily(
            "inheritance-traversal",
            """
            MATCH (impl:Class)-[:INHERITS*1..10]->(base)
            WHERE base:Class AND base.path STARTS WITH $prefix
            RETURN impl.path AS path, impl.line_number AS line, impl.name AS name,
                   impl.occurrence_index AS occurrence, base.path AS base_path,
                   base.line_number AS base_line, base.name AS base_name,
                   base.occurrence_index AS base_occurrence
            """,
            {"prefix": prefix},
        ),
        ReadQueryFamily(
            "properties-labels-read",
            """
            MATCH (n) WHERE n:Chunk OR n:ReflexRevision
            RETURN labels(n) AS labels, properties(n) AS props
            """,
            unordered_columns=frozenset({"labels"}),
        ),
        ReadQueryFamily(
            "verifier-imports",
            """
            MATCH (a:File)-[r:IMPORTS]->(b:File)
            RETURN a.path AS src, b.path AS dst
            """,
        ),
        ReadQueryFamily(
            "unwind-parameter-map",
            """
            UNWIND $rows AS row
            MATCH (f:Function {name: row.name})
            RETURN row.name AS requested, f.path AS path, f.params AS params
            """,
            {"rows": [{"name": "helper"}, {"name": "caller_one"}]},
        ),
        ReadQueryFamily(
            "verifier-chunks",
            """
            MATCH (c:Chunk)-[r:CHUNK_OF]->(f:Function)
            RETURN elementId(r) AS engine_id, c.path AS path, c.start_line AS cs, c.end_line AS ce,
                   f.path AS function_path, f.line_number AS fl, f.end_line AS fe,
                   r.overlap_lines AS recorded_overlap
            """,
        ),
        ReadQueryFamily(
            "required-property-verification",
            """
            MATCH (src)-[r:`CALLS`]->(dst)
            WHERE NOT (r.line_number IS :: INTEGER NOT NULL)
            RETURN elementId(r) AS engine_id, src.path AS src_path, src.line_number AS src_line,
                   dst.path AS dst_path, dst.line_number AS dst_line, r.call_col AS call_col
            ORDER BY src_path, src_line, dst_path, dst_line, call_col LIMIT 100
            """,
        ),
    )


def _family_report(
    outcomes: Mapping[str, QueryOutcome],
    unordered_columns: frozenset[str] = frozenset(),
) -> dict[str, object]:
    per_engine: dict[str, object] = {}
    for engine, outcome in outcomes.items():
        per_engine[engine] = {
            "status": outcome.status,
            "diagnostic": outcome.diagnostic.message if outcome.diagnostic else None,
            "elapsed_seconds": outcome.elapsed_seconds,
            "row_count": len(outcome.rows),
        }
    equal = False
    row_count = 0
    relations: list[str] = []
    if outcomes and all(outcome.diagnostic is None for outcome in outcomes.values()):
        canonical = {
            engine: canonical_rows(outcome.rows, unordered_columns=unordered_columns)
            for engine, outcome in outcomes.items()
        }
        values = list(canonical.values())
        equal = all(value == values[0] for value in values)
        row_count = len(values[0])
        first = next(iter(outcomes.values()))
        relations = sorted(
            {str(row["relation"]) for row in first.rows if "relation" in row}
        )
    vacuous = bool(outcomes) and all(
        outcome.diagnostic is None and not outcome.rows for outcome in outcomes.values()
    )
    return {
        **per_engine,
        "equal": equal,
        "row_count": row_count,
        "vacuous": vacuous,
        "relations": relations,
    }


def evaluate_read_parity(
    view: GraphRecordsSource,
    families: Iterable[ReadQueryFamily],
    *,
    engines: tuple[str, ...] = ("relate", "ocg"),
    factory: WorkspaceFactory,
) -> ReadParityReport:
    """Seed fresh workspaces via ``factory``, run read families, and measure."""
    family_list = tuple(families)
    engine_reports: dict[str, EngineReadReport] = {}
    raw_outcomes: dict[str, dict[str, QueryOutcome]] = {
        **{family.name: {} for family in family_list},
        EDGE_LOOKUP_FAMILY: {},
    }
    snapshots: dict[str, GraphSnapshot] = {}

    for engine in engines:
        workspace = factory.open(engine)
        seed_started = time.perf_counter()
        seed_diagnostic: str | None = None
        try:
            workspace.seed(view)
        except Exception as exc:
            seed_diagnostic = f"{type(exc).__name__}: {exc}"
        seed_seconds = time.perf_counter() - seed_started

        query_seconds = 0.0
        query_timings: dict[str, float] = {}
        if seed_diagnostic is None:
            for family in family_list:
                outcome = workspace.execute(family.query, family.params, access="read")
                if outcome.diagnostic is not None:
                    outcome = QueryOutcome(
                        diagnostic=WorkspaceDiagnostic(
                            engine,
                            outcome.diagnostic.phase,
                            outcome.diagnostic.message,
                            family.name,
                        ),
                        elapsed_seconds=outcome.elapsed_seconds,
                    )
                raw_outcomes[family.name][engine] = outcome
                query_timings[family.name] = outcome.elapsed_seconds
                query_seconds += outcome.elapsed_seconds
            edge_probe = edge_lookup_probe(workspace, engine)
            raw_outcomes[EDGE_LOOKUP_FAMILY][engine] = edge_probe
            query_timings[EDGE_LOOKUP_FAMILY] = edge_probe.elapsed_seconds
            query_seconds += edge_probe.elapsed_seconds
        else:
            for family in family_list:
                raw_outcomes[family.name][engine] = QueryOutcome(
                    diagnostic=WorkspaceDiagnostic(engine, "seed", seed_diagnostic, family.name)
                )
            raw_outcomes[EDGE_LOOKUP_FAMILY][engine] = QueryOutcome(
                diagnostic=WorkspaceDiagnostic(engine, "seed", seed_diagnostic, EDGE_LOOKUP_FAMILY)
            )

        snapshot_started = time.perf_counter()
        snapshot_diagnostic: str | None = None
        if seed_diagnostic is None:
            try:
                snapshots[engine] = workspace.snapshot()
            except Exception as exc:
                snapshot_diagnostic = f"{type(exc).__name__}: {exc}"
        snapshot_seconds = time.perf_counter() - snapshot_started
        workspace.close()
        memory = measure_isolated(
            {
                "operation": "read",
                "engine": engine,
                "view": view,
                "families": family_list,
            },
        )
        engine_reports[engine] = {
            "engine": engine,
            "memory_measurement": memory["memory_measurement"],
            "baseline_peak_rss_bytes": memory["baseline_peak_rss_bytes"],
            "peak_rss_bytes": memory["peak_rss_bytes"],
            "peak_rss_delta_bytes": memory["peak_rss_delta_bytes"],
            "memory_probe_error": memory["memory_probe_error"],
            "seed_seconds": seed_seconds,
            "query_seconds": query_seconds,
            "query_timings": query_timings,
            "snapshot_seconds": snapshot_seconds,
            "seed_diagnostic": seed_diagnostic,
            "snapshot_diagnostic": snapshot_diagnostic,
        }

    family_reports: dict[str, dict[str, object]] = {
        family.name: _family_report(raw_outcomes[family.name], family.unordered_columns)
        for family in family_list
    }
    family_reports[EDGE_LOOKUP_FAMILY] = _family_report(raw_outcomes[EDGE_LOOKUP_FAMILY])
    snapshot_equal = False
    if snapshots and len(snapshots) == len(engines):
        normalized = [normalize_view(snapshots[engine]) for engine in engines]
        snapshot_equal = all(item == normalized[0] for item in normalized)
    capability_failures: dict[str, list[str]] = {}
    for engine in engines:
        failed_names: list[str] = []
        for name, report in family_reports.items():
            entry = report.get(engine)
            if isinstance(entry, Mapping) and entry.get("status") == "error":
                failed_names.append(name)
        capability_failures[engine] = sorted(failed_names)
    return {
        "engines": engine_reports,
        "families": family_reports,
        "snapshot_equal": snapshot_equal,
        "capability_failures": capability_failures,
    }


__all__ = [
    "EDGE_LOOKUP_FAMILY",
    "EngineReadReport",
    "ReadParityReport",
    "edge_lookup_probe",
    "evaluate_read_parity",
    "reflex_read_query_families",
]
