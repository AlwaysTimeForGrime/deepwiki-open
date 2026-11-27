from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COPY_ITEMS = (
    ".pre-commit-config.yaml",
    ".github/workflows/docs-hygiene.yml",
    "AGENTS.md",
    "docs",
    "scripts/check_agents_md_size.py",
    "scripts/check_generated_docs.py",
    "scripts/generate_llms_txt.py",
    "bench",
)
PYTHON = sys.executable


def _copy_repo(source: Path, destination: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    for item in COPY_ITEMS:
        src = source / item
        dst = destination / item
        if not src.exists():
            raise RuntimeError(f"measurement input missing: {src}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
        else:
            shutil.copy2(src, dst)
    subprocess.run(["git", "init", "--quiet"], cwd=destination, check=True, capture_output=True)
    subprocess.run(["git", "add", "-A"], cwd=destination, check=True, capture_output=True)


def _replace_once(path: Path, old: str, new: str) -> None:
    text = path.read_text(encoding="utf-8")
    count = text.count(old)
    if count != 1:
        raise RuntimeError(f"expected one mutation anchor in {path}, found {count}: {old!r}")
    path.write_text(text.replace(old, new, 1), encoding="utf-8", newline="\n")


def _env(repo: Path) -> dict[str, str]:
    env = os.environ.copy()
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(repo / "bench"), env.get("PYTHONPATH", "")]))
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _run_tests(repo: Path) -> tuple[int, str, float]:
    start = time.monotonic()
    proc = subprocess.run(
        [PYTHON, "-m", "pytest", "bench/tests/test_docs_hygiene.py", "-q"],
        cwd=repo,
        env=_env(repo),
        capture_output=True,
        text=True,
        timeout=120,
    )
    return proc.returncode, proc.stdout + proc.stderr, time.monotonic() - start


def _regenerate(repo: Path) -> None:
    proc = subprocess.run(
        [PYTHON, str(repo / "scripts/generate_llms_txt.py"), "--repo", str(repo)],
        cwd=repo,
        env=_env(repo),
        capture_output=True,
        text=True,
        timeout=30,
    )
    if proc.returncode:
        raise RuntimeError(f"mutant setup could not regenerate docs:\n{proc.stdout}\n{proc.stderr}")


def _mutate_stale_llms(repo: Path) -> None:
    path = repo / "docs/llms.txt"
    path.write_text(path.read_text(encoding="utf-8") + "\n<!-- deliberately stale -->\n", encoding="utf-8")


def _mutate_unindexed_new_page(repo: Path) -> None:
    (repo / "docs/agent-patch-failure-modes.md").write_text(
        "# Agent Patch Failure Modes\n\nA deliberately added page not present in generated catalogs.\n",
        encoding="utf-8",
    )


def _mutate_omitted_source_page(repo: Path) -> None:
    generator = repo / "scripts/generate_llms_txt.py"
    anchor = "        # Exclude archive/, bench-results/ (which has its own generated catalog), and generated files\n"
    _replace_once(
        generator,
        anchor,
        "        if rel == \"ADR/0002-documentation-hygiene.md\":\n            continue\n" + anchor,
    )
    _regenerate(repo)


def _mutate_stale_check_disabled(repo: Path) -> None:
    generator = repo / "scripts/generate_llms_txt.py"
    _replace_once(generator, "    if check:\n        return True\n", "    if check:\n        return False\n")
    _mutate_stale_llms(repo)


def _mutate_root_cap_disabled(repo: Path) -> None:
    checker = repo / "scripts/check_agents_md_size.py"
    _replace_once(checker, "        if size > cap:\n", "        if False and size > cap:\n")
    (repo / "AGENTS.md").write_text("x" * 12_101, encoding="utf-8")


def _mutate_chain_cap_disabled(repo: Path) -> None:
    checker = repo / "scripts/check_agents_md_size.py"
    _replace_once(
        checker,
        "        if len(chain) > 1 and chain_sum > CHAIN_MAX_CHARS:\n",
        "        if False and len(chain) > 1 and chain_sum > CHAIN_MAX_CHARS:\n",
    )
    (repo / "AGENTS.md").write_text("r" * 12_000, encoding="utf-8")
    (repo / "docs/AGENTS.md").write_text("d" * 18_601, encoding="utf-8")
    _regenerate(repo)


def _mutate_precommit_hook_removed(repo: Path) -> None:
    path = repo / ".pre-commit-config.yaml"
    text = path.read_text(encoding="utf-8")
    start = text.find("      - id: generated-docs\n")
    end_marker = "        pass_filenames: false\n"
    end_start = text.find(end_marker, start)
    if start < 0 or end_start < 0:
        raise RuntimeError("generated-docs hook mutation anchors missing")
    path.write_text(text[:start] + text[end_start + len(end_marker):], encoding="utf-8")


def _mutate_ci_guards_removed(repo: Path) -> None:
    path = repo / ".github/workflows/docs-hygiene.yml"
    text = path.read_text(encoding="utf-8")
    start = text.find("      - name: Check AGENTS.md size caps\n")
    end_marker = "          python scripts/check_generated_docs.py --strict\n"
    end_start = text.find(end_marker, start)
    if start < 0 or end_start < 0:
        raise RuntimeError("CI guard mutation anchors missing")
    path.write_text(text[:start] + text[end_start + len(end_marker):], encoding="utf-8")


def _mutate_strict_fail_open(repo: Path) -> None:
    checker = repo / "scripts/check_generated_docs.py"
    _replace_once(checker, "if args.strict or os.environ.get(\"CI\"):", "if False:")


MUTANTS: tuple[tuple[str, Callable[[Path], None]], ...] = (
    ("stale_generated_output", _mutate_stale_llms),
    ("new_page_not_reindexed", _mutate_unindexed_new_page),
    ("source_page_omitted_then_regenerated", _mutate_omitted_source_page),
    ("stale_check_silenced", _mutate_stale_check_disabled),
    ("root_agents_cap_disabled", _mutate_root_cap_disabled),
    ("agents_chain_cap_disabled", _mutate_chain_cap_disabled),
    ("precommit_docs_hook_removed", _mutate_precommit_hook_removed),
    ("ci_docs_guards_removed", _mutate_ci_guards_removed),
    ("strict_check_fails_open", _mutate_strict_fail_open),
)


def main() -> int:
    overall_start = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="adr002-guardrail-mutations-") as temp:
        work = Path(temp)
        baseline = work / "baseline"
        _copy_repo(ROOT, baseline)
        rc, output, clean_seconds = _run_tests(baseline)
        if rc:
            print("CONTROL clean_repository=FAIL")
            print(output[-3000:])
            return 2
        print(f"CONTROL clean_repository=PASS seconds={clean_seconds:.2f}")

        survivors: list[str] = []
        for name, mutate in MUTANTS:
            case = work / name
            _copy_repo(baseline, case)
            mutate(case)
            code, output, _ = _run_tests(case)
            killed = code != 0
            print(f"CASE {name}={'CAUGHT' if killed else 'SURVIVED'}")
            if not killed:
                survivors.append(name)
                tail = output.strip().splitlines()[-4:]
                if tail:
                    print("  output: " + " | ".join(tail))

        killed_count = len(MUTANTS) - len(survivors)
        score = 100.0 * killed_count / len(MUTANTS)
        elapsed = time.monotonic() - overall_start
        print(f"METRIC mutation_score_pct={score:.2f}")
        print(f"METRIC mutants_killed={killed_count}")
        print(f"METRIC mutants_total={len(MUTANTS)}")
        print(f"METRIC false_accepts={len(survivors)}")
        print(f"METRIC measurement_seconds={elapsed:.2f}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
