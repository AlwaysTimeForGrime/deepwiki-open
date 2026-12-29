"""Domain types for the subset of a SCIP index that Reflex consumes.

No protobuf types or wire-format concerns appear here. The ingestion adapter
decodes an index into these records; stages and helpers see symbol identity,
roles, ranges, and document identity only.
"""

from __future__ import annotations

from dataclasses import dataclass, field

# SCIP ``SymbolRole`` definitions used by Reflex. The wire format packs roles
# as bit flags; definition is bit 0.
DEFINITION_SYMBOL_ROLE = 1

# SCIP ``PositionEncoding`` values. Kept as plain integers so decoded indexes
# preserve unknown future enum values without failing construction.
UNSPECIFIED_POSITION_ENCODING = 0
UTF8_CODE_UNIT_OFFSET_FROM_LINE_START = 1
UTF16_CODE_UNIT_OFFSET_FROM_LINE_START = 2
UTF32_CODE_UNIT_OFFSET_FROM_LINE_START = 3


@dataclass(frozen=True, slots=True)
class ScipMetadata:
    """Index-level identity and format metadata."""

    project_root: str = ""
    protocol_version: int = 0
    text_document_encoding: int = 0
    tool_name: str = ""
    tool_version: str = ""


@dataclass(frozen=True, slots=True)
class ScipOccurrence:
    """One symbol occurrence at a source range.

    ``range`` is the SCIP range tuple: either three values ``(line, start_col,
    end_col)`` for a single-line occurrence or four values ``(start_line,
    start_col, end_line, end_col)`` for a multi-line occurrence. Lines are
    zero-based; columns use the document's position encoding.
    """

    symbol: str
    symbol_roles: int = 0
    range: tuple[int, ...] = ()

    @property
    def is_definition(self) -> bool:
        """Whether this occurrence defines its symbol."""
        return bool(self.symbol_roles & DEFINITION_SYMBOL_ROLE)


@dataclass(frozen=True, slots=True)
class ScipRelationship:
    """A relationship attached to a symbol definition."""

    symbol: str
    is_implementation: bool = False
    is_reference: bool = False
    is_type_definition: bool = False
    is_definition: bool = False


@dataclass(frozen=True, slots=True)
class ScipSymbolInfo:
    """Information about a symbol defined in a document."""

    symbol: str
    relationships: tuple[ScipRelationship, ...] = ()
    kind: int = 0
    display_name: str = ""


@dataclass(frozen=True, slots=True)
class ScipDocument:
    """One indexed source document."""

    relative_path: str
    occurrences: tuple[ScipOccurrence, ...] = ()
    symbols: tuple[ScipSymbolInfo, ...] = ()
    position_encoding: int = UNSPECIFIED_POSITION_ENCODING
    language: str = ""


@dataclass(frozen=True, slots=True)
class ScipIndex:
    """A decoded, validated SCIP index."""

    metadata: ScipMetadata = field(default_factory=ScipMetadata)
    documents: tuple[ScipDocument, ...] = ()

    def occurrences(self):
        """Yield every occurrence across all documents, in index order."""
        for document in self.documents:
            yield from document.occurrences
