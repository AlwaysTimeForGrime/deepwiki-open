"""Compatibility facade for the former graph-view pilot runner.

Canonical graph-native stages and runners now live in ``app/pipeline``.
This module keeps the older pilot entry points working while callers migrate.
"""

from __future__ import annotations

import argparse
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

from . import external as external_mod
from .app.pipeline import runner as app_runner
from .app.pipeline.seed import seed_view
from .app.pipeline.stages import (
    DeriveSpans,
    EnrichInheritance,
    ExtractParams,
    InferCallEdges,
    ResolveExternalCalls,
    ResolveImports,
)
from .app.pipeline.stages._support import (
    calls_external_key,
    function_rows as _function_rows,
)
from .app.pipeline.working_graph import GraphView
from .indexcheck import require_consistent
from .model.pipeline.stage import StageContext, StageResult
from .model.scip.index import ScipIndex
from .paths import REPO
from .ports.scip.ingestion import ScipDecoder


@dataclass
class Ctx:
    """Compatibility context for old pilot-stage call sites."""

    root: Path
    lsp_factory: Callable[[], object] | None = None
    scip: ScipIndex | None = None


# --- legacy manifest validation (kept for old runner compatibility) ---------

WritePattern = tuple[Any, ...]


@dataclass(frozen=True)
class Manifest:
    name: str
    needs: frozenset[str]
    produces: frozenset[str]
    writes: frozenset[WritePattern]


SEED_ARTIFACTS = frozenset({"seed", "scip_index"})

_PARAMS_PROPS = (
    "params",
    "arity",
    "n_defaults",
    "kwonly",
    "kwonly_required",
    "vararg",
    "varkw",
    "posonly",
    "sig_spec",
)

MANIFESTS = {
    "spans": Manifest(
        name="spans",
        needs=frozenset({"seed"}),
        produces=frozenset({"spans"}),
        writes=frozenset({("prop", frozenset({"Function", "Class"}), "end_line")}),
    ),
    "calls": Manifest(
        name="calls",
        needs=frozenset({"seed", "scip_index"}),
        produces=frozenset({"calls"}),
        writes=frozenset({("edge", "CALLS")}),
    ),
    "enrich": Manifest(
        name="enrich",
        needs=frozenset({"seed", "scip_index"}),
        produces=frozenset({"enrich"}),
        writes=frozenset(
            {
                ("edge", "INSTANTIATES"),
                ("edge", "INHERITS"),
                ("node", "ExternalClass"),
            }
        ),
    ),
    "imports": Manifest(
        name="imports",
        needs=frozenset({"seed"}),
        produces=frozenset({"imports"}),
        writes=frozenset({("edge", "IMPORTS")}),
    ),
    "params": Manifest(
        name="params",
        needs=frozenset({"seed"}),
        produces=frozenset({"params"}),
        writes=frozenset(
            {("prop", frozenset({"Function"}), p) for p in _PARAMS_PROPS}
        ),
    ),
    "external": Manifest(
        name="external",
        needs=frozenset({"seed"}),
        produces=frozenset({"external"}),
        writes=frozenset(
            {
                ("node", "ExternalFunction"),
                ("edge", "CALLS_EXTERNAL"),
            }
        ),
    ),
}


def writes_conflict(a: WritePattern, b: WritePattern) -> bool:
    if a[0] == "prop" and b[0] == "prop":
        return a[1] & b[1] and a[2] == b[2]
    if a[0] == "node" and b[0] == "node":
        return a[1] == b[1]
    if a[0] == "edge" and b[0] == "edge":
        return a[1] == b[1]
    if {a[0], b[0]} == {"prop", "node"}:
        prop_pat, node_pat = (a, b) if a[0] == "prop" else (b, a)
        return node_pat[1] in prop_pat[1]
    return False


def validate_batch(
    members: list[tuple[str, Callable[..., Any]]], available: frozenset[str]
) -> None:
    manifests = [MANIFESTS[name] for name, _ in members]
    for m in manifests:
        missing = m.needs - available
        if missing:
            raise ValueError(f"{m.name}: missing inputs {sorted(missing)}")
        intra = m.needs & frozenset().union(
            *(o.produces for o in manifests if o is not m)
        )
        if intra:
            raise ValueError(f"{m.name}: depends on in-batch output {sorted(intra)}")
    for i, a in enumerate(manifests):
        for b in manifests[i + 1 :]:
            for wa in a.writes:
                for wb in b.writes:
                    if writes_conflict(wa, wb):
                        raise ValueError(
                            f"batch conflict: {a.name} and {b.name} both write {wa} ~ {wb}"
                        )


# --- compatibility stage functions -----------------------------------------


def _apply_stage(stage: Any, view: GraphView, ctx: Ctx) -> GraphView:
    result: StageResult = stage.run(view, StageContext(root=ctx.root, scip=ctx.scip))
    return app_runner.apply_result(view, stage, result)


def stage_spans(view: GraphView, ctx: Ctx) -> GraphView:
    return _apply_stage(DeriveSpans(), view, ctx)


def stage_calls(view: GraphView, ctx: Ctx) -> GraphView:
    return _apply_stage(InferCallEdges(), view, ctx)


def stage_imports(view: GraphView, ctx: Ctx) -> GraphView:
    return _apply_stage(ResolveImports(), view, ctx)


def stage_params(view: GraphView, ctx: Ctx) -> GraphView:
    return _apply_stage(ExtractParams(), view, ctx)


def stage_enrich(view: GraphView, ctx: Ctx) -> GraphView:
    return _apply_stage(EnrichInheritance(), view, ctx)


def stage_external(view: GraphView, ctx: Ctx) -> GraphView:
    return _apply_stage(
        ResolveExternalCalls(lsp_factory=ctx.lsp_factory), view, ctx
    )


STAGES = {
    "spans": stage_spans,
    "calls": stage_calls,
    "enrich": stage_enrich,
    "imports": stage_imports,
    "params": stage_params,
    "external": stage_external,
}


def run_sequential(
    view: GraphView, names: Iterable[str], ctx: Ctx
) -> tuple[GraphView, dict[str, float]]:
    timings = {}
    for name in names:
        start = time.perf_counter()
        view = STAGES[name](view, ctx)
        timings[name] = time.perf_counter() - start
    return view, timings


def run_batch(
    view: GraphView, names: list[str], ctx: Ctx
) -> tuple[GraphView, dict[str, float]]:
    members = [(name, STAGES[name]) for name in names]
    validate_batch(members, SEED_ARTIFACTS)
    timings: dict[str, float] = {}
    results: list[tuple[str, GraphView, float]] = []

    def run_one(
        name: str, stage: Callable[[GraphView, Ctx], GraphView]
    ) -> tuple[str, GraphView, float]:
        start = time.perf_counter()
        out = stage(view.fork(), ctx)
        return name, out, time.perf_counter() - start

    with ThreadPoolExecutor(max_workers=len(members)) as pool:
        futures = [pool.submit(run_one, n, s) for n, s in members]
        for fut in futures:
            results.append(fut.result())

    composed = view
    for name, out, elapsed in results:
        timings[name] = elapsed
        composed = composed.apply(*out.ops_since(view))
        for key, value in out.meta.items():
            if key not in view.meta or value != view.meta[key]:
                composed.meta[key] = value
    return composed, timings


# --- pilot verifier ---------------------------------------------------------


@dataclass
class Check:
    name: str
    total: int
    failures: list[str]

    @property
    def ok(self) -> bool:
        return not self.failures


@dataclass
class Report:
    checks: list[Check]
    subset: str = "pilot: local graph + external"

    @property
    def ok(self) -> bool:
        return all(c.ok for c in self.checks)

    def summary(self) -> str:
        lines = [f"verify ({self.subset}):"]
        for c in self.checks:
            status = "ok" if c.ok else f"{len(c.failures)} FAIL"
            lines.append(f"  {c.name:24} {c.total:5} checked  {status}")
            for f in c.failures[:5]:
                lines.append(f"      {f}")
        return "\n".join(lines)


def verify_pilot(view: GraphView, root: Path) -> Report:
    nodes = view.nodes()
    edges = view.edges()
    prefix = root.as_posix().rstrip("/") + "/"
    checks: list[Check] = []

    funcs = [
        n
        for n in nodes.values()
        if "Function" in n.labels
        and str(n.props.get("path") or "").startswith(prefix)
    ]
    bad_spans = [
        f"{n.props.get('path')}:{n.props.get('line_number')}"
        for n in funcs
        if not isinstance(n.props.get("end_line"), int)
        or n.props["end_line"] < int(n.props.get("line_number") or 0)
    ]
    checks.append(Check("function_spans", len(funcs), bad_spans))

    bad_edges: list[str] = []
    lsp_edges = 0
    for edge in edges.values():
        if edge.type != "CALLS_EXTERNAL":
            continue
        lsp_edges += 1
        start = nodes.get(edge.start)
        end = nodes.get(edge.end)
        if (
            start is None
            or "Function" not in start.labels
            or not str(start.props.get("path") or "").startswith(prefix)
        ):
            bad_edges.append("edge with caller outside root or not a Function")
            continue
        if end is None or "ExternalFunction" not in end.labels:
            bad_edges.append("edge -> missing ExternalFunction")
            continue
        if not isinstance(edge.props.get("line_number"), int):
            bad_edges.append("CALLS_EXTERNAL missing line_number")
    checks.append(Check("calls_external", lsp_edges, bad_edges))

    bad_ext = [
        str(n.props.get("qualified_name") or "")
        for n in nodes.values()
        if "ExternalFunction" in n.labels
        and not n.props.get("qualified_name")
    ]
    checks.append(
        Check(
            "external_nodes",
            sum(1 for n in nodes.values() if "ExternalFunction" in n.labels),
            bad_ext,
        )
    )
    return Report(checks)


# --- CLI ---------------------------------------------------------------------


def load_index(
    scip_path: Path, root: Path, *, decoder: ScipDecoder
) -> ScipIndex:
    index = decoder.decode(scip_path, expected_root=root)
    require_consistent(index, str(scip_path))
    return index


def load_seed(
    scip_path: Path, root: Path, *, decoder: ScipDecoder
) -> GraphView:
    return seed_view(load_index(scip_path, root, decoder=decoder), root)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--root", required=True, help="project root the index describes")
    ap.add_argument("--scip", type=Path, required=True, help="validated SCIP index")
    ap.add_argument("--target", type=Path, help="output .rl database (with --write)")
    ap.add_argument("--mode", choices=["sequential", "parallel"], default="sequential")
    ap.add_argument(
        "--stages",
        default="spans,calls,enrich,imports,params,external",
    )
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--lsp-script", type=Path, help="replay recorded LSP responses (JSON)")
    ap.add_argument("--measure", type=Path, help="write timing report JSON here")
    args = ap.parse_args()
    if args.write and args.measure is not None and args.target is not None:
        if args.measure.resolve() == args.target.resolve():
            ap.error("--measure and --target must name different files")

    root = Path(args.root)
    if not root.is_absolute():
        root = REPO / root
    root = root.resolve()

    from .adapters.scip.decode import PyreflyScipDecoder

    timings: dict[str, float] = {}
    t0 = time.perf_counter()
    index = load_index(args.scip, root, decoder=PyreflyScipDecoder())
    view = seed_view(index, root)
    timings["seed"] = time.perf_counter() - t0

    names = [s.strip() for s in args.stages.split(",") if s.strip()]
    unknown = [n for n in names if n not in STAGES]
    if unknown:
        raise SystemExit(f"unknown stages: {unknown} (have {sorted(STAGES)})")
    lsp_factory = None
    if "external" in names:
        if args.lsp_script:
            from . import lsp_script

            lsp_factory = lambda: lsp_script.ScriptedLsp(args.lsp_script)  # noqa: E731
        else:
            def lsp_factory():
                lsp = external_mod.Lsp(root)
                lsp.request(
                    "initialize",
                    {
                        "processId": os.getpid(),
                        "rootUri": root.as_uri(),
                        "capabilities": {
                            "textDocument": {
                                "callHierarchy": {"dynamicRegistration": False}
                            }
                        },
                        "workspaceFolders": [{"uri": root.as_uri(), "name": root.name}],
                    },
                )
                lsp.notify("initialized", {})
                return lsp
    ctx = Ctx(root=root, lsp_factory=lsp_factory, scip=index)

    t1 = time.perf_counter()
    if args.mode == "parallel":
        view, stage_timings = run_batch(view, names, ctx)
    else:
        view, stage_timings = run_sequential(view, names, ctx)
    timings.update(stage_timings)
    timings["stages_total"] = time.perf_counter() - t1

    tv = time.perf_counter()
    report = verify_pilot(view, root)
    report.subset = f"pilot: {', '.join(names)}"
    timings["verify"] = time.perf_counter() - tv
    print(report.summary())
    if not report.ok:
        print("verify failed — not publishing")
        return 1

    t2 = time.perf_counter()
    if args.write:
        if not args.target:
            raise SystemExit("--write requires --target")
        from .publish import publish_view

        publish_view(view, args.target)
    timings["publish"] = time.perf_counter() - t2
    timings["elapsed"] = time.perf_counter() - t0

    if args.measure:
        args.measure.write_text(json.dumps(timings, indent=2), encoding="utf-8")
    print(f"mode={args.mode} stages={names} elapsed={timings['elapsed']:.2f}s")
    for k, v in timings.items():
        print(f"  {k:14} {v:7.2f}s")
    return 0


__all__ = [
    "Check",
    "Ctx",
    "MANIFESTS",
    "Manifest",
    "Report",
    "SEED_ARTIFACTS",
    "STAGES",
    "WritePattern",
    "calls_external_key",
    "load_index",
    "load_seed",
    "main",
    "run_batch",
    "run_sequential",
    "stage_calls",
    "stage_enrich",
    "stage_external",
    "stage_imports",
    "stage_params",
    "stage_spans",
    "validate_batch",
    "verify_pilot",
    "writes_conflict",
]


if __name__ == "__main__":
    raise SystemExit(main())
