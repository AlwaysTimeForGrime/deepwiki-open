"""Isolated peak-memory probes and shared edge-lookup probe for evaluation."""

from __future__ import annotations

import pickle
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict, assert_never

from ...model.graph.records import Edge, Node, PropertyValue, is_property_value
from ...model.graph.revision import (
    GraphRecordsSource,
    _AttributeRecords,
    _CallableRecords,
    _MaterializableGraph,
    _graph_records,
    revision_from_nodes,
)
from ...model.graph.snapshot import GraphSnapshot
from ...ports.evaluation.workspace import (
    ProbeOperation,
    QueryOutcome,
    ReadQueryFamily,
    Workspace,
    WorkspaceDiagnostic,
    WorkspaceFactory,
    normalize_probe_operation,
)

EDGE_LOOKUP_FAMILY = "edge-element-id-lookup"
CHILD_MODULE = "cerberus_bench.reflex.cli.memory_probe_child"


class MemoryProbeReport(TypedDict):
    """Subprocess-isolated peak-memory measurement report."""

    memory_measurement: str
    baseline_peak_rss_bytes: int
    peak_rss_bytes: int
    peak_rss_delta_bytes: int
    memory_probe_error: str | None


@dataclass(frozen=True)
class ReadProbeRequest:
    engine: str
    view: GraphRecordsSource
    families: tuple[tuple[str, Mapping[str, object]], ...]
    operation: ProbeOperation = "read"


@dataclass(frozen=True)
class WriteProbeRequest:
    engine: str
    view: GraphRecordsSource
    query: str
    params: Mapping[str, object]
    operation: ProbeOperation = "write"


def edge_lookup_probe(workspace: Workspace, engine: str) -> QueryOutcome:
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


def process_peak_rss_bytes() -> int:
    """Return the operating-system process peak resident/working-set size."""
    if sys.platform == "win32":  # pragma: no cover - exercised on Windows CI/dev hosts
        import ctypes

        class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.c_ulong),
                ("PageFaultCount", ctypes.c_ulong),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = PROCESS_MEMORY_COUNTERS()
        counters.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
        handle = ctypes.c_void_p(-1)  # current-process pseudo-handle
        if not ctypes.windll.psapi.GetProcessMemoryInfo(
            handle, ctypes.byref(counters), counters.cb
        ):
            raise OSError("GetProcessMemoryInfo failed")
        return int(counters.PeakWorkingSetSize)

    import resource

    peak = int(getattr(resource, "getrusage")(getattr(resource, "RUSAGE_SELF")).ru_maxrss)
    if sys.platform == "darwin":
        return peak
    return peak * 1024


def _decode_probe_request(raw: object) -> ReadProbeRequest | WriteProbeRequest:
    if isinstance(raw, (ReadProbeRequest, WriteProbeRequest)):
        normalize_probe_operation(raw.operation)
        return raw
    if not isinstance(raw, Mapping):
        raise ValueError(f"expected memory probe payload mapping, got {type(raw).__name__}")
    operation = normalize_probe_operation(raw.get("operation"))
    engine_raw = raw.get("engine")
    if not isinstance(engine_raw, str):
        raise ValueError(f"expected string engine in memory probe payload, got {type(engine_raw).__name__}")
    view_raw = raw.get("view")
    if not isinstance(view_raw, (_MaterializableGraph, _CallableRecords, _AttributeRecords)):
        raise ValueError("memory probe payload missing valid 'view'")
    view = view_raw if isinstance(view_raw, GraphSnapshot) else GraphSnapshot.from_graph(view_raw)
    match operation:
        case "read":
            families_raw = raw.get("families", ())
            if not isinstance(families_raw, (list, tuple)):
                raise ValueError("read probe payload 'families' must be a sequence")
            families: list[tuple[str, Mapping[str, object]]] = []
            for item in families_raw:
                if not isinstance(item, tuple) or len(item) != 2:
                    raise ValueError("read probe family entry must be (query, params)")
                query, params = item
                if not isinstance(query, str) or not isinstance(params, Mapping):
                    raise ValueError("read probe family must be (str, Mapping)")
                families.append((query, dict(params)))
            return ReadProbeRequest(engine=engine_raw, view=view, families=tuple(families))
        case "write":
            query = raw.get("query")
            params = raw.get("params")
            if not isinstance(query, str) or not isinstance(params, Mapping):
                raise ValueError("write probe payload requires str 'query' and Mapping 'params'")
            return WriteProbeRequest(engine=engine_raw, view=view, query=query, params=dict(params))
        case _ as unreachable:
            assert_never(unreachable)


def _run_read_probe(factory: WorkspaceFactory, request: ReadProbeRequest) -> None:
    workspace = factory.open(request.engine)
    try:
        workspace.seed(request.view)
        outcomes = [
            workspace.execute(query, params, access="read")
            for query, params in request.families
        ]
        outcomes.append(edge_lookup_probe(workspace, request.engine))
        workspace.snapshot()
    finally:
        workspace.close()


def _run_write_probe(factory: WorkspaceFactory, request: WriteProbeRequest) -> None:
    workspace = factory.open(request.engine)
    try:
        workspace.seed(request.view)
        workspace.execute(request.query, request.params, access="write")
        workspace.snapshot()
    finally:
        workspace.close()


def run_probe_child(
    factory: WorkspaceFactory, input_path: Path, output_path: Path
) -> None:
    """Run one probe operation in this process with the injected factory."""
    payload: object = pickle.loads(input_path.read_bytes())
    baseline = process_peak_rss_bytes()
    error: str | None = None
    try:
        request = _decode_probe_request(payload)
        match request.operation:
            case "read":
                assert isinstance(request, ReadProbeRequest)
                _run_read_probe(factory, request)
            case "write":
                assert isinstance(request, WriteProbeRequest)
                _run_write_probe(factory, request)
            case _ as unreachable:
                assert_never(unreachable)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    peak = process_peak_rss_bytes()
    output: MemoryProbeReport = {
        "memory_measurement": "isolated-subprocess",
        "baseline_peak_rss_bytes": baseline,
        "peak_rss_bytes": peak,
        "peak_rss_delta_bytes": max(0, peak - baseline),
        "memory_probe_error": error,
    }
    output_path.write_bytes(pickle.dumps(output))


def _plain(value: object) -> object:
    if isinstance(value, Mapping):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_plain(item) for item in value)
    return value


def _plain_props(props: Mapping[str, PropertyValue]) -> dict[str, PropertyValue]:
    out: dict[str, PropertyValue] = {}
    for key, value in props.items():
        plain_val = _plain(value)
        if not is_property_value(plain_val):
            raise ValueError(f"property {key!r} is not pickle-safe PropertyValue")
        out[key] = plain_val
    return out


def _picklable_snapshot(view: GraphRecordsSource) -> GraphSnapshot:
    """A materially identical snapshot made only of pickle-safe plain values."""
    raw_nodes, raw_edges = _graph_records(view)
    nodes = {
        key: Node(node.labels, _plain_props(node.props))
        for key, node in raw_nodes.items()
    }
    edges = {
        key: Edge(edge.type, edge.start, edge.end, _plain_props(edge.props))
        for key, edge in raw_edges.items()
    }
    return GraphSnapshot(
        nodes=nodes,
        edges=edges,
        base_revision=revision_from_nodes(nodes),
    )


def measure_isolated(
    payload: Mapping[str, object],
    *,
    timeout_seconds: float = 30.0,
    child_module: str = CHILD_MODULE,
) -> MemoryProbeReport:
    """Run one operation in a child process and return its peak-memory report."""
    operation = normalize_probe_operation(payload.get("operation"))
    engine_raw = payload.get("engine")
    if not isinstance(engine_raw, str):
        raise ValueError(f"expected string engine, got {type(engine_raw).__name__}")
    view_raw = payload.get("view")
    if not isinstance(view_raw, (_MaterializableGraph, _CallableRecords, _AttributeRecords)):
        raise ValueError("memory probe payload missing valid 'view'")
    snapshot = _picklable_snapshot(view_raw)
    serialized: dict[str, object]
    match operation:
        case "read":
            families_raw = payload.get("families", ())
            if not isinstance(families_raw, (list, tuple)):
                raise ValueError("read probe 'families' must be a sequence")
            encoded_families: list[tuple[str, dict[str, object]]] = []
            for family in families_raw:
                if not isinstance(family, ReadQueryFamily):
                    raise ValueError(f"expected ReadQueryFamily, got {type(family).__name__}")
                encoded_params = _plain(family.params)
                assert isinstance(encoded_params, dict)
                encoded_families.append((family.query, encoded_params))
            serialized = {
                "operation": "read",
                "engine": engine_raw,
                "view": snapshot,
                "families": tuple(encoded_families),
            }
        case "write":
            query = payload.get("query")
            params = payload.get("params")
            if not isinstance(query, str) or not isinstance(params, Mapping):
                raise ValueError("write probe requires str 'query' and Mapping 'params'")
            encoded_params = _plain(params)
            assert isinstance(encoded_params, dict)
            serialized = {
                "operation": "write",
                "engine": engine_raw,
                "view": snapshot,
                "query": query,
                "params": encoded_params,
            }
        case _ as unreachable:
            assert_never(unreachable)

    with tempfile.TemporaryDirectory(prefix="reflex-memory-probe-") as temporary:
        directory = Path(temporary)
        input_path = directory / "input.pkl"
        output_path = directory / "output.pkl"
        input_path.write_bytes(pickle.dumps(serialized))
        completed = subprocess.run(
            [sys.executable, "-m", child_module, str(input_path), str(output_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=timeout_seconds,
            check=False,
        )
        if completed.returncode != 0:
            stderr = completed.stderr.decode("utf-8", errors="replace")[-1000:]
            raise RuntimeError(f"memory probe exited {completed.returncode}: {stderr}")
        return pickle.loads(output_path.read_bytes())


__all__ = [
    "CHILD_MODULE",
    "EDGE_LOOKUP_FAMILY",
    "MemoryProbeReport",
    "ReadProbeRequest",
    "WriteProbeRequest",
    "edge_lookup_probe",
    "measure_isolated",
    "process_peak_rss_bytes",
    "run_probe_child",
]
