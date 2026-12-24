"""Deterministic checks for Python native-operation result boundaries."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Any

import pytest

from cerberus_bench.python_tool_operations import (
    _ast_grep,
    _env,
    _hierarchy_edges,
    _locations,
    _lsp_location,
    _path,
    _pyrefly_config_text,
    _repo_edges,
    _repo_references,
    _result,
    _terminal_identifier,
    _tree_sitter,
    _utf16_column,
    _zoekt,
    _zoekt_evidence,
)
from cerberus_bench.tool_experiment import Evidence, ToolResult, _source_verify


def test_clean_environment_removes_pythonpath_and_disables_user_site(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("PYTHONPATH", "untrusted")
    env = _env(tmp_path)
    assert "PYTHONPATH" not in env
    assert env["PYTHONNOUSERSITE"] == "1"
    assert Path(env["HOME"]) == tmp_path / "home"


def test_paths_reject_escape_and_normalize_root_relative(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    assert _path(tmp_path, "pkg\\mod.py") == "pkg/mod.py"
    assert _path(tmp_path, "../outside.py") is None


def test_zoekt_native_lines_are_verified_and_deduplicated(tmp_path: Path) -> None:
    source = tmp_path / "pkg" / "module.py"
    source.parent.mkdir()
    source.write_bytes(b"target()\nother = target\n")

    def match(line: int, text: bytes, offset: int) -> dict[str, int | list[dict[str, int]] | str]:
        return {
            "LineNumber": line,
            "Line": base64.b64encode(text).decode(),
            "LineFragments": [{"LineOffset": offset, "MatchLength": 6}],
        }

    record = {
        "FileName": str(source),
        "LineMatches": [
            match(1, b"target()\n", 0),
            match(2, b"other = target\n", 8),
            match(1, b"target()\n", 0),
        ],
    }
    result = _zoekt_evidence([record, record], tmp_path)
    assert [
        (item["path"], item["start_line"], item["end_line"], item["verified"])
        for item in result
    ] == [("pkg/module.py", 1, 1, True), ("pkg/module.py", 2, 2, True)]
    assert _zoekt_evidence(record, tmp_path) == result


def test_zoekt_rejects_stale_invalid_and_outside_source(tmp_path: Path) -> None:
    source = tmp_path / "module.py"
    source.write_bytes(b"target()\n")
    outside = tmp_path.parent / "outside.py"
    good: dict[str, object] = {
        "LineNumber": 1,
        "Line": base64.b64encode(b"target()\n").decode(),
        "LineFragments": [{"LineOffset": 0, "MatchLength": 6}],
    }
    records: list[dict[str, object]] = [
        {"FileName": str(outside), "LineMatches": [good]},
        {"FileName": "../outside.py", "LineMatches": [good]},
        {
            "FileName": str(source),
            "LineMatches": [
                {**good, "Line": base64.b64encode(b"changed\n").decode()},
                {**good, "LineNumber": 2},
                {**good, "LineNumber": True},
                {**good, "Line": "not base64"},
                {**good, "LineFragments": []},
                {**good, "LineFragments": [{"LineOffset": 8, "MatchLength": 6}]},
            ],
        },
        {"FileName": str(tmp_path / "missing.py"), "LineMatches": [good]},
        {"FileName": str(source), "LineMatches": None},
    ]
    assert _zoekt_evidence(records, tmp_path) == []


def test_terminal_identifier_preserves_plain_names_and_uses_qualified_tail() -> None:
    assert _terminal_identifier("target") == "target"
    assert _terminal_identifier("pkg.module.Target") == "Target"


def test_ast_grep_queries_terminal_identifier_and_preserves_symbol(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cerberus_bench import python_tool_operations as operations

    calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    def fake_run(*args: Any, **kwargs: Any) -> ToolResult:
        calls.append((args, kwargs))
        return ToolResult(
            tool="ast-grep", status="available", raw={}, duration_seconds=0.01
        )

    def fake_extract(raw: object) -> list[dict[str, object]]:
        return []

    monkeypatch.setattr(operations, "_run", fake_run)
    monkeypatch.setattr(operations, "_extract", fake_extract)
    result = _ast_grep(tmp_path, "pkg.module.Target", tmp_path / "query")
    rule = __import__("json").loads((tmp_path / "query" / "ast-rule.json").read_text())
    assert rule["rule"]["regex"] == "^Target$"
    assert calls[0][0][1][-1] == str(tmp_path)
    assert result["provenance"]["symbol"] == "pkg.module.Target"
    assert result["provenance"]["search_identifier"] == "Target"
    assert result["provenance"]["kind"] == "syntax"


def test_zoekt_queries_terminal_identifier_using_existing_index(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cerberus_bench import python_tool_operations as operations

    calls: list[list[str]] = []

    def fake_command(argv: list[str], cwd: Path, env: dict[str, str]) -> dict[str, object]:
        calls.append(argv)
        return {"status": "available", "stdout": "[]", "stderr": "", "returncode": 0}

    def fake_measure(*args: object, **kwargs: object) -> dict[str, str]:
        return {"status": "available"}

    monkeypatch.setattr(operations, "_command", fake_command)
    monkeypatch.setattr(operations, "_measure", fake_measure)
    index: dict[str, object] = {"status": "available", "index": "existing-index"}
    result = _zoekt(tmp_path, "pkg.module.Target", tmp_path, {}, index)
    assert calls[0][-1] == "Target"
    assert result["invocation"][-1] == "Target"
    assert result["provenance"]["symbol"] == "pkg.module.Target"
    assert result["provenance"]["search_identifier"] == "Target"
    assert result["provenance"]["evidence_kind"] == "lexical"


def test_tree_sitter_queries_terminal_identifier_and_preserves_symbol(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cerberus_bench import python_tool_operations as operations

    calls: list[list[str]] = []

    def fake_command(
        argv: list[str], cwd: Path, env: dict[str, str], timeout: int = 300
    ) -> dict[str, object]:
        calls.append(argv)
        return {
            "status": "available",
            "stdout": '{"references":[],"versions":{},"executable":"tooling"}',
            "stderr": "",
            "returncode": 0,
        }

    def fake_measure(*args: object, **kwargs: object) -> dict[str, str]:
        return {"status": "available"}

    monkeypatch.setattr(operations, "_command", fake_command)
    monkeypatch.setattr(operations, "_measure", fake_measure)
    result = _tree_sitter(
        tmp_path,
        "pkg.module.Target",
        tmp_path,
        {"tooling_interpreter": "tooling-python"},
    )
    assert calls[0][-1] == "Target"
    assert result["provenance"]["symbol"] == "pkg.module.Target"
    assert result["provenance"]["search_identifier"] == "Target"
    assert result["provenance"]["kind"] == "syntax"


def test_lsp_location_normalizes_zero_based_utf16_and_path(tmp_path: Path) -> None:
    (tmp_path / "mod.py").write_text("x = '😀'; target()\n", encoding="utf-8")
    # The four-character prefix plus space is followed by an emoji (two UTF-16 units).
    # 'target' starts at UTF-16 offset 10.
    location = {
        "uri": (tmp_path / "mod.py").as_uri(),
        "range": {
            "start": {"line": 0, "character": 10},
            "end": {"line": 0, "character": 16},
        },
    }
    assert _lsp_location(tmp_path, location) == {
        "path": "mod.py",
        "line": 1,
        "column": 10,
        "end_line": 1,
        "end_column": 16,
    }


def test_nested_lsp_payload_extracts_locations_without_edge_inference(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("f()\n", encoding="utf-8")
    raw: dict[str, Any] = {
        "references": [
            {
                "uri": (tmp_path / "a.py").as_uri(),
                "range": {
                    "start": {"line": 0, "character": 0},
                    "end": {"line": 0, "character": 1},
                },
            }
        ]
    }
    found = _locations(tmp_path, raw)
    assert found == [
        {"path": "a.py", "line": 1, "column": 1, "end_line": 1, "end_column": 2}
    ]
    result = _result("available", references=found)
    assert result["references"] == found
    assert result["edges"] == []
    assert result["complete"] is False


def test_utf16_translation_rejects_split_surrogate_and_invalid_bounds() -> None:
    assert _utf16_column("a😀b", 3) == 3
    try:
        _utf16_column("a😀b", 2)
    except ValueError:
        pass
    else:
        raise AssertionError("split surrogate offset must be rejected")
    try:
        _utf16_column("abc", 4)
    except ValueError:
        pass
    else:
        raise AssertionError("out-of-range offset must be rejected")


def test_result_keeps_unavailability_explicit() -> None:
    result = _result(
        "unsupported", "CLI has no persistent query API", raw={"status": "unsupported"}
    )
    assert result["status"] == "unsupported"
    assert result["edges"] == []
    assert result["references"] == []
    assert result["raw"] == {"status": "unsupported"}


def test_tree_sitter_uses_tooling_interpreter_and_records_versions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cerberus_bench import python_tool_operations as operations

    source = tmp_path / "src"
    source.mkdir()
    tooling = tmp_path / "tooling-python.exe"
    calls: list[tuple[list[str], dict[str, str]]] = []

    def command(
        argv: list[str], cwd: Path, env: dict[str, str], timeout: int = 300
    ) -> dict[str, int | str]:
        calls.append((argv, env))
        return {
            "status": "available",
            "stdout": '{"references":[{"path":"a.py"}],"versions":{"tree-sitter":"0.27.0","tree-sitter-python":"0.25.0","ijson":"3.6.0"},"executable":"tooling"}',
            "stderr": "",
            "returncode": 0,
        }

    def fake_measure(*args: object, **kwargs: object) -> dict[str, str]:
        return {"status": "available"}

    monkeypatch.setattr(operations, "_command", command)
    monkeypatch.setattr(operations, "_measure", fake_measure)
    result = _tree_sitter(
        source, "target", tmp_path, {"tooling_interpreter": str(tooling)}
    )
    assert result["status"] == "available"
    assert calls[0][0][0] == str(tooling)
    assert calls[0][1]["PYTHONNOUSERSITE"] == "1"
    assert result["provenance"]["versions"] == {
        "tree-sitter": "0.27.0",
        "tree-sitter-python": "0.25.0",
        "ijson": "3.6.0",
    }
    assert result["references"] == [{"path": "a.py"}]


def test_tree_sitter_without_tooling_interpreter_is_unavailable(tmp_path: Path) -> None:
    result = _tree_sitter(tmp_path, "target", tmp_path, {})
    assert result["status"] == "unavailable"
    assert result["references"] == []


def test_lsp_hierarchy_edge_requires_native_ranges_and_source_call(tmp_path: Path) -> None:
    (tmp_path / "callee.py").write_text("def target():\n    pass\n", encoding="utf-8")
    (tmp_path / "caller.py").write_text(
        "def caller():\n    target()\n", encoding="utf-8"
    )
    query = {
        "symbol": "target",
        "definition": {
            "path": "callee.py",
            "line": 1,
            "column": 5,
            "end_line": 1,
            "end_column": 11,
        },
    }
    caller_uri = (tmp_path / "caller.py").as_uri()
    raw: dict[str, Any] = {
        "result": {
            "incomingCalls": [
                {
                    "from": {
                        "name": "caller",
                        "uri": caller_uri,
                        "range": {
                            "start": {"line": 0, "character": 0},
                            "end": {"line": 1, "character": 12},
                        },
                        "selectionRange": {
                            "start": {"line": 0, "character": 4},
                            "end": {"line": 0, "character": 10},
                        },
                    },
                    "fromRanges": [
                        {
                            "start": {"line": 1, "character": 4},
                            "end": {"line": 1, "character": 12},
                        }
                    ],
                }
            ],
            "outgoingCalls": [],
        }
    }
    edges, complete, reason = _hierarchy_edges(tmp_path, query, raw)
    assert complete, reason
    assert edges == [
        {
            "caller": {
                "path": "caller.py",
                "line": 1,
                "column": 5,
                "end_line": 1,
                "end_column": 11,
            },
            "callee": query["definition"],
            "site": {
                "path": "caller.py",
                "line": 2,
                "column": 5,
                "end_line": 2,
                "end_column": 13,
            },
        }
    ]


def test_hierarchy_command_failure_reports_native_diagnostic(tmp_path: Path) -> None:
    from cerberus_bench.python_tool_operations import _hierarchy_response

    command = {
        "status": "error",
        "stderr": "the requested symbol is not a function or method\n",
    }
    edges, complete, reason = _hierarchy_response(tmp_path, {}, [], command)
    assert edges == []
    assert not complete
    assert reason == "the requested symbol is not a function or method"


def test_repo_context_caller_metadata_joins_to_verified_call_site(tmp_path: Path) -> None:
    (tmp_path / "module.py").write_text(
        "def target():\n    pass\n\ndef caller():\n    return target()\n",
        encoding="utf-8",
    )
    query = {
        "symbol": "target",
        "definition": {
            "path": "module.py",
            "line": 1,
            "column": 5,
            "end_line": 1,
            "end_column": 11,
        },
    }
    target = {
        "complete": True,
        "callers": [
            {
                "symbol_id": "module.py::caller",
                "name": "caller",
                "file": "module.py",
                "line": 4,
                "call_line": 5,
                "edge_type": "calls",
                "text": "return target(",
            }
        ],
    }
    edges, complete, reason = _repo_edges(tmp_path, query, target)
    assert complete, reason
    assert edges == [
        {
            "caller": {
                "path": "module.py",
                "line": 4,
                "column": 5,
                "end_line": 4,
                "end_column": 11,
            },
            "callee": query["definition"],
            "site": {
                "path": "module.py",
                "line": 5,
                "column": 12,
                "end_line": 5,
                "end_column": 20,
            },
        }
    ]


def test_repo_references_without_reported_completeness_stay_incomplete(tmp_path: Path) -> None:
    references, complete, reason = _repo_references(
        tmp_path, {"references": [{"file": "x.py", "line": 1}]}
    )
    assert references == []
    assert not complete
    assert "completeness" in reason


def test_evidence_paths_are_verified_against_disposable_source_copy(tmp_path: Path) -> None:
    copy = tmp_path / "analysis"
    copy.mkdir()
    (copy / "module.py").write_text("def target():\n    pass\n", encoding="utf-8")
    checked = _source_verify(Evidence(path="module.py", start_line=1, end_line=1), copy)
    assert checked.verified is True
    assert checked.path == "module.py"


def test_pyrefly_temporary_config_pins_python_and_import_root() -> None:
    config = _pyrefly_config_text("3.14", Path("C:/bench/.venv/Scripts/python.exe"))
    assert 'python-version = "3.14"' in config
    assert "python-interpreter-path = " in config
    assert 'search-path = ["."]' in config
