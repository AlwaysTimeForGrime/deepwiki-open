"""Resolve symbols to graph identities for snapshot exploration."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal, override

from ...model.graph.records import EdgeKey, Node, NodeKey
from ...ports.graph.reader import GraphReader

_EXTERNAL_LABELS = frozenset({"ExternalFunction", "ExternalClass"})
type LookupStatus = Literal["missing", "unique", "ambiguous"]


@dataclass(frozen=True, slots=True)
class SymbolCandidate:
    """One symbol candidate resolved to its stable graph identity."""

    key: NodeKey
    display_name: str
    labels: frozenset[str]
    path: str | None = None
    line_number: int | None = None
    match_tier: int = 0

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
    """Base type for deterministic symbol lookup outcomes."""

    @property
    def candidates(self) -> tuple[SymbolCandidate, ...]:
        raise NotImplementedError

    def __len__(self) -> int:
        return len(self.candidates)

    def __iter__(self) -> Iterator[SymbolCandidate]:
        return iter(self.candidates)

    def __getitem__(self, index: int) -> SymbolCandidate:
        return self.candidates[index]


@dataclass(frozen=True, slots=True)
class MissingSymbolLookup(SymbolLookup):
    """Lookup outcome when no symbol matches the query scope."""

    status: Literal["missing"] = "missing"

    @property
    @override
    def candidates(self) -> tuple[SymbolCandidate, ...]:
        return ()


@dataclass(frozen=True, slots=True)
class UniqueSymbolLookup(SymbolLookup):
    """Lookup outcome carrying the single unambiguous candidate."""

    candidate: SymbolCandidate
    status: Literal["unique"] = "unique"

    @property
    @override
    def candidates(self) -> tuple[SymbolCandidate, ...]:
        return (self.candidate,)


@dataclass(frozen=True, slots=True)
class AmbiguousSymbolLookup(SymbolLookup):
    """Lookup outcome when multiple distinct candidates match."""

    _candidates: tuple[SymbolCandidate, ...]
    status: Literal["ambiguous"] = "ambiguous"

    @property
    @override
    def candidates(self) -> tuple[SymbolCandidate, ...]:
        return self._candidates


type SymbolLookupOutcome = (
    MissingSymbolLookup | UniqueSymbolLookup | AmbiguousSymbolLookup
)


def _stable_part(value: object) -> tuple[object, ...]:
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


def _stable_key(key: NodeKey | EdgeKey) -> tuple[object, ...]:
    return tuple(_stable_part(item) for item in key)


def _int_prop(value: object) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


def _searchable_texts(node: Node) -> tuple[str, ...]:
    """Return the fields a lookup term is matched against.

    Path matching prefers ``relative_path`` (repository-relative) over the
    absolute ``path`` so checkout-directory substrings cannot match every
    symbol; nodes without ``relative_path`` fall back to ``path``.
    """
    texts: list[str] = []
    for field in ("name", "qualified_name"):
        value = node.props.get(field)
        if isinstance(value, str) and value:
            texts.append(value)
    path = node.props.get("relative_path")
    if not (isinstance(path, str) and path):
        path = node.props.get("path")
    if isinstance(path, str) and path:
        texts.append(path)
    return tuple(texts)


def _match_tier(node: Node, term: str) -> int:
    """Rank exact ``name``/``qualified_name`` matches ahead of substrings."""
    for field in ("name", "qualified_name"):
        value = node.props.get(field)
        if isinstance(value, str) and value == term:
            return 0
    return 1


def _candidate(key: NodeKey, node: Node, term: str) -> SymbolCandidate:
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
        match_tier=_match_tier(node, term),
    )


def _candidate_order(candidate: SymbolCandidate) -> tuple[object, ...]:
    return (
        candidate.match_tier,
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
    """Return deterministic candidates matching ``term`` on a graph reader.

    ``term`` is a case-sensitive substring matched against ``name``,
    ``qualified_name``, and the repository-relative path (``relative_path``
    when present, otherwise the absolute ``path``). Candidates whose ``name``
    or ``qualified_name`` equals ``term`` exactly sort before substring-only
    matches; remaining ties order by path, line, display name, labels, and
    key, so distinct keys with identical display names stay distinct.

    An empty ``term`` matches every node in scope; combine it with ``label``
    or ``external`` to enumerate nodes of a kind. Internal lookups exclude
    ``ExternalFunction``/``ExternalClass`` nodes unless ``external=True``.
    """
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
        candidates.append(_candidate(key, node, term))
    candidates.sort(key=_candidate_order)
    return tuple(candidates)


def find_symbols(
    graph: GraphReader,
    term: str,
    *,
    label: str | None = None,
    external: bool = False,
) -> SymbolLookupOutcome:
    """Resolve a term to missing, unique, or ambiguous typed candidates."""
    candidates = lookup_symbols(graph, term, label=label, external=external)
    match len(candidates):
        case 0:
            return MissingSymbolLookup()
        case 1:
            return UniqueSymbolLookup(candidate=candidates[0])
        case _:
            return AmbiguousSymbolLookup(_candidates=candidates)


__all__ = [
    "AmbiguousSymbolLookup",
    "MissingSymbolLookup",
    "SymbolCandidate",
    "SymbolLookup",
    "SymbolLookupOutcome",
    "UniqueSymbolLookup",
    "find_symbols",
    "lookup_symbols",
]
