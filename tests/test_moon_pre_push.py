from __future__ import annotations

import io
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import moon_pre_push


def test_build_command_targets_unit_tier() -> None:
    assert moon_pre_push.build_command() == ["moon", "run", ":test-unit"]


def test_main_drains_stdin_and_ignores_push_args() -> None:
    stdin = io.StringIO("refs/heads/main abc refs/heads/main def\n")
    calls: list[list[str]] = []

    def fake_run(command: list[str], check: bool = False) -> subprocess.CompletedProcess:
        calls.append(command)
        return subprocess.CompletedProcess(command, 0)

    assert moon_pre_push.main(argv=["origin", "url"], stdin=stdin, run=fake_run) == 0
    assert calls == [["moon", "run", ":test-unit"]]
    assert stdin.read() == ""


def test_main_propagates_failure() -> None:
    stdin = io.StringIO("")

    def fake_run(command: list[str], check: bool = False) -> subprocess.CompletedProcess:
        return subprocess.CompletedProcess(command, 2)

    assert moon_pre_push.main(stdin=stdin, run=fake_run) == 2


def test_main_reports_missing_moon(capsys) -> None:
    def fake_run(command: list[str], check: bool = False) -> subprocess.CompletedProcess:
        raise FileNotFoundError("moon")

    assert moon_pre_push.main(stdin=io.StringIO(""), run=fake_run) == 1
    assert "moon" in capsys.readouterr().err
