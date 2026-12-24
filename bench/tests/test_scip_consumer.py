from __future__ import annotations

from collections.abc import Sequence
import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace as NS, SimpleNamespace
from typing import Any

import pytest
from cerberus_bench.scip_consumer import SCHEMA_REVISION, Consumer, serve


def occurrence(symbol: str, line: int, start: int, end: int, roles: int) -> SimpleNamespace:
    return NS(symbol=symbol, range=[line, start, end], symbol_roles=roles)


def document(
    path: str, occurrences: Sequence[SimpleNamespace], encoding: int = 3
) -> SimpleNamespace:
    return NS(relative_path=path, occurrences=occurrences, position_encoding=encoding)


class IndexFactory:
    index: SimpleNamespace | None = None

    def __call__(self) -> SimpleNamespace | None:
        return self.index


def _noop_parse(_data: bytes) -> None:
    return None


def _empty_metadata(_m: object) -> dict[str, object]:
    return {}


def setup_consumer(
    tmp_path: Path, docs: Sequence[SimpleNamespace], encoding: int = 1
) -> tuple[Consumer, dict[str, Any], Path]:
    (tmp_path / "a.py").write_text("def foo():\n  foo()\n", encoding="utf-8")
    (tmp_path / "b.py").write_text("def foo():\n", encoding="utf-8")
    metadata = NS(project_root=tmp_path.as_uri(), text_document_encoding=encoding)
    factory = IndexFactory()
    factory.index = NS(
        metadata=metadata, documents=docs, ParseFromString=_noop_parse
    )

    def _metadata(m: Any) -> dict[str, object]:
        return {
            "project_root": m.project_root,
            "text_document_encoding": m.text_document_encoding,
        }

    consumer = Consumer(factory, _metadata)
    index = tmp_path / "index.scip"
    index.write_bytes(b"test-index")
    response = consumer.load(
        {
            "op": "load",
            "index": str(index),
            "source_root": str(tmp_path),
            "descriptor": {"tag": "env"},
        }
    )
    return consumer, response, index


def test_load_preserves_digest_metadata_and_descriptor(tmp_path: Path) -> None:
    _consumer, response, index = setup_consumer(tmp_path, [document("a.py", [])])
    assert response["status"] == "ok"
    assert response["index_digest"] == hashlib.sha256(index.read_bytes()).hexdigest()
    assert response["descriptor"] == {"tag": "env"}
    assert response["metadata"]["text_document_encoding"] == 1
    assert response["schema_revision"] == SCHEMA_REVISION
    assert response["document_count"] == 1


def test_reference_lookup_is_exact_and_scoped_for_local_symbols(tmp_path: Path) -> None:
    local = "local x"
    a = document("a.py", [occurrence(local, 0, 4, 7, 1), occurrence(local, 1, 2, 5, 2)])
    b = document("b.py", [occurrence(local, 0, 4, 7, 1)])
    consumer, _, _ = setup_consumer(tmp_path, [a, b])
    result = consumer.handle(
        {"op": "references", "path": "a.py", "line": 1, "column": 5}
    )
    assert result["status"] == "ok"
    assert result["symbol"] == local
    assert [item["path"] for item in result["occurrences"]] == ["a.py", "a.py"]
    assert result["occurrences"][1]["range"] == {
        "start": {"line": 2, "column": 3},
        "end": {"line": 2, "column": 6},
    }
    assert result["definition"]["native_range"] == [0, 4, 7]


def test_nonlocal_references_cross_documents(tmp_path: Path) -> None:
    symbol = "scip-python python pkg 1.0 pkg/foo()."
    a = document("a.py", [occurrence(symbol, 0, 4, 7, 1)])
    b = document("b.py", [occurrence(symbol, 0, 4, 7, 2)])
    consumer, _, _ = setup_consumer(tmp_path, [a, b])
    result = consumer.handle(
        {"op": "references", "path": "a.py", "line": 1, "column": 5}
    )
    assert [item["path"] for item in result["occurrences"]] == ["a.py", "b.py"]
    assert [item["symbol_roles"] for item in result["occurrences"]] == [1, 2]


def test_unspecified_document_encoding_requires_override_and_converts_utf16(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("def 🚀foo():\n", encoding="utf-8")
    doc = document("a.py", [occurrence("symbol", 0, 6, 9, 1)], encoding=0)
    consumer, _response, _ = setup_consumer(tmp_path, [doc])
    missing = consumer.handle(
        {"op": "references", "path": "a.py", "line": 1, "column": 7}
    )
    assert missing["status"] == "error"
    assert missing["error"]["code"] == "unsupported_position_encoding"

    consumer.load(
        {
            "op": "load",
            "index": str(tmp_path / "index.scip"),
            "source_root": str(tmp_path),
            "position_encoding_override": 2,
        }
    )
    result = consumer.handle(
        {"op": "references", "path": "a.py", "line": 1, "column": 7}
    )
    assert result["status"] == "ok"
    assert result["definition"]["range"]["start"]["column"] == 7
    assert result["position_encoding_override"] == 2


@pytest.mark.parametrize("override", [0, 4, True, "utf16", None])
def test_load_rejects_invalid_position_encoding_override(
    tmp_path: Path, override: object
) -> None:
    consumer, _, _ = setup_consumer(tmp_path, [])
    result = consumer.handle(
        {
            "op": "load",
            "index": str(tmp_path / "index.scip"),
            "source_root": str(tmp_path),
            "position_encoding_override": override,
        }
    )
    assert result["status"] == "error"
    assert result["error"]["code"] == "invalid_position_encoding_override"


def test_explicit_document_encoding_wins_over_valid_override(tmp_path: Path) -> None:
    consumer, _, _ = setup_consumer(
        tmp_path, [document("a.py", [occurrence("symbol", 0, 2, 5, 1)], encoding=2)]
    )
    (tmp_path / "a.py").write_text("🚀foo\n", encoding="utf-8")
    consumer.load(
        {
            "op": "load",
            "index": str(tmp_path / "index.scip"),
            "source_root": str(tmp_path),
            "position_encoding_override": 1,
        }
    )
    result = consumer.handle(
        {"op": "references", "path": "a.py", "line": 1, "column": 2}
    )
    assert result["definition"]["range"]["start"]["column"] == 2
    assert result["definition"]["position_encoding"] == 2


def test_range_conversion_utf16_and_four_values(tmp_path: Path) -> None:
    doc = document("a.py", [occurrence("symbol", 0, 2, 5, 1)], encoding=2)
    consumer, _, _ = setup_consumer(tmp_path, [doc])
    (tmp_path / "a.py").write_text("🚀foo\n", encoding="utf-8")
    result = consumer.handle(
        {"op": "references", "path": "a.py", "line": 1, "column": 2}
    )
    assert result["status"] == "ok"
    # UTF-16 units: the rocket consumes two; convert to one-based code points.
    assert result["definition"]["range"] == {
        "start": {"line": 1, "column": 2},
        "end": {"line": 1, "column": 5},
    }
    four = NS(symbol="symbol", range=[0, 2, 0, 5], symbol_roles=1)
    doc.occurrences = [four]
    consumer.source_lines.clear()
    result = consumer.handle(
        {"op": "references", "path": "a.py", "line": 1, "column": 2}
    )
    assert result["definition"]["native_range"] == [0, 2, 0, 5]


def test_definition_ambiguity_and_missing_are_explicit(tmp_path: Path) -> None:
    doc = document(
        "a.py", [occurrence("one", 0, 4, 7, 1), occurrence("two", 0, 4, 7, 1)]
    )
    consumer, _, _ = setup_consumer(tmp_path, [doc])
    ambiguous = consumer.handle(
        {"op": "references", "path": "a.py", "line": 1, "column": 5}
    )
    assert ambiguous["error"]["code"] == "ambiguous_definition"
    missing = consumer.handle(
        {"op": "references", "path": "a.py", "line": 2, "column": 1}
    )
    assert missing["error"]["code"] == "missing_definition"
    absent = consumer.handle(
        {"op": "references", "path": "not-indexed.py", "line": 1, "column": 1}
    )
    assert absent["error"]["code"] == "missing_document"


def test_empty_index_returns_missing_definition_not_a_match(tmp_path: Path) -> None:
    consumer, response, _ = setup_consumer(tmp_path, [])
    assert response["document_count"] == 0
    assert (
        consumer.handle({"op": "references", "path": "a.py", "line": 1, "column": 1})[
            "error"
        ]["code"]
        == "missing_document"
    )


@pytest.mark.parametrize(
    "path",
    [
        "../outside.py",
        r"..\outside.py",
        r"dir\..\outside.py",
        "/absolute.py",
        r"\absolute.py",
        r"C:\absolute.py",
        "C:relative.py",
        r"\\server\share\file.py",
        "dir//file.py",
        r"dir\.\file.py",
    ],
)
def test_load_validates_source_document_paths(tmp_path: Path, path: str) -> None:
    factory = IndexFactory()
    factory.index = NS(
        metadata=NS(project_root=tmp_path.as_uri(), text_document_encoding=1),
        documents=[document(path, [])],
        ParseFromString=_noop_parse,
    )
    index = tmp_path / "index.scip"
    index.write_bytes(b"x")
    response = Consumer(factory, _empty_metadata).handle(
        {"op": "load", "index": str(index), "source_root": str(tmp_path)}
    )
    assert response["error"]["code"] == "invalid_path"


def test_windows_paths_match_canonical_queries_and_local_symbols(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("def foo():\n  foo()\n", encoding="utf-8")
    (tmp_path / "pkg" / "b.py").write_text("def foo():\n", encoding="utf-8")
    symbol = "local x"
    a = document(
        r"pkg\a.py", [occurrence(symbol, 0, 4, 7, 1), occurrence(symbol, 1, 2, 5, 2)]
    )
    b = document(r"pkg\b.py", [occurrence(symbol, 0, 4, 7, 1)])
    consumer, _, _ = setup_consumer(tmp_path, [a, b])
    for path in ("pkg/a.py", r"pkg\a.py"):
        result = consumer.handle(
            {"op": "references", "path": path, "line": 1, "column": 5}
        )
        assert result["status"] == "ok"
        assert result["definition"]["path"] == "pkg/a.py"
        assert [item["path"] for item in result["occurrences"]] == [
            "pkg/a.py",
            "pkg/a.py",
        ]


def test_mixed_slash_documents_have_canonical_duplicate_detection(tmp_path: Path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("def foo():\n", encoding="utf-8")
    factory = IndexFactory()
    factory.index = NS(
        metadata=NS(project_root=tmp_path.as_uri(), text_document_encoding=1),
        documents=[document("pkg/a.py", []), document(r"pkg\a.py", [])],
        ParseFromString=_noop_parse,
    )
    index = tmp_path / "index.scip"
    index.write_bytes(b"x")
    response = Consumer(factory, _empty_metadata).handle(
        {"op": "load", "index": str(index), "source_root": str(tmp_path)}
    )
    assert response["error"]["code"] == "duplicate_document"


def test_jsonl_persistent_protocol_handles_multiple_requests(tmp_path: Path) -> None:
    symbol = "scip-python python pkg 1 pkg/foo()."
    doc = document("a.py", [occurrence(symbol, 0, 4, 7, 1)])
    consumer, _, _ = setup_consumer(tmp_path, [doc])
    src = io.StringIO(
        json.dumps({"op": "references", "path": "a.py", "line": 1, "column": 5})
        + "\n"
        + "{bad\n"
        + json.dumps({"op": "unknown"})
        + "\n"
    )
    out = io.StringIO()
    serve(consumer, src, out)
    lines = [json.loads(line) for line in out.getvalue().splitlines()]
    assert [item["status"] for item in lines] == ["ok", "error", "error"]
    assert lines[1]["error"]["code"] == "invalid_json"
    assert lines[2]["error"]["code"] == "unknown_operation"
