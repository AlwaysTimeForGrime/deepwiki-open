"""Stdlib-only runtime introspection helpers shared by ``runtime_sig`` and its worker.

Must depend exclusively on the Python standard library because ``_worker.py``
imports this module directly under arbitrary target ``--python`` interpreters.
"""

from __future__ import annotations

import importlib
import inspect
import json
import typing


def sig_props(obj: object) -> dict[str, object]:
    """Convert an ``inspect.Signature`` into graph properties."""
    if not callable(obj):
        return {"runtime_status": f"no-signature: {obj!r} is not a callable object"}
    try:
        sig = inspect.signature(obj)
    except (TypeError, ValueError) as exc:
        return {"runtime_status": f"no-signature: {exc}"}
    params = []
    kwonly = []
    kwonly_required = []
    spec = []
    n_posonly = 0
    n_defaults = 0
    vararg = varkw = False
    _kind = {
        inspect.Parameter.POSITIONAL_ONLY: "posonly",
        inspect.Parameter.POSITIONAL_OR_KEYWORD: "pos_or_kw",
        inspect.Parameter.VAR_POSITIONAL: "var_pos",
        inspect.Parameter.KEYWORD_ONLY: "kwonly",
        inspect.Parameter.VAR_KEYWORD: "var_kw",
    }
    for param in sig.parameters.values():
        kind = _kind[param.kind]
        spec.append(
            {
                "name": param.name,
                "kind": kind,
                "default": param.default is not inspect.Parameter.empty,
            }
        )
        if param.kind == inspect.Parameter.VAR_POSITIONAL:
            vararg = True
            continue
        if param.kind == inspect.Parameter.VAR_KEYWORD:
            varkw = True
            continue
        if param.kind == inspect.Parameter.KEYWORD_ONLY:
            kwonly.append(param.name)
            if param.default is inspect.Parameter.empty:
                kwonly_required.append(param.name)
            continue
        if param.kind == inspect.Parameter.POSITIONAL_ONLY:
            n_posonly += 1
        if param.default is not inspect.Parameter.empty:
            n_defaults += 1
        params.append(param.name)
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
    """Resolve string annotations via ``typing.get_type_hints``."""
    target: object = getattr(obj, "__init__", None) if is_class else obj
    if not callable(target):
        return {}
    try:
        hints = typing.get_type_hints(target)
    except Exception:
        return {}

    def fmt(hint: object) -> str:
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
    """Resolve ``qn`` and return its runtime properties, or a status."""
    hit = resolve(qn)
    if hit is None:
        return {"runtime_status": "unresolved"}
    obj, _is_class, unbound_method = hit
    props = sig_props(obj)
    rt_params = props.get("runtime_params")
    if unbound_method and isinstance(rt_params, list) and rt_params:
        receiver = rt_params[0]
        props["runtime_params"] = rt_params[1:]
        props["runtime_arity"] = len(rt_params) - 1
        spec_json = props.get("runtime_sig_spec")
        if isinstance(spec_json, str):
            spec_list = json.loads(spec_json)
            if spec_list:
                if spec_list[0].get("kind") == "posonly":
                    posonly = props.get("runtime_posonly")
                    props["runtime_posonly"] = max(
                        0, (posonly if isinstance(posonly, int) else 0) - 1
                    )
                if spec_list[0].get("default"):
                    n_defaults = props.get("runtime_n_defaults")
                    props["runtime_n_defaults"] = max(
                        0, (n_defaults if isinstance(n_defaults, int) else 0) - 1
                    )
                props["runtime_sig_spec"] = json.dumps(spec_list[1:])
        ptypes = props.get("runtime_param_types")
        if isinstance(ptypes, str):
            pmap = json.loads(ptypes)
            pmap.pop(receiver, None)
            props["runtime_param_types"] = json.dumps(pmap)
    return props


def resolve(qn: str) -> tuple[object, bool, bool] | None:
    """Import the module prefix of ``qn`` and walk to the object."""
    parts = qn.split(".")
    for cut in range(len(parts) - 1, 0, -1):
        mod_name = ".".join(parts[:cut])
        attrs = parts[cut:]
        try:
            mod = importlib.import_module(mod_name)
        except Exception:
            continue
        obj: object = mod
        owner: object = mod
        ok = True
        for attr in attrs:
            owner = obj
            try:
                obj = getattr(obj, attr)
            except AttributeError:
                ok = False
                break
        if ok:
            is_class = isinstance(obj, type)
            descriptor = inspect.getattr_static(owner, attrs[-1], None)
            unbound_method = (
                isinstance(owner, type)
                and not is_class
                and not isinstance(descriptor, (staticmethod, classmethod))
                and (inspect.isfunction(descriptor) or inspect.ismethoddescriptor(descriptor))
            )
            return obj, is_class, unbound_method
    return None


__all__ = ["hint_props", "probe", "resolve", "sig_props"]
