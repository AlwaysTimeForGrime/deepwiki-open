"""Contract, manifest validation, and isolation tests for ``ports.analyzers``."""

from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path

import pytest

from cerberus_bench.reflex.model.evidence import manifest_fingerprint
from cerberus_bench.reflex.ports.analyzers import SourceSnapshot


def test_from_paths_normalizes_validates_and_derives_include_tests(tmp_path: Path) -> None:
    sub = tmp_path / "pkg"
    sub.mkdir()
    mod = sub / "sub.py"
    mod.write_text("x = 1\n", encoding="utf-8")
    test_mod = sub / "test_mod.py"
    test_mod.write_text("def test_x(): pass\n", encoding="utf-8")

    snap = SourceSnapshot.from_paths("proj", [("pkg\\sub.py", mod)])
    assert [entry["path"] for entry in snap.manifest] == ["pkg/sub.py"]
    assert snap.include_tests is False
    assert snap.source_fingerprint == manifest_fingerprint(snap.manifest)

    derived = SourceSnapshot.from_paths("proj", [("pkg\\test_mod.py", test_mod)])
    assert derived.include_tests is True

    explicit_false = SourceSnapshot.from_paths(
        "proj", [("pkg/test_mod.py", test_mod)], include_tests=False
    )
    assert explicit_false.include_tests is False

    for bad in ("", "/abs.py", "../escape.py", "a/../escape.py"):
        with pytest.raises(ValueError, match="relative"):
            SourceSnapshot.from_paths("proj", [(bad, mod)])

    with pytest.raises(ValueError, match="duplicate"):
        SourceSnapshot.from_paths("proj", [("a\\b.py", mod), ("a/b.py", mod)])


def test_from_root_skips_excluded_dirs_and_matches_manifest_entries(tmp_path: Path) -> None:
    for folder in (".venv", "__pycache__", "_build", "data", "pkg"):
        (tmp_path / folder).mkdir()
    (tmp_path / ".venv" / "a.py").write_text("a = 1\n", encoding="utf-8")
    (tmp_path / "__pycache__" / "b.py").write_text("b = 1\n", encoding="utf-8")
    (tmp_path / "_build" / "c.py").write_text("c = 1\n", encoding="utf-8")
    (tmp_path / "data" / "d.py").write_text("d = 1\n", encoding="utf-8")
    (tmp_path / "test_skip.py").write_text("def test_skip(): pass\n", encoding="utf-8")
    keep = tmp_path / "pkg" / "keep.py"
    keep.write_text("keep = 1\n", encoding="utf-8")

    snap = SourceSnapshot.from_root(tmp_path, project="proj")
    assert [entry["path"] for entry in snap.manifest] == ["pkg/keep.py"]
    assert snap.include_tests is False
    assert snap.file_selection_policy == "root-relative-python"
    assert snap.source_fingerprint == manifest_fingerprint(snap.manifest)


def test_ports_analyzers_imports_only_model_evidence_and_stdlib() -> None:
    port_dir = (
        Path(__file__).resolve().parents[1]
        / "cerberus_bench"
        / "reflex"
        / "ports"
        / "analyzers"
    )
    forbidden = (
        "cerberus_bench.reflex.ports.graph",
        "cerberus_bench.reflex.helpers",
        "cerberus_bench.reflex.app",
        "cerberus_bench.reflex.adapters",
        "treeloom",
    )
    for path in sorted(port_dir.glob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                if node.level > 0:
                    if node.level >= 3 and node.module and not node.module.startswith("model.evidence"):
                        raise AssertionError(f"{path.name} crosses layer via relative import: {node.module!r}")
                    continue
                modules = [node.module] if node.module else []
            else:
                continue
            for mod in modules:
                if any(mod == prefix or mod.startswith(prefix + ".") for prefix in forbidden):
                    raise AssertionError(f"{path.name} imports forbidden module {mod!r}")


def test_offline_replay_with_treeloom_blocked_and_capture_raises_import_error() -> None:
    bench_root = Path(__file__).resolve().parents[1]
    fixture_dir = Path(__file__).resolve().parent / "fixtures" / "reflex_analyzer"
    golden = json.loads((fixture_dir / "golden_replay.json").read_text(encoding="utf-8"))
    script = "\n".join(
        [
            "import json, sys",
            "from pathlib import Path",
            "sys.modules['treeloom'] = None",
            "from cerberus_bench.reflex.adapters.analyzers.treeloom import TreeloomAdapter",
            "from cerberus_bench.reflex.model.evidence import AnalyzerArtifact",
            "from cerberus_bench.reflex.ports.analyzers import AnalyzerRequest, SourceSnapshot",
            "assert sys.modules.get('treeloom') is None",
            f"fixture_dir = Path({str(fixture_dir)!r})",
            "golden = json.loads((fixture_dir / 'golden_replay.json').read_text(encoding='utf-8'))",
            "snap = SourceSnapshot.from_root(fixture_dir, project='reflex-analyzer-fixture')",
            "assert snap.source_fingerprint == golden['source_fingerprint']",
            "artifact = AnalyzerArtifact.from_dict(golden['artifact'])",
            "batch = TreeloomAdapter().normalize(artifact, snap)",
            "assert [c.id for c in batch.claims] == golden['claim_ids']",
            "try:",
            "    TreeloomAdapter().capture(AnalyzerRequest(snapshot=snap, capabilities=('call-candidates',)))",
            "except ImportError:",
            "    pass",
            "else:",
            "    raise AssertionError('expected ImportError when treeloom is blocked')",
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
    assert golden["claim_ids"]
