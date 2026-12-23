"""Runtime introspection helpers shared by ``runtime_sig`` and its worker.

Stdlib-only on purpose: ``_runtime_worker`` imports this module under an
arbitrary interpreter, so nothing here may depend on the bench environment.
"""

from __future__ import annotations

import importlib
import inspect
import json
import typing


def sig_props(obj: object) -> dict[str, object]:
    """Convert an ``inspect.Signature`` into graph properties.

    Args:
        obj: The resolved callable or class (``inspect.signature`` handles
            classes via their constructor).

    Returns:
        Property dict mirroring the stub signature schema, plus
        ``runtime_sig``/``runtime_status``.
    """
    try:
        sig = inspect.signature(obj)  # pyrefly: ignore[bad-argument-type]
    except (TypeError, ValueError) as e:
        return {"runtime_status": f"no-signature: {e}"}
    params = []
    kwonly = []
    kwonly_required = []
    spec = []
    n_posonly = 0
    n_defaults = 0
    vararg = varkw = False
    _KIND = {
        inspect.Parameter.POSITIONAL_ONLY: "posonly",
        inspect.Parameter.POSITIONAL_OR_KEYWORD: "pos_or_kw",
        inspect.Parameter.VAR_POSITIONAL: "var_pos",
        inspect.Parameter.KEYWORD_ONLY: "kwonly",
        inspect.Parameter.VAR_KEYWORD: "var_kw",
    }
    for p in sig.parameters.values():
        kind = _KIND[p.kind]
        spec.append(
            {
                "name": p.name,
                "kind": kind,
                "default": p.default is not inspect.Parameter.empty,
            }
        )
        if p.kind == inspect.Parameter.VAR_POSITIONAL:
            vararg = True
            continue
        if p.kind == inspect.Parameter.VAR_KEYWORD:
            varkw = True
            continue
        if p.kind == inspect.Parameter.KEYWORD_ONLY:
            kwonly.append(p.name)
            if p.default is inspect.Parameter.empty:
                kwonly_required.append(p.name)
            continue
        if p.kind == inspect.Parameter.POSITIONAL_ONLY:
            n_posonly += 1
        if p.default is not inspect.Parameter.empty:
            n_defaults += 1
        params.append(p.name)
    props: dict[str, object] = {
        "runtime_params": params,
        "runtime_arity": len(params),
        "runtime_n_defaults": n_defaults,
        "runtime_kwonly": kwonly,
        "runtime_kwonly_required": kwonly_required,
        "runtime_sig_spec": json.dumps(spec),
        "runtime_vararg": vararg,
        "runtime_varkw": varkw,
        "runtime_posonly": n_posonly,
        "runtime_sig": str(sig),
        "runtime_status": "ok",
    }
    props.update(hint_props(obj, is_class=isinstance(obj, type)))
    return props


def hint_props(obj: object, *, is_class: bool) -> dict[str, object]:
    """Resolve string annotations via ``typing.get_type_hints``.

    ``inspect.signature`` leaves ``from __future__ import annotations``
    strings unevaluated; ``get_type_hints`` evaluates them in the module's
    namespace. For classes the hints come from ``__init__`` (the signature
    ``inspect`` reports). Failures degrade to absent properties — a module
    whose annotations can't resolve still gets its signature.

    Args:
        obj: The resolved callable or class.
        is_class: Whether ``obj`` is a class (hints target ``__init__``).

    Returns:
        ``runtime_return_type`` plus ``runtime_param_types`` (JSON object
        mapping parameter name to annotation string), when resolvable.
    """
    target = obj.__init__ if is_class else obj  # pyrefly: ignore[missing-attribute]
    try:
        hints = typing.get_type_hints(target)  # pyrefly: ignore[bad-argument-type]
    except Exception:
        return {}
    def fmt(hint: object) -> str:
        # str(type) renders "<class 'int'>"; the bare name reads better in
        # the graph. Generic aliases (``list[int]``) keep their str() form.
        return str(getattr(hint, "__qualname__", hint))

    out: dict[str, object] = {}
    ret = hints.get("return")
    if ret is not None:
        out["runtime_return_type"] = fmt(ret)
    param_types = {
        name: fmt(hint)
        for name, hint in hints.items()
        if name != "return" and not name.startswith("__")
    }
    if param_types:
        out["runtime_param_types"] = json.dumps(param_types)
    return out


def probe(qn: str) -> dict[str, object]:
    """Resolve ``qn`` and return its runtime properties, or a status.

    The single entry point shared by the in-process path and
    ``_runtime_worker`` so both modes stamp identically.
    """
    hit = resolve(qn)
    if hit is None:
        return {"runtime_status": "unresolved"}
    obj, is_class, unbound_method = hit
    props = sig_props(obj)
    # unbound method: drop leading self/cls positional — the call sites this
    # graph records never supply a receiver, and the spec must lose it too or
    # bind() sees one extra parameter.
    rt_params = props.get("runtime_params")
    if unbound_method and isinstance(rt_params, list) and rt_params:
        receiver = rt_params[0]
        props["runtime_params"] = rt_params[1:]
        props["runtime_arity"] = len(rt_params) - 1
        spec_json = props.get("runtime_sig_spec")
        if isinstance(spec_json, str):
            spec_list = json.loads(spec_json)
            if spec_list:
                props["runtime_sig_spec"] = json.dumps(spec_list[1:])
        ptypes = props.get("runtime_param_types")
        if isinstance(ptypes, str):
            pmap = json.loads(ptypes)
            pmap.pop(receiver, None)
            props["runtime_param_types"] = json.dumps(pmap)
    return props


def resolve(qn: str):
    """Import the module prefix of ``qn`` and walk to the object.

    Tries progressively shorter module prefixes so ``click.decorators.``
    resolves whether the symbol lives in ``click.decorators`` or ``click``.

    Args:
        qn: Dotted qualified name (``module.path.member``).

    Returns:
        ``(obj, is_class, is_method_depth)`` or ``None``.
    """
    parts = qn.split(".")
    for cut in range(len(parts) - 1, 0, -1):
        mod_name = ".".join(parts[:cut])
        attrs = parts[cut:]
        try:
            mod = importlib.import_module(mod_name)
        except Exception:
            continue
        obj = owner = mod
        ok = True
        for a in attrs:
            owner = obj
            try:
                obj = getattr(obj, a)
            except AttributeError:
                ok = False
                break
        if ok:
            is_class = isinstance(obj, type)
            # Strip a leading receiver only for *unbound* callables reached
            # through a class: Python functions (``Class.method``) and C
            # method descriptors (``bytes.decode``) both expose ``self``.
            # Bound methods/classmethods and builtins already exclude it.
            descriptor = inspect.getattr_static(owner, attrs[-1], None)
            unbound_method = (
                isinstance(owner, type)
                and not is_class
                and not isinstance(descriptor, (staticmethod, classmethod))
                and (inspect.isfunction(descriptor) or inspect.ismethoddescriptor(descriptor))
            )
            return obj, is_class, unbound_method
    return None


from collections.abc import Mapping, Sequence  # noqa: E402
from pathlib import Path  # noqa: E402
from typing import Any  # noqa: E402

from ...ports.runtime.probe import RuntimeProbe  # noqa: E402
from . import tracer as _tracer  # noqa: E402
from . import worker as _worker  # noqa: E402


class RuntimeProbeAdapter(RuntimeProbe):
    """Live runtime capture adapter used by CLI composition roots."""

    def __init__(
        self,
        *,
        trace_capture: Any = None,
        signature_worker: Any = None,
    ) -> None:
        self._trace_capture = trace_capture
        self._signature_worker = signature_worker

    def capture_trace(
        self, root: Path, workload: Sequence[str]
    ) -> tuple[list[dict[str, Any]], int]:
        capture = self._trace_capture or _tracer.capture_trace
        return capture(root, list(workload))

    def resolve_signatures(
        self, python: str, qualified_names: Sequence[str]
    ) -> Mapping[str, Mapping[str, Any]]:
        resolve = self._signature_worker or _worker.resolve_signatures
        return resolve(python, list(qualified_names))

    capture = capture_trace
    resolve = resolve_signatures
    probe_signatures = resolve_signatures
    worker_resolve = resolve_signatures


__all__ = ["RuntimeProbeAdapter"]

