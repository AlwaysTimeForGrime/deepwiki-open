"""Ordered graph operations with a portable Cypher write contract.

SetProp uses MATCH and SET; RemoveProp uses MATCH and REMOVE. UpsertNode
merges an exact node identity, adds its labels, and patches properties.
UpsertEdge resolves both endpoints and merges the exact relationship
identity before patching its properties. Incremental execution must resolve
both endpoints at each edge upsert and reject attempts to rebind an edge
identity to another type or endpoints. Legacy GraphView replay can build
records before their endpoints; snapshot publication validates the final
graph. DeleteNode uses DETACH DELETE, and DeleteEdges deletes relationships
selected by type, properties, and endpoints. Missing targets for SetProp,
RemoveProp, and the deletes are no-ops.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from math import isfinite
from typing import Any, TypeGuard

from .idents import safe_cypher_ident
from .records import EdgeKey, NodeKey

# Cypher property domain enforced by ``is_property_value``/``_freeze_property``:
# bool/int64/finite-float/str scalars and homogeneous lists of them. Public op
# surfaces accept any scalar sequence; the runtime check is stricter — only
# ``list`` instances with uniform scalar items pass, and int64 range, float
# finiteness, and list homogeneity cannot be expressed in the type.
type ScalarProp = bool | int | float | str
type PropertyValue = ScalarProp | Sequence[ScalarProp]
type FrozenPropValue = ScalarProp | tuple[ScalarProp, ...]


def _is_scalar_prop(value: object) -> bool:
    if type(value) in (bool, str):
        return True
    if type(value) is int:
        return -(2**63) <= value < 2**63
    if type(value) is float:
        return isfinite(value)
    return False


def is_property_value(value: object) -> TypeGuard[ScalarProp | list[ScalarProp]]:
    """Whether ``value`` is in the Cypher property domain.

    Scalars (``bool``, ``int`` in the int64 range, finite ``float``,
    ``str``) and homogeneous lists of valid scalars qualify; everything
    else — including ``tuple``, ``dict``, and mixed-type lists — does
    not.
    """
    if _is_scalar_prop(value):
        return True
    if isinstance(value, list):
        if not value:
            return True
        item_type = type(value[0])
        return item_type in (bool, str, int, float) and all(
            type(item) is item_type and _is_scalar_prop(item) for item in value
        )
    return False


def _freeze_property(value: object) -> FrozenPropValue:
    if not is_property_value(value):
        raise ValueError(f"invalid Cypher property value: {value!r}")
    if isinstance(value, list):
        return tuple(value)
    return value


def _read_property(value: FrozenPropValue) -> PropertyValue:
    return list(value) if isinstance(value, tuple) else value


class _OpProperties(Mapping[str, PropertyValue]):
    """Freeze validated values and return lists in the public property view."""

    def __init__(self, props: Mapping[str, PropertyValue]) -> None:
        self._values: dict[str, FrozenPropValue] = {
            safe_cypher_ident(name): _freeze_property(value) for name, value in props.items()
        }

    def __getitem__(self, key: str) -> PropertyValue:
        return _read_property(self._values[key])

    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)


def matches_property(actual: Any, expected: PropertyValue) -> bool:
    """Compare a property without Python's boolean/integer equivalence."""
    if isinstance(actual, bool) or isinstance(expected, bool):
        return type(actual) is type(expected) and actual == expected
    if isinstance(actual, list) and isinstance(expected, list):
        return len(actual) == len(expected) and all(
            matches_property(a, b) for a, b in zip(actual, expected, strict=True)
        )
    return actual == expected


def _check_key_scalar(part: Any) -> None:
    # Graph keys use ordinary Python tuples. Restrict numeric components to
    # integers, so False, 0 and 0.0 cannot silently identify the same record.
    if (type(part) is str and part) or (type(part) is int and -(2**63) <= part < 2**63):
        return
    raise ValueError(f"invalid graph key component: {part!r}")


def _check_node_key(key: NodeKey) -> None:
    if not isinstance(key, tuple) or not key:
        raise ValueError(f"invalid node key: {key!r}")
    for part in key:
        _check_key_scalar(part)


_CALL_SITE_KEY_LENGTHS = {
    "CALLS_EXTERNAL": 6,
    "CALLS_RUNTIME": 6,
    "REFERENCES": 5,
    "REFERENCES_EXTERNAL": 5,
}


def _check_edge_key(key: EdgeKey, kind: str, start: NodeKey, end: NodeKey) -> None:
    if not isinstance(key, tuple) or not key:
        raise ValueError(f"invalid edge key: {key!r}")
    for index, part in enumerate(key):
        if isinstance(part, tuple):
            _check_node_key(part)
        elif (
            part is None
            and index == 4
            and len(key) == _CALL_SITE_KEY_LENGTHS.get(kind)
            and key[:3] == (kind, start, end)
            and type(key[3]) is int
        ):
            # These identities include an explicit slot for an unknown column.
            continue
        else:
            _check_key_scalar(part)


@dataclass(frozen=True, init=False)
class SetProp:
    """Set one property on an existing node (the spans stage's write)."""

    node: NodeKey
    prop: str
    _value: FrozenPropValue = field(repr=False)
    __match_args__ = ("node", "prop", "value")

    def __init__(self, node: NodeKey, prop: str, value: PropertyValue) -> None:
        _check_node_key(node)
        object.__setattr__(self, "node", node)
        object.__setattr__(self, "prop", safe_cypher_ident(prop))
        object.__setattr__(self, "_value", _freeze_property(value))

    @property
    def value(self) -> PropertyValue:
        return _read_property(self._value)


@dataclass(frozen=True)
class RemoveProp:
    """Remove one property from an existing node (Cypher ``SET n.p = null``).

    A missing node or absent property is a no-op.
    """

    node: NodeKey
    prop: str

    def __post_init__(self) -> None:
        _check_node_key(self.node)
        safe_cypher_ident(self.prop)


@dataclass(frozen=True)
class UpsertNode:
    """MERGE a node by key and SET the given properties."""

    key: NodeKey
    labels: frozenset[str]
    props: Mapping[str, PropertyValue]

    def __post_init__(self) -> None:
        _check_node_key(self.key)
        object.__setattr__(self, "labels", frozenset(map(safe_cypher_ident, self.labels)))
        object.__setattr__(self, "props", _OpProperties(self.props))


@dataclass(frozen=True)
class UpsertEdge:
    """MERGE an edge by key and SET the given properties."""

    key: EdgeKey
    type: str
    start: NodeKey
    end: NodeKey
    props: Mapping[str, PropertyValue]

    def __post_init__(self) -> None:
        safe_cypher_ident(self.type)
        _check_node_key(self.start)
        _check_node_key(self.end)
        _check_edge_key(self.key, self.type, self.start, self.end)
        object.__setattr__(self, "props", _OpProperties(self.props))


@dataclass(frozen=True)
class DeleteNode:
    """Detach-delete a node and every incident edge, including self-loops.

    A missing key is a no-op. Operations later in the same batch observe the
    deletion; the input view is never mutated.
    """

    key: NodeKey

    def __post_init__(self) -> None:
        _check_node_key(self.key)


@dataclass(frozen=True)
class DeleteEdges:
    """Delete edges matching a selector.

    ``edge_type`` restricts the type; ``props`` are equality conditions on
    edge properties; ``start_in``/``end_in`` optionally restrict to edges
    whose start/end node is one of the given node keys. An empty set selects
    no edges; None leaves it unrestricted.
    """

    edge_type: str
    props: Mapping[str, PropertyValue] = field(default_factory=dict)
    start_in: frozenset[NodeKey] | None = None
    end_in: frozenset[NodeKey] | None = None

    def __post_init__(self) -> None:
        safe_cypher_ident(self.edge_type)
        object.__setattr__(self, "props", _OpProperties(self.props))
        if self.start_in is not None:
            for key in self.start_in:
                _check_node_key(key)
            object.__setattr__(self, "start_in", frozenset(self.start_in))
        if self.end_in is not None:
            for key in self.end_in:
                _check_node_key(key)
            object.__setattr__(self, "end_in", frozenset(self.end_in))


Op = SetProp | RemoveProp | UpsertNode | UpsertEdge | DeleteNode | DeleteEdges
