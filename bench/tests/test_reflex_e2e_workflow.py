"""Offline headless E2E workflow tests for bench/reflex CLI, SCIP, and HTTP service."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path
import threading
from typing import Any
from urllib.parse import quote

import httpx
import pytest

from cerberus_bench.reflex.adapters.analyzers import TreeloomAdapter
from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.adapters.scip.pyrefly_index import PyreflyScipGenerator
from cerberus_bench.reflex.app.evidence import (
    apply_analyzer_evidence,
    bind_analyzer_evidence,
    indexed_source_snapshot,
)
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.cli import build as build_cli
from cerberus_bench.reflex.cli import capture as capture_cli
from cerberus_bench.reflex.cli import inspect as inspect_cli
from cerberus_bench.reflex.adapters.lsp import build_lsp_factory
from cerberus_bench.reflex.model.graph.snapshot import GraphSnapshot, SnapshotTarget
from cerberus_bench.reflex.app.pipeline.build import rebuild, stamp_revision
from cerberus_bench.reflex.ports.analyzers import AnalyzerRequest

_BANNER_RE = re.compile(r"Reflex service at (http://127\.0\.0\.1:\d+)")


def _create_sample_repo(root: Path) -> Path:
    repo = root / "sample_repo"
    pkg = repo / "pkg"
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text('"""Sample Reflex E2E package."""\n', encoding="utf-8")
    (pkg / "mod.py").write_text(
        "def helper(x: int) -> int:\n"
        "    total = x + 1\n"
        "    if total > 0:\n"
        "        return total\n"
        "    return 0\n",
        encoding="utf-8",
    )
    (pkg / "caller.py").write_text(
        "from pkg.mod import helper\n\n\n"
        "def run() -> int:\n"
        "    return helper(2)\n",
        encoding="utf-8",
    )
    return repo


def _child_env() -> dict[str, str]:
    env = dict(os.environ)
    env["MIMALLOC_VERBOSE"] = "0"
    return env


@pytest.mark.slow
def test_live_pyrefly_scip_generator_rebuild_and_publish(tmp_path: Path) -> None:
    """Invoke the locked ``pyrefly`` binary via PyreflyScipGenerator and publish a .rl."""
    repo = _create_sample_repo(tmp_path)
    scip_out = tmp_path / "generated.scip"
    index = PyreflyScipGenerator(out=scip_out).generate(repo)

    assert scip_out.is_file()
    docs = {doc.relative_path: doc for doc in index.documents}
    assert {"pkg/__init__.py", "pkg/mod.py", "pkg/caller.py"} <= set(docs)
    assert any("helper" in sym.symbol for sym in docs["pkg/mod.py"].symbols)
    assert any("run" in sym.symbol for sym in docs["pkg/caller.py"].symbols)

    lsp_path = tmp_path / "lsp.json"
    lsp_path.write_text('{"functions": {}}', encoding="utf-8")
    view, _timings = rebuild(repo, index, build_lsp_factory(repo, lsp_path), budget=50)
    stamped, revision = stamp_revision(view, repo)

    target = tmp_path / "built.rl"
    store = RelateStore()
    ref = store.publish(GraphSnapshot.from_graph(stamped), SnapshotTarget(target))
    reader = store.open(ref)
    opened_rev = reader.base_revision()
    assert opened_rev is not None
    assert opened_rev.revision == revision

    fn_names = {
        node.props.get("name")
        for node in reader.nodes().values()
        if "Function" in node.labels
    }
    assert {"helper", "run"} <= fn_names


@pytest.mark.slow
def test_end_to_end_cli_to_http_service_workflow(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Exercise build -> capture/Treeloom -> layout -> inspect -> HTTP service over one .rl."""
    repo = _create_sample_repo(tmp_path)
    lsp_path = tmp_path / "lsp.json"
    lsp_path.write_text('{"functions": {}}', encoding="utf-8")

    base_rl = tmp_path / "01-base.rl"
    trace_json = tmp_path / "trace.json"
    runtime_rl = tmp_path / "02-runtime.rl"
    analyzed_rl = tmp_path / "03-analyzed.rl"
    layout_rl = tmp_path / "04-layout.rl"

    rc = build_cli.main(
        [
            "--root",
            str(repo),
            "--lsp-script",
            str(lsp_path),
            "--target",
            str(base_rl),
        ]
    )
    assert rc == 0
    build_report: dict[str, Any] = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert build_report["revision"]
    assert base_rl.is_file()

    driver_script = tmp_path / "drive_workload.py"
    driver_script.write_text(
        "import sys\n"
        f"sys.path.insert(0, {str(repo)!r})\n"
        "import pkg.caller\n"
        "assert pkg.caller.run() == 3\n",
        encoding="utf-8",
    )
    rc = capture_cli.main(
        [
            "capture",
            "--base",
            str(base_rl),
            "--out",
            str(trace_json),
            "--signatures",
            "--",
            str(driver_script),
        ]
    )
    assert rc == 0
    capsys.readouterr()
    assert trace_json.is_file()
    trace_payload = json.loads(trace_json.read_text(encoding="utf-8"))
    assert trace_payload.get("rows") or trace_payload.get("signatures")

    rc = capture_cli.main(
        [
            "apply",
            "--base",
            str(base_rl),
            "--target",
            str(runtime_rl),
            "--trace",
            str(trace_json),
        ]
    )
    assert rc == 0
    capsys.readouterr()
    assert runtime_rl.is_file()

    store = RelateStore()
    runtime_ref = store.reference_for_path(runtime_rl)
    runtime_reader = store.open(runtime_ref)
    revision = runtime_reader.base_revision()
    assert revision is not None

    snapshot = indexed_source_snapshot(runtime_reader, project=repo.name)
    analyzer = TreeloomAdapter()
    analyzer_artifact = analyzer.capture(
        AnalyzerRequest(snapshot=snapshot, capabilities=("ast", "cfg", "dfg", "pdg"))
    )
    batch = analyzer.normalize(analyzer_artifact, snapshot)
    assert batch.source_fingerprint == snapshot.source_fingerprint
    assert batch.endpoints
    assert any(ep.name == "helper" for ep in batch.endpoints)
    bound = bind_analyzer_evidence(runtime_reader, revision.revision, snapshot, batch)
    analyzed_view = apply_analyzer_evidence(
        GraphView.from_reader(runtime_reader),
        revision.revision,
        bound,
    )
    store.publish_derived(
        runtime_ref,
        GraphSnapshot.from_graph(analyzed_view, revision),
        SnapshotTarget(analyzed_rl),
    )

    bench_root = Path(__file__).resolve().parents[1]
    layout_proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "cerberus_bench.reflex.cli.layout",
            "--base",
            str(analyzed_rl),
            "--target",
            str(layout_rl),
        ],
        cwd=bench_root,
        capture_output=True,
        text=True,
        env=_child_env(),
        check=False,
        timeout=30,
    )
    assert layout_proc.returncode == 0, layout_proc.stderr
    layout_report: dict[str, Any] = json.loads(layout_proc.stdout.strip().splitlines()[-1])
    assert layout_report["revision"] == build_report["revision"]
    assert layout_rl.is_file()
    final_ref = store.reference_for_path(layout_rl)

    rc = inspect_cli.main(["--base", str(layout_rl), "helper"])
    assert rc == 0
    inspect_out = capsys.readouterr().out
    assert "helper" in inspect_out

    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "cerberus_bench.reflex.cli.service",
            "--snapshot",
            str(layout_rl),
            "--port",
            "0",
        ],
        cwd=bench_root,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        env=_child_env(),
    )
    try:
        assert proc.stdout is not None
        banner_timer = threading.Timer(10.0, proc.kill)
        banner_timer.start()
        try:
            banner = proc.stdout.readline().strip()
        finally:
            banner_timer.cancel()
        match = _BANNER_RE.match(banner)
        if match is None:
            proc.wait(timeout=5)
            stderr_text = proc.stderr.read() if proc.stderr is not None else ""
            raise AssertionError(
                f"unexpected service banner: {banner!r} (rc={proc.returncode}, stderr={stderr_text!r})"
            )
        base_url = match.group(1)

        with httpx.Client(base_url=base_url, timeout=10.0) as client:
            health = client.get("/health")
            assert health.status_code == 200
            health_body = health.json()
            assert health_body["ok"] is True
            assert health_body["artifactId"] == final_ref.artifact_id
            assert health_body["nodes"] > 0
            assert health_body["edges"] > 0

            search = client.get(f"/search?artifact={final_ref.artifact_id}&q=helper")
            assert search.status_code == 200
            hits = search.json()["results"]
            helper_hits = [item for item in hits if item["label"] == "helper"]
            assert helper_hits
            helper_key = str(helper_hits[0]["nodeKey"])

            neighbors = client.get(
                f"/neighbors?artifact={final_ref.artifact_id}"
                f"&nodeKey={quote(helper_key, safe='')}&depth=1"
            )
            assert neighbors.status_code == 200
            neighbors_body = neighbors.json()
            assert neighbors_body["center"] == helper_key
            assert neighbors_body["nodes"]

            cypher = client.post(
                f"/cypher?artifact={final_ref.artifact_id}",
                json={
                    "query": "MATCH (f:Function) RETURN f.name AS name ORDER BY name",
                    "params": {},
                },
            )
            assert cypher.status_code == 200
            cypher_body = cypher.json()
            assert cypher_body["columns"] == ["name"]
            returned_names = {row[0] for row in cypher_body["rows"]}
            assert {"helper", "run"} <= returned_names

            expand = client.post(
                f"/expand?artifact={final_ref.artifact_id}",
                json={"nodes": [helper_key], "depth": 1},
            )
            assert expand.status_code == 200
            assert helper_key in expand.json()["nodeKeys"]
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=5)
