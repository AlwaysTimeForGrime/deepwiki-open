import os
import shutil
import subprocess
import sys
from pathlib import Path


def test_installed_cli_entrypoint_reports_version():
    env = os.environ.copy()
    env["PATH"] = str(Path(sys.executable).parent) + os.pathsep + env.get("PATH", "")
    executable = shutil.which("deepwiki-bench", path=env["PATH"])
    assert executable is not None

    result = subprocess.run(
        [executable, "--version"],
        capture_output=True,
        text=True,
        check=False,
        env=env,
    )

    assert result.returncode == 0
    assert "deepwiki-bench" in result.stdout
    assert result.stderr == ""


def test_legacy_module_entrypoint_reports_version():
    result = subprocess.run(
        [sys.executable, "-m", "deepwiki_bench.cli", "--version"],
        capture_output=True,
        text=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert "deepwiki-bench" in result.stdout
