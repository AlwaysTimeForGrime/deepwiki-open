from __future__ import annotations

import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def test_every_docs_page_is_indexed() -> None:
    """Every non-archived docs page must appear in llms.txt."""
    from scripts.generate_llms_txt import iter_docs

    docs_dir = REPO_ROOT / "docs"
    pages = iter_docs(docs_dir)
    llms_txt = (docs_dir / "llms.txt").read_text(encoding="utf-8")

    for p in pages:
        assert p.rel_path in llms_txt, f"{p.rel_path} is missing from docs/llms.txt"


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
    from scripts.generate_llms_txt import iter_docs

    docs_dir = REPO_ROOT / "docs"
    pages = iter_docs(docs_dir)
    llms_full = (docs_dir / "llms-full.txt").read_text(encoding="utf-8")

    for p in pages:
        marker = f"<!-- source: docs/{p.rel_path} -->"
        assert marker in llms_full, f"Marker {marker} missing from llms-full.txt"


def test_agents_root_and_chain_caps() -> None:
    """Current AGENTS.md files must satisfy size caps."""
    from scripts.check_agents_md_size import check

    violations = check(REPO_ROOT)
    assert violations == [], f"AGENTS.md cap violations: {violations}"


def test_generated_docs_check_is_clean() -> None:
    """check_generated_docs.py must exit 0 on clean tree."""
    res = subprocess.run([sys.executable, str(REPO_ROOT / "scripts" / "check_generated_docs.py"), "--repo", str(REPO_ROOT)], capture_output=True, text=True)
    assert res.returncode == 0, f"check_generated_docs failed:\n{res.stdout}\n{res.stderr}"
