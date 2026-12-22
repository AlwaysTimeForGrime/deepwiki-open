"""Graph-view pilot: spans + external as ``stage(view, ctx) -> GraphView``.

First slice of the pipeline-model migration (tasks/plan.md): the SCIP seed
and two writers run over an in-process :class:`GraphView` instead of Neo4j
sessions. ``spans`` and ``external`` keep their existing identities and
provenance; ``external`` takes its LSP responses through ``ctx.lsp_factory``
so tests can replay recorded sessions with no subprocess.

    python -m cerberus_bench.reflex.pilot --root <project> --scip <index> \
        --target out.rl --write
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

from . import calls as calls_mod
from . import enrich as enrich_mod
from . import external as external_mod
from . import imports as imports_mod
from . import params as params_mod
from . import spans as spans_mod
from .paths import REPO
from .scipgen import validate_index
from .indexcheck import require_consistent
from . import scip_pb2
from .view import (
    DeleteEdges,
    EdgeKey,
    GraphView,
    Node,
    NodeKey,
    Op,
    SetProp,
    UpsertEdge,
    UpsertNode,
    external_key,
    file_key,
    symbol_key,
)


@dataclass
class Ctx:
    """Effect boundary for pilot stages.

    ``root`` is the project the graph describes (source of truth for span
    rows, external-call filtering, and Function-node prefix). ``lsp_factory``
    returns a fresh call-hierarchy client per stage — the real ``Lsp`` in
    production, a recorded adapter in tests.
    """

    root: Path
    lsp_factory: Callable[[], object] | None = None
    # Parsed SCIP index for stages that consume occurrences directly
    # (calls today; enrich/external_scip later).
    scip: Any | None = None


# --- manifests -------------------------------------------------------------

# Write patterns: ("prop", labels, prop) | ("node", label) | ("edge", type).
# Two stages conflict when their patterns can touch the same graph fact.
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
    """Whether two write patterns can touch the same graph fact."""
    if a[0] == "prop" and b[0] == "prop":
        return a[1] & b[1] and a[2] == b[2]
    if a[0] == "node" and b[0] == "node":
        return a[1] == b[1]
    if a[0] == "edge" and b[0] == "edge":
        return a[1] == b[1]
    # A property write and a node upsert interact only when they share a
    # label; edge writes never collide with node/property writes.
    if {a[0], b[0]} == {"prop", "node"}:
        prop_pat, node_pat = (a, b) if a[0] == "prop" else (b, a)
        return node_pat[1] in prop_pat[1]
    return False


def validate_batch(
    members: list[tuple[str, Callable[..., Any]]], available: frozenset[str]
) -> None:
    """Reject intra-batch dependencies and overlapping write ownership.

    Every member's ``needs`` must already be satisfied before the batch —
    a member may not depend on another member's ``produces``. Write
    patterns must be pairwise disjoint.
    """
    manifests = [MANIFESTS[name] for name, _ in members]
    for m in manifests:
        missing = m.needs - available
        if missing:
            raise ValueError(f"{m.name}: missing inputs {sorted(missing)}")
        intra = m.needs & frozenset().union(
            *(o.produces for o in manifests if o is not m)
        )
        if intra:
            raise ValueError(
                f"{m.name}: depends on in-batch output {sorted(intra)}"
            )
    for i, a in enumerate(manifests):
        for b in manifests[i + 1 :]:
            for wa in a.writes:
                for wb in b.writes:
                    if writes_conflict(wa, wb):
                        raise ValueError(
                            f"batch conflict: {a.name} and {b.name} both write {wa} ~ {wb}"
                        )


# --- stages -----------------------------------------------------------------


def _matching_nodes(
    view: GraphView, labels: set[str], **props: Any
) -> list[tuple[NodeKey, Node]]:
    return [
        (key, node)
        for key, node in view.nodes().items()
        if labels & set(node.labels)
        and all(node.props.get(k) == v for k, v in props.items())
    ]


def stage_spans(view: GraphView, ctx: Ctx) -> GraphView:
    """Set ``end_line`` on Function/Class nodes from the Python AST."""
    rows = spans_mod.span_rows(ctx.root)
    by_key: dict[tuple[str, int], list[NodeKey]] = {}
    for key, node in view.nodes().items():
        if {"Function", "Class"} & set(node.labels):
            by_key.setdefault(
                (str(node.props.get("path")), int(node.props.get("line_number") or 0)),
                [],
            ).append(key)
    ops = []
    for row in rows:
        for key in by_key.get((row["path"], row["line"]), []):
            ops.append(SetProp(key, "end_line", row["end"]))
    out = view.apply(*ops)
    out.meta["spans"] = {"rows": len(rows), "updates": len(ops)}
    return out


def _function_rows(view: GraphView, project: Path) -> list[dict[str, Any]]:
    """Function nodes under ``project`` in (path, line) order — the same set
    the CLI queries from Neo4j."""
    prefix = project.as_posix().rstrip("/") + "/"
    rows = [
        {
            "path": str(node.props.get("path")),
            "line": int(node.props.get("line_number") or 0),
            "name": str(node.props.get("name") or ""),
        }
        for node in view.nodes().values()
        if "Function" in node.labels
        and str(node.props.get("path") or "").startswith(prefix)
    ]
    rows.sort(key=lambda r: (r["path"], r["line"]))
    return rows


def calls_external_key(
    start: NodeKey, end: NodeKey, line: int, col: int | None, source: str
) -> EdgeKey:
    return ("CALLS_EXTERNAL", start, end, line, col, source)


def stage_external(view: GraphView, ctx: Ctx) -> GraphView:
    """Harvest LSP outgoing calls and write ExternalFunction/CALLS_EXTERNAL.

    Mirrors the CLI writer: LSP edges are authoritative only for callers
    whose lookup completed; a successful empty response clears them, a
    failed lookup leaves them and is recorded as incomplete evidence.
    """
    if ctx.lsp_factory is None:
        raise ValueError("external stage requires ctx.lsp_factory")
    funcs = _function_rows(view, ctx.root)
    lsp = ctx.lsp_factory()
    try:
        result = external_mod.harvest(lsp, funcs, ctx.root)
    finally:
        close = getattr(lsp, "close", None)
        if callable(close):
            close()

    project_prefix = ctx.root.as_posix().rstrip("/") + "/"
    ops: list[Op] = []

    # Authoritative refresh: drop this source's edges for exactly the
    # queried callers before replacing them.
    queried_keys = frozenset(
        key
        for key, node in view.nodes().items()
        if "Function" in node.labels
        and str(node.props.get("path") or "").startswith(project_prefix)
        and any(
            node.props.get("path") == q["path"]
            and node.props.get("line_number") == q["line"]
            for q in result.queried
        )
    )
    ops.append(
        DeleteEdges(
            "CALLS_EXTERNAL",
            props={"source": external_mod.LSP_CALL_SOURCE},
            start_in=queried_keys,
        )
    )

    for row in result.external.values():
        detail = row["detail"]
        ops.append(
            UpsertNode(
                external_key(detail),
                frozenset({"ExternalFunction"}),
                {
                    "qualified_name": detail,
                    "name": row["name"],
                    "uri": row["uri"],
                    "module": detail,
                    "lang": "python",
                },
            )
        )

    # The Neo4j writer matches every Function node on (path, line_number);
    # mirror that by emitting an edge per matching node.
    for edge in result.edges:
        end = external_key(edge["detail"])
        for key, _node in _matching_nodes(
            view,
            {"Function"},
            path=edge["path"],
            line_number=edge["line"],
        ):
            props = {
                "line_number": edge["call_line"],
                "call_col": edge["call_col"],
                "source": external_mod.LSP_CALL_SOURCE,
            }
            props = {k: v for k, v in props.items() if v is not None}
            ops.append(
                UpsertEdge(
                    calls_external_key(
                        key, end, edge["call_line"], edge["call_col"],
                        external_mod.LSP_CALL_SOURCE,
                    ),
                    "CALLS_EXTERNAL",
                    key,
                    end,
                    props,
                )
            )

    out = view.apply(*ops)
    out.meta["external"] = {
        "symbols": len(result.external),
        "edges": len(result.edges),
        "queried": len(result.queried),
        "failed": result.failed,
        "failed_funcs": result.failed_funcs,
    }
    return out


def _label_nodes_by_path_line(
    view: GraphView, label: str, prefix: str
) -> dict[tuple[str, int], list[tuple[NodeKey, Node]]]:
    """Nodes carrying ``label`` under ``prefix`` grouped by (path, line)."""
    out: dict[tuple[str, int], list[tuple[NodeKey, Node]]] = {}
    for key, node in view.nodes().items():
        if label not in node.labels:
            continue
        path = str(node.props.get("path") or "")
        if not path.startswith(prefix):
            continue
        out.setdefault(
            (path, int(node.props.get("line_number") or 0)), []
        ).append((key, node))
    return out


def _funcs_by_path_line(
    view: GraphView, prefix: str
) -> dict[tuple[str, int], list[tuple[NodeKey, Node]]]:
    """Function nodes under ``prefix`` grouped by ``(path, line_number)``."""
    return _label_nodes_by_path_line(view, "Function", prefix)


def stage_calls(view: GraphView, ctx: Ctx) -> GraphView:
    """CALLS edges from SCIP symbol identity + AST call sites.

    Mirrors the CLI writer: all CALLS edges whose caller is a Function under
    ``root`` are re-derived each run, so a changed target cannot leave a stale
    edge. Caller match is (path, line, name); callee match is
    (path, line, occurrence_index) — both replicated per matching node.
    """
    if ctx.scip is None:
        raise ValueError("calls stage requires ctx.scip")
    rows, skipped = calls_mod.call_rows(ctx.scip, ctx.root)
    prefix = ctx.root.as_posix().rstrip("/") + "/"
    funcs = _funcs_by_path_line(view, prefix)

    ops: list[Op] = [
        DeleteEdges(
            "CALLS",
            start_in=frozenset(
                key for group in funcs.values() for key, _ in group
            ),
        )
    ]
    for row in rows:
        callers = [
            (key, node)
            for key, node in funcs.get(
                (row["caller_path"], row["caller_line"]), []
            )
            if node.props.get("name") == row["caller_name"]
        ]
        callees = [
            (key, node)
            for key, node in funcs.get(
                (row["callee_path"], row["callee_line"]), []
            )
            if node.props.get("occurrence_index") == row["callee_occ"]
        ]
        for start, _ in callers:
            for end, _ in callees:
                ops.append(
                    UpsertEdge(
                        (
                            "CALLS",
                            start,
                            end,
                            row["call_line"],
                            row["call_col"],
                        ),
                        "CALLS",
                        start,
                        end,
                        {
                            "line_number": row["call_line"],
                            "call_col": row["call_col"],
                            "confidence_label": "EXTRACTED",
                            "resolution_tier": 1,
                            "source": "pyrefly-scip+ast",
                        },
                    )
                )
    out = view.apply(*ops)
    out.meta["calls"] = {
        "rows": len(rows),
        "skipped": skipped,
        "ops": len(ops),
    }
    return out


def stage_imports(view: GraphView, ctx: Ctx) -> GraphView:
    """File->File IMPORTS edges from parsed imports (``ast-imports`` source).

    Mirrors the CLI writer: prior ``ast-imports`` and
    ``pyrefly-dependency-graph`` IMPORTS edges under ``root`` are deleted,
    then one edge per resolved in-tree module is merged.
    """
    prefix = ctx.root.as_posix().rstrip("/") + "/"
    skip = {".venv", "__pycache__", "_build", "data"}
    files = [
        p
        for p in ctx.root.rglob("*.py")
        if not any(part in skip for part in p.parts)
    ]
    rows = imports_mod.find_import_edges(ctx.root, files)

    nodes = view.nodes()
    file_keys = frozenset(
        key
        for key, node in nodes.items()
        if "File" in node.labels
        and str(node.props.get("path") or "").startswith(prefix)
    )
    ops: list[Op] = [
        DeleteEdges(
            "IMPORTS",
            props={"source": "pyrefly-dependency-graph"},
            start_in=file_keys,
        ),
        DeleteEdges(
            "IMPORTS",
            props={"source": "ast-imports"},
            start_in=file_keys,
        ),
    ]
    written = 0
    for row in rows:
        start, end = file_key(row["src"]), file_key(row["dst"])
        if start not in nodes or end not in nodes:
            continue
        ops.append(
            UpsertEdge(
                ("IMPORTS", start, end),
                "IMPORTS",
                start,
                end,
                {"source": "ast-imports"},
            )
        )
        written += 1
    out = view.apply(*ops)
    out.meta["imports"] = {"rows": len(rows), "edges": written}
    return out


def stage_params(view: GraphView, ctx: Ctx) -> GraphView:
    """Parameter metadata props on Function nodes (``params`` stage)."""
    rows = params_mod.rows_for(ctx.root)
    prefix = ctx.root.as_posix().rstrip("/") + "/"
    funcs = _funcs_by_path_line(view, prefix)

    ops: list[Op] = []
    updated = 0
    for row in rows:
        for key, _node in funcs.get((row["path"], row["line"]), []):
            for prop_name in _PARAMS_PROPS:
                ops.append(SetProp(key, prop_name, row[prop_name]))
            updated += 1
    out = view.apply(*ops)
    out.meta["params"] = {"rows": len(rows), "nodes": updated}
    return out


def stage_enrich(view: GraphView, ctx: Ctx) -> GraphView:
    """INSTANTIATES/INHERITS edges + ExternalClass stubs from SCIP.

    Mirrors the CLI writer, including its guards: the INSTANTIATES and
    INHERITS refreshes (delete-then-merge) only run when their row lists
    are non-empty, while external-base upserts always run.
    """
    if ctx.scip is None:
        raise ValueError("enrich stage requires ctx.scip")
    prefix = ctx.root.as_posix().rstrip("/") + "/"
    classes = {
        (path, line)
        for (path, line), _nodes in _label_nodes_by_path_line(
            view, "Class", prefix
        ).items()
    }
    rows, inherits, external_bases = enrich_mod.enrich_rows(
        ctx.scip, ctx.root, classes
    )

    funcs = _funcs_by_path_line(view, prefix)
    class_nodes = _label_nodes_by_path_line(view, "Class", prefix)
    func_keys = frozenset(k for g in funcs.values() for k, _ in g)
    class_keys = frozenset(k for g in class_nodes.values() for k, _ in g)

    ops: list[Op] = []
    if rows:
        ops.append(
            DeleteEdges(
                "INSTANTIATES",
                props={"source": "scip-enrich"},
                start_in=func_keys,
            )
        )
        for row in rows:
            for fk, _ in funcs.get((row["caller_path"], row["caller_line"]), []):
                for ck, _ in class_nodes.get(
                    (row["class_path"], row["class_line"]), []
                ):
                    ops.append(
                        UpsertEdge(
                            ("INSTANTIATES", fk, ck),
                            "INSTANTIATES",
                            fk,
                            ck,
                            {"source": "scip-enrich"},
                        )
                    )
    if inherits:
        ops.append(
            DeleteEdges(
                "INHERITS",
                props={"source": "scip-enrich"},
                start_in=class_keys,
            )
        )
        for row in inherits:
            for ck, _ in class_nodes.get(
                (row["child_path"], row["child_line"]), []
            ):
                for pk, _ in class_nodes.get(
                    (row["parent_path"], row["parent_line"]), []
                ):
                    ops.append(
                        UpsertEdge(
                            ("INHERITS", ck, pk),
                            "INHERITS",
                            ck,
                            pk,
                            {"source": "scip-enrich"},
                        )
                    )
    for row in external_bases:
        ext_key = ("ExternalClass", row["parent_name"])
        ops.append(
            UpsertNode(
                ext_key,
                frozenset({"ExternalClass"}),
                {"name": row["parent_name"]},
            )
        )
        for ck, _ in class_nodes.get(
            (row["child_path"], row["child_line"]), []
        ):
            ops.append(
                UpsertEdge(
                    ("INHERITS", ck, ext_key),
                    "INHERITS",
                    ck,
                    ext_key,
                    {"source": "scip-enrich"},
                )
            )

    out = view.apply(*ops)
    out.meta["enrich"] = {
        "instantiates": len(rows),
        "inherits": len(inherits),
        "external_bases": len(external_bases),
    }
    return out


STAGES = {
    "spans": stage_spans,
    "calls": stage_calls,
    "enrich": stage_enrich,
    "imports": stage_imports,
    "params": stage_params,
    "external": stage_external,
}


# --- runner ------------------------------------------------------------------


def run_sequential(
    view: GraphView, names: Iterable[str], ctx: Ctx
) -> tuple[GraphView, dict[str, float]]:
    """Run stages in order; each sees the previous stage's ops."""
    timings = {}
    for name in names:
        start = time.perf_counter()
        view = STAGES[name](view, ctx)
        timings[name] = time.perf_counter() - start
    return view, timings


def run_batch(
    view: GraphView, names: list[str], ctx: Ctx
) -> tuple[GraphView, dict[str, float]]:
    """Run batch members against forks of the same input view.

    All members must succeed before any of their ops are composed onto the
    input — a failure or a manifest conflict leaves the input untouched.
    Ops are applied in declared order, which equals the sequential result
    when the write sets are disjoint (enforced by ``validate_batch``).
    """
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
    return composed, timings


# --- pilot verifier -----------------------------------------------------------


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
    """Validate the pilot's declared subset of graph facts.

    Covers: definition spans on Function nodes, CALLS_EXTERNAL endpoints
    (Function caller under root -> ExternalFunction), and the edge
    properties the writers set unconditionally.
    """
    nodes = view.nodes()
    edges = view.edges()
    prefix = root.as_posix().rstrip("/") + "/"
    checks: list[Check] = []

    # Spans: every Function under root has an integer end_line >= line_number.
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

    # External edges: endpoints and required properties.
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

    # ExternalFunction nodes carry their merge identity.
    bad_ext = [
        str(n.props.get("qualified_name"))
        for n in nodes.values()
        if "ExternalFunction" in n.labels
        and not n.props.get("qualified_name")
    ]
    checks.append(Check("external_nodes", sum(1 for n in nodes.values() if "ExternalFunction" in n.labels), bad_ext))

    return Report(checks)


# --- CLI ---------------------------------------------------------------------


def load_index(scip_path: Path, root: Path):
    """Parse, validate, and consistency-check a SCIP index."""
    index = scip_pb2.Index()  # pyrefly: ignore[missing-attribute]
    index.ParseFromString(scip_path.read_bytes())
    validate_index(scip_path, root, None)
    require_consistent(index, str(scip_path))
    return index


def load_seed(scip_path: Path, root: Path) -> GraphView:
    """Seed a view from a validated SCIP index."""
    return GraphView.seed_scip(load_index(scip_path, root), root)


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

    root = Path(args.root)
    if not root.is_absolute():
        root = REPO / root
    root = root.resolve()

    timings: dict[str, float] = {}
    t0 = time.perf_counter()
    index = load_index(args.scip, root)
    view = GraphView.seed_scip(index, root)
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


if __name__ == "__main__":
    raise SystemExit(main())
