"""Decode protobuf SCIP wire artifacts into Reflex's domain index."""

from __future__ import annotations

from pathlib import Path
from typing import override
from urllib.parse import unquote, urlparse
from urllib.request import url2pathname

from ...model.scip.index import (
    ScipDocument,
    ScipIndex,
    ScipMetadata,
    ScipOccurrence,
    ScipRelationship,
    ScipSymbolInfo,
)
from ...ports.scip.ingestion import ScipDecoder
from .pb2 import scip_pb2


def _project_root_path(project_root: str) -> Path | None:
    uri = urlparse(project_root)
    if uri.scheme != "file":
        return None
    return Path(url2pathname(unquote(uri.path))).resolve()


def _to_domain(proto: scip_pb2.Index) -> ScipIndex:
    metadata = ScipMetadata(
        project_root=proto.metadata.project_root,
        protocol_version=proto.metadata.version,
        text_document_encoding=proto.metadata.text_document_encoding,
        tool_name=proto.metadata.tool_info.name,
        tool_version=proto.metadata.tool_info.version,
    )
    documents = []
    for doc in proto.documents:
        occurrences = tuple(
            ScipOccurrence(
                symbol=occ.symbol,
                symbol_roles=int(occ.symbol_roles),
                range=tuple(int(value) for value in occ.range),
            )
            for occ in doc.occurrences
        )
        symbols = tuple(
            ScipSymbolInfo(
                symbol=sym.symbol,
                relationships=tuple(
                    ScipRelationship(
                        symbol=rel.symbol,
                        is_implementation=bool(rel.is_implementation),
                        is_reference=bool(rel.is_reference),
                        is_type_definition=bool(rel.is_type_definition),
                        is_definition=bool(rel.is_definition),
                    )
                    for rel in sym.relationships
                ),
                kind=int(sym.kind),
                display_name=sym.display_name,
            )
            for sym in doc.symbols
        )
        documents.append(
            ScipDocument(
                relative_path=doc.relative_path,
                occurrences=occurrences,
                symbols=symbols,
                position_encoding=int(doc.position_encoding),
                language=doc.language,
            )
        )
    return ScipIndex(metadata=metadata, documents=tuple(documents))


def decode_bytes(
    data: bytes,
    *,
    path_label: str = "<bytes>",
    root_rebind: Path | None = None,
    expected_root: Path | None = None,
    exit_code: int | None = None,
) -> ScipIndex:
    """Decode raw SCIP protobuf bytes into a validated domain index."""
    ran = f" (pyrefly exited {exit_code})" if exit_code is not None else ""
    if not data:
        raise SystemExit(f"no usable SCIP index at {path_label}{ran}")
    proto = scip_pb2.Index()
    proto.ParseFromString(data)
    if not proto.documents:
        raise SystemExit(
            f"{path_label} is not a usable SCIP index: zero documents{ran}"
        )
    if root_rebind is not None:
        proto.metadata.project_root = root_rebind.resolve().as_uri()
    if expected_root is not None:
        root = expected_root.resolve()
        produced = _project_root_path(proto.metadata.project_root)
        if produced != root:
            raise SystemExit(
                f"{path_label} indexes "
                f"{produced or proto.metadata.project_root}, "
                f"not {root} — refusing to build edges against the wrong project"
            )
    return _to_domain(proto)


def decode_index_file(
    path: Path,
    *,
    root_rebind: Path | None = None,
    expected_root: Path | None = None,
    exit_code: int | None = None,
) -> ScipIndex:
    """Decode a SCIP artifact file into a validated domain index."""
    ran = f" (pyrefly exited {exit_code})" if exit_code is not None else ""
    if not path.is_file() or path.stat().st_size == 0:
        raise SystemExit(f"no usable SCIP index at {path}{ran}")
    return decode_bytes(
        path.read_bytes(),
        path_label=str(path),
        root_rebind=root_rebind,
        expected_root=expected_root,
        exit_code=exit_code,
    )


class PyreflyScipDecoder(ScipDecoder):
    """Decode Pyrefly-emitted SCIP protobuf artifacts."""

    @override
    def decode(
        self,
        path: Path,
        *,
        root_rebind: Path | None = None,
        expected_root: Path | None = None,
    ) -> ScipIndex:
        return decode_index_file(
            Path(path), root_rebind=root_rebind, expected_root=expected_root
        )

    def decode_with_context(
        self,
        path: Path,
        *,
        root_rebind: Path | None = None,
        expected_root: Path | None = None,
        exit_code: int | None = None,
    ) -> ScipIndex:
        """Decode with optional generator exit context in error messages."""
        return decode_index_file(
            Path(path),
            root_rebind=root_rebind,
            expected_root=expected_root,
            exit_code=exit_code,
        )


def validate_index(
    out: Path,
    root: Path,
    exit_code: int | None = None,
) -> ScipIndex:
    """Decode and validate a SCIP file against the expected project root."""
    return PyreflyScipDecoder().decode_with_context(
        Path(out), expected_root=Path(root), exit_code=exit_code
    )


__all__ = ["PyreflyScipDecoder", "decode_bytes", "decode_index_file", "validate_index"]
