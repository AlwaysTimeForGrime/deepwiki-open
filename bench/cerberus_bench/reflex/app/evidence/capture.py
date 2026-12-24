"""Capture and reconcile optional runtime evidence for a published revision."""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable, Mapping, Sequence
from operator import itemgetter
from pathlib import Path
from typing import Any

from ...app.pipeline.working_graph import GraphView
from ...model.graph.records import prop_str
from ...ports.graph.reader import GraphReader
from ...ports.runtime.probe import RuntimeProbe
from .binding import (
    _record,
    _require_revision,
    evidence_record,
    require_revision,
    require_stamped,
    revision_of,
    working_copy,
)
from .proposals import apply_proposal
from .signatures import apply_signatures, audit_arity
from .trace import apply_trace


def _int_field(value: object) -> int:
    """``int(value)`` restricted to the scalar types ``int()`` accepts."""
    if isinstance(value, (bool, int, float, str, bytes, bytearray)):
        return int(value)
    raise TypeError(
        "int() argument must be a string, a bytes-like object or a real "
        f"number, not '{type(value).__name__}'"
    )


def manifest_fingerprint(entries: Sequence[Mapping[str, object]]) -> str:
    """Fingerprint root-relative source manifest entries portably."""
    rows = sorted(
        (
            (
                str(entry["path"]).replace("\\", "/"),
                entry["sha256"],
                _int_field(entry["bytes"]),
            )
            for entry in entries
        ),
        key=itemgetter(0),
    )
    canonical = [
        {"path": path, "sha256": digest, "bytes": size}
        for path, digest, size in rows
    ]
    payload = json.dumps(
        canonical,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def indexed_python_files(view: GraphReader) -> list[tuple[str, str | None]]:
    """Select the Python files that belong to the graph's indexed source set."""
    rows: list[tuple[str, str | None]] = []
    for node in view.nodes().values():
        if "File" not in node.labels:
            continue
        path = prop_str(node, "path")
        if not path.endswith(".py"):
            continue
        rows.append((path, prop_str(node, "relative_path") or None))
    rows.sort(key=itemgetter(0))
    return rows


def source_fingerprints(view: GraphReader) -> tuple[str | None, str]:
    """Read each source once for portable manifests and legacy stamps."""
    entries = []
    legacy = hashlib.sha256()
    portable = True
    for path, relative in indexed_python_files(view):
        payload = Path(path).read_bytes()
        digest = hashlib.sha256(payload)
        legacy.update(json.dumps(path).encode("utf-8"))
        legacy.update(digest.digest())
        if not relative:
            portable = False
            continue
        entries.append(
            {
                "path": relative,
                "sha256": digest.hexdigest(),
                "bytes": len(payload),
            }
        )
    return (manifest_fingerprint(entries) if portable else None), legacy.hexdigest()


_source_fingerprints = source_fingerprints


def source_fingerprint(view: GraphReader) -> str:
    portable, _legacy = source_fingerprints(view)
    if portable is None:
        raise ValueError("cannot fingerprint a File node without relative_path")
    return portable


def _trace_capture(
    runtime_probe: RuntimeProbe, root: Path, workload: Sequence[str]
) -> tuple[list[dict[str, object]], int]:
    for name in ("capture_trace", "capture"):
        capture = getattr(runtime_probe, name, None)
        if callable(capture):
            return capture(root, list(workload))
    raise TypeError("runtime probe does not provide trace capture")


def _signature_probe(
    runtime_probe: RuntimeProbe, python: str, names: Sequence[str]
) -> Mapping[str, Mapping[str, object]]:
    for name in ("resolve_signatures", "probe_signatures", "worker_resolve"):
        resolve = getattr(runtime_probe, name, None)
        if callable(resolve):
            return resolve(python, list(names))
    raise TypeError("runtime probe does not provide signature resolution")


def capture_artifact(
    view: GraphReader,
    *,
    workload: Sequence[str] | None = None,
    signatures: bool = False,
    python: str = sys.executable,
    runtime_probe: RuntimeProbe | None = None,
    runtime_capture: RuntimeProbe | None = None,
) -> dict[str, Any]:
    """Capture trace and/or signatures after validating source fingerprints."""
    require_stamped(view)
    _key, revision = revision_of(view)
    base_rev = view.base_revision()
    assert base_rev is not None
    if revision.props.get("revision") != base_rev.revision:
        raise ValueError("published revision node does not match the base revision")
    before = source_fingerprints(view)
    expected = revision.props.get("source_fingerprint")
    if not isinstance(expected, str) or expected not in before:
        raise ValueError("source files differ from the published revision")
    workload_list = list(workload or [])
    if not workload_list and not signatures:
        raise ValueError("capture requires a workload after -- or --signatures")
    artifact: dict[str, Any] = {"revision": revision.props["revision"]}
    probe = runtime_probe if runtime_probe is not None else runtime_capture
    if workload_list:
        if probe is None:
            raise ValueError("trace capture requires a runtime probe")
        rows, code = _trace_capture(
            probe, Path(prop_str(revision, "root")), workload_list
        )
        artifact.update(rows=rows, workload=workload_list, exit_code=code)
    if signatures:
        names = sorted(
            {
                qn
                for node in view.nodes().values()
                if node.labels & {"ExternalClass", "ExternalFunction"}
                and isinstance((qn := node.props.get("qualified_name")), str)
                and qn
            }
        )
        found: Mapping[str, Mapping[str, object]]
        if names:
            if probe is None:
                raise ValueError("signature capture requires a runtime probe")
            found = _signature_probe(probe, python, names)
        else:
            found = {}
        artifact["signatures"] = {
            name: found.get(name, {"runtime_status": "unresolved"})
            for name in names
        }
    try:
        after = source_fingerprints(view)
    except OSError as exc:
        raise ValueError("source changed during runtime capture") from exc
    if after != before:
        raise ValueError("source changed during runtime capture")
    return artifact


capture = capture_artifact


def apply_evidence(
    view: GraphReader,
    *,
    trace_artifact: Mapping[str, object] | None = None,
    proposal_artifact: Mapping[str, object] | None = None,
    apply_signatures_fn: Callable[
        [GraphView, Mapping[str, object]], GraphView
    ]
    | None = None,
) -> GraphView:
    """Apply a runtime trace/signatures artifact and optional proposal."""
    working = working_copy(view)
    if trace_artifact is not None:
        if "rows" in trace_artifact:
            working = apply_trace(working, trace_artifact)
        if "signatures" in trace_artifact:
            if apply_signatures_fn is None:
                working = apply_signatures(working, trace_artifact)
            else:
                working = apply_signatures_fn(working, trace_artifact)
        if "rows" not in trace_artifact and "signatures" not in trace_artifact:
            raise ValueError("runtime artifact has neither rows nor signatures")
    if proposal_artifact is not None:
        working = apply_proposal(working, proposal_artifact)
    return working


__all__ = [
    "apply_evidence",
    "apply_proposal",
    "apply_signatures",
    "apply_trace",
    "audit_arity",
    "capture",
    "capture_artifact",
    "evidence_record",
    "indexed_python_files",
    "manifest_fingerprint",
    "require_revision",
    "require_stamped",
    "revision_of",
    "source_fingerprint",
    "source_fingerprints",
    "working_copy",
]
