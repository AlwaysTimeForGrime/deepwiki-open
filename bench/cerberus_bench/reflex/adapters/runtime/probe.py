"""Runtime introspection adapter.

The signature-probing implementation lives once in
``cerberus_bench.reflex.runtime_probe`` — the stdlib-only module the
``_runtime_worker`` subprocess imports under an arbitrary interpreter.
This module re-exports it and adds the live ``RuntimeProbe`` adapter used
by CLI composition roots.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, override

from ...ports.runtime.probe import RuntimeProbe
from ...runtime_probe import hint_props, probe, resolve, sig_props
from . import tracer as _tracer
from . import worker as _worker

__all__ = [
    "RuntimeProbeAdapter",
    "SignatureWorkerFn",
    "TraceCaptureFn",
    "hint_props",
    "probe",
    "resolve",
    "sig_props",
]

type TraceCaptureFn = Callable[
    [Path, list[str]], tuple[list[dict[str, object]], int]
]
type SignatureWorkerFn = Callable[
    [str, list[str]], Mapping[str, Mapping[str, object]]
]


class RuntimeProbeAdapter(RuntimeProbe):
    """Live runtime capture adapter used by CLI composition roots."""

    def __init__(
        self,
        *,
        trace_capture: TraceCaptureFn | None = None,
        signature_worker: SignatureWorkerFn | None = None,
    ) -> None:
        self._trace_capture = trace_capture
        self._signature_worker = signature_worker

    @override
    def capture_trace(
        self, root: Path, workload: Sequence[str]
    ) -> tuple[list[dict[str, Any]], int]:
        capture = self._trace_capture or _tracer.capture_trace
        return capture(root, list(workload))

    @override
    def resolve_signatures(
        self, python: str, qualified_names: Sequence[str]
    ) -> Mapping[str, Mapping[str, Any]]:
        resolve = self._signature_worker or _worker.resolve_signatures
        return resolve(python, list(qualified_names))

    # Direct aliases of overrides are checked as overrides by Pyrefly.
    def capture(
        self, root: Path, workload: Sequence[str]
    ) -> tuple[list[dict[str, Any]], int]:
        return RuntimeProbeAdapter.capture_trace(self, root, workload)

    def resolve(
        self, python: str, qualified_names: Sequence[str]
    ) -> Mapping[str, Mapping[str, Any]]:
        return RuntimeProbeAdapter.resolve_signatures(self, python, qualified_names)

    probe_signatures = resolve
    worker_resolve = resolve
