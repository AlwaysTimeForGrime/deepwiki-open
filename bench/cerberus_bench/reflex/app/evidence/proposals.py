"""Apply saved model proposals to a bound evidence working graph."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from ...model.graph.changes import DeleteEdges, UpsertEdge
from ...model.graph.records import NodeKey
from ...ports.graph.reader import GraphReader
from .binding import evidence_record, require_revision, working_copy
from .validate import PROPOSAL_ENDPOINT_LABELS, validate_proposal_artifact


def _proposal_endpoint(view: Any, identity: str | list[Any]) -> NodeKey:
    if isinstance(identity, str):
        matches = [
            key
            for key, node in view.nodes().items()
            if identity in (node.props.get("qualified_name"), node.props.get("name"))
        ]
        if len(matches) != 1:
            raise ValueError(
                f"proposal identity {identity!r} matches {len(matches)} graph nodes"
            )
        key = matches[0]
    else:
        if not all(isinstance(part, str) or type(part) is int for part in identity):
            raise ValueError("proposal node key parts must be strings or integers")
        key = tuple(identity)
        if key not in view.nodes():
            raise ValueError("proposal refers to an unknown graph identity")
    node = view.nodes()[key]
    if not node.labels & PROPOSAL_ENDPOINT_LABELS:
        raise ValueError(
            f"proposal endpoint {key!r} has disallowed labels "
            f"{sorted(node.labels)}"
        )
    return key


def apply_proposal(view: GraphReader, artifact: Mapping[str, Any]) -> Any:
    """Apply a RECOMMEND proposal; abstentions leave the input untouched."""
    working = working_copy(view)
    validate_proposal_artifact(artifact)
    require_revision(working, artifact)
    proposal = artifact["proposal"]
    if proposal is None or proposal.get("verdict") == "ABSTAIN":
        return working
    start = _proposal_endpoint(working, proposal["subject"])
    end = _proposal_endpoint(working, proposal["object"])
    supplied = artifact.get("evidence", {})
    cited = proposal["evidence"]
    references = (
        set(cited)
        | set(proposal.get("counterevidence", []))
        | set(proposal.get("context", []))
    )
    if not cited or references - supplied.keys():
        raise ValueError("proposal requires evidence IDs present in the capture")
    record = evidence_record("proposal", artifact)
    identifier = record.props["id"]
    return working.apply(
        record,
        DeleteEdges("INFERRED_RELATIONSHIP", {"evidence_id": identifier}),
        UpsertEdge(
            ("INFERRED_RELATIONSHIP", start, end, identifier),
            "INFERRED_RELATIONSHIP",
            start,
            end,
            {
                "predicate": proposal["predicate"],
                "status": "inferred",
                "evidence_id": identifier,
            },
        ),
    )


__all__ = ["apply_proposal"]
