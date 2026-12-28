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
