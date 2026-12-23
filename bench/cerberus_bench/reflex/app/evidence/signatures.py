"""Apply runtime signatures and audit call-site arity in the working graph."""

from __future__ import annotations

import inspect
import json
import re
from collections.abc import Callable, Mapping
from typing import Any

from ...model.graph.changes import Op, SetProp, UpsertEdge
from ...ports.graph.reader import GraphReader
from .binding import evidence_record, require_revision, working_copy

_ALLOWED_PROPS = frozenset(
    "runtime_" + name
    for name in (
        "params",
        "arity",
        "n_defaults",
        "kwonly",
        "kwonly_required",
        "sig_spec",
        "vararg",
        "varkw",
        "posonly",
        "sig",
        "return_type",
        "param_types",
        "status",
    )
)

_KIND = {
    "posonly": inspect.Parameter.POSITIONAL_ONLY,
    "pos_or_kw": inspect.Parameter.POSITIONAL_OR_KEYWORD,
    "var_pos": inspect.Parameter.VAR_POSITIONAL,
    "kwonly": inspect.Parameter.KEYWORD_ONLY,
    "var_kw": inspect.Parameter.VAR_KEYWORD,
}

_ANY_DEFAULT = object()


def _signature_from_spec(spec_json: str) -> inspect.Signature | None:
    try:
        entries = json.loads(spec_json)
    except (TypeError, ValueError):
        return None
    params = []
    for entry in entries:
        kind = _KIND.get(entry.get("kind"))
        name = entry.get("name")
        if kind is None or not isinstance(name, str):
            return None
        has_default = bool(entry.get("default"))
        default = (
            inspect.Parameter.empty
            if not has_default
            or kind
            in (
                inspect.Parameter.VAR_POSITIONAL,
                inspect.Parameter.VAR_KEYWORD,
            )
            else _ANY_DEFAULT
        )
        try:
            params.append(inspect.Parameter(name, kind, default=default))
        except ValueError:
            return None
    try:
        return inspect.Signature(params)
    except (TypeError, ValueError):
        return None


def _bind_verdict(sig: inspect.Signature, arg_count: int, kws: list[str]) -> str:
    try:
        sig.bind(*([None] * arg_count), **{key: None for key in kws})
    except TypeError as exc:
        message = str(exc)
        if "multiple values" in message:
            return "MULTI_VALUE"
        if "unexpected keyword" in message or "positional-only" in message:
            return "KEYWORD"
        if "too many positional" in message:
            return "POSITIONAL"
        match = re.search(r"missing a required.*argument: '([^']+)'", message)
        if match:
            kind = sig.parameters[match.group(1)].kind
            return (
                "KEYWORD"
                if kind is inspect.Parameter.KEYWORD_ONLY
                else "POSITIONAL"
            )
        return "UNVERIFIABLE"
    return "OK"


def _classify_legacy(row: Mapping[str, Any]) -> str:
    if row["star_args"] or row["posonly"]:
        return "UNVERIFIABLE"
    use_runtime = row["r_arity"] is not None
    arity = row["r_arity"] if use_runtime else row["arity"]
    if arity is None:
        return "UNVERIFIABLE"
    n_defaults = (
        row["r_n_defaults"] if use_runtime else row["n_defaults"]
    ) or 0
    vararg = row["r_vararg"] if use_runtime else row["vararg"]
    varkw = row["r_varkw"] if use_runtime else row["varkw"]
    params = list(row["r_params"] if use_runtime else (row["params"] or []))
    kwonly = set((row["r_kwonly"] if use_runtime else row["kwonly"]) or [])
    kwonly_required = set(
        (
            row["r_kwonly_required"]
            if use_runtime
            else row["kwonly_required"]
        )
        or []
    )
    kws = [key for key in (row["kw_names"] or []) if key]
    kw_positional = [key for key in kws if key in params]
    for key in kw_positional:
        if row["arg_count"] > params.index(key):
            return "MULTI_VALUE"
    effective_pos = row["arg_count"] + len(kw_positional)
    pos_min = arity - n_defaults
    pos_max = arity if not vararg else 10**9
    if not (pos_min <= effective_pos <= pos_max):
        return "POSITIONAL"
    allowed = set(params) | kwonly
    if not varkw and any(key not in allowed for key in kws):
        return "KEYWORD"
    if kwonly_required - set(kws):
        return "KEYWORD"
    return "OK"


def _classify_row(row: Mapping[str, Any]) -> str:
    if row["star_args"]:
        return "UNVERIFIABLE"
    use_runtime = row["r_arity"] is not None
    spec_json = row["r_sig_spec"] if use_runtime else row["sig_spec"]
    if spec_json:
        sig = _signature_from_spec(spec_json)
        if sig is not None:
            kws = [key for key in (row["kw_names"] or []) if key]
            return _bind_verdict(sig, row["arg_count"], kws)
    return _classify_legacy(row)


def _arity_row(edge_props: Mapping[str, Any], callee: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "star_args": edge_props.get("star_args"),
        "arg_count": edge_props.get("arg_count"),
        "kw_names": edge_props.get("kw_names"),
        "r_arity": callee.get("runtime_arity"),
        "r_params": callee.get("runtime_params"),
        "r_n_defaults": callee.get("runtime_n_defaults"),
        "r_kwonly": callee.get("runtime_kwonly"),
        "r_kwonly_required": callee.get("runtime_kwonly_required"),
        "r_vararg": callee.get("runtime_vararg"),
        "r_varkw": callee.get("runtime_varkw"),
        "r_sig_spec": callee.get("runtime_sig_spec"),
        "arity": callee.get("arity"),
        "n_defaults": callee.get("n_defaults"),
        "vararg": callee.get("vararg"),
        "varkw": callee.get("varkw"),
        "params": callee.get("params"),
        "kwonly": callee.get("kwonly"),
        "kwonly_required": callee.get("kwonly_required"),
        "posonly": callee.get("posonly"),
        "sig_spec": callee.get("sig_spec"),
    }


def audit_arity(view: Any) -> Any:
    """Classify and stamp ``arity_check`` on reachable call edges."""
    working = working_copy(view)
    ops: list[Op] = []
    for key, edge in working.edges().items():
        if edge.type not in {"CALLS", "CALLS_EXTERNAL"}:
            continue
        if edge.props.get("arg_count") is None:
            continue
        caller = working.node(edge.start)
        callee = working.node(edge.end)
        if caller is None or "Function" not in caller.labels or callee is None:
            continue
        verdict = _classify_row(_arity_row(edge.props, callee.props))
        ops.append(
            UpsertEdge(
                key,
                edge.type,
                edge.start,
                edge.end,
                {"arity_check": verdict},
            )
        )
    return working.apply(*ops)


def apply_signatures(
    view: GraphReader,
    artifact: Mapping[str, Any],
    *,
    arity_audit: Callable[[Any], Any] | None = None,
    scratch_driver_factory: Any = None,
    legacy_bridge: Any = None,
) -> Any:
    """Stamp runtime signature facts and rerun the arity audit."""
    # The audit is a pure graph transformation over the application-owned
    # working copy; no scratch database or executor is needed. Accept the
    # scratch wiring keywords for composition compatibility.
    del scratch_driver_factory, legacy_bridge
    working = working_copy(view)
    require_revision(working, artifact)
    record = evidence_record("signatures", artifact)
    ops: list[Op] = [record]
    for key, node in working.nodes().items():
        name = node.props.get("qualified_name")
        if (
            not node.labels & {"ExternalClass", "ExternalFunction"}
            or name not in artifact["signatures"]
        ):
            continue
        signature = artifact["signatures"][name]
        ops.extend(
            SetProp(key, prop, signature.get(prop))
            for prop in sorted(_ALLOWED_PROPS)
        )
        ops.append(SetProp(key, "runtime_source", "inspect"))
        ops.append(SetProp(key, "runtime_evidence_id", record.props["id"]))
    stamped = working.apply(*ops)
    if arity_audit is None:
        return audit_arity(stamped)
    result = arity_audit(stamped)
    if isinstance(result, int):
        if result:
            raise ValueError("runtime arity audit failed")
        return stamped
    return stamped if result is None else result


__all__ = ["apply_signatures", "audit_arity"]
