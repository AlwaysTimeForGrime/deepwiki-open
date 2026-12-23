"""Resolve symbols to graph identities for snapshot exploration."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from ...model.graph.records import Node, NodeKey
from ...ports.graph.reader import GraphReader

_EXTERNAL_LABELS = frozenset({"ExternalFunction", "ExternalClass"})
_Status = Literal["missing", "unique", "ambiguous"]


@dataclass(frozen=True, slots=True)
class SymbolCandidate:
    """One symbol candidate resolved to its stable graph identity."""

    key: NodeKey
    display_name: str
    labels: frozenset[str]
    path: str | None = None
    line_number: int | None = None

    @property
    def node_key(self) -> NodeKey:
        return self.key

    @property
    def location(self) -> str | None:
        if self.path and self.line_number is not None:
            return f"{self.path}:{self.line_number}"
        return self.path


@dataclass(frozen=True, slots=True)
class SymbolLookup:
    """Deterministic symbol lookup result with match status."""

    status: _Status
    candidates: tuple[SymbolCandidate, ...]

    def __len__(self) -> int:
        return len(self.candidates)

    def __iter__(self):
        return iter(self.candidates)

    def __getitem__(self, index: int) -> SymbolCandidate:
        return self.candidates[index]


def _stable_part(value: Any) -> tuple[Any, ...]:
    if isinstance(value, tuple):
        return ("tuple", tuple(_stable_part(item) for item in value))
    if isinstance(value, bool):
        return ("bool", int(value))
    if isinstance(value, (int, float)):
        return ("number", value)
    if isinstance(value, str):
        return ("str", value)
    if value is None:
        return ("none",)
    return (type(value).__name__, repr(value))


def _stable_key(key: NodeKey) -> tuple[Any, ...]:
    return tuple(_stable_part(item) for item in key)


def _int_prop(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _searchable_texts(node: Node) -> tuple[str, ...]:
    texts: list[str] = []
    for field in ("name", "path", "qualified_name"):
        value = node.props.get(field)
        if isinstance(value, str) and value:
            texts.append(value)
    return tuple(texts)


def _candidate(key: NodeKey, node: Node) -> SymbolCandidate:
    props = node.props
    display: str | None = None
    for field in ("name", "qualified_name", "path"):
        value = props.get(field)
        if isinstance(value, str) and value:
            display = value
            break
    if display is None:
        display = str(key)

    raw_path = props.get("path")
    path = raw_path if isinstance(raw_path, str) and raw_path else None
    line_number = _int_prop(props.get("line_number"))
    if line_number is None:
        line_number = _int_prop(props.get("start_line"))
    return SymbolCandidate(
        key=key,
        display_name=display,
        labels=frozenset(node.labels),
        path=path,
        line_number=line_number,
    )


def _candidate_order(candidate: SymbolCandidate) -> tuple[Any, ...]:
    return (
        candidate.path or "",
        candidate.line_number if candidate.line_number is not None else -1,
        candidate.display_name,
        tuple(sorted(candidate.labels)),
        _stable_key(candidate.key),
    )


def lookup_symbols(
    graph: GraphReader,
    term: str,
    *,
    label: str | None = None,
    external: bool = False,
) -> tuple[SymbolCandidate, ...]:
    """Return deterministic candidates matching ``term`` on a graph reader."""
    candidates: list[SymbolCandidate] = []
    for key, node in graph.nodes().items():
        has_external_label = bool(node.labels & _EXTERNAL_LABELS)
        if external:
            if not has_external_label:
                continue
        elif has_external_label:
            continue
        if label is not None and label not in node.labels:
            continue
        if not any(term in text for text in _searchable_texts(node)):
            continue
        candidates.append(_candidate(key, node))
    candidates.sort(key=_candidate_order)
    return tuple(candidates)


def find_symbols(
    graph: GraphReader,
    term: str,
    *,
    label: str | None = None,
    external: bool = False,
) -> SymbolLookup:
    """Resolve a term to missing, unique, or ambiguous typed candidates."""
    candidates = lookup_symbols(graph, term, label=label, external=external)
    if not candidates:
        status: _Status = "missing"
    elif len(candidates) == 1:
        status = "unique"
    else:
        status = "ambiguous"
    return SymbolLookup(status=status, candidates=candidates)


__all__ = ["SymbolCandidate", "SymbolLookup", "find_symbols", "lookup_symbols"]
