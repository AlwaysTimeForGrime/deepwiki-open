"""Capture and apply snapshot-backed runtime evidence."""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from ..adapters.relate.store import RelateStore
from ..adapters.runtime import RuntimeProbeAdapter
from ..app.evidence import apply_evidence, capture_artifact
from ..model.graph.snapshot import GraphSnapshot, SnapshotTarget
from ..ports.graph.store import GraphStore, GraphStoreError
from ..ports.runtime.probe import RuntimeProbe



def main(
    argv: list[str] | None = None,
    *,
    graph_store: GraphStore | None = None,
    runtime_probe: RuntimeProbe | None = None,
    runtime_capture: RuntimeProbe | None = None,
) -> int:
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
    apply.add_argument("--full", action="store_true", help="force full snapshot publication")
    apply.add_argument("--trace", type=Path)
    apply.add_argument("--proposal", type=Path)
    started = time.perf_counter()
    args = parser.parse_args(argv)

    store = graph_store if graph_store is not None else RelateStore()
    try:
        source = store.reference_for_path(args.base)
        view = store.open(source)
    except GraphStoreError as exc:
        parser.error(f"--base must name a published .rl file: {exc}")
    if args.action == "capture":
        workload = args.workload[1:] if args.workload[:1] == ["--"] else args.workload
        if not workload and not args.signatures:
            parser.error("capture requires a workload after -- or --signatures")
        injected = runtime_probe if runtime_probe is not None else runtime_capture
        probe = injected if injected is not None else RuntimeProbeAdapter()
        artifact = capture_artifact(
            view,
            workload=workload,
            signatures=args.signatures,
            python=args.python,
            runtime_probe=probe,
        )
        args.out.write_text(json.dumps(artifact, indent=2), encoding="utf-8")
        print(json.dumps({"runtime_capture_seconds": time.perf_counter() - started}))
        return 0

    if args.target.resolve() == args.base.resolve():
        parser.error("publish evidence to a separate .rl snapshot")
    if not (args.trace or args.proposal):
        parser.error("apply requires --trace or --proposal")
    trace_artifact: Mapping[str, Any] | None = None
    if args.trace:
        loaded_trace: Mapping[str, Any] = json.loads(args.trace.read_text(encoding="utf-8"))
        if "rows" not in loaded_trace and "signatures" not in loaded_trace:
            parser.error("runtime artifact has neither rows nor signatures")
        trace_artifact = loaded_trace
    proposal_artifact: Mapping[str, Any] | None = None
    if args.proposal:
        proposal_artifact = json.loads(args.proposal.read_text(encoding="utf-8"))
    working = apply_evidence(
        view,
        trace_artifact=trace_artifact,
        proposal_artifact=proposal_artifact,
    )
    try:
        store.publish_derived(
            source, GraphSnapshot.from_graph(working), SnapshotTarget(args.target),
            full=args.full,
        )
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps({"evidence_queryable_seconds": time.perf_counter() - started}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
