from __future__ import annotations

import subprocess
import tempfile
import time
from pathlib import Path
from typing import Callable

import measure as development

ROOT = Path(__file__).resolve().parents[1]


def replace_once(path: Path, old: str, new: str) -> None:
    development._replace_once(path, old, new)


def regenerate(repo: Path) -> None:
    development._regenerate(repo)


def mutate_archive_included(repo: Path) -> None:
    generator = repo / "scripts/generate_llms_txt.py"
    replace_once(
        generator,
        '        if rel.startswith("archive/") or rel.startswith("bench-results/") or rel in ("llms.txt", "llms-full.txt"):\n',
        '        if rel.startswith("bench-results/") or rel in ("llms.txt", "llms-full.txt"):\n',
    )
    regenerate(repo)


def mutate_full_reference_body_omitted(repo: Path) -> None:
    generator = repo / "scripts/generate_llms_txt.py"
    replace_once(generator, '        out.append(p.content.strip())\n', '        out.append("")\n')
    regenerate(repo)


def mutate_pr_trigger_removed(repo: Path) -> None:
    workflow = repo / ".github/workflows/docs-hygiene.yml"
    replace_once(workflow, "  pull_request:\n    branches: [main]\n", "")


def mutate_deep_chain_skips_intermediate(repo: Path) -> None:
    checker = repo / "scripts/check_agents_md_size.py"
    replace_once(
        checker,
        "    for parent in p.parents:\n",
        "    parents = list(p.parents)\n"
        "    if len(parents) > 2:\n"
        "        parents.pop(1)  # Deliberately ignore one intermediate AGENTS.md\n"
        "    for parent in parents:\n",
    )

    # A three-level chain exceeds the aggregate cap, while every file is below
    # its individual cap. The fixed development test only exercises a two-level
    # chain, so this probes depth generalization without altering that suite.
    (repo / "AGENTS.md").write_text("r" * 10_000, encoding="utf-8")
    (repo / "docs/AGENTS.md").write_text("d" * 11_000, encoding="utf-8")
    (repo / "docs/bench-results/AGENTS.md").write_text("b" * 10_000, encoding="utf-8")
    regenerate(repo)


HOLDOUT: tuple[tuple[str, Callable[[Path], None]], ...] = (
    ("archive_pages_reincluded", mutate_archive_included),
    ("full_reference_body_omitted", mutate_full_reference_body_omitted),
    ("pull_request_trigger_removed", mutate_pr_trigger_removed),
    ("deep_agents_chain_skips_intermediate", mutate_deep_chain_skips_intermediate),
)


def add_mutation_files(repo: Path) -> None:
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)


def main() -> int:
    started = time.monotonic()
    killed = 0
    total = len(HOLDOUT)

    with tempfile.TemporaryDirectory(prefix="adr002-heldout-") as temp:
        temp_root = Path(temp)
        baseline = temp_root / "baseline"
        development._copy_repo(ROOT, baseline)
        code, output, _ = development._run_tests(baseline)
        if code:
            print("CONTROL clean_repository=FAIL")
            print(output[-4000:])
            return 1
        print("CONTROL clean_repository=PASS")

        for name, mutate in HOLDOUT:
            case = temp_root / name
            development._copy_repo(baseline, case)
            mutate(case)
            add_mutation_files(case)
            code, output, _ = development._run_tests(case)
            caught = code != 0
            killed += int(caught)
            print(f"CASE {name}={'CAUGHT' if caught else 'SURVIVED'}")
            if not caught and output:
                print(f"  output: {output[-1800:].replace(chr(10), ' | ')}")

    elapsed = time.monotonic() - started
    score = 100.0 * killed / total
    print(f"METRIC holdout_detection_pct={score:.2f}")
    print(f"METRIC holdout_killed={killed}")
    print(f"METRIC holdout_total={total}")
    print(f"METRIC false_accepts={total - killed}")
    print(f"METRIC measurement_seconds={elapsed:.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
