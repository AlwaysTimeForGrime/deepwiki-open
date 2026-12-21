import os
import shutil
import subprocess
import sys
from pathlib import Path


def test_installed_cli_entrypoint_reports_version() -> None:
    env = os.environ.copy()
    for key in [k for k in env if k.startswith("MIMALLOC_")]:
        del env[key]
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    executable = shutil.which("cerberus-bench", path=env["PATH"])
    assert executable is not None

    result = subprocess.run(
        [executable, "--version"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )

    assert result.returncode == 0
    assert "cerberus-bench" in result.stdout
    assert result.stderr == ""


def test_legacy_module_entrypoint_reports_version() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "cerberus_bench.cli", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "cerberus-bench" in result.stdout
