"""Graph record and identity value types."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from math import isfinite
from typing import TypeGuard

# Cypher property domain enforced by ``is_property_value``/``changes._freeze_property``:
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


# Node key conventions. Symbol nodes carry their full MERGE identity; File and
# Repository key on path; ExternalFunction on its qualified name. Key elements
# are scalars; edge keys additionally embed whole node keys — one level of
# nesting, since edges reference nodes and never other edges.
#
# These aliases describe the shape only. Runtime validation in
# ``changes._check_key_scalar`` is stricter: node key parts must be
# non-empty strings or int64-range integers (``bool`` is excluded despite
# being an ``int`` subclass), and edge keys may contain ``None`` only in
# the call-site slot checked by ``changes._check_edge_key``.
type NodeKeyPart = str | int
type NodeKey = tuple[NodeKeyPart, ...]
type SymbolKey = tuple[str, str, str, int, int]
type EdgeKeyPart = NodeKeyPart | NodeKey | None
type EdgeKey = tuple[EdgeKeyPart, ...]


def symbol_key(label: str, name: str, path: str, line: int, occ: int) -> SymbolKey:
    """Return the (label, name, path, line, occurrence index) identity."""
    return (label, name, path, line, occ)


def file_key(path: str) -> NodeKey:
    return ("File", path)


def repo_key(path: str) -> NodeKey:
    return ("Repository", path)


def external_key(qualified_name: str) -> NodeKey:
    return ("ExternalFunction", qualified_name)


@dataclass(frozen=True)
class Node:
    labels: frozenset[str]
    props: Mapping[str, PropertyValue]


@dataclass(frozen=True)
class Edge:
    type: str
    start: NodeKey
    end: NodeKey
    props: Mapping[str, PropertyValue]


def node_labels(node: Node) -> set[str]:
    return set(node.labels)


def prop(node: Node, name: str, default: object = None) -> object:
    return node.props.get(name, default)


def prop_str(node: Node, name: str, default: str = "") -> str:
    """String view of a property; falsy values yield ``default``."""
    value = node.props.get(name)
    return default if not value else str(value)


def prop_int(node: Node, name: str, default: int = 0) -> int:
    """Integer view of a scalar property; falsy values yield ``default``."""
    value = node.props.get(name)
    if not value:
        return default
    if isinstance(value, (bool, int, float, str)):
        return int(value)
    raise TypeError(f"property {name!r} is not int-convertible: {value!r}")


def _key_part(value: object, field: str) -> NodeKeyPart:
    """Narrow an untrusted property to a legal node-key component."""
    if isinstance(value, str):
        return value
    if type(value) is int:
        return value
    raise ValueError(
        f"node key part {field!r} must be a string or integer, got {value!r}"
    )


def _prop_int(props: Mapping[str, object], name: str) -> int:
    """``int(props.get(name) or 0)`` with the same scalar coercions."""
    value = props.get(name) or 0
    if isinstance(value, (bool, int, float, str, bytes, bytearray)):
        return int(value)
    raise TypeError(
        "int() argument must be a string, a bytes-like object or a real "
        f"number, not '{type(value).__name__}'"
    )


def node_key_of(labels: Iterable[str], props: Mapping[str, object]) -> NodeKey:
    """Derive a node's identity key from its labels and properties."""
    label_set = set(labels)
    for label in ("ExternalFunction", "ExternalClass", "Module"):
        if label in label_set:
            name = _key_part(props.get("name"), "name")
            if label == "ExternalFunction":
                qn = props.get("qualified_name")
                return external_key(str(qn)) if qn else (label, "name", name)
            return (label, name)
    if "Chunk" in label_set:
        return (
            "Chunk",
            _key_part(props["path"], "path"),
            _key_part(props["chunk_index"], "chunk_index"),
        )
    if "ReflexRevision" in label_set:
        return ("ReflexRevision", _key_part(props["revision"], "revision"))
    if "ReflexEvidence" in label_set:
        return ("ReflexEvidence", _key_part(props["id"], "id"))
    if "File" in label_set:
        path = props.get("path")
        if not path:
            raise ValueError("File node missing 'path'")
        return file_key(str(path))
    if "Repository" in label_set:
        path = props.get("path")
        if not path:
            raise ValueError("Repository node missing 'path'")
        return repo_key(str(path))
    for label in ("Function", "Class", "Variable"):
        if label in label_set:
            name = props.get("name")
            path = props.get("path")
            if not name or not path:
                raise ValueError(f"{label} node missing 'name' or 'path'")
            return symbol_key(
                label,
                str(name),
                str(path),
                _prop_int(props, "line_number"),
                _prop_int(props, "occurrence_index"),
            )
    raise ValueError(f"no graph identity for labels {sorted(label_set)}")
