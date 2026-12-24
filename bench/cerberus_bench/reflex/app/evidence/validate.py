"""Envelope validation for runtime evidence artifacts.

Artifacts arrive as JSON from capture tools, saved files, or analyzer
producers — none of them are trusted. Validation runs before any graph
change is computed so a malformed envelope fails the whole application
instead of producing partial evidence.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal, Never

type TraceIntKey = Literal["caller_line", "callee_line", "hits"]
type TraceCoordKey = Literal["call_line", "call_col"]
type Artifact = Mapping[str, object]
type JsonScalar = str | int | float | bool | None
type JsonValue = JsonScalar | list[JsonValue] | dict[str, JsonValue]

#: Node labels a saved proposal may bind as an endpoint. Provenance and
#: derived nodes (``ReflexRevision``, ``ReflexEvidence``, ``Chunk``,
#: ``Repository``) are never legitimate proposal subjects or objects.
PROPOSAL_ENDPOINT_LABELS = frozenset(
    {
        "Function",
        "Class",
        "Variable",
        "File",
        "Module",
        "ExternalFunction",
        "ExternalClass",
    }
)

_TRACE_ROW_KEYS = (
    "caller_path",
    "caller_name",
    "caller_line",
    "callee_path",
    "callee_name",
    "callee_line",
    "call_line",
    "call_col",
    "hits",
)

_TRACE_STR_KEYS = ("caller_path", "caller_name", "callee_path", "callee_name")
#: Lines and hit counts the tracer always emits; ``call_line``/``call_col``
#: may be ``None`` when the interpreter reports no call instruction position.
_TRACE_INT_KEYS: tuple[TraceIntKey, ...] = (
    "caller_line",
    "callee_line",
    "hits",
)
# ``caller_line``/``callee_line`` are 1-based ``co_firstlineno`` values (0 could
# still match within ``LINE_TOLERANCE``); ``hits == 0`` remains valid as
# unresolved evidence while negative counts are always corrupt.
_TRACE_INT_FLOORS: dict[TraceIntKey, int] = {
    "caller_line": 1,
    "callee_line": 1,
    "hits": 0,
}
_TRACE_COORD_KEYS: tuple[TraceCoordKey, ...] = ("call_line", "call_col")


def _fail(message: str) -> Never:
    raise ValueError(f"invalid evidence artifact: {message}")


def _exact_int(value: object) -> int | None:
    return value if type(value) is int else None


def validate_trace_artifact(artifact: Artifact) -> None:
    """Validate a trace artifact envelope and row shapes."""
    if not isinstance(artifact, Mapping):
        _fail("artifact must be a JSON object")
    if "rows" not in artifact:
        _fail("trace artifact requires 'rows'")
    rows = artifact["rows"]
    if not isinstance(rows, list):
        _fail("'rows' must be a list")
    for index, row in enumerate(rows):
        if not isinstance(row, Mapping):
            _fail(f"row {index} must be an object")
        missing = [key for key in _TRACE_ROW_KEYS if key not in row]
        if missing:
            _fail(f"row {index} missing keys: {', '.join(missing)}")
        for key in _TRACE_STR_KEYS:
            if not isinstance(row[key], str):
                _fail(f"row {index} '{key}' must be a string")
        for key in _TRACE_INT_KEYS:
            value = _exact_int(row[key])
            if value is None:
                _fail(f"row {index} '{key}' must be an integer")
            floor = _TRACE_INT_FLOORS[key]
            if value < floor:
                _fail(f"row {index} '{key}' must be >= {floor}")
        for key in _TRACE_COORD_KEYS:
            raw = row[key]
            if raw is None:
                continue
            value = _exact_int(raw)
            if value is None:
                _fail(f"row {index} '{key}' must be an integer or null")
            # ``dis`` positions are 1-based lines and 0-based byte-offset
            # columns; negative or zero-line coordinates cannot come from a
            # real tracer and would stamp corrupt CALLS_RUNTIME edges.
            floor = 1 if key == "call_line" else 0
            if value < floor:
                _fail(f"row {index} '{key}' must be >= {floor} or null")
    workload = artifact.get("workload")
    if workload is not None and not isinstance(workload, list):
        _fail("'workload' must be a list")
    exit_code = artifact.get("exit_code")
    if exit_code is not None and _exact_int(exit_code) is None:
        _fail("'exit_code' must be an integer")


def _citation_list(value: object, field: str) -> None:
    if not isinstance(value, list) or not all(
        isinstance(item, str) for item in value
    ):
        _fail(f"'{field}' must be a list of evidence ID strings")


def validate_proposal_artifact(artifact: Artifact) -> None:
    """Validate a proposal artifact envelope, citations, and endpoint shapes."""
    if not isinstance(artifact, Mapping):
        _fail("artifact must be a JSON object")
    supplied = artifact.get("evidence", {})
    if not isinstance(supplied, Mapping):
        _fail("'evidence' must be an object mapping evidence IDs to citations")
    if "proposal" not in artifact:
        _fail("proposal artifact requires 'proposal'")
    proposal = artifact["proposal"]
    if proposal is None:
        return  # an explicit null abstains, matching apply_proposal
    if not isinstance(proposal, Mapping):
        _fail("'proposal' must be an object or null")
    verdict = proposal.get("verdict")
    if verdict == "ABSTAIN":
        return
    if verdict != "RECOMMEND":
        _fail("proposal verdict must be RECOMMEND or ABSTAIN")
    for field in ("subject", "object"):
        identity = proposal.get(field)
        if isinstance(identity, str):
            continue
        if (
            isinstance(identity, (list, tuple))
            and identity
            and all(
                isinstance(part, str) or _exact_int(part) is not None
                for part in identity
            )
        ):
            continue
        _fail(f"proposal '{field}' must be a name string or a node key list")
    predicate = proposal.get("predicate")
    if not isinstance(predicate, str) or not predicate:
        _fail("proposal 'predicate' must be a non-empty string")
    _citation_list(proposal.get("evidence"), "proposal.evidence")
    for field in ("counterevidence", "context"):
        value = proposal.get(field)
        if value is not None:
            _citation_list(value, f"proposal.{field}")


def validate_signatures_artifact(artifact: Artifact) -> None:
    """Validate the signatures map of a capture artifact."""
    if not isinstance(artifact, Mapping):
        _fail("artifact must be a JSON object")
    if "signatures" not in artifact:
        _fail("signatures artifact requires 'signatures'")
    signatures = artifact["signatures"]
    if not isinstance(signatures, Mapping):
        _fail("'signatures' must be an object mapping qualified names to properties")
    for name, props in signatures.items():
        if not isinstance(name, str):
            _fail("signature keys must be qualified-name strings")
        if not isinstance(props, Mapping):
            _fail(f"signature for {name!r} must be a property object")


__all__ = [
    "PROPOSAL_ENDPOINT_LABELS",
    "validate_proposal_artifact",
    "validate_signatures_artifact",
    "validate_trace_artifact",
]
