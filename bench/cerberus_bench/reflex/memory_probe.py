"""Isolated peak-memory probes for workspace engine evaluation.

The probe reruns the same bounded workspace operation in a fresh Python
process.  Peak memory is therefore an operating-system high-water mark for
that engine invocation rather than a sample inherited from another engine in
the parent process.
"""

from __future__ import annotations

import pickle
import subprocess
import sys
import tempfile
from collections.abc import Mapping
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from .workspace import WorkspaceFactory


class _ProbeWorkspaceFactory(Protocol):
    """Structural contract the probe bodies need from a workspace factory."""

    def open(self, engine: str, config: Any = None) -> Any: ...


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


def _run_read_probe(factory: _ProbeWorkspaceFactory, payload: dict[str, Any]) -> None:
    from .workspace import _edge_lookup_probe

    workspace = factory.open(payload["engine"])
    try:
        workspace.seed(payload["view"])
        # Hold the outcomes through snapshotting, just as the evaluator does.
        outcomes = [
            workspace.execute(query, params, access="read")
            for query, params in payload["families"]
        ]
        outcomes.append(_edge_lookup_probe(workspace, payload["engine"]))
        workspace.snapshot()
    finally:
        workspace.close()


def _run_write_probe(factory: _ProbeWorkspaceFactory, payload: dict[str, Any]) -> None:
    workspace = factory.open(payload["engine"])
    try:
        workspace.seed(payload["view"])
        workspace.execute(payload["query"], payload["params"], access="write")
        workspace.snapshot()
    finally:
        workspace.close()


def run_probe_child(
    factory: _ProbeWorkspaceFactory, input_path: Path, output_path: Path
) -> None:
    """Run one probe operation in this process with the injected factory.

    The child composition root (``cli.memory_probe_child``) owns factory
    selection; the pickled request carries only the engine name and probe
    inputs, so factories holding unpicklable callables work unchanged.
    """
    payload = pickle.loads(input_path.read_bytes())
    baseline = process_peak_rss_bytes()
    error = None
    try:
        if payload["operation"] == "read":
            _run_read_probe(factory, payload)
        elif payload["operation"] == "write":
            _run_write_probe(factory, payload)
        else:
            raise ValueError(f"unknown memory probe operation {payload['operation']!r}")
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"
    peak = process_peak_rss_bytes()
    output = {
        "memory_measurement": "isolated-subprocess",
        "baseline_peak_rss_bytes": baseline,
        "peak_rss_bytes": peak,
        "peak_rss_delta_bytes": max(0, peak - baseline),
        "memory_probe_error": error,
    }
    output_path.write_bytes(pickle.dumps(output))


def _plain(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _plain(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_plain(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_plain(item) for item in value)
    return value


def _picklable_view(view: Any) -> Any:
    """A materially identical view made only of pickle-safe plain values."""
    from .app.pipeline.working_graph import GraphView
    from .model.graph.records import Edge, Node

    nodes, edges = view.materialize()
    return GraphView.from_records(
        {
            key: Node(node.labels, _plain(node.props))
            for key, node in nodes.items()
        },
        {
            key: Edge(edge.type, edge.start, edge.end, _plain(edge.props))
            for key, edge in edges.items()
        },
    )


CHILD_MODULE = "cerberus_bench.reflex.cli.memory_probe_child"


def measure_isolated(
    payload: dict[str, Any],
    *,
    timeout_seconds: float = 30.0,
    child_module: str = CHILD_MODULE,
) -> dict[str, Any]:
    """Run one operation in a child process and return its peak-memory report.

    The request carries the engine name and probe inputs only; the child
    composition root named by ``child_module`` selects and injects the
    workspace factory.
    """
    payload = _plain(payload)
    payload["view"] = _picklable_view(payload["view"])
    if payload["operation"] == "read":
        payload["families"] = tuple(
            (family.query, _plain(family.params)) for family in payload["families"]
        )
    with tempfile.TemporaryDirectory(prefix="reflex-memory-probe-") as temporary:
        directory = Path(temporary)
        input_path = directory / "input.pkl"
        output_path = directory / "output.pkl"
        input_path.write_bytes(pickle.dumps(payload))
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


def main(argv: list[str] | None = None) -> int:
    """Compatibility entry point; the child CLI owns factory selection."""
    from .cli.memory_probe_child import main as child_main

    return child_main(argv)


if __name__ == "__main__":  # pragma: no cover - exercised through subprocesses
    raise SystemExit(main())
