import json
from pathlib import Path

import click
import pytest
from cerberus_bench_cli.cli import cli, main


def _fixture(tmp_path: Path) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "lib.rs").write_text("/// Alpha.\nfn alpha() {}\n", encoding="utf-8")
    questions = tmp_path / "questions.json"
    questions.write_text(
        json.dumps(
            [
                {
                    "query": "where is alpha",
                    "file": "lib.rs",
                    "doc_start": 1,
                    "start": 2,
                    "end": 2,
                }
            ]
        ),
        encoding="utf-8",
    )
    return repo, questions


def test_main_help_lists_commands(capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["--help"]) == 0

    captured = capsys.readouterr()
    assert "run" in captured.out
    assert "doctor" in captured.out
    assert "retrieve" not in captured.out


def test_cli_exposes_only_retained_commands() -> None:
    ctx = click.Context(cli)
    assert set(cli.list_commands(ctx)) == {
        "run",
        "scan",
        "chunks",
        "questions",
        "doctor",
        "config",
        "inspect",
        "init",
        "completion",
        "experiment",
    }


def test_config_path_prints_selected_config(
    capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    config_path = tmp_path / "bench.toml"

    assert main(["--config", str(config_path), "config", "path"]) == 0

    assert capsys.readouterr().out.strip() == str(config_path)


def test_inspect_query_command_remains_available(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert main(["inspect", "query", "--help"]) == 0

    captured = capsys.readouterr()
    assert "QUERY_ID" in captured.out
    assert "--top" in captured.out


def test_main_scan_emits_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "src"
    source.mkdir()
    (source / "lib.rs").write_text("fn alpha() {}\n", encoding="utf-8")

    assert main(["--repo", str(tmp_path), "scan", "--json"]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["command"] == "scan"
    assert payload["data"]["files"] == 1


def test_main_doctor_failure_returns_one(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    missing = tmp_path / "missing"

    assert main(["--repo", str(missing), "doctor", "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert any(check["status"] == "fail" for check in payload["data"]["checks"])


def test_main_validation_failure_returns_two(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    questions = tmp_path / "bad.json"
    questions.write_text(
        json.dumps([{"query": "x", "file": "a.rs", "doc_start": 5, "start": 7, "end": 3}]),
        encoding="utf-8",
    )

    assert main(["questions", "validate", str(questions), "--json"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "failed"
