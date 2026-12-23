"""Stamp runtime signatures onto External nodes — tier-4 provenance.

Static sources (SCIP, stubs) can disagree with the interpreter; this writer
boots the project venv, imports each external module, resolves the qualified
name to a callable/class, and records ``inspect.signature`` output as
``runtime_*`` properties. Stub and runtime values coexist — disagreements are
evidence (stub skew), not something to silently overwrite.

Safety: importing executes module top-level code. Resolution is per-module
cached, every import/attribute walk is guarded, and failures are recorded as
``runtime_status`` rather than retried.

Two execution modes:

- default: resolve in this process — run with the interpreter that has the
  target packages installed (``.venv/Scripts/python -m ...``).
- ``--python PATH``: spawn ``_runtime_worker`` under that interpreter and
  stream qualified names to it. Use this to probe packages that live in a
  different environment — imports then happen inside the disposable worker,
  never in the graph writer's process.

    .venv/Scripts/python -m cerberus_bench.reflex.runtime_sig --write
    python -m cerberus_bench.reflex.runtime_sig --python api/.venv/Scripts/python.exe --write
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

from neo4j import GraphDatabase

from .paths import PACKAGE
from .runtime_probe import probe

QUERY = """
MATCH (e) WHERE e.qualified_name IS NOT NULL
    AND any(l IN labels(e) WHERE l IN ['ExternalFunction', 'ExternalClass'])
RETURN e.qualified_name AS qn, labels(e) AS labels, e.params AS params,
       e.arity AS arity
"""

WORKER = PACKAGE / "_runtime_worker.py"


def worker_resolve(python: str, qns: list[str]) -> dict[str, dict[str, object]]:
    """Resolve every qualified name inside a ``_runtime_worker`` subprocess.

    Args:
        python: Interpreter to run the worker under.
        qns: Qualified names to probe.

    Returns:
        ``qn -> props`` for every name the worker answered; names the worker
        never answered are absent (treated as unresolved by the caller).
    """
    results: dict[str, dict[str, object]] = {}
    proc = subprocess.run(
        [python, str(WORKER)],
        input="".join(json.dumps({"qn": qn}) + "\n" for qn in qns),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
        timeout=120,
    )
    for line in proc.stdout.splitlines():
        row = json.loads(line)
        qn = row.pop("qn")
        results[qn] = row
    if proc.returncode and not results:
        raise RuntimeError(f"runtime signature worker failed ({proc.returncode}): {proc.stderr.strip()}")
    return results


def main() -> int:
    """Resolve runtime signatures for external nodes and stamp the graph."""
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--python",
        default=None,
        help="interpreter to run _runtime_worker under; default resolves "
        "in this process",
    )
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()

    d = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ["NEO4J_USERNAME"], os.environ["NEO4J_PASSWORD"]),
    )
    with d.session(database="neo4j") as s:
        rows = [dict(r) for r in s.run(QUERY)]

    qns = [r["qn"] for r in rows]
    if args.python:
        probed = worker_resolve(args.python, qns)
        results: dict[str, dict[str, object]] = {}
        failures: dict[str, int] = defaultdict(int)
        for qn in qns:
            props = probed.get(qn)
            if props is None or props.get("runtime_status") == "unresolved":
                results[qn] = {"runtime_status": "unresolved"}
                failures[qn.split(".")[0]] += 1
            else:
                results[qn] = props
        source = f"inspect@{args.python}"
    else:
        results = {}
        failures = defaultdict(int)
        for qn in qns:
            props = probe(qn)
            if props.get("runtime_status") == "unresolved":
                failures[qn.split(".")[0]] += 1
            results[qn] = props
        source = "inspect"

    ok = sum(1 for v in results.values() if v.get("runtime_status") == "ok")
    print(f"external nodes: {len(rows)}  resolved: {ok}  failed: {len(rows) - ok}")
    top_failures = sorted(failures.items(), key=lambda x: -x[1])[:8]  # pyrefly: ignore[implicit-any-lambda]
    print("top failure modules:", top_failures)

    # stub-vs-runtime arity disagreements
    skew = [
        (r["qn"], r["arity"], results[r["qn"]].get("runtime_arity"))
        for r in rows
        if r["arity"] is not None
        and results[r["qn"]].get("runtime_arity") is not None
        and r["arity"] != results[r["qn"]]["runtime_arity"]
    ]
    print(f"stub/runtime arity mismatches: {len(skew)}")
    for qn, a, b in skew[:15]:
        print(f"  {qn}: stub={a} runtime={b}")

    if not args.write:
        d.close()
        return 0

    stamped = 0
    with d.session(database="neo4j") as s:
        for i in range(0, len(rows), 200):
            batch = [
                {
                    "qn": r["qn"],
                    "label": "ExternalClass" if "ExternalClass" in r["labels"] else "ExternalFunction",
                    "source": source,
                    **results[r["qn"]],
                }
                for r in rows[i : i + 200]
            ]
            # pyrefly: ignore[unsupported-operation]
            stamped += s.run(
                """
                UNWIND $rows AS row
                MATCH (e) WHERE e.qualified_name = row.qn
                    AND any(l IN labels(e) WHERE l = row.label)
                SET e.runtime_params = row.runtime_params,
                    e.runtime_arity = row.runtime_arity,
                    e.runtime_n_defaults = row.runtime_n_defaults,
                    e.runtime_kwonly = row.runtime_kwonly,
                    e.runtime_kwonly_required = row.runtime_kwonly_required,
                    e.runtime_sig_spec = row.runtime_sig_spec,
                    e.runtime_vararg = row.runtime_vararg,
                    e.runtime_varkw = row.runtime_varkw,
                    e.runtime_posonly = row.runtime_posonly,
                    e.runtime_sig = row.runtime_sig,
                    e.runtime_return_type = row.runtime_return_type,
                    e.runtime_param_types = row.runtime_param_types,
                    e.runtime_status = row.runtime_status,
                    e.runtime_source = row.source
                RETURN count(e) AS n
                """,
                rows=batch,
            ).single()["n"]
    print("nodes stamped:", stamped)
    d.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
