from __future__ import annotations

import importlib.util
import re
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


def _is_superseded_doc(path: Path) -> bool:
    """Match the generator's superseded/deprecated and llms opt-out rules."""
    text = path.read_text(encoding="utf-8-sig")
    front = re.match(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", text, re.DOTALL)
    if front:
        for line in front.group(1).splitlines():
            if ":" not in line or line.lstrip().startswith("#"):
                continue
            key, value = line.split(":", 1)
            key = key.strip().lower()
            value = value.strip().strip("'\"")
            if key == "llms" and value.lower() in {"false", "no", "off", "exclude"}:
                return True
            if key == "superseded_by" and value:
                return True
            if key == "status" and value.lower().startswith(("superseded", "deprecated")):
                return True
    for pattern in (
        r"^\s*(?:>\s*)?(?:[-*]\s*)?\*\*Status:\*\*\s*(.+?)\s*$",
        r"^\s*(?:>\s*)?(?:[-*]\s*)?Status:\s*(.+?)\s*$",
    ):
        match = re.search(pattern, text, re.IGNORECASE | re.MULTILINE)
        if match and match.group(1).strip().lower().startswith(
            ("superseded", "deprecated")
        ):
            return True
    return False


def expected_docs_pages(docs_dir: Path) -> list[str]:
    """Walk the public documentation tree independently of the generator."""
    pages: list[str] = []
    for path in sorted(docs_dir.rglob("*.md")):
        if not path.is_file():
            continue
        rel = path.relative_to(docs_dir)
        if rel.parts[0] in {"archive", "bench-results", "scratchpad"}:
            continue
        if rel.as_posix() == "ADR/adr-template-full.myst.md":
            continue
        if _is_superseded_doc(path):
            continue
        pages.append(rel.as_posix())
    return sorted(pages)


def test_every_docs_page_is_indexed() -> None:
    """Every eligible docs page must appear in llms.txt."""
    docs_dir = REPO_ROOT / "docs"
    llms_txt = (docs_dir / "llms.txt").read_text(encoding="utf-8")

    for rel in expected_docs_pages(docs_dir):
        assert f"]({rel})" in llms_txt, f"{rel} is missing from docs/llms.txt"

    required_page = "ADR/0002-documentation-hygiene.myst.md"
    assert (docs_dir / required_page).is_file()
    assert required_page in llms_txt, f"Required page {required_page} is missing from docs/llms.txt"
    template = "ADR/adr-template-full.myst.md"
    assert f"]({template})" not in llms_txt
    llms_full = (docs_dir / "llms-full.txt").read_text(encoding="utf-8")
    assert f"<!-- source: docs/{template} -->" not in llms_full


def test_every_indexed_link_resolves() -> None:
    """Every link in llms.txt must point to a real file in docs/."""
    docs_dir = REPO_ROOT / "docs"
    llms_txt = (docs_dir / "llms.txt").read_text(encoding="utf-8")

    link_pattern = re.compile(r"\[.*?\]\((.*?)\)")
    for target in link_pattern.findall(llms_txt):
        target_path = docs_dir / target
        assert target_path.exists(), f"Target {target} in llms.txt does not exist on disk"


def test_archive_and_scratchpad_are_excluded(tmp_path: Path) -> None:
    generator = load_script("generate_llms_txt")
    docs_dir = tmp_path / "docs"
    archive = docs_dir / "archive" / "nested"
    archive.mkdir(parents=True)
    (archive / "old.md").write_text("# Archived page\n", encoding="utf-8")
    scratchpad = docs_dir / "scratchpad" / "nested"
    scratchpad.mkdir(parents=True)
    (scratchpad / "draft.md").write_text("# Scratchpad page\n", encoding="utf-8")
    (docs_dir / "current.md").write_text("# Current page\n", encoding="utf-8")

    assert generator.main(["--repo", str(tmp_path)]) == 0
    index = (docs_dir / "llms.txt").read_text(encoding="utf-8")
    full = (docs_dir / "llms-full.txt").read_text(encoding="utf-8")
    assert "](current.md)" in index
    assert "<!-- source: docs/current.md -->" in full
    assert "](archive/nested/old.md)" not in index
    assert "<!-- source: docs/archive/nested/old.md -->" not in full
    assert "](scratchpad/nested/draft.md)" not in index
    assert "<!-- source: docs/scratchpad/nested/draft.md -->" not in full


def test_superseded_pages_are_excluded(tmp_path: Path) -> None:
    """Superseded, deprecated, and llms-opted-out pages stay out of both files."""
    generator = load_script("generate_llms_txt")
    docs_dir = tmp_path / "docs"
    adr_dir = docs_dir / "ADR"
    adr_dir.mkdir(parents=True)
    (docs_dir / "current.md").write_text("# Current page\n", encoding="utf-8")
    (adr_dir / "frontmatter.myst.md").write_text(
        "---\nstatus: superseded by ADR-0002\n---\n\n# Old page\n", encoding="utf-8"
    )
    (adr_dir / "body.myst.md").write_text(
        "# Old body\n\n**Status:** Superseded by ADR-0002\n", encoding="utf-8"
    )
    (adr_dir / "flag.myst.md").write_text(
        "---\nllms: false\n---\n\n# Hidden page\n", encoding="utf-8"
    )
    (adr_dir / "deprecated.myst.md").write_text(
        "# Deprecated\n\n- **Status:** Deprecated\n", encoding="utf-8"
    )

    assert generator.main(["--repo", str(tmp_path)]) == 0
    index = (docs_dir / "llms.txt").read_text(encoding="utf-8")
    full = (docs_dir / "llms-full.txt").read_text(encoding="utf-8")

    assert "](current.md)" in index
    for rel in (
        "ADR/frontmatter.myst.md",
        "ADR/body.myst.md",
        "ADR/flag.myst.md",
        "ADR/deprecated.myst.md",
    ):
        assert f"]({rel})" not in index
        assert f"<!-- source: docs/{rel} -->" not in full


def test_iter_docs_uses_platform_independent_path_order(tmp_path: Path) -> None:
    generator = load_script("generate_llms_txt")
    docs_dir = tmp_path / "docs"
    docs_dir.mkdir()
    (docs_dir / "a.md").write_text("# Lowercase page\n", encoding="utf-8")
    (docs_dir / "B.md").write_text("# Uppercase page\n", encoding="utf-8")

    pages = generator.iter_docs(docs_dir)

    assert [page.rel_path for page in pages] == ["B.md", "a.md"]


def test_llms_full_contains_every_page() -> None:
    """Each full-reference source marker must be followed by that page's body."""
    docs_dir = REPO_ROOT / "docs"
    llms_full = (docs_dir / "llms-full.txt").read_text(encoding="utf-8")
    _, *sections = re.split(r"^<!-- source: docs/(.+?) -->$", llms_full, flags=re.MULTILINE)
    bodies = dict(zip(sections[::2], sections[1::2], strict=True))

    for rel in expected_docs_pages(docs_dir):
        assert rel in bodies, f"Source marker for {rel} missing from docs/llms-full.txt"
        expected = (docs_dir / rel).read_text(encoding="utf-8-sig").strip()
        assert bodies[rel].strip() == expected, f"Body for {rel} differs in docs/llms-full.txt"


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


def test_agents_chain_cap_includes_intermediate_ancestor(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    checker = load_script("check_agents_md_size")
    sizes = {"AGENTS.md": 10_000, "area/AGENTS.md": 11_000, "area/nested/AGENTS.md": 10_000}
    for rel, size in sizes.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x" * size, encoding="utf-8")
    monkeypatch.setattr(checker, "tracked_agents_files", lambda _repo: list(sizes))

    assert checker.check(tmp_path) == [
        "AGENTS.md + area/AGENTS.md + area/nested/AGENTS.md: 31,000 chars > 30,600 chain cap"
    ]


def test_docs_guards_are_wired_into_precommit_and_ci() -> None:
    precommit = (REPO_ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    workflow = (REPO_ROOT / ".github" / "workflows" / "docs-hygiene.yml").read_text(encoding="utf-8")
    azure = (REPO_ROOT / "azure-pipelines.yml").read_text(encoding="utf-8")
    root_moon = (REPO_ROOT / "moon.yml").read_text(encoding="utf-8")
    docs_moon = (REPO_ROOT / "docs" / "moon.yml").read_text(encoding="utf-8")

    assert "id: generated-docs" in precommit
    assert "entry: python scripts/check_generated_docs.py" in precommit
    for pipeline in (workflow, azure):
        assert "npm ci --no-audit --no-fund" in pipeline
        assert "moon run root:docs" in pipeline
    assert r"node_modules\.bin" in azure
    assert "$GITHUB_WORKSPACE/node_modules/.bin" in workflow
    assert "docs:check" in root_moon
    assert "check-agents-size:" in docs_moon
    assert "check-generated:" in docs_moon
    assert "mystmd@1.15.0" in docs_moon
    assert "test-hygiene:" in docs_moon


def test_docs_guards_run_on_pull_requests() -> None:
    workflow = (REPO_ROOT / ".github" / "workflows" / "docs-hygiene.yml").read_text(encoding="utf-8")
    # Match the workflow's block-style `on:` mapping, not mentions in jobs or comments.
    trigger_block = re.search(r"^on:[ \t]*(?:#[^\n]*)?\n((?:[ \t]+[^\n]*\n|\n)*)", workflow, re.MULTILINE)
    assert trigger_block, "Documentation hygiene workflow is missing its on: mapping"
    assert re.search(r"^  pull_request:", trigger_block[1], re.MULTILINE), (
        "Documentation hygiene workflow must run on pull requests"
    )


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


def test_find_bench_python_prefers_workspace_venv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    checker = load_script("check_generated_docs")
    workspace = tmp_path / ".venv" / "Scripts" / "python.exe"
    legacy = tmp_path / "api" / ".venv" / "Scripts" / "python.exe"
    for interpreter in (workspace, legacy):
        interpreter.parent.mkdir(parents=True)
        interpreter.touch()
    monkeypatch.setattr(checker, "python_can_import_bench", lambda _python, _repo: True)

    assert checker.find_bench_python(tmp_path) == workspace

@pytest.mark.parametrize(
    "relative",
    [
        Path("bench.venv/Scripts/python.exe"),
        Path("bench.venv/bin/python"),
        Path("bench/.venv/Scripts/python.exe"),
        Path("bench/.venv/bin/python"),
    ],
)
def test_find_bench_python_finds_bench_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, relative: Path,
) -> None:
    checker = load_script("check_generated_docs")
    interpreter = tmp_path / relative
    interpreter.parent.mkdir(parents=True)
    interpreter.touch()
    monkeypatch.setattr(checker, "python_can_import_bench", lambda _python, _repo: True)

    assert checker.find_bench_python(tmp_path) == interpreter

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
