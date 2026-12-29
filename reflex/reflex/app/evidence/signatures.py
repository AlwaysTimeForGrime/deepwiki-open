"""Apply runtime signatures and audit call-site arity in the working graph."""

from __future__ import annotations

import inspect
import json
import re
from collections.abc import Callable, Mapping
from typing import Literal, ReadOnly, TypedDict

from ...model.graph.changes import Op, RemoveProp, SetProp, UpsertEdge
from ...ports.graph.reader import GraphReader
from ..pipeline.working_graph import GraphView
from .binding import evidence_record, require_revision, working_copy
from .validate import validate_signatures_artifact

type Verdict = Literal[
    "OK", "POSITIONAL", "KEYWORD", "MULTI_VALUE", "UNVERIFIABLE"
]
type Partial[T] = T | None
type PropMap = Mapping[str, object]


class _ArityRow(TypedDict):
    star_args: ReadOnly[object]
    arg_count: ReadOnly[object]
    kw_names: ReadOnly[object]
    r_arity: ReadOnly[object]
    r_params: ReadOnly[object]
    r_n_defaults: ReadOnly[object]
    r_kwonly: ReadOnly[object]
    r_kwonly_required: ReadOnly[object]
    r_vararg: ReadOnly[object]
    r_varkw: ReadOnly[object]
    r_posonly: ReadOnly[object]
    r_sig_spec: ReadOnly[object]
    arity: ReadOnly[object]
    n_defaults: ReadOnly[object]
    vararg: ReadOnly[object]
    varkw: ReadOnly[object]
    params: ReadOnly[object]
    kwonly: ReadOnly[object]
    kwonly_required: ReadOnly[object]
    posonly: ReadOnly[object]
    sig_spec: ReadOnly[object]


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


def _exact_int(value: object) -> Partial[int]:
    return value if type(value) is int else None


def _str_list(value: object) -> Partial[list[str]]:
    if not isinstance(value, (list, tuple)) or any(
        not isinstance(item, str) for item in value
    ):
        return None
    return list(value)


def _optional_str_list(value: object) -> Partial[list[str]]:
    return [] if value is None else _str_list(value)


def _call_site(row: _ArityRow) -> Partial[tuple[int, list[str]]]:
    arg_count = _exact_int(row["arg_count"])
    if arg_count is None or arg_count < 0:
        return None
    raw_kws = row["kw_names"]
    if raw_kws is None:
        return arg_count, []
    if not isinstance(raw_kws, (list, tuple)) or any(
        key is not None and not isinstance(key, str) for key in raw_kws
    ):
        return None
    return arg_count, [key for key in raw_kws if isinstance(key, str) and key]


def _signature_from_spec(spec_json: object) -> Partial[inspect.Signature]:
    if not isinstance(spec_json, str):
        return None
    try:
        entries = json.loads(spec_json)
    except (TypeError, ValueError):
        return None
    if not isinstance(entries, list):
        return None
    params = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            return None
        kind_key = entry.get("kind")
        kind = _KIND.get(kind_key) if isinstance(kind_key, str) else None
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


def _bind_verdict(
    sig: inspect.Signature, arg_count: int, kws: list[str]
) -> Verdict:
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


def _classify_legacy(row: _ArityRow) -> Verdict:
    if row["star_args"]:
        return "UNVERIFIABLE"
    site = _call_site(row)
    if site is None:
        return "UNVERIFIABLE"
    arg_count, kws = site

    use_runtime = row["r_arity"] is not None
    arity = _exact_int(row["r_arity"] if use_runtime else row["arity"])
    if arity is None or arity < 0:
        return "UNVERIFIABLE"
    params = _str_list(row["r_params"] if use_runtime else row["params"])
    if params is None or len(params) != arity:
        return "UNVERIFIABLE"

    if use_runtime:
        # Partial runtime signatures missing any arity/keyword field cannot be
        # safely reconciled without guessing defaults; treat as unverifiable.
        posonly = _exact_int(row["r_posonly"])
        n_defaults = _exact_int(row["r_n_defaults"])
        vararg = row["r_vararg"]
        varkw = row["r_varkw"]
        raw_kwonly = _str_list(row["r_kwonly"])
        raw_kwonly_req = _str_list(row["r_kwonly_required"])
        if (
            posonly is None
            or n_defaults is None
            or type(vararg) is not bool
            or type(varkw) is not bool
            or raw_kwonly is None
            or raw_kwonly_req is None
        ):
            return "UNVERIFIABLE"
        kwonly = set(raw_kwonly)
        kwonly_required = set(raw_kwonly_req)
    else:
        raw_posonly = row["posonly"]
        posonly = 0 if raw_posonly is None else _exact_int(raw_posonly)
        if posonly is None or posonly:
            # Flat static ``posonly`` cannot be reconciled with stub params.
            return "UNVERIFIABLE"
        raw_n_defaults = row["n_defaults"]
        n_defaults = 0 if raw_n_defaults is None else _exact_int(raw_n_defaults)
        if n_defaults is None:
            return "UNVERIFIABLE"
        vararg = bool(row["vararg"])
        varkw = bool(row["varkw"])
        raw_kwonly = _optional_str_list(row["kwonly"])
        raw_kwonly_req = _optional_str_list(row["kwonly_required"])
        if raw_kwonly is None or raw_kwonly_req is None:
            return "UNVERIFIABLE"
        kwonly = set(raw_kwonly)
        kwonly_required = set(raw_kwonly_req)

    if not (0 <= n_defaults <= arity) or not (0 <= posonly <= len(params)):
        return "UNVERIFIABLE"

    # Positional-only parameters reject keyword binding outright — unless the
    # callee accepts ``**kwargs``, in which case the keyword is absorbed into
    # it (``f(a, /, **kw)`` called as ``f(1, a=2)`` is valid). They also
    # cannot collide with a positional slot the way pos-or-kw names can.
    posonly_names = set(params[:posonly]) if posonly else set()
    if not varkw and posonly_names & set(kws):
        return "KEYWORD"
    kw_positional = [
        key for key in kws if key in params and key not in posonly_names
    ]
    for key in kw_positional:
        if arg_count > params.index(key):
            return "MULTI_VALUE"
    effective_pos = arg_count + len(kw_positional)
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


def _classify_row(row: _ArityRow) -> Verdict:
    if row["star_args"]:
        return "UNVERIFIABLE"
    site = _call_site(row)
    if site is None:
        return "UNVERIFIABLE"
    arg_count, kws = site
    use_runtime = row["r_arity"] is not None
    spec_json = row["r_sig_spec"] if use_runtime else row["sig_spec"]
    if spec_json:
        sig = _signature_from_spec(spec_json)
        if sig is not None:
            return _bind_verdict(sig, arg_count, kws)
    return _classify_legacy(row)


def classify(row: PropMap) -> Verdict:
    """Classify one joined call/callee property row into an arity verdict."""
    normalized: _ArityRow = {
        "star_args": row.get("star_args"),
        "arg_count": row.get("arg_count"),
        "kw_names": row.get("kw_names"),
        "r_arity": row.get("r_arity"),
        "r_params": row.get("r_params"),
        "r_n_defaults": row.get("r_n_defaults"),
        "r_kwonly": row.get("r_kwonly"),
        "r_kwonly_required": row.get("r_kwonly_required"),
        "r_vararg": row.get("r_vararg"),
        "r_varkw": row.get("r_varkw"),
        "r_posonly": row.get("r_posonly"),
        "r_sig_spec": row.get("r_sig_spec"),
        "arity": row.get("arity"),
        "n_defaults": row.get("n_defaults"),
        "vararg": row.get("vararg"),
        "varkw": row.get("varkw"),
        "params": row.get("params"),
        "kwonly": row.get("kwonly"),
        "kwonly_required": row.get("kwonly_required"),
        "posonly": row.get("posonly"),
        "sig_spec": row.get("sig_spec"),
    }
    return _classify_row(normalized)


def _arity_row(edge_props: PropMap, callee: PropMap) -> _ArityRow:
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
        "r_posonly": callee.get("runtime_posonly"),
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


def audit_arity[G: GraphReader](view: G) -> GraphView:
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


def apply_signatures[R](
    view: GraphReader,
    artifact: PropMap,
    *,
    arity_audit: Callable[[GraphView], R] | None = None,
    scratch_driver_factory: object = None,
    legacy_bridge: object = None,
) -> GraphView | R:
    """Stamp runtime signature facts and rerun the arity audit."""
    # The audit is a pure graph transformation over the application-owned
    # working copy; no scratch database or executor is needed. Accept the
    # scratch wiring keywords for composition compatibility.
    del scratch_driver_factory, legacy_bridge
    working = working_copy(view)
    validate_signatures_artifact(artifact)
    require_revision(working, artifact)
    signatures_raw = artifact["signatures"]
    if not isinstance(signatures_raw, Mapping):
        raise ValueError("invalid evidence artifact: 'signatures' must be an object")
    record = evidence_record("signatures", artifact)
    ops: list[Op] = [record]
    for key, node in working.nodes().items():
        name = node.props.get("qualified_name")
        if (
            not node.labels & {"ExternalClass", "ExternalFunction"}
            or not isinstance(name, str)
            or name not in signatures_raw
        ):
            continue
        signature = signatures_raw[name]
        if not isinstance(signature, Mapping):
            raise ValueError(
                f"invalid evidence artifact: signature for {name!r} must be a property object"
            )
        # A missing field clears any value stamped by an earlier capture —
        # SetProp(None) would leave a null property behind instead.
        ops.extend(
            SetProp(key, prop, signature[prop])
            if prop in signature and signature[prop] is not None
            else RemoveProp(key, prop)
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


__all__ = ["apply_signatures", "audit_arity", "classify"]
