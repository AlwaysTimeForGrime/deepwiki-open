"""Run bench typing probes with the same Pyrefly configuration as the suite."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from textwrap import dedent


_BENCH = Path(__file__).resolve().parents[2]


def check_typing(
    tmp_path: Path, control: str, rejected: tuple[tuple[str, str], ...]
) -> None:
    checker = shutil.which("pyrefly", path=str(Path(sys.executable).parent))
    assert checker is not None, "Run the typing probes with the bench dev dependencies"
    probe = tmp_path / "probe.py"
    control = dedent(control).strip() + "\n"
    command = [
        checker,
        "check",
        "--threads",
        "1",
        "--config",
        str(_BENCH / "pyrefly.toml"),
        "--output-format",
        "json",
        str(probe),
    ]
    probe.write_text(control, encoding="utf-8")
    passed = subprocess.run(command, cwd=_BENCH, capture_output=True, text=True, check=False)
    assert passed.returncode == 0, passed.stdout + passed.stderr

    probe.write_text(
        control + "".join(f"{line}\n" for line, _ in rejected), encoding="utf-8"
    )
    failed = subprocess.run(command, cwd=_BENCH, capture_output=True, text=True, check=False)
    assert failed.returncode == 1, failed.stdout + failed.stderr
    diagnostics = json.loads(failed.stdout)["errors"]
    assert {
        (Path(diagnostic["path"]).name, diagnostic["line"], diagnostic["name"])
        for diagnostic in diagnostics
        if diagnostic["severity"] == "error"
    } == {
        (probe.name, len(control.splitlines()) + index, code)
        for index, (_, code) in enumerate(rejected, start=1)
    }
