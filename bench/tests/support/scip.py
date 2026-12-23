"""Wire-format helpers for tests constructing SCIP artifacts."""

from __future__ import annotations

from pathlib import Path

from cerberus_bench.reflex.adapters.scip.decode import decode_bytes
from cerberus_bench.reflex.adapters.scip.pb2 import scip_pb2
from cerberus_bench.reflex.model.scip.index import ScipIndex


def encode_index(index: ScipIndex) -> bytes:
    """Encode a domain SCIP index to protobuf wire bytes for test fixtures."""
    proto = scip_pb2.Index()
    proto.metadata.project_root = index.metadata.project_root
    proto.metadata.version = index.metadata.protocol_version
    proto.metadata.text_document_encoding = index.metadata.text_document_encoding
    proto.metadata.tool_info.name = index.metadata.tool_name
    proto.metadata.tool_info.version = index.metadata.tool_version
    for doc in index.documents:
        pdoc = proto.documents.add(
            relative_path=doc.relative_path, language=doc.language
        )
        pdoc.position_encoding = doc.position_encoding
        for occ in doc.occurrences:
            pocc = pdoc.occurrences.add(
                symbol=occ.symbol, symbol_roles=occ.symbol_roles
            )
            pocc.range.extend(occ.range)
        for sym in doc.symbols:
            psym = pdoc.symbols.add(
                symbol=sym.symbol,
                kind=sym.kind,
                display_name=sym.display_name,
            )
            for rel in sym.relationships:
                prel = psym.relationships.add(
                    symbol=rel.symbol,
                    is_implementation=rel.is_implementation,
                    is_reference=rel.is_reference,
                    is_type_definition=rel.is_type_definition,
                    is_definition=rel.is_definition,
                )
    return proto.SerializeToString()


def write_index(path: Path, index: ScipIndex) -> None:
    """Write a domain SCIP index to a wire artifact."""
    path.write_bytes(encode_index(index))


def decode_wire(data: bytes) -> ScipIndex:
    """Decode wire bytes in tests that explicitly construct protobuf fixtures."""
    return decode_bytes(data)
