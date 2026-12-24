"""Deterministic tests for the isolated evidence-tool experiment."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

import pytest
from cerberus_bench import tool_experiment
from cerberus_bench.tool_experiment import ARMS, Adapter, Evidence, ToolResult, run_experiment


def test_experiment_preserves_order_failures_and_verifies_evidence(
    tmp_path: Path,
) -> None:
    repo = tmp_path / "repo"
    source = repo / "src" / "lib.rs"
    source.parent.mkdir(parents=True)
    source.write_text("fn target() {\n    call();\n}\n", encoding="utf-8")
    queries = tmp_path / "queries.json"
    queries.write_text(
        json.dumps(
            {
                "queries": [
                    {
                        "id": "q1",
                        "track": "symbol",
                        "question": "trace target",
                        "expected_evidence": [
                            {
                                "type": "span",
                                "path": "src/lib.rs",
                                "start_line": 1,
                                "end_line": 3,
                            }
                        ],
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    calls: list[tuple[str, dict[str, Any]]] = []

    def adapter(tool: str) -> Adapter:
        def run(query: dict[str, Any], repo: Path) -> ToolResult:
            calls.append((tool, query))
            if tool == "codemap":
                raise RuntimeError("simulated unavailable index")
            return ToolResult(
                tool=tool,
                status="available",
                coverage="partial" if tool == "repowise" else "unknown",
                evidence=[
                    Evidence(path="src/lib.rs", start_line=1, end_line=3),
                    Evidence(path="../outside.rs", start_line=1, end_line=2),
                ],
            )

        return run

    report = run_experiment(
        repo,
        queries,
        tmp_path / "output",
        adapters={t: adapter(t) for t in ("zoekt", "ast-grep", "codemap", "repowise")},
    )

    assert [tuple(arm["tools"]) for arm in report["arms"]] == list(ARMS)
    assert len(calls) == 4
    assert all(item["id"] == "q1" for arm in report["arms"] for item in arm["queries"])
    assert (
        report["arms"][0]["queries"][0]["results"][0]["evidence"][0]["verified"] is True
    )
    assert (
        report["arms"][0]["queries"][0]["results"][0]["evidence"][1]["verified"]
        is False
    )
    codemap_result = report["arms"][2]["queries"][0]["results"][0]
    assert codemap_result["status"] == "error"
    assert "simulated unavailable index" in codemap_result["error"]
    repowise_result = report["arms"][3]["queries"][0]["results"][0]
    assert repowise_result["coverage"] == "partial"
    assert report["tool_cache"]["unique_executions"] == {
        tool: 1 for tool in ("zoekt", "ast-grep", "codemap", "repowise")
    }
    assert report["tool_cache"]["hits"] == 16
    assert report["arms"][0]["queries"][0]["results"][0]["cache_hit"] is False
    assert report["arms"][1]["queries"][0]["results"][0]["cache_hit"] is False
    assert report["arms"][4]["queries"][0]["results"][1]["cache_hit"] is True
    assert (tmp_path / "output" / "report.json").is_file()


def test_external_tool_targets_do_not_come_from_expected_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cerberus_bench import tool_experiment

    repo = tmp_path / "repo"
    repo.mkdir()
    invocations: list[list[str]] = []

    def fake_run(tool: str, argv: list[str], cwd: Path) -> ToolResult:
        invocations.append(argv)
        return ToolResult(tool=tool, status="available")

    monkeypatch.setattr(tool_experiment, "_run", fake_run)
    adapters = tool_experiment.default_adapters(
        tmp_path / "indexes", {"codemap": "codemap", "repowise": "repowise"}
    )
    query = {
        "question": "inspect a caller relationship",
        "codemap_importers": ["src/query-target.rs"],
        "repowise_context": ["src/query-target.rs::caller"],
        "expected_evidence": [
            {
                "type": "relation",
                "source": "src/gold-only.rs::hidden",
                "relation": "calls",
                "target": "src/gold-only.rs::gold",
            }
        ],
    }
    adapters["codemap"](query, repo)
    adapters["repowise"](query, repo)
    assert ["codemap", "--importers", "src/query-target.rs"] in invocations
    assert [
        "repowise",
        "context",
        "--include",
        "callers",
        "--format",
        "json",
        "--full",
        "src/query-target.rs::caller",
    ] in invocations
    assert all(
        "gold-only" not in arg for invocation in invocations for arg in invocation
    )


def test_stale_revision_marks_anchors_invalid_but_keeps_query(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "main.rs").write_text("fn main() {}\n", encoding="utf-8")
    queries = tmp_path / "queries.json"
    queries.write_text(
        json.dumps(
            {
                "source_revision": "not-the-current-revision",
                "queries": [
                    {
                        "id": "stale",
                        "track": "lexical",
                        "question": "main",
                        "expected_evidence": [],
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    def _make_stub(tool: str) -> Adapter:
        def _stub(query: dict[str, Any], repo: Path) -> ToolResult:
            return ToolResult(tool=tool, status="available")

        return _stub

    adapters: dict[str, Adapter] = {
        tool: _make_stub(tool)
        for tool in ("zoekt", "ast-grep", "codemap", "repowise")
    }

    report = run_experiment(repo, queries, tmp_path / "output", adapters=adapters)

    assert report["source_revision_matches"] is False
    assert all(arm["queries"][0]["id"] == "stale" for arm in report["arms"])
    assert all(arm["queries"][0]["anchors_valid"] is False for arm in report["arms"])
    assert all(arm["metrics"]["invalid_queries"] == 1 for arm in report["arms"])


def test_experiment_refuses_output_inside_source_repo(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    queries = tmp_path / "queries.json"
    queries.write_text("[]", encoding="utf-8")
    try:
        run_experiment(repo, queries, repo / "generated", adapters={})
    except ValueError as exc:
        assert "inside the source repository" in str(exc)
    else:
        raise AssertionError("in-repository output must be rejected")


def test_ast_adapter_passes_requested_cpu_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: dict[str, int | None] = {}

    def fake_run(
        tool: str, argv: list[str], cwd: Path, *, cpu_limit_percent: int | None = None
    ) -> ToolResult:
        seen["percent"] = cpu_limit_percent
        return ToolResult(tool=tool, status="available")

    monkeypatch.setattr(tool_experiment, "_run", fake_run)
    adapter = tool_experiment.default_adapters(
        tmp_path / "indexes", ast_cpu_percent=10
    )["ast-grep"]

    result = adapter({"pattern": "fn $F() { $$$BODY }"}, tmp_path)

    assert isinstance(result, ToolResult)
    assert result.status == "available"
    assert seen["percent"] == 10


def test_job_cpu_rate_configures_ten_percent_hard_cap() -> None:
    rate = tool_experiment._job_cpu_rate_control(10)

    assert rate.ControlFlags == 0x1 | 0x4
    assert rate.CpuRate == 1000

    with pytest.raises(ValueError, match="between 1 and 100"):
        tool_experiment._job_cpu_rate_control(101)


@pytest.mark.skipif(os.name != "nt", reason="Windows Job Objects provide the CPU cap")
def test_process_is_assigned_to_cpu_limited_job(tmp_path: Path) -> None:
    result = tool_experiment._run(
        "fixture",
        [sys.executable, "-c", "print('cpu-limited')"],
        tmp_path,
        cpu_limit_percent=10,
    )

    assert result.status == "available", result.error
    assert result.cpu_limit_percent == 10
    assert result.raw.strip() == "cpu-limited"


def test_ast_grep_stream_ranges_normalize_and_do_not_duplicate_nested_ranges() -> None:
    raw = {
        "file": "src/a.py",
        "range": {"start": {"line": 2, "column": 0}, "end": {"line": 5, "column": 0}},
        "text": "def outer():\n  call(inner)",
        "metaVariables": {
            "$FUNC": {"range": {"start": {"line": 2}, "end": {"line": 2}}}
        },
    }
    matches = tool_experiment._extract(
        [
            raw,
            {
                "file": "src/b.py",
                "range": {
                    "start": {"line": 0, "column": 0},
                    "end": {"line": 0, "column": 9},
                },
            },
        ]
    )
    assert [(item.path, item.start_line, item.end_line) for item in matches] == [
        ("src/a.py", 3, 5),
        ("src/b.py", 1, 1),
    ]
    result = tool_experiment._completed_result(
        "ast-grep", [], json.dumps(raw), "", 0, 0.1
    )
    assert result.raw == raw
    assert len(result.evidence) == 1


def test_ast_grep_nonzero_is_error_but_empty_success_is_available() -> None:
    failed = tool_experiment._completed_result(
        "ast-grep", [], "", "parse failure", 2, 0.1
    )
    no_matches = tool_experiment._completed_result("ast-grep", [], "[]", "", 0, 0.1)
    assert failed.status == "error"
    assert failed.error == "parse failure"
    assert no_matches.status == "available"
    assert no_matches.evidence == []


def test_ast_adapter_selects_python_and_uses_rule_file_for_definition(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, object] = {}

    def fake_run(
        tool: str, argv: list[str], cwd: Path, *, cpu_limit_percent: int | None = None
    ) -> ToolResult:
        captured.update(tool=tool, argv=argv, cwd=cwd, cap=cpu_limit_percent)
        rule_path = Path(argv[argv.index("--rule") + 1])
        captured["rule"] = json.loads(rule_path.read_text(encoding="utf-8"))
        captured["exists_during_run"] = rule_path.exists()
        return ToolResult(tool=tool, status="available")

    monkeypatch.setattr(tool_experiment, "_run", fake_run)
    adapter = tool_experiment.default_adapters(tmp_path / "idx", {"ast-grep": "sg"})[
        "ast-grep"
    ]
    adapter({"language": "python", "ast_definition": "target"}, tmp_path)
    argv = captured["argv"]
    assert isinstance(argv, list)
    assert argv[:3] == ["sg", "scan", "--rule"]
    rule = captured["rule"]
    assert isinstance(rule, dict)
    assert rule["rule"] == {
        "kind": "function_definition",
        "has": {"field": "name", "regex": "^target$"},
    }
    assert captured["exists_during_run"] is True
    assert captured["cap"] == 10


@pytest.mark.skipif(
    not os.environ.get("RUN_AST_GREP_CONTROL"),
    reason="set RUN_AST_GREP_CONTROL=1 to run the real-tool control",
)
def test_real_ast_grep_python_control(tmp_path: Path) -> None:
    source = tmp_path / "control.py"
    source.write_text(
        "def annotated(value: int) -> int:\n    return value\n\n"
        "def plain():\n    return annotated(1)\n",
        encoding="utf-8",
    )
    adapters = tool_experiment.default_adapters(tmp_path / "indexes")
    definitions = adapters["ast-grep"](
        {"language": "python", "ast_definition": "annotated"}, tmp_path
    )
    calls = adapters["ast-grep"](
        {
            "language": "python",
            "ast_rule": {
                "kind": "call",
                "has": {"field": "function", "pattern": "annotated"},
            },
        },
        tmp_path,
    )
    assert isinstance(definitions, ToolResult)
    assert isinstance(calls, ToolResult)
    assert definitions.status == "available", definitions.error
    normalized_definitions = [
        tool_experiment._source_verify(item, tmp_path) for item in definitions.evidence
    ]
    assert any(
        item.path == "control.py" and item.start_line == 1
        for item in normalized_definitions
    ), (definitions.raw, [item.model_dump() for item in definitions.evidence])
    unannotated = adapters["ast-grep"](
        {"language": "python", "ast_definition": "plain"}, tmp_path
    )
    assert isinstance(unannotated, ToolResult)
    assert unannotated.status == "available", unannotated.error
    normalized_unannotated = [
        tool_experiment._source_verify(item, tmp_path) for item in unannotated.evidence
    ]
    assert any(
        item.path == "control.py" and item.start_line == 4
        for item in normalized_unannotated
    ), (unannotated.raw, [item.model_dump() for item in unannotated.evidence])
    assert calls.status == "available", calls.error
    assert any(
        item.path == "control.py" and item.start_line == 5
        for item in (
            tool_experiment._source_verify(e, tmp_path) for e in calls.evidence
        )
    )
    assert all(
        tool_experiment._source_verify(item, tmp_path).verified is True
        for item in calls.evidence
    )
