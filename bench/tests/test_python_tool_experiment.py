"""Unit tests for Python comparison validation and scoring."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from cerberus_bench.python_tool_experiment import (
    InvalidGold,
    canonical_digest,
    edge_corroboration,
    independent_roots,
    interpreter_descriptor,
    operation_coverage,
    score_edges,
    score_operation,
    score_references,
    source_manifest,
    validate_manifest,
    validate_query,
)


def _edge(caller: str, callee: str, site: str) -> dict[str, Any]:
    def anchor(path: str, line: int) -> dict[str, object]:
        return {
            "path": path,
            "line": line,
            "column": 1,
            "end_line": line,
            "end_column": 5,
        }

    return {
        "caller": anchor("m.py", 1),
        "callee": anchor("m.py", 2),
        "site": anchor("m.py", 3),
        "label": (caller, callee, site),
    }


def test_complete_edges_require_all_three_exact_ranges() -> None:
    gold = [_edge("caller", "callee", "site")]
    exact = {
        "status": "available",
        "complete": True,
        "edge_kind": "native-complete",
        "edges": [gold[0]],
    }
    assert score_edges(gold, exact)["score"] == {"tp": 1, "fp": 0, "fn": 0}
    site_only = {
        "status": "available",
        "complete": True,
        "edge_kind": "native-complete",
        "edges": [{"site": gold[0]["site"]}],
    }
    assert score_edges(gold, site_only)["status"] == "ambiguous"
    wrong_callee = _edge("caller", "different", "site")
    wrong_callee["callee"]["path"] = "other.py"
    assert score_edges(
        gold,
        {
            "status": "available",
            "complete": True,
            "edge_kind": "native-complete",
            "edges": [wrong_callee],
        },
    )["score"] == {"tp": 0, "fp": 1, "fn": 1}
    assert (
        score_edges(gold, {"status": "available", "complete": True, "edges": []})[
            "status"
        ]
        == "unsupported"
    )


def test_unavailable_and_incomplete_operations_are_not_zero_scores() -> None:
    gold = [_edge("caller", "callee", "site")]
    assert score_edges(
        gold, {"status": "unavailable", "edge_kind": "native-complete"}
    ) == {"status": "unavailable", "score": None}
    assert score_edges(
        gold,
        {
            "status": "available",
            "complete": False,
            "edge_kind": "native-complete",
            "edges": [],
        },
    ) == {"status": "incomplete", "score": None}


def test_reference_scores_are_separate_and_require_complete_results() -> None:
    reference = {
        "path": "m.py",
        "line": 4,
        "column": 5,
        "end_line": 4,
        "end_column": 11,
    }
    result = {"status": "available", "complete": True, "references": [reference]}
    assert score_references([reference], result, gold_complete=True)["score"] == {
        "tp": 1,
        "fp": 0,
        "fn": 0,
    }
    assert (
        score_references(
            [reference], {**result, "complete": False}, gold_complete=True
        )["status"]
        == "incomplete"
    )
    assert score_references([reference], result)["status"] == "gold-incomplete"


def test_operation_coverage_keeps_unsupported_operations_separate() -> None:
    reference = {"path": "m.py", "line": 1, "column": 1, "end_line": 1, "end_column": 4}
    gold: dict[str, Any] = {"references": [reference], "edges": []}
    result = {"status": "available", "complete": True, "references": [reference]}
    lexical = score_operation("zoekt.find", result, gold)
    assert lexical["reference_scoring"]["status"] == "unsupported"
    coverage = operation_coverage({"pyrefly.references": result})
    assert coverage["pyrefly-scip.call_hierarchy"]["status"] == "unsupported"
    assert coverage["pyrefly-scip.references"]["status"] == "unavailable"


def test_scip_matched_condition_needs_both_environment_checks() -> None:
    gold: dict[str, Any] = {"references": [], "edges": []}
    mismatch: dict[str, Any] = {
        "status": "available",
        "complete": True,
        "references": [],
        "environment_status": "mismatch",
        "provenance": {
            "environment_comparison": {"status": "mismatch", "reason": "stdlib differs"}
        },
    }
    result = score_operation("pyrefly-scip.references", mismatch, gold)
    assert result["matched_condition"] == {
        "eligible": False,
        "reason": "stdlib differs",
    }
    matched = {
        **mismatch,
        "environment_status": "matched",
        "provenance": {"environment_comparison": {"status": "matched"}},
    }
    assert (
        score_operation("pyrefly-scip.references", matched, gold)["matched_condition"][
            "eligible"
        ]
        is True
    )


def test_incomplete_reference_gold_and_inferred_only_edges_are_not_scored() -> None:
    reference = {"path": "m.py", "line": 1, "column": 1, "end_line": 1, "end_column": 4}
    result: dict[str, Any] = {
        "status": "available",
        "complete": True,
        "references": [reference],
        "edge_kind": "native-complete",
        "edges": [],
    }
    gold: dict[str, Any] = {
        "references": [reference],
        "references_complete": False,
        "edges": [],
        "edges_complete": True,
        "inferred_edges": [{"classification": "dynamic_literal_getattr"}],
        "property_relations": [{"kind": "attribute_read"}],
    }
    scored = score_operation("pyrefly.references", result, gold)
    assert scored["reference_scoring"]["status"] == "gold-incomplete"
    assert scored["edge_scoring"]["status"] == "unsupported"
    assert scored["inferred_edge_classes"] == ["dynamic_literal_getattr"]
    assert scored["separate_gold_category_counts"]["property_relations"] == 1


def test_complete_call_hierarchy_is_not_reference_evidence() -> None:
    edge = _edge("caller", "callee", "call")
    edge["classification"] = "unconditional_direct"
    result = {
        "status": "available",
        "complete": True,
        "edge_kind": "native-complete",
        "edges": [edge],
    }
    gold = {
        "references": [edge["site"]],
        "references_complete": True,
        "edges": [edge],
        "edges_complete": True,
    }
    scored = score_operation("pyrefly.call_hierarchy", result, gold)
    assert scored["reference_scoring"]["status"] == "unsupported"
    assert scored["reference_scoring"]["score"] is None
    assert scored["edge_scoring"]["score"] == {"tp": 1, "fp": 0, "fn": 0}


def test_partial_edge_gold_is_not_scored_as_complete() -> None:
    edge = _edge("caller", "callee", "call")
    edge["classification"] = "unconditional_direct"
    result = {
        "status": "available",
        "complete": True,
        "edge_kind": "native-complete",
        "edges": [edge],
    }
    scores = score_operation(
        "pyrefly.call_hierarchy", result, {"edges": [edge], "edges_complete": False}
    )
    assert scores["edge_scoring"]["status"] == "gold-incomplete"
    assert scores["edge_scoring"]["score"] is None


def test_typed_receiver_targets_use_separate_static_score_group() -> None:
    edge = _edge("caller", "callee", "call")
    edge["classification"] = "typed_receiver_declared_target"
    result = {
        "status": "available",
        "complete": True,
        "edge_kind": "native-complete",
        "edges": [edge],
    }
    scored = score_operation(
        "pyrefly.call_hierarchy",
        result,
        {"edges": [edge], "edges_complete": True, "references_complete": False},
    )
    assert scored["edge_scoring"]["status"] == "unsupported"
    assert scored["typed_target_scoring"]["score"] == {"tp": 1, "fp": 0, "fn": 0}


def test_outgoing_call_edges_are_not_false_positives() -> None:
    def anchor(line: int) -> dict[str, object]:
        return {
            "path": "m.py",
            "line": line,
            "column": 5,
            "end_line": line,
            "end_column": 9,
        }

    incoming: dict[str, Any] = {"caller": anchor(1), "callee": anchor(2), "site": anchor(3)}
    outgoing: dict[str, Any] = {"caller": anchor(2), "callee": anchor(4), "site": anchor(3)}
    gold = [incoming]
    result: dict[str, Any] = {
        "status": "available",
        "complete": True,
        "edge_kind": "native-complete",
        "edges": [incoming, outgoing],
    }
    assert score_edges(gold, result)["score"] == {"tp": 1, "fp": 0, "fn": 0}


def test_missing_completeness_flags_are_gold_incomplete() -> None:
    reference = {
        "path": "m.py",
        "line": 4,
        "column": 5,
        "end_line": 4,
        "end_column": 11,
    }
    result: dict[str, Any] = {
        "status": "available",
        "complete": True,
        "references": [reference],
        "edge_kind": "native-complete",
        "edges": [],
    }
    scored = score_operation(
        "pyrefly.references", result, {"references": [reference], "edges": []}
    )
    assert scored["reference_scoring"]["status"] == "gold-incomplete"
    assert scored["edge_scoring"]["status"] == "gold-incomplete"


def test_independence_counts_root_producers_and_retains_unknown() -> None:
    root_deps: dict[str, list[str] | None] = {
        "codemap": ["ast"],
        "ast": [],
        "tree": [],
    }
    result = independent_roots(["codemap", "ast", "tree"], root_deps)
    assert result == {
        "roots": ["ast", "tree"],
        "unknown": [],
        "independence_verified": True,
    }
    unknown_deps: dict[str, list[str] | None] = {"scip": [], "mystery": None}
    unknown = independent_roots(["scip", "mystery"], unknown_deps)
    assert unknown["roots"] == ["scip"] and unknown["independence_verified"] is False


def test_corroboration_counts_dependencies_as_one_root() -> None:
    edge = _edge("caller", "callee", "site")
    edge["classification"] = "unconditional_direct"
    result: dict[str, Any] = {
        "status": "available",
        "complete": True,
        "edge_kind": "native-complete",
        "edges": [edge],
    }
    dependencies: dict[str, list[str] | None] = {
        "ast-grep": [],
        "codemap": ["ast-grep"],
        "tree-sitter": [],
    }
    dependent = edge_corroboration(
        [edge], {"ast-grep.references": result, "codemap.find": result}, dependencies
    )
    assert dependent[0]["roots"] == ["ast-grep"]
    assert dependent[0]["corroborated"] is False
    independent = edge_corroboration(
        [edge],
        {"ast-grep.references": result, "tree-sitter.references": result},
        dependencies,
    )
    assert independent[0]["roots"] == ["ast-grep", "tree-sitter"]
    assert independent[0]["corroborated"] is True


def test_manifest_validation_checks_source_anchors_and_digest(tmp_path: Path) -> None:
    (tmp_path / "m.py").write_text(
        "def target():\n    return 1\n\ndef caller():\n    target()\n", encoding="utf-8"
    )
    query = {
        "id": "q",
        "symbol": "target",
        "definition": {
            "path": "m.py",
            "line": 1,
            "column": 5,
            "end_line": 1,
            "end_column": 11,
        },
        "gold": {
            "references": [
                {
                    "path": "m.py",
                    "line": 5,
                    "column": 5,
                    "end_line": 5,
                    "end_column": 13,
                    "text": "target()",
                }
            ],
            "edges": [
                {
                    "caller": {
                        "path": "m.py",
                        "line": 4,
                        "column": 5,
                        "end_line": 4,
                        "end_column": 11,
                    },
                    "callee": {
                        "path": "m.py",
                        "line": 1,
                        "column": 5,
                        "end_line": 1,
                        "end_column": 11,
                    },
                    "site": {
                        "path": "m.py",
                        "line": 5,
                        "column": 5,
                        "end_line": 5,
                        "end_column": 13,
                        "text": "target()",
                    },
                }
            ],
        },
    }
    validate_query(tmp_path, query)
    assert canonical_digest(source_manifest(tmp_path))
    query["gold"]["references"][0]["text"] = "wrong"
    with pytest.raises(InvalidGold, match="source text mismatch"):
        validate_query(tmp_path, query)


def test_source_digest_is_independent_of_gold_metadata(tmp_path: Path) -> None:
    (tmp_path / "m.py").write_text("value = 1\n", encoding="utf-8")
    before = canonical_digest(source_manifest(tmp_path))
    (tmp_path / "gold.json").write_text(
        json.dumps({"source_digest": "not source"}), encoding="utf-8"
    )
    assert canonical_digest(source_manifest(tmp_path)) == before


def test_manifest_rejects_source_digest_mismatch(tmp_path: Path) -> None:
    (tmp_path / "m.py").write_text("value = 1\n", encoding="utf-8")
    with pytest.raises(InvalidGold, match="source digest mismatch"):
        validate_manifest(tmp_path, {"queries": [], "source_digest": "wrong"})


def test_interpreter_descriptor_hashes_canonical_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    interpreter = tmp_path / "python.exe"
    interpreter.write_bytes(b"isolated interpreter")

    def fake_run(*args: object, **kwargs: object) -> object:
        return type(
            "Completed",
            (),
            {
                "returncode": 0,
                "stdout": '{"major_minor":"3.13","distributions":[]}',
                "stderr": "",
            },
        )()

    monkeypatch.setattr(
        "cerberus_bench.python_tool_experiment.subprocess.run", fake_run
    )
    descriptor = interpreter_descriptor(interpreter)
    without_digest = {
        key: value for key, value in descriptor.items() if key != "digest"
    }
    assert descriptor["interpreter_sha256"]
    assert descriptor["digest"] == canonical_digest(without_digest)


def test_tooling_setup_reuses_verified_bindings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from cerberus_bench.python_tool_experiment import (
        SCIP_SCHEMA_REVISION,
        file_digest,
        prepare_tooling,
    )

    bindings = tmp_path / "bindings"
    bindings.mkdir()
    (bindings / "scip_pb2.py").write_text("# generated\n", encoding="utf-8")
    schema = tmp_path / "scip-schema" / "scip.proto"
    schema.parent.mkdir()
    schema.write_text("syntax = 'proto3';\n", encoding="utf-8")
    python = tmp_path / "python.exe"
    python.touch()
    expected = {
        "status": "available",
        "python": str(python),
        "bindings": str(bindings),
        "schema_revision": SCIP_SCHEMA_REVISION,
        "schema_sha256": file_digest(schema),
    }
    (tmp_path / "tooling-setup.json").write_text(json.dumps(expected), encoding="utf-8")

    def _fail_subprocess(*_args: object, **_kwargs: object) -> None:
        pytest.fail("setup should be reused")

    monkeypatch.setattr("subprocess.run", _fail_subprocess)
    actual_python, actual_setup = prepare_tooling(tmp_path, bindings)
    assert actual_python == python
    assert actual_setup == expected
