import json
from pathlib import Path

from deepwiki_bench_cli.cli import main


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


def test_main_help_lists_commands(capsys):
    assert main(["--help"]) == 0

    captured = capsys.readouterr()
    assert "retrieve" in captured.out
    assert "doctor" in captured.out



def test_results_index_keeps_check_command_available(capsys):
    assert main(["results", "index", "--help"]) == 0

    captured = capsys.readouterr()
    assert "results index" in captured.out
    assert "--check" in captured.out


def test_config_path_prints_selected_config(capsys, tmp_path: Path):
    config_path = tmp_path / "bench.toml"

    assert main(["--config", str(config_path), "config", "path"]) == 0

    assert capsys.readouterr().out.strip() == str(config_path)


def test_runs_list_options_remain_available(capsys):
    assert main(["runs", "list", "--help"]) == 0

    captured = capsys.readouterr()
    assert "--limit" in captured.out
    assert "--recipe" in captured.out


def test_report_command_options_remain_available(capsys):
    assert main(["report", "--help"]) == 0

    captured = capsys.readouterr()
    assert "--out" in captured.out
    assert "--open" in captured.out


def test_inspect_query_command_remains_available(capsys):
    assert main(["inspect", "query", "--help"]) == 0

    captured = capsys.readouterr()
    assert "QUERY_ID" in captured.out
    assert "--top" in captured.out

def test_main_scan_emits_json(tmp_path: Path, capsys):
    source = tmp_path / "src"
    source.mkdir()
    (source / "lib.rs").write_text("fn alpha() {}\n", encoding="utf-8")

    assert main(["--repo", str(tmp_path), "scan", "--json"]) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["command"] == "scan"
    assert payload["data"]["files"] == 1


def test_main_doctor_failure_returns_one(tmp_path: Path, capsys):
    missing = tmp_path / "missing"

    assert main(["--repo", str(missing), "doctor", "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert any(check["status"] == "fail" for check in payload["data"]["checks"])


def test_main_validation_failure_returns_two(tmp_path: Path, capsys):
    questions = tmp_path / "bad.json"
    questions.write_text(
        json.dumps([{"query": "x", "file": "a.rs", "doc_start": 5, "start": 7, "end": 3}]),
        encoding="utf-8",
    )

    assert main(["questions", "validate", str(questions), "--json"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "failed"


def test_main_retrieve_dry_run_is_offline_and_planned(tmp_path: Path, capsys):
    repo, questions = _fixture(tmp_path)

    assert main(
        [
            "--repo",
            str(repo),
            "retrieve",
            "--questions",
            str(questions),
            "--dry-run",
            "--json",
        ]
    ) == 0

    payload = json.loads(capsys.readouterr().out)
    assert payload["command"] == "retrieve"
    assert payload["status"] == "planned"
    assert payload["data"]["files"] == 1
    assert payload["data"]["chunks"] >= 1
    assert payload["data"]["queries"] == 1


def test_main_retrieve_missing_key_exits_with_json_error(tmp_path: Path, capsys, monkeypatch):
    repo, questions = _fixture(tmp_path)
    monkeypatch.delenv("VOYAGE_API_KEY", raising=False)

    assert main(
        [
            "--repo",
            str(repo),
            "retrieve",
            "--questions",
            str(questions),
            "--yes",
            "--json",
        ]
    ) == 3

    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "failed"
    assert payload["error"]["code"] == "missing_api_key"


def test_compare_metrics_and_regression_gate(tmp_path: Path, capsys):
    old = tmp_path / "old"
    new = tmp_path / "new"
    old.mkdir()
    new.mkdir()
    (old / "manifest.json").write_text(
        json.dumps({"run_id": "old", "metrics": {"recall@5": 0.8}}), encoding="utf-8"
    )
    (new / "manifest.json").write_text(
        json.dumps({"run_id": "new", "metrics": {"recall@5": 0.5}}), encoding="utf-8"
    )

    assert main(["compare", str(old), str(new), "--json"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert abs(payload["data"]["metrics"]["recall@5"]["delta"] + 0.3) < 1e-12

    assert main(["compare", str(old), str(new), "--fail-if-worse", "recall@5", "--json"]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["error"]["code"] == "gate_failed"
