"""Slice 14: CLI composition, shared snapshot errors, and gate validation."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from cerberus_bench.reflex import build, gate, pipeline, publish
from cerberus_bench.reflex.adapters.relate.store import RelateStore
from cerberus_bench.reflex.adapters.scip.decode import PyreflyScipDecoder
from cerberus_bench.reflex.app.pipeline.working_graph import GraphView
from cerberus_bench.reflex.cli import capture as capture_cli
from cerberus_bench.reflex.cli import inspect as inspect_cli
from cerberus_bench.reflex.cli import retrieve as retrieve_cli
from cerberus_bench.reflex.model.graph.snapshot import (
    GraphSnapshot,
    SnapshotRef,
    SnapshotTarget,
)
from cerberus_bench.reflex.model.scip.index import ScipIndex
from cerberus_bench.reflex.pipeline import stamp_revision
from cerberus_bench.reflex.ports.graph.reader import GraphReader
from cerberus_bench.reflex.ports.graph.store import (
    GraphStore,
    GraphStoreError,
    SnapshotUnavailableError,
    StaleSnapshotError,
    UnstampedSnapshotError,
)
from cerberus_bench.reflex.ports.scip.ingestion import ScipDecoder, ScipGenerator

from support.scip import write_index

BENCH = Path(__file__).resolve().parents[1]
WORKLOAD = Path(__file__).parent / "fixtures" / "reflex_comparison_workload"
FIXTURE = Path(__file__).parent / "fixtures" / "reflex_pilot_local"


def _pinned_index() -> ScipIndex:
    return PyreflyScipDecoder().decode(
        WORKLOAD / "index.scip", root_rebind=FIXTURE.resolve()
    )


def test_build_target_dispatch_publishes_real_snapshot(tmp_path, capsys):
    """``build --target`` composes the pipeline with production adapters."""
    scip = tmp_path / "index.scip"
    write_index(scip, _pinned_index())
    lsp = tmp_path / "lsp.json"
    lsp.write_bytes((WORKLOAD / "lsp.json").read_bytes())
    target = tmp_path / "base.rl"

    rc = build.main(
        [
            "--root",
            "bench/tests/fixtures/reflex_pilot_local",
            "--scip",
            str(scip),
            "--lsp-script",
            str(lsp),
            "--target",
            str(target),
            "--write",
        ]
    )
    assert rc == 0
    report = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert report["revision"]
    assert "verify" in report["stages"]
    assert target.is_file()
    reader = RelateStore().open(RelateStore().reference_for_path(target))
    revision = reader.base_revision()
    assert revision is not None
    assert revision.revision == report["revision"]


def test_pipeline_main_dispatches_injected_generator_and_store(
    tmp_path, monkeypatch
):
    """Without ``--scip``, pipeline.main uses the injected generator."""
    index = _pinned_index()
    generated: list[Path] = []

    class Generator:
        def generate(self, root: Path) -> ScipIndex:
            generated.append(root)
            return index

    class Decoder:
        def decode(self, *args, **kwargs):
            raise AssertionError("decoder must not run without --scip")

    class Store(GraphStore):
        def __init__(self) -> None:
            self.inner = RelateStore()
            self.targets: list[SnapshotTarget] = []

        def publish(self, snapshot: GraphSnapshot, target: SnapshotTarget):
            self.targets.append(target)
            return self.inner.publish(snapshot, target)

        def open(self, reference: SnapshotRef) -> GraphReader:
            return self.inner.open(reference)

        def reference_for_path(self, target):
            return self.inner.reference_for_path(target)

    def fake_rebuild(root, idx, lsp_factory, *, budget=800, parallel=False):
        assert idx is index
        view = GraphView.empty()
        view.meta["external"] = {}
        return view, {"fake": 0.0}

    monkeypatch.setattr(pipeline, "rebuild", fake_rebuild)
    store = Store()
    target = tmp_path / "generated.rl"
    rc = pipeline.main(
        [
            "--root",
            str(FIXTURE.resolve()),
            "--target",
            str(target),
            "--lsp-script",
            str(WORKLOAD / "lsp.json"),
        ],
        generator=Generator(),
        decoder=Decoder(),  # pyrefly: ignore[bad-argument-type]
        graph_store=store,
    )
    assert rc == 0
    assert generated == [FIXTURE.resolve()]
    assert store.targets == [SnapshotTarget(target)]
    assert target.is_file()


class _FailingStore(GraphStore):
    """Store double whose reference lookup or open raises a chosen error."""

    def __init__(self, error: GraphStoreError, *, at: str) -> None:
        self.error = error
        self.at = at

    def publish(self, snapshot: GraphSnapshot, target: SnapshotTarget):
        raise AssertionError("inspection commands must not publish")

    def reference_for_path(self, target):
        if self.at == "reference":
            raise self.error
        return SnapshotRef(
            target=SnapshotTarget(Path(target)), artifact_id="test-ref"
        )

    def open(self, reference: SnapshotRef) -> GraphReader:
        if self.at == "open":
            raise self.error
        raise AssertionError("unreachable")


_SNAPSHOT_ERRORS = [
    SnapshotUnavailableError("artifact is missing or unavailable"),
    UnstampedSnapshotError("unstamped published snapshot"),
    StaleSnapshotError("stale snapshot reference"),
    GraphStoreError("store backend failure"),
]


@pytest.mark.parametrize("error", _SNAPSHOT_ERRORS)
@pytest.mark.parametrize("at", ["reference", "open"])
def test_capture_reports_every_snapshot_error(error, at, tmp_path, capsys):
    store = _FailingStore(error, at=at)
    with pytest.raises(SystemExit) as exc:
        capture_cli.main(
            [
                "capture",
                "--base",
                str(tmp_path / "base.rl"),
                "--out",
                str(tmp_path / "out.json"),
                "--signatures",
            ],
            graph_store=store,
        )
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "--base must name a published .rl file" in err
    assert str(error) in err


@pytest.mark.parametrize("error", _SNAPSHOT_ERRORS)
@pytest.mark.parametrize("at", ["reference", "open"])
def test_retrieve_reports_every_snapshot_error(error, at, tmp_path, capsys):
    store = _FailingStore(error, at=at)
    with pytest.raises(SystemExit) as exc:
        retrieve_cli.main(
            [
                "query",
                "--base",
                str(tmp_path / "base.rl"),
                "where is the graph published?",
            ],
            graph_store=store,
        )
    assert exc.value.code == 2
    err = capsys.readouterr().err
    assert "--base must name a published .rl file" in err
    assert str(error) in err


@pytest.mark.parametrize("error", _SNAPSHOT_ERRORS)
@pytest.mark.parametrize("at", ["reference", "open"])
def test_inspect_reports_every_snapshot_error(error, at, tmp_path, capsys):
    store = _FailingStore(error, at=at)
    rc = inspect_cli.main(
        ["--base", str(tmp_path / "base.rl"), "term"], graph_store=store
    )
    assert rc == 1
    out = capsys.readouterr().out
    assert f"error: {error}" in out


def test_corrupt_snapshot_translates_to_store_error(tmp_path):
    """``RelateStore.open`` maps native read failures to ``GraphStoreError``."""
    bad = tmp_path / "bad.rl"
    bad.write_bytes(b"this is not a relate database")
    store = RelateStore()
    ref = store.reference_for_path(bad)
    with pytest.raises(SnapshotUnavailableError):
        store.open(ref)


def test_inspect_reports_corrupt_snapshot(tmp_path, capsys):
    """A corrupt ``.rl`` surfaces through the CLI error contract, not a traceback."""
    bad = tmp_path / "bad.rl"
    bad.write_bytes(b"this is not a relate database")
    rc = inspect_cli.main(["--base", str(bad), "term"])
    assert rc == 1
    assert "error:" in capsys.readouterr().out


def test_publish_rejects_missing_target_directory(tmp_path):
    stamped, _revision = stamp_revision(GraphView.empty(), tmp_path)
    snapshot = GraphSnapshot.from_graph(stamped)
    missing = tmp_path / "missing" / "base.rl"
    with pytest.raises(ValueError, match="does not exist"):
        RelateStore().publish(snapshot, SnapshotTarget(missing))
    with pytest.raises(ValueError, match="does not exist"):
        publish.publish_view(GraphView.empty(), missing)
    assert not missing.parent.exists()

    target = tmp_path / "base.rl"
    ref = RelateStore().publish(snapshot, SnapshotTarget(target))
    assert target.is_file()
    assert RelateStore().open(ref).base_revision() is not None


def test_gate_write_requires_context_before_creating_provider(monkeypatch):
    created: list[object] = []

    def provider_spy(*args, **kwargs):
        created.append(args)
        raise AssertionError("provider must not be created for invalid args")

    monkeypatch.setattr(gate, "build_embedding_provider", provider_spy)
    for argv in (
        ["gate", "--questions", "missing.json", "--decider", "--write"],
        ["gate", "--questions", "missing.json", "--write"],
        ["gate", "--questions", "missing.json", "--decider", "--write", "--context", ""],
        ["gate", "--questions", "missing.json", "--decider", "--context", ""],
    ):
        monkeypatch.setattr(sys, "argv", argv)
        with pytest.raises(SystemExit) as exc:
            gate.main()
        assert exc.value.code == 2
    assert created == []


def test_pipeline_and_cli_build_module_commands():
    for module in (
        "cerberus_bench.reflex.pipeline",
        "cerberus_bench.reflex.cli.build",
    ):
        helped = subprocess.run(
            [sys.executable, "-m", module, "--help"],
            cwd=BENCH,
            capture_output=True,
            text=True,
            check=False,
        )
        assert helped.returncode == 0, helped.stderr
        assert "--target" in helped.stdout
        invalid = subprocess.run(
            [sys.executable, "-m", module, "--not-a-real-option"],
            cwd=BENCH,
            capture_output=True,
            text=True,
            check=False,
        )
        assert invalid.returncode == 2
