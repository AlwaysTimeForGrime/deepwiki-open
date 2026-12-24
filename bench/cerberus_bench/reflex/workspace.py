"""Invocation-local Cypher workspaces and OCG read-parity evaluation.

The workspace boundary deliberately exposes only the operations Reflex needs:
seed a materialized ``GraphView``, execute an authored query with typed
parameters, recover a detached snapshot, and close the invocation.  Engine
element IDs never leave query rows as graph identity; canonical comparison is
owned by ``comparison.canonical_rows``.
"""

from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, Literal, Mapping, override

from .adapters.relate.driver import RelateDriver
from .comparison import canonical_rows
from .memory_probe import measure_isolated
from .publish import read_view, write_view
from .app.pipeline.working_graph import GraphView
from .model.graph.records import Edge, Node, NodeKey, node_key_of

type QueryStatus = Literal["pass", "error"]


class UnsupportedEngineError(ValueError):
    """Raised when a requested workspace engine has no adapter."""


class WorkspaceSeedError(RuntimeError):
    """Raised when a workspace cannot preserve the supplied graph view."""


@dataclass(frozen=True)
class WorkspaceDiagnostic:
    """A typed, reportable workspace failure."""

    engine: str
    phase: str
    message: str
    query_name: str | None = None


@dataclass(frozen=True)
class QueryOutcome:
    """Rows or a diagnostic from one authored query execution."""

    rows: tuple[dict[str, Any], ...] = ()
    diagnostic: WorkspaceDiagnostic | None = None
    elapsed_seconds: float = 0.0

    @property
    def status(self) -> QueryStatus:
        return "error" if self.diagnostic is not None else "pass"


@dataclass(frozen=True)
class ReadQueryFamily:
    """One actual Reflex read family and its typed parameters."""

    name: str
    query: str
    params: Mapping[str, Any] = field(default_factory=dict)
    unordered_columns: frozenset[str] = frozenset()


class Workspace:
    """Small engine-agnostic workspace interface used by the evaluation."""

    engine = "abstract"

    def seed(self, view: GraphView) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def execute(
        self,
        query: str,
        params: Mapping[str, Any] | None = None,
        *,
        access: str = "read",
    ) -> QueryOutcome:  # pragma: no cover - interface
        raise NotImplementedError

    def snapshot(self) -> GraphView:  # pragma: no cover - interface
        raise NotImplementedError

    def close(self) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    @staticmethod
    def _validate_access(access: str) -> None:
        if access not in {"read", "write"}:
            raise ValueError("workspace access must be 'read' or 'write'")


class RelateWorkspace(Workspace):
    """Baseline invocation-local Relate workspace."""

    engine = "relate"

    def __init__(self) -> None:
        self._db = RelateDriver.connect(":memory:")
        self._closed = False

    @override
    def seed(self, view: GraphView) -> None:
        try:
            write_view(view, self._db)
        except Exception as exc:
            raise WorkspaceSeedError(f"relate seed failed: {exc}") from exc

    @override
    def execute(
        self,
        query: str,
        params: Mapping[str, Any] | None = None,
        *,
        access: str = "read",
    ) -> QueryOutcome:
        self._validate_access(access)
        started = time.perf_counter()
        try:
            result = self._db.execute(query, dict(params or {}))
            rows = tuple(dict(row) for row in result)
        except Exception as exc:
            return QueryOutcome(
                diagnostic=WorkspaceDiagnostic(
                    self.engine,
                    "execute",
                    f"{type(exc).__name__}: {exc}",
                ),
                elapsed_seconds=time.perf_counter() - started,
            )
        return QueryOutcome(rows=rows, elapsed_seconds=time.perf_counter() - started)

    @override
    def snapshot(self) -> GraphView:
        return read_view(self._db)

    @override
    def close(self) -> None:
        if not self._closed:
            self._db.close()
            self._closed = True


def _cypher_props(props: Mapping[str, Any]) -> dict[str, Any]:
    """Cypher property semantics: a null value means the key is absent."""
    return {key: value for key, value in props.items() if value is not None}


class OcgWorkspace(Workspace):
    """OCG workspace backed by the locked ``ocg`` Python package."""

    engine = "ocg"

    def __init__(self) -> None:
        try:
            import ocg
        except Exception as exc:  # pragma: no cover - dependency is locked
            raise UnsupportedEngineError(f"unsupported engine 'ocg': {exc}") from exc
        self._ocg = ocg
        self._graph = ocg.Graph()
        self._closed = False

    @override
    def seed(self, view: GraphView) -> None:
        nodes, edges = view.materialize()
        try:
            ordered_keys = sorted(nodes, key=repr)
            node_rows = [
                (sorted(nodes[key].labels), _cypher_props(nodes[key].props)) for key in ordered_keys
            ]
            ids = self._graph.bulk_create_nodes(node_rows)
            element_ids = dict(zip(ordered_keys, ids, strict=True))
            edge_rows = []
            for key in sorted(edges, key=repr):
                edge = edges[key]
                try:
                    start = element_ids[edge.start]
                    end = element_ids[edge.end]
                except KeyError as exc:
                    raise ValueError(f"edge {edge.type} references a missing node") from exc
                edge_rows.append((start, end, edge.type, _cypher_props(edge.props)))
            self._graph.bulk_create_relationships(edge_rows)
        except Exception as exc:
            raise WorkspaceSeedError(f"ocg seed failed: {exc}") from exc

    @override
    def execute(
        self,
        query: str,
        params: Mapping[str, Any] | None = None,
        *,
        access: str = "read",
    ) -> QueryOutcome:
        self._validate_access(access)
        started = time.perf_counter()
        try:
            rows = tuple(dict(row) for row in self._graph.execute(query, dict(params or {})))
        except Exception as exc:
            return QueryOutcome(
                diagnostic=WorkspaceDiagnostic(
                    self.engine,
                    "execute",
                    f"{type(exc).__name__}: {exc}",
                ),
                elapsed_seconds=time.perf_counter() - started,
            )
        return QueryOutcome(rows=rows, elapsed_seconds=time.perf_counter() - started)

    @override
    def snapshot(self) -> GraphView:
        nodes: dict[NodeKey, Node] = {}
        element_keys: dict[Any, NodeKey] = {}
        node_rows = self._graph.execute("MATCH (n) RETURN n AS node")
        for row in node_rows:
            payload = row["node"]
            key = node_key_of(payload["labels"], payload["properties"])
            if key in nodes:
                raise ValueError(f"duplicate graph identity {key!r}")
            element_keys[payload["id"]] = key
            nodes[key] = Node(frozenset(payload["labels"]), dict(payload["properties"]))

        edges: dict[tuple[Any, ...], Edge] = {}
        counts: dict[tuple[str, NodeKey, NodeKey], int] = defaultdict(int)
        edge_rows = self._graph.execute("MATCH ()-[r]->() RETURN r AS rel")
        for row in edge_rows:
            payload = row["rel"]
            start = element_keys[payload["start_node_id"]]
            end = element_keys[payload["end_node_id"]]
            group = (payload["type"], start, end)
            number = counts[group]
            counts[group] += 1
            edges[(*group, number)] = Edge(
                payload["type"], start, end, dict(payload["properties"])
            )
        return GraphView.from_records(nodes, edges)

    @override
    def close(self) -> None:
        self._graph = None
        self._closed = True


class WorkspaceFactory:
    """Open an empty invocation-local workspace for a supported engine."""

    def open(self, engine: str, config: Mapping[str, Any] | None = None) -> Workspace:
        del config  # no engine-specific settings are supported yet
        normalized = engine.lower()
        if normalized == "relate":
            return RelateWorkspace()
        if normalized == "ocg":
            return OcgWorkspace()
        raise UnsupportedEngineError(f"unsupported workspace engine {engine!r}")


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
    outcomes: Mapping[str, QueryOutcome], unordered_columns: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    per_engine = {}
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


EDGE_LOOKUP_FAMILY = "edge-element-id-lookup"


def _edge_lookup_probe(workspace: Workspace, engine: str) -> QueryOutcome:
    """Probe workspace-local element-ID edge lookup without comparing IDs."""
    first = workspace.execute(
        "MATCH ()-[r]->() RETURN elementId(r) AS rid LIMIT 1", access="read"
    )
    if first.diagnostic is not None:
        return QueryOutcome(
            diagnostic=WorkspaceDiagnostic(
                engine, first.diagnostic.phase, first.diagnostic.message, EDGE_LOOKUP_FAMILY
            ),
            elapsed_seconds=first.elapsed_seconds,
        )
    if not first.rows:
        return QueryOutcome(
            diagnostic=WorkspaceDiagnostic(
                engine, "execute", "workspace has no relationships to probe", EDGE_LOOKUP_FAMILY
            ),
            elapsed_seconds=first.elapsed_seconds,
        )
    second = workspace.execute(
        "MATCH ()-[r]->() WHERE elementId(r) = $rid RETURN type(r) AS kind",
        {"rid": first.rows[0]["rid"]},
        access="read",
    )
    elapsed = first.elapsed_seconds + second.elapsed_seconds
    if second.diagnostic is not None:
        return QueryOutcome(
            diagnostic=WorkspaceDiagnostic(
                engine, second.diagnostic.phase, second.diagnostic.message, EDGE_LOOKUP_FAMILY
            ),
            elapsed_seconds=elapsed,
        )
    return QueryOutcome(rows=second.rows, elapsed_seconds=elapsed)


def evaluate_read_parity(
    view: GraphView,
    families: Iterable[ReadQueryFamily],
    *,
    engines: tuple[str, ...] = ("relate", "ocg"),
    factory: WorkspaceFactory | None = None,
) -> dict[str, Any]:
    """Seed fresh workspaces, run read families, snapshot, and measure.

    ``factory`` selects the workspace factory for the in-process
    workspaces; isolated memory-probe children select their own factory
    through the child composition root.
    """
    if factory is None:
        factory = WorkspaceFactory()
    family_list = tuple(families)
    engine_reports: dict[str, dict[str, Any]] = {}
    raw_outcomes: dict[str, dict[str, QueryOutcome]] = {
        **{family.name: {} for family in family_list},
        EDGE_LOOKUP_FAMILY: {},
    }
    snapshots: dict[str, GraphView] = {}

    for engine in engines:
        workspace = factory.open(engine)
        seed_started = time.perf_counter()
        seed_diagnostic = None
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
            edge_probe = _edge_lookup_probe(workspace, engine)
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
        snapshot_diagnostic = None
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
            **memory,
            "seed_seconds": seed_seconds,
            "query_seconds": query_seconds,
            "query_timings": query_timings,
            "snapshot_seconds": snapshot_seconds,
            "seed_diagnostic": seed_diagnostic,
            "snapshot_diagnostic": snapshot_diagnostic,
        }

    family_reports = {
        family.name: _family_report(raw_outcomes[family.name], family.unordered_columns)
        for family in family_list
    }
    family_reports[EDGE_LOOKUP_FAMILY] = _family_report(raw_outcomes[EDGE_LOOKUP_FAMILY])
    snapshot_equal = False
    if snapshots and len(snapshots) == len(engines):
        from .publish import normalize_view

        normalized = [normalize_view(snapshots[engine]) for engine in engines]
        snapshot_equal = all(item == normalized[0] for item in normalized)
    capability_failures = {
        engine: sorted(
            name
            for name, report in family_reports.items()
            if report.get(engine, {}).get("status") == "error"
        )
        for engine in engines
    }
    return {
        "engines": engine_reports,
        "families": family_reports,
        "snapshot_equal": snapshot_equal,
        "capability_failures": capability_failures,
    }


__all__ = [
    "EDGE_LOOKUP_FAMILY",
    "OcgWorkspace",
    "QueryOutcome",
    "ReadQueryFamily",
    "RelateWorkspace",
    "UnsupportedEngineError",
    "Workspace",
    "WorkspaceDiagnostic",
    "WorkspaceFactory",
    "WorkspaceSeedError",
    "evaluate_read_parity",
    "reflex_read_query_families",
]
