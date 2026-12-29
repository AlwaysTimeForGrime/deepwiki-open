"""Binding of runtime evidence artifacts to one stamped graph revision."""

from __future__ import annotations

import hashlib
import json

from ...model.graph.changes import UpsertNode
from ...model.graph.records import Node, NodeKey, PropertyValue
from ...ports.graph.reader import GraphReader
from ...ports.graph.store import UnstampedSnapshotError
from ..pipeline.working_graph import GraphView
from .validate import Artifact


def working_copy(view: GraphReader) -> GraphView:
    if isinstance(view, GraphView):
        return view
    return GraphView.from_reader(view)


def require_stamped(view: GraphReader) -> None:
    if view.base_revision() is None:
        raise UnstampedSnapshotError(
            "evidence requires a stamped graph snapshot with a base revision"
        )


def revision_of(view: GraphReader) -> tuple[NodeKey, Node]:
    """Return the single published Reflex revision node and key."""
    revisions = [
        (key, node)
        for key, node in view.nodes().items()
        if "ReflexRevision" in node.labels
    ]
    if len(revisions) != 1:
        raise ValueError("expected exactly one published Reflex revision")
    return revisions[0]


def require_revision(view: GraphReader, artifact: Artifact) -> NodeKey:
    """Bind an artifact to the snapshot's stamped matching base revision."""
    base = view.base_revision()
    if base is None:
        raise UnstampedSnapshotError(
            "evidence requires a stamped graph snapshot with a base revision"
        )
    key, node = revision_of(view)
    if node.props.get("revision") != base.revision:
        raise ValueError("published revision node does not match the base revision")
    if artifact.get("revision") != base.revision:
        raise ValueError("evidence revision does not match the published graph")
    return key


_require_revision = require_revision


def evidence_record(kind: str, artifact: Artifact) -> UpsertNode:
    """Build the deterministic ReflexEvidence node for an artifact envelope."""
    payload = json.dumps(
        artifact, sort_keys=True, ensure_ascii=False, allow_nan=False
    )
    identifier = f"{kind}:{hashlib.sha256(payload.encode()).hexdigest()}"
    revision = artifact["revision"]
    if not isinstance(revision, str):
        raise ValueError("evidence artifact 'revision' must be a string")
    props: dict[str, PropertyValue] = {
        "id": identifier,
        "kind": kind,
        "revision": revision,
        "payload": payload,
    }
    return UpsertNode(
        ("ReflexEvidence", identifier),
        frozenset({"ReflexEvidence"}),
        props,
    )


_record = evidence_record


__all__ = [
    "evidence_record",
    "require_revision",
    "require_stamped",
    "revision_of",
    "working_copy",
]
