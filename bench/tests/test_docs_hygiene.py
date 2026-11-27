from __future__ import annotations

import importlib.util
import subprocess
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]


def load_script(name: str) -> ModuleType:
    spec = importlib.util.spec_from_file_location(name, REPO_ROOT / "scripts" / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(f"Cannot load repository script: {name}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def test_every_docs_page_is_indexed() -> None:
    """Every non-archived docs page must appear in llms.txt."""
    iter_docs = load_script("generate_llms_txt").iter_docs

    docs_dir = REPO_ROOT / "docs"
    pages = iter_docs(docs_dir)
    llms_txt = (docs_dir / "llms.txt").read_text(encoding="utf-8")

    for p in pages:
        assert p.rel_path in llms_txt, f"{p.rel_path} is missing from docs/llms.txt"

    required_page = "ADR/0002-documentation-hygiene.md"
    assert (docs_dir / required_page).is_file()
    assert required_page in llms_txt, f"Required page {required_page} is missing from docs/llms.txt"


def test_every_indexed_link_resolves() -> None:
    """Every link in llms.txt must point to a real file in docs/."""
    import re

    docs_dir = REPO_ROOT / "docs"
    llms_txt = (docs_dir / "llms.txt").read_text(encoding="utf-8")

    link_pattern = re.compile(r"\[.*?\]\((.*?)\)")
    for target in link_pattern.findall(llms_txt):
        target_path = docs_dir / target
        assert target_path.exists(), f"Target {target} in llms.txt does not exist on disk"


def test_llms_full_contains_every_page() -> None:
    """Every non-archived docs page must appear in llms-full.txt."""
    iter_docs = load_script("generate_llms_txt").iter_docs

    docs_dir = REPO_ROOT / "docs"
    pages = iter_docs(docs_dir)
    llms_full = (docs_dir / "llms-full.txt").read_text(encoding="utf-8")

    for p in pages:
        marker = f"<!-- source: docs/{p.rel_path} -->"
        assert marker in llms_full, f"Marker {marker} missing from llms-full.txt"


def test_agents_root_and_chain_caps() -> None:
    """Current AGENTS.md files must satisfy size caps."""
    check = load_script("check_agents_md_size").check
    violations = check(REPO_ROOT)
    assert violations == [], f"AGENTS.md cap violations: {violations}"


def test_root_agents_cap_is_enforced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    checker = load_script("check_agents_md_size")
    (tmp_path / "AGENTS.md").write_text("x" * 12_101, encoding="utf-8")
    monkeypatch.setattr(checker, "tracked_agents_files", lambda _repo: ["AGENTS.md"])

    assert any("AGENTS.md" in violation for violation in checker.check(tmp_path))


def test_agents_chain_cap_is_enforced(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    checker = load_script("check_agents_md_size")
    (tmp_path / "AGENTS.md").write_text("x" * 12_000, encoding="utf-8")
    child = tmp_path / "bench" / "AGENTS.md"
    child.parent.mkdir()
    child.write_text("x" * 19_000, encoding="utf-8")
    monkeypatch.setattr(
        checker, "tracked_agents_files", lambda _repo: ["AGENTS.md", "bench/AGENTS.md"]
    )

    violations = checker.check(tmp_path)
    assert any("chain cap" in violation for violation in violations)


def test_docs_guards_are_wired_into_precommit_and_ci() -> None:
    precommit = (REPO_ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    workflow = (REPO_ROOT / ".github" / "workflows" / "docs-hygiene.yml").read_text(encoding="utf-8")

    assert "id: generated-docs" in precommit
    assert "entry: python scripts/check_generated_docs.py" in precommit
    assert "python scripts/check_agents_md_size.py" in workflow
    assert "python scripts/check_generated_docs.py --strict" in workflow


def test_generated_docs_check_detects_stale_output(tmp_path: Path) -> None:
    checker = load_script("generate_llms_txt")
    output = tmp_path / "llms.txt"
    output.write_text("stale", encoding="utf-8")

    assert checker.write_or_check(output, "current", check=True) is True


def test_strict_check_fails_without_bench_interpreter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    checker = load_script("check_generated_docs")
    monkeypatch.setattr(checker, "find_bench_python", lambda _repo: None)
    monkeypatch.delenv("CI", raising=False)

    assert checker.main(["--repo", str(REPO_ROOT), "--strict"]) == 1


def test_generated_docs_check_is_clean() -> None:
    """check_generated_docs.py must exit 0 on clean tree."""
    res = subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "check_generated_docs.py"), "--repo", str(REPO_ROOT)], capture_output=True, text=True)
    assert res.returncode == 0, f"check_generated_docs failed:\n{res.stdout}\n{res.stderr}"


def test_find_bench_python_skips_unusable_venv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An existing API venv without bench imports must not mask a usable interpreter."""
    checker = load_script("check_generated_docs")
    unusable = tmp_path / "api" / ".venv" / "Scripts" / "python.exe"
    unusable.parent.mkdir(parents=True)
    unusable.touch()
    usable = tmp_path / "python.exe"
    usable.touch()
    monkeypatch.setattr(checker.sys, "executable", str(usable))
    attempted: list[str] = []

    def fake_run(command, **kwargs):
        attempted.append(command[0])
        return subprocess.CompletedProcess(command, returncode=1 if command[0] == str(unusable) else 0)

    monkeypatch.setattr(checker.subprocess, "run", fake_run)
    assert checker.find_bench_python(tmp_path) == usable
    assert attempted == [str(unusable), str(usable)]
