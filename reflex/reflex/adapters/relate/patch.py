"""Apply property-only changes to an atomic copy of a published Relate artifact."""

from __future__ import annotations

import hashlib
import os
import tempfile
from collections import Counter, defaultdict
from collections.abc import Iterable
from pathlib import Path

import relate

from ...model.graph.canonical import _canonical_props, _canonical_prop_value
from ...model.graph.changes import Op, RemoveProp, SetProp
from ...model.graph.idents import safe_cypher_ident
from ...model.graph.records import Edge, NodeKey, PropertyValue, node_key_of
from ...model.graph.snapshot import GraphSnapshot, SnapshotRef, SnapshotTarget
from ...ports.graph.reader import GraphReader
from ...ports.graph.store import (
    SnapshotUnavailableError,
    StaleSnapshotError,
    UnstampedSnapshotError,
    require_separate_target,
)
from .snapshot import _RelateExec

_BATCH = 2000

type _PropertyChanges = dict[NodeKey, dict[str, PropertyValue | None]]


def _edges(records: Iterable[Edge]) -> Counter[object]:
    # Edge keys read from Relate are snapshot-local ordinals.
    return Counter(
        (edge.type, edge.start, edge.end, _canonical_props(edge.props))
        for edge in records
    )


def property_patch(base: GraphReader, snapshot: GraphSnapshot) -> tuple[Op, ...] | None:
    """Return a lossless property delta, or require full publication."""
    if base.base_revision() != snapshot.base_revision:
        return None
    before = base.nodes()
    if before.keys() != snapshot.nodes.keys():
        return None
    if any(before[key].labels != node.labels for key, node in snapshot.nodes.items()):
        return None
    if _edges(base.edges().values()) != _edges(snapshot.edges.values()):
        return None

    ops: list[Op] = []
    for key, node in snapshot.nodes.items():
        old = before[key].props
        try:
            if node_key_of(node.labels, node.props) != key:
                return None
            for field in old.keys() - node.props.keys():
                ops.append(RemoveProp(key, field))
            for field, value in node.props.items():
                if _canonical_prop_value(old.get(field)) != _canonical_prop_value(value):
                    ops.append(SetProp(key, field, value))
        except (ValueError, KeyError, TypeError):
            return None
    return tuple(ops)


def _apply_batch(db: _RelateExec, query: str, rows: list[dict[str, object]]) -> None:
    for start in range(0, len(rows), _BATCH):
        batch = rows[start : start + _BATCH]
        result = db.execute(query, {"rows": batch})
        count = sum(int(row["c"]) for row in result)
        result.consume()
        if count != len(batch):
            raise ValueError(f"patch updated {count} of {len(batch)} resolved nodes")


def _apply_to_copy(db: _RelateExec, changes: _PropertyChanges) -> None:
    sets: list[dict[str, object]] = []
    removals: defaultdict[str, list[dict[str, object]]] = defaultdict(list)
    seen: set[NodeKey] = set()
    revisions = 0
    for row in db.execute(
        "MATCH (n) RETURN elementId(n) AS id, labels(n) AS labels, properties(n) AS props"
    ):
        labels = row["labels"]
        props = row["props"]
        key = node_key_of(labels, props)
        if key in seen:
            raise ValueError(f"duplicate graph identity {key!r}")
        seen.add(key)
        if "ReflexRevision" in labels:
            revisions += 1
        delta = changes.get(key)
        if delta is None:
            continue
        merged = dict(props)
        additions: dict[str, PropertyValue] = {}
        for field, value in delta.items():
            if value is None:
                merged.pop(field, None)
                removals[field].append({"id": row["id"]})
            else:
                merged[field] = value
                additions[field] = value
        try:
            stable = key == node_key_of(labels, merged)
        except (ValueError, KeyError, TypeError) as error:
            raise ValueError(f"patch would change graph identity {key!r}") from error
        if not stable:
            raise ValueError(f"patch would change graph identity {key!r}")
        if additions:
            sets.append({"id": row["id"], "props": additions})

    if revisions != 1:
        raise UnstampedSnapshotError("patch requires a unique ReflexRevision node")
    missing = changes.keys() - seen
    if missing:
        example = sorted(missing, key=repr)[0]
        raise ValueError(f"patch matched no node for {len(missing)} identities, including {example!r}")
    match = "UNWIND $rows AS row MATCH (n) WHERE elementId(n) = row.id "
    for field, rows in removals.items():
        ident = safe_cypher_ident(field)
        _apply_batch(db, match + f"REMOVE n.`{ident}` RETURN count(n) AS c", rows)
    _apply_batch(db, match + "SET n += row.props RETURN count(n) AS c", sets)


def patch_snapshot(source: SnapshotRef, target: SnapshotTarget, ops: Iterable[Op]) -> SnapshotRef:
    """Patch existing nodes against the exact referenced bytes and publish atomically.

    Only SetProp and RemoveProp are supported. Every changed node must resolve
    uniquely and keep its logical identity. Multiple writes to one property
    take the value of the final operation.
    """
    require_separate_target(source, target)
    dst = target.path
    if dst.suffix != ".rl" or not dst.parent.is_dir():
        raise ValueError("patch target must be an .rl file in an existing directory")
    changes: _PropertyChanges = {}
    for op in ops:
        if isinstance(op, SetProp):
            changes.setdefault(op.node, {})[op.prop] = op.value
        elif isinstance(op, RemoveProp):
            changes.setdefault(op.node, {})[op.prop] = None
        else:
            raise ValueError(f"unsupported snapshot patch operation: {type(op).__name__}")

    try:
        data = source.target.path.read_bytes()
    except OSError as error:
        raise SnapshotUnavailableError(
            f"snapshot artifact is missing or unavailable: {source.target.path}"
        ) from error
    if hashlib.sha256(data).hexdigest() != source.artifact_id:
        raise StaleSnapshotError(f"stale snapshot reference for {source.target.path}")

    with tempfile.TemporaryDirectory(dir=dst.parent) as directory:
        tmp = Path(directory) / "graph.rl"
        tmp.write_bytes(data)
        try:
            db = relate.connect(str(tmp))
            try:
                _apply_to_copy(db, changes)
            finally:
                db.close()
        except relate.Error as error:
            raise SnapshotUnavailableError(f"cannot patch snapshot {source.target.path}: {error}") from error
        if not changes:
            # A read-only backend open may still update file metadata.
            tmp.write_bytes(data)
        digest = hashlib.sha256(tmp.read_bytes()).hexdigest()
        os.replace(tmp, dst)
    return SnapshotRef(target=target, artifact_id=digest)


__all__ = ["patch_snapshot"]
