"""Capture and reconcile optional evidence for a published Reflex revision."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
import time
from collections import defaultdict
from pathlib import Path
from typing import Any

from . import arityaudit, runtime_sig, trace
from .publish import publish_view, read_view, write_view
from .relate_session import connect
from .view import (
    DeleteEdges,
    GraphView,
    Node,
    NodeKey,
    Op,
    SetProp,
    UpsertEdge,
    UpsertNode,
)


def revision_of(view: GraphView) -> tuple[NodeKey, Node]:
    revisions = [
        (key, node)
        for key, node in view.nodes().items()
        if "ReflexRevision" in node.labels
    ]
    if len(revisions) != 1:
        raise ValueError("expected exactly one published Reflex revision")
    return revisions[0]


def manifest_fingerprint(entries: list[dict[str, Any]]) -> str:
    """Fingerprint root-relative source manifest entries portably."""
    canonical = sorted(
        (
            {
                "path": str(entry["path"]).replace("\\", "/"),
                "sha256": entry["sha256"],
                "bytes": int(entry["bytes"]),
            }
            for entry in entries
        ),
        key=lambda entry: entry["path"],
    )
    payload = json.dumps(
        canonical,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def source_fingerprint(view: GraphView) -> str:
    entries = []
    for node in view.nodes().values():
        if "File" not in node.labels or not node.props.get("path", "").endswith(".py"):
            continue
        relative = node.props.get("relative_path")
        if not relative:
            raise ValueError("cannot fingerprint a File node without relative_path")
        payload = Path(node.props["path"]).read_bytes()
        entries.append(
            {
                "path": str(relative),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "bytes": len(payload),
            }
        )
    return manifest_fingerprint(entries)


def _require_revision(view: GraphView, artifact: dict[str, Any]) -> NodeKey:
    key, node = revision_of(view)
    if artifact.get("revision") != node.props["revision"]:
        raise ValueError("evidence revision does not match the published graph")
    return key


def _record(kind: str, artifact: dict[str, Any]) -> UpsertNode:
    payload = json.dumps(artifact, sort_keys=True, ensure_ascii=False, allow_nan=False)
    identifier = f"{kind}:{hashlib.sha256(payload.encode()).hexdigest()}"
    return UpsertNode(
        ("ReflexEvidence", identifier),
        frozenset({"ReflexEvidence"}),
        {
            "id": identifier,
            "kind": kind,
            "revision": artifact["revision"],
            "payload": payload,
        },
    )


def apply_trace(view: GraphView, artifact: dict[str, Any]) -> GraphView:
    revision = _require_revision(view, artifact)
    record = _record("runtime", artifact)
    functions = defaultdict(list)
    for key, node in view.nodes().items():
        if "Function" in node.labels:
            functions[node.props["path"]].append((key, node.props))

    def endpoint(row: dict[str, Any], side: str) -> NodeKey | None:
        line = row[f"{side}_line"]
        candidates = [
            (abs(props["line_number"] - line), key)
            for key, props in functions[row[f"{side}_path"]]
            if props["name"] == row[f"{side}_name"]
            and abs(props["line_number"] - line) <= trace.LINE_TOLERANCE
        ]
        candidates.sort()
        if candidates and (len(candidates) == 1 or candidates[0][0] < candidates[1][0]):
            return candidates[0][1]
        return None

    identifier = record.props["id"]
    ops: list[Op] = [record, DeleteEdges("CALLS_RUNTIME", {"evidence_id": identifier})]
    unresolved = 0
    observations = defaultdict(int)
    for row in artifact["rows"]:
        start, end = endpoint(row, "caller"), endpoint(row, "callee")
        line, col, hits = row["call_line"], row["call_col"], row["hits"]
        if (
            start is None
            or end is None
            or type(line) is not int
            or type(hits) is not int
            or hits <= 0
        ):
            unresolved += 1
            continue
        observations[(start, end, line, col)] += hits
    for (start, end, line, col), hits in observations.items():
        ops.append(
            UpsertEdge(
                ("CALLS_RUNTIME", start, end, line, col, identifier),
                "CALLS_RUNTIME",
                start,
                end,
                {
                    "line_number": line,
                    "call_col": col,
                    "hits": hits,
                    "source": "sys.monitoring",
                    "callee_name": view.nodes()[end].props["name"],
                    "observations": 1,
                    "run_id": identifier,
                    "evidence_id": identifier,
                    "revision": artifact["revision"],
                },
            )
        )
    status = "unresolved" if unresolved or artifact.get("exit_code", 0) else "observed"
    ops.extend(
        (
            SetProp(record.key, "runtime_status", status),
            SetProp(record.key, "unresolved_count", unresolved),
            SetProp(revision, "runtime_status", status),
        )
    )
    return view.apply(*ops)


def apply_signatures(view: GraphView, artifact: dict[str, Any]) -> GraphView:
    _require_revision(view, artifact)
    record = _record("signatures", artifact)
    allowed = {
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
    }
    ops: list[Op] = [record]
    for key, node in view.nodes().items():
        name = node.props.get("qualified_name")
        if (
            not node.labels & {"ExternalClass", "ExternalFunction"}
            or name not in artifact["signatures"]
        ):
            continue
        signature = artifact["signatures"][name]
        ops.extend(SetProp(key, prop, signature.get(prop)) for prop in sorted(allowed))
        ops.append(SetProp(key, "runtime_source", "inspect"))
        ops.append(SetProp(key, "runtime_evidence_id", record.props["id"]))
    with connect(":memory:") as driver:
        write_view(view.apply(*ops), driver)
        if arityaudit.main(["--write"], graph_driver=driver):
            raise ValueError("runtime arity audit failed")
        return read_view(driver)


def _proposal_endpoint(view: GraphView, identity: str | list[Any]) -> NodeKey:
    if isinstance(identity, str):
        matches = [
            key
            for key, node in view.nodes().items()
            if identity in (node.props.get("qualified_name"), node.props.get("name"))
        ]
        if len(matches) != 1:
            raise ValueError(
                f"proposal identity {identity!r} matches {len(matches)} graph nodes"
            )
        return matches[0]
    key = tuple(identity)
    if key not in view.nodes():
        raise ValueError("proposal refers to an unknown graph identity")
    return key


def apply_proposal(view: GraphView, artifact: dict[str, Any]) -> GraphView:
    _require_revision(view, artifact)
    proposal = artifact["proposal"]
    if not proposal or proposal.get("verdict") == "ABSTAIN":
        return view
    if proposal.get("verdict") != "RECOMMEND":
        raise ValueError("proposal verdict must be RECOMMEND or ABSTAIN")
    start = _proposal_endpoint(view, proposal["subject"])
    end = _proposal_endpoint(view, proposal["object"])
    supplied = artifact.get("evidence", {})
    cited = proposal["evidence"]
    references = (
        set(cited)
        | set(proposal.get("counterevidence", []))
        | set(proposal.get("context", []))
    )
    if not cited or references - supplied.keys():
        raise ValueError("proposal requires evidence IDs present in the capture")
    record = _record("proposal", artifact)
    identifier = record.props["id"]
    return view.apply(
        record,
        DeleteEdges("INFERRED_RELATIONSHIP", {"evidence_id": identifier}),
        UpsertEdge(
            ("INFERRED_RELATIONSHIP", start, end, identifier),
            "INFERRED_RELATIONSHIP",
            start,
            end,
            {
                "predicate": proposal["predicate"],
                "status": "inferred",
                "evidence_id": identifier,
            },
        ),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    capture = commands.add_parser("capture")
    capture.add_argument("--base", type=Path, required=True)
    capture.add_argument("--out", type=Path, required=True)
    capture.add_argument("--python", default=sys.executable)
    capture.add_argument("--signatures", action="store_true")
    capture.add_argument("workload", nargs=argparse.REMAINDER)
    apply = commands.add_parser("apply")
    apply.add_argument("--base", type=Path, required=True)
    apply.add_argument("--target", type=Path, required=True)
    apply.add_argument("--trace", type=Path)
    apply.add_argument("--proposal", type=Path)
    started = time.perf_counter()
    args = parser.parse_args(argv)
    if not args.base.is_file():
        parser.error("--base must name a published .rl file")
    with connect(args.base) as db:
        view = read_view(db)
    _, revision = revision_of(view)
    if args.action == "capture":
        before = source_fingerprint(view)
        if before != revision.props.get("source_fingerprint"):
            raise ValueError("source files differ from the published revision")
        workload = args.workload[1:] if args.workload[:1] == ["--"] else args.workload
        if not workload and not args.signatures:
            parser.error("capture requires a workload after -- or --signatures")
        artifact: dict[str, Any] = {"revision": revision.props["revision"]}
        if workload:
            rows, code = trace.capture(Path(revision.props["root"]), workload)
            artifact.update(rows=rows, workload=workload, exit_code=code)
        if args.signatures:
            names = sorted(
                {
                    n.props["qualified_name"]
                    for n in view.nodes().values()
                    if n.labels & {"ExternalClass", "ExternalFunction"}
                    and n.props.get("qualified_name")
                }
            )
            found = runtime_sig.worker_resolve(args.python, names) if names else {}
            artifact["signatures"] = {
                name: found.get(name, {"runtime_status": "unresolved"})
                for name in names
            }
        if source_fingerprint(view) != before:
            raise ValueError("source changed during runtime capture")
        args.out.write_text(json.dumps(artifact, indent=2), encoding="utf-8")
        print(json.dumps({"runtime_capture_seconds": time.perf_counter() - started}))
        return 0
    if args.target.resolve() == args.base.resolve():
        parser.error("publish evidence to a separate .rl snapshot")
    if not (args.trace or args.proposal):
        parser.error("apply requires --trace or --proposal")
    if args.trace:
        artifact = json.loads(args.trace.read_text(encoding="utf-8"))
        if "rows" in artifact:
            view = apply_trace(view, artifact)
        if "signatures" in artifact:
            view = apply_signatures(view, artifact)
        if "rows" not in artifact and "signatures" not in artifact:
            parser.error("runtime artifact has neither rows nor signatures")
    if args.proposal:
        view = apply_proposal(
            view, json.loads(args.proposal.read_text(encoding="utf-8"))
        )
    publish_view(view, args.target)
    print(json.dumps({"evidence_queryable_seconds": time.perf_counter() - started}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
