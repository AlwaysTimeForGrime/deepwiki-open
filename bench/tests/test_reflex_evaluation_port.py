"""Contract, validation, and isolation tests for ``ports.evaluation`` & ``adapters.evaluation``."""

from __future__ import annotations

import ast
import sys
from pathlib import Path

import pytest

from cerberus_bench.reflex.ports.evaluation import (
    AccessMode,
    EngineName,
    ProbeOperation,
    QueryOutcome,
    QueryStatus,
    ReadQueryFamily,
    SnapshotArchiver,
    UnsupportedEngineError,
    Workspace,
    WorkspaceDiagnostic,
    WorkspaceFactory,
    WorkspaceSeedError,
    normalize_engine,
    normalize_probe_operation,
    validate_access,
)


def test_engine_and_probe_validators_normalize_and_reject_invalid_values() -> None:
    assert normalize_engine("Relate") == "relate"
    assert normalize_engine("OCG") == "ocg"
    for bad_engine in ("", "not-an-engine", "neo4j", " relate ", object()):
        with pytest.raises(UnsupportedEngineError, match="unsupported"):
            normalize_engine(bad_engine)

    assert normalize_probe_operation("read") == "read"
    assert normalize_probe_operation("write") == "write"
    for bad_op in ("", "READ", "delete", object()):
        with pytest.raises(ValueError, match="unknown memory probe operation"):
            normalize_probe_operation(bad_op)

    assert validate_access("read") == "read"
    assert validate_access("write") == "write"
    for bad_access in ("", "READ", "invalid", object()):
        with pytest.raises(ValueError, match="workspace access must be 'read' or 'write'"):
            validate_access(bad_access)

    empty_outcome = QueryOutcome()
    assert empty_outcome.status == "pass"
    errored = QueryOutcome(diagnostic=WorkspaceDiagnostic("relate", "execute", "boom"))
    assert errored.status == "error"


def _is_rel_model_mod(mod: str | None) -> bool:
    return mod == "model" or (mod is not None and mod.startswith("model."))


def _is_abs_model_mod(mod: str) -> bool:
    return mod == "cerberus_bench.reflex.model" or mod.startswith(
        "cerberus_bench.reflex.model."
    )


def _eval_port_import_violations(source: str, *, filename: str = "<source>") -> list[str]:
    provider_prefixes = ("relate", "ocg", "neo4j", "treeloom")
    violations: list[str] = []
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                if node.level == 1:
                    continue
                if node.level == 3 and _is_rel_model_mod(node.module):
                    continue
                violations.append(
                    f"{filename} crosses layer via level={node.level} relative import: {node.module!r}"
                )
                continue
            modules = [node.module] if node.module else []
        else:
            continue
        for mod in modules:
            if any(mod == prefix or mod.startswith(prefix + ".") for prefix in provider_prefixes):
                violations.append(f"{filename} imports forbidden provider module {mod!r}")
            elif (mod == "cerberus_bench" or mod.startswith("cerberus_bench.")) and not _is_abs_model_mod(mod):
                violations.append(f"{filename} imports forbidden internal module {mod!r}")
    return violations


def test_ports_evaluation_imports_only_model_and_stdlib() -> None:
    port_dir = (
        Path(__file__).resolve().parents[1]
        / "cerberus_bench"
        / "reflex"
        / "ports"
        / "evaluation"
    )
    assert port_dir.is_dir()
    for path in sorted(port_dir.glob("*.py")):
        violations = _eval_port_import_violations(
            path.read_text(encoding="utf-8-sig"),
            filename=path.name,
        )
        assert not violations, "; ".join(violations)


def test_eval_port_import_guard_rejects_bypass_patterns() -> None:
    for snippet in (
        "from ..graph.reader import GraphReader\n",
        "from ... import app\n",
        "from ...model_extra import Thing\n",
        "from cerberus_bench.reflex.ports.cypher import CypherDriver\n",
        "import ocg\n",
    ):
        assert _eval_port_import_violations(snippet), f"expected violation for {snippet!r}"


def test_default_workspace_factory_dispatches_and_defers_ocg_import(tmp_path: Path) -> None:
    import subprocess

    from cerberus_bench.reflex.adapters.evaluation import (
        DefaultWorkspaceFactory,
        OcgWorkspace,
        RelateSnapshotArchiver,
        RelateWorkspace,
    )
    from cerberus_bench.reflex.model.graph.records import (
        Edge,
        Node,
        PropertyValue,
        node_key_of,
    )
    from cerberus_bench.reflex.model.graph.snapshot import GraphSnapshot

    bench_root = Path(__file__).resolve().parents[1]
    script = "\n".join(
        [
            "import sys",
            "sys.modules['ocg'] = None",
            "from cerberus_bench.reflex.adapters.evaluation import DefaultWorkspaceFactory, RelateWorkspace",
            "from cerberus_bench.reflex.ports.evaluation import UnsupportedEngineError",
            "factory = DefaultWorkspaceFactory()",
            "try:",
            "    factory.open('invalid-engine')",
            "except UnsupportedEngineError:",
            "    pass",
            "else:",
            "    raise AssertionError('expected UnsupportedEngineError')",
            "ws = factory.open('RELATE')",
            "assert isinstance(ws, RelateWorkspace)",
            "ws.close()",
            "print('OK')",
        ]
    )
    proc = subprocess.run(
        [sys.executable, "-c", script],
        cwd=bench_root,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout.strip().endswith("OK")

    factory: WorkspaceFactory = DefaultWorkspaceFactory()
    labels = frozenset({"Function"})
    n1_props: dict[str, PropertyValue] = {"name": "a", "path": "x.py", "line_number": 1, "occurrence_index": 0}
    n2_props: dict[str, PropertyValue] = {"name": "b", "path": "x.py", "line_number": 2, "occurrence_index": 0}
    k1 = node_key_of(labels, n1_props)
    k2 = node_key_of(labels, n2_props)
    snap = GraphSnapshot(
        nodes={k1: Node(labels, n1_props), k2: Node(labels, n2_props)},
        edges={("CALLS", k1, k2, 0): Edge("CALLS", k1, k2, {"line_number": 3})},
        base_revision=None,
    )
    for engine_name, expected_cls in (("relate", RelateWorkspace), ("ocg", OcgWorkspace)):
        ws = factory.open(engine_name)
        try:
            assert isinstance(ws, expected_cls)
            ws.seed(snap)
            out = ws.snapshot()
            assert isinstance(out, GraphSnapshot)
            assert len(out.nodes) == 2
            assert len(out.edges) == 1
        finally:
            ws.close()

    archiver: SnapshotArchiver = RelateSnapshotArchiver()
    target = tmp_path / "out.rl"
    recovered = archiver.publish_and_read(snap, target)
    assert target.is_file()
    assert len(recovered.nodes) == 2
    with pytest.raises(ValueError, match=r"\.rl"):
        archiver.publish_and_read(snap, tmp_path / "bad.db")


def test_adapters_evaluation_firewall_and_lazy_ocg() -> None:
    adapter_dir = (
        Path(__file__).resolve().parents[1]
        / "cerberus_bench"
        / "reflex"
        / "adapters"
        / "evaluation"
    )
    assert adapter_dir.is_dir()
    forbidden = (
        "cerberus_bench.reflex.app",
        "cerberus_bench.reflex.cli",
        "cerberus_bench.reflex.publish",
    )
    for path in sorted(adapter_dir.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert not any(
                        alias.name == p or alias.name.startswith(p + ".") for p in forbidden
                    )
                    if alias.name == "ocg":
                        assert path.name == "ocg_workspace.py"
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                assert not any(
                    node.module == p or node.module.startswith(p + ".") for p in forbidden
                )
        # No module-level ocg import anywhere in adapters/evaluation.
        for stmt in tree.body:
            if isinstance(stmt, ast.Import):
                assert all(alias.name != "ocg" for alias in stmt.names)
            elif isinstance(stmt, ast.ImportFrom) and stmt.module == "ocg":
                raise AssertionError(f"{path.name} imports ocg at module scope")


def test_app_evaluation_firewall() -> None:
    app_dir = (
        Path(__file__).resolve().parents[1]
        / "cerberus_bench"
        / "reflex"
        / "app"
        / "evaluation"
    )
    assert app_dir.is_dir()
    forbidden = (
        "cerberus_bench.reflex.adapters",
        "cerberus_bench.reflex.cli",
        "cerberus_bench.reflex.publish",
        "ocg",
        "relate",
    )
    for path in sorted(app_dir.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                mods = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                mods = [node.module]
            elif isinstance(node, ast.ImportFrom) and node.level >= 2 and node.module:
                mods = [node.module]
            else:
                continue
            for mod in mods:
                assert not any(mod == p or mod.startswith(p + ".") for p in forbidden), (
                    f"{path.name} imports forbidden module {mod!r}"
                )
                assert not mod.startswith("adapters"), f"{path.name} crosses into adapters via {mod!r}"


def test_run_probe_child_validates_operation_before_opening_workspace(tmp_path: Path) -> None:
    import pickle

    from cerberus_bench.reflex.app.evaluation import run_probe_child
    from cerberus_bench.reflex.model.graph.snapshot import GraphSnapshot

    class ExplodingFactory:
        def open(self, engine: str, config: object = None) -> Workspace:
            raise AssertionError(f"factory.open should not run before operation check (got {engine!r})")

    in_path = tmp_path / "in.pkl"
    out_path = tmp_path / "out.pkl"
    in_path.write_bytes(
        pickle.dumps(
            {
                "operation": "delete",
                "engine": "relate",
                "view": GraphSnapshot(nodes={}, edges={}, base_revision=None),
            }
        )
    )
    run_probe_child(ExplodingFactory(), in_path, out_path)
    report = pickle.loads(out_path.read_bytes())
    assert "unknown memory probe operation" in str(report["memory_probe_error"])


def test_app_evaluation_rejects_missing_publication_ports(tmp_path: Path) -> None:
    from cerberus_bench.reflex.adapters.evaluation import DefaultWorkspaceFactory
    from cerberus_bench.reflex.app.evaluation import (
        ComparisonInputs,
        compare_rebuilds,
        evaluate_write_segment,
    )
    from cerberus_bench.reflex.model.graph.snapshot import GraphSnapshot
    from cerberus_bench.reflex.model.scip.index import ScipIndex

    with pytest.raises(ValueError, match="archiver"):
        evaluate_write_segment(
            GraphSnapshot(nodes={}, edges={}, base_revision=None),
            "seg",
            "RETURN 0 AS n",
            {},
            engines=("relate",),
            directory=tmp_path,
            factory=DefaultWorkspaceFactory(),
        )

    scip = tmp_path / "index.scip"
    scip.write_bytes(b"")
    lsp = tmp_path / "lsp.json"
    lsp.write_text('{"functions": {}}', encoding="utf-8")
    inputs = ComparisonInputs(
        root=tmp_path,
        manifest=(),
        scip=scip,
        lsp_script=lsp,
        base=tmp_path / "base.rl",
        index=ScipIndex(),
    )
    with pytest.raises(ValueError, match="graph_store"):
        compare_rebuilds(inputs, publish_first=True)


def _with_tests_on_pythonpath(monkeypatch: pytest.MonkeyPatch) -> None:
    import os

    tests_dir = str(Path(__file__).resolve().parent)
    existing = os.environ.get("PYTHONPATH")
    monkeypatch.setenv(
        "PYTHONPATH",
        f"{tests_dir}{os.pathsep}{existing}" if existing else tests_dir,
    )


def test_measure_isolated_surfaces_child_exit_and_stderr(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from cerberus_bench.reflex.app.evaluation import measure_isolated
    from cerberus_bench.reflex.model.graph.snapshot import GraphSnapshot

    _with_tests_on_pythonpath(monkeypatch)
    monkeypatch.setenv("MIMALLOC_VERBOSE", "0")
    monkeypatch.setenv("REFLEX_TEST_PROBE_MODE", "fail")
    payload: dict[str, object] = {
        "operation": "read",
        "engine": "relate",
        "view": GraphSnapshot(nodes={}, edges={}, base_revision=None),
        "families": (),
    }
    with pytest.raises(RuntimeError) as exc_info:
        measure_isolated(
            payload,
            timeout_seconds=10.0,
            child_module="support.memory_probe_fault_child",
        )
    message = str(exc_info.value)
    assert "memory probe exited 2:" in message
    assert "child-probe-failure-sentinel" in message


@pytest.mark.slow
def test_measure_isolated_enforces_timeout_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import subprocess

    from cerberus_bench.reflex.app.evaluation import measure_isolated
    from cerberus_bench.reflex.model.graph.snapshot import GraphSnapshot

    _with_tests_on_pythonpath(monkeypatch)
    monkeypatch.setenv("REFLEX_TEST_PROBE_MODE", "sleep")
    payload: dict[str, object] = {
        "operation": "read",
        "engine": "relate",
        "view": GraphSnapshot(nodes={}, edges={}, base_revision=None),
        "families": (),
    }
    with pytest.raises(subprocess.TimeoutExpired):
        measure_isolated(
            payload,
            timeout_seconds=0.2,
            child_module="support.memory_probe_fault_child",
        )
