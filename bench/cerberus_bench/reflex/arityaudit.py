"""Audit CALLS edges for arity/keyword mismatches — deterministic, report-only.

``callshape.py`` stamps each CALLS edge with call-site facts (``arg_count``,
``kw_names``, ``star_args``); ``params.py``/``runtime_sig.py`` stamp each
callee with signature facts. When the callee carries ``sig_spec`` /
``runtime_sig_spec`` — a JSON list of ``{name, kind, default}`` preserving
each parameter's kind and default-ness — the verdict comes from
``inspect.Signature.bind`` itself, the same binder CPython applies at call
time. Nodes without a spec fall back to the flat-prop heuristic.

- ``OK``                the call binds under ``Signature.bind``
- ``POSITIONAL``        too many/few positional arguments, or a missing
                        required positional parameter
- ``KEYWORD``           an unknown keyword (and no ``**``), a required
                        keyword-only parameter absent, or a positional-only
                        parameter passed by keyword
- ``MULTI_VALUE``       a parameter bound both positionally and by keyword
- ``UNVERIFIABLE``      ``*``/``**`` at the site, missing signature/spec

    python -m cerberus_bench.reflex.arityaudit            # report
    python -m cerberus_bench.reflex.arityaudit --write    # stamp r.arity_check
"""

from __future__ import annotations

import argparse
import inspect
import json
import os
import re
from collections import Counter
from collections.abc import Mapping

from typing import Any, LiteralString

from neo4j import GraphDatabase, Record

from .app.evidence.signatures import Verdict

QUERY: LiteralString = """
MATCH (a:Function)-[r]->(b)
WHERE type(r) IN ['CALLS', 'CALLS_EXTERNAL'] AND r.arg_count IS NOT NULL
RETURN elementId(r) AS edge_id, a.path AS caller_path, a.line_number AS caller_line,
       coalesce(b.path, b.qualified_name) AS callee_path,
       coalesce(b.line_number, 0) AS callee_line,
       type(r) AS edge_type,
       r.line_number AS site_line, r.call_col AS call_col, r.arg_count AS arg_count,
       r.kw_names AS kw_names, r.star_args AS star_args,
       b.arity AS arity, b.n_defaults AS n_defaults, b.kwonly AS kwonly,
       b.kwonly_required AS kwonly_required,
       b.vararg AS vararg, b.varkw AS varkw, b.params AS params,
       b.posonly AS posonly,
       b.runtime_arity AS r_arity, b.runtime_params AS r_params,
       b.runtime_n_defaults AS r_n_defaults, b.runtime_kwonly AS r_kwonly,
       b.runtime_kwonly_required AS r_kwonly_required,
       b.runtime_vararg AS r_vararg, b.runtime_varkw AS r_varkw,
       b.runtime_posonly AS r_posonly,
       b.sig_spec AS sig_spec, b.runtime_sig_spec AS r_sig_spec
"""


_KIND = {
    "posonly": inspect.Parameter.POSITIONAL_ONLY,
    "pos_or_kw": inspect.Parameter.POSITIONAL_OR_KEYWORD,
    "var_pos": inspect.Parameter.VAR_POSITIONAL,
    "kwonly": inspect.Parameter.KEYWORD_ONLY,
    "var_kw": inspect.Parameter.VAR_KEYWORD,
}


def _signature_from_spec(spec_json: str) -> inspect.Signature | None:
    """Rebuild an ``inspect.Signature`` from a stored ``sig_spec`` JSON list.

    Returns ``None`` when the spec is missing, malformed, or describes an
    invalid signature — the caller treats that as ``UNVERIFIABLE``.
    """
    try:
        entries = json.loads(spec_json)
    except (TypeError, ValueError):
        return None
    params = []
    for e in entries:
        kind = _KIND.get(e.get("kind"))
        name = e.get("name")
        if kind is None or not isinstance(name, str):
            return None
        has_default = bool(e.get("default"))
        default = (
            inspect.Parameter.empty
            if not has_default or kind in (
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


# Sentinel default: bind() only checks presence, never the value, so any
# non-empty marker works. A plain object() would compare by identity — fine.
_ANY_DEFAULT = object()


def _bind_verdict(sig: inspect.Signature, arg_count: int, kws: list[str]) -> Verdict:
    """Classify a call by actually binding it against ``sig``.

    ``bind`` raises ``TypeError`` with CPython's own diagnostics; the verdict
    is mapped from the message so the taxonomy stays stable for consumers.
    """
    try:
        sig.bind(*([None] * arg_count), **{k: None for k in kws})
    except TypeError as e:
        msg = str(e)
        if "multiple values" in msg:
            return "MULTI_VALUE"
        if "unexpected keyword" in msg or "positional-only" in msg:
            return "KEYWORD"
        if "too many positional" in msg:
            return "POSITIONAL"
        m = re.search(r"missing a required.*argument: '([^']+)'", msg)
        if m:
            kind = sig.parameters[m.group(1)].kind
            return "KEYWORD" if kind is inspect.Parameter.KEYWORD_ONLY else "POSITIONAL"
        return "UNVERIFIABLE"
    return "OK"


def _classify_legacy(row: Mapping[str, Any]) -> Verdict:
    """Flat-prop heuristic for callees without a ``sig_spec``."""
    if row["star_args"]:
        return "UNVERIFIABLE"
    # runtime (inspect) signatures outrank stub signatures when present
    use_runtime = row["r_arity"] is not None
    # Runtime signatures carry an exact positional-only count; the flat
    # static ``posonly`` prop stays conservative (UNVERIFIABLE) because it
    # cannot be reconciled with the stub parameter list.
    posonly = (row["r_posonly"] or 0) if use_runtime else (row["posonly"] or 0)
    if posonly and not use_runtime:
        return "UNVERIFIABLE"
    arity = row["r_arity"] if use_runtime else row["arity"]
    if arity is None:
        return "UNVERIFIABLE"
    n_defaults = (row["r_n_defaults"] if use_runtime else row["n_defaults"]) or 0
    vararg = row["r_vararg"] if use_runtime else row["vararg"]
    varkw = row["r_varkw"] if use_runtime else row["varkw"]
    params = list(row["r_params"] if use_runtime else (row["params"] or []))
    kwonly = set(
        (row["r_kwonly"] if use_runtime else row["kwonly"]) or []
    )
    kwonly_required = set(
        (row["r_kwonly_required"] if use_runtime else row["kwonly_required"])
        or []
    )
    kws = [k for k in (row["kw_names"] or []) if k]
    # Positional-only parameters reject keyword binding outright — unless the
    # callee accepts ``**kwargs``, in which case the keyword is absorbed into
    # it (``f(a, /, **kw)`` called as ``f(1, a=2)`` is valid). They also
    # cannot collide with a positional slot the way pos-or-kw names can.
    posonly_names = set(params[:posonly]) if posonly else set()
    if not varkw and posonly_names & set(kws):
        return "KEYWORD"
    # keywords naming positional params fill those slots — count them toward
    # both bounds before declaring a positional mismatch
    kw_positional = [
        k for k in kws if k in params and k not in posonly_names
    ]
    # A keyword naming a parameter already filled positionally is a duplicate
    # binding — report it before positional bounds, which would otherwise
    # misclassify `f(1, a=2)` on `f(a, **kw)` as POSITIONAL. This holds even
    # when the callee accepts ``**kwargs``.
    for k in kw_positional:
        if row["arg_count"] > params.index(k):
            return "MULTI_VALUE"
    effective_pos = row["arg_count"] + len(kw_positional)
    pos_min = arity - n_defaults
    pos_max = arity if not vararg else 10**9
    if not (pos_min <= effective_pos <= pos_max):
        return "POSITIONAL"

    allowed = set(params) | kwonly
    if not varkw and any(k not in allowed for k in kws):
        return "KEYWORD"
    # A required keyword-only parameter must be named explicitly; ``**kwargs``
    # on the callee does not make it optional.
    if kwonly_required - set(kws):
        return "KEYWORD"
    return "OK"


def classify(row: Mapping[str, Any]) -> Verdict:
    """Classify one joined edge row into an arity verdict.

    Prefers ``inspect.Signature.bind`` over the flat-prop heuristic whenever
    the callee carries a ``sig_spec``/``runtime_sig_spec`` — the spec keeps
    each parameter's kind and default-ness, which positional counts and
    keyword-name lists cannot express.

    Args:
        row: Record with call-site and callee-signature fields.

    Returns:
        One of ``OK``, ``POSITIONAL``, ``KEYWORD``, ``MULTI_VALUE``,
        ``UNVERIFIABLE``.
    """
    if row["star_args"]:
        return "UNVERIFIABLE"
    use_runtime = row["r_arity"] is not None
    spec_json = row["r_sig_spec"] if use_runtime else row["sig_spec"]
    if spec_json:
        sig = _signature_from_spec(spec_json)
        if sig is not None:
            kws = [k for k in (row["kw_names"] or []) if k]
            return _bind_verdict(sig, row["arg_count"], kws)
    return _classify_legacy(row)


def main(argv: list[str] | None = None, *, graph_driver: Any = None) -> int:
    """Classify every stamped CALLS edge and print the verdict report."""
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true", help="stamp r.arity_check")
    args = ap.parse_args(argv)

    d = graph_driver if graph_driver is not None else GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    verdicts: Counter[Verdict] = Counter()
    flagged: list[tuple[Verdict, Record]] = []
    with d.session(database="neo4j") as s:
        rows = list(s.run(QUERY))
        scored = [(r, classify(r)) for r in rows]
        for row, v in scored:
            verdicts[v] += 1
            if v not in ("OK", "UNVERIFIABLE"):
                flagged.append((v, row))

        print(f"edges checked: {len(rows)}")
        for v, c in verdicts.most_common():
            print(f"  {v}: {c}")
        print(f"\nflagged ({len(flagged)}):")
        for v, row in flagged[:60]:
            print(
                f"  [{v}:{row['edge_type']}] {row['caller_path']}:{row['caller_line']} "
                f"-> {row['callee_path']}:{row['callee_line']} "
                f"(site {row['site_line']}, args={row['arg_count']}, "
                f"kw={row['kw_names']}, arity={row['arity']}, "
                f"defaults={row['n_defaults']}, vararg={row['vararg']}, "
                f"varkw={row['varkw']}, kwonly={row['kwonly']})"
            )

        if args.write:
            total = 0
            batch = [
                {
                    "edge_id": r["edge_id"],
                    "verdict": v,
                }
                for r, v in scored
            ]
            for i in range(0, len(batch), 500):
                record = s.run(
                    """
                    UNWIND $rows AS row
                    MATCH ()-[r]->() WHERE elementId(r) = row.edge_id
                    SET r.arity_check = row.verdict
                    RETURN count(r) AS n
                    """,
                    rows=batch[i : i + 500],
                ).single()
                if record is not None:
                    total += int(record["n"])
            print(f"edges stamped: {total}")
    if graph_driver is None:
        d.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
