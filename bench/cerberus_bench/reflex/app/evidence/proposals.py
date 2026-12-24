"""Apply saved model proposals to a bound evidence working graph."""

from __future__ import annotations

from collections.abc import Mapping
from typing import assert_never

from ...model.graph.changes import DeleteEdges, UpsertEdge
from ...model.graph.records import NodeKey
from ...ports.graph.reader import GraphReader
from ..pipeline.working_graph import GraphView
from .binding import evidence_record, require_revision, working_copy
from .validate import (
    PROPOSAL_ENDPOINT_LABELS,
    AbstainProposal,
    Artifact,
    EndpointIdentity,
    RecommendProposal,
    validate_proposal_artifact,
)


def _proposal_endpoint(view: GraphReader, identity: EndpointIdentity) -> NodeKey:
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
        key: NodeKey = matches[0]
    else:
        key = identity
        if key not in view.nodes():
            raise ValueError("proposal refers to an unknown graph identity")
    node = view.nodes()[key]
    if not node.labels & PROPOSAL_ENDPOINT_LABELS:
        raise ValueError(
            f"proposal endpoint {key!r} has disallowed labels "
            f"{sorted(node.labels)}"
        )
    return key


def apply_proposal(view: GraphReader, artifact: Artifact) -> GraphView:
    """Apply a RECOMMEND proposal; abstentions leave the input untouched."""
    working = working_copy(view)
    validated = validate_proposal_artifact(artifact)
    require_revision(working, artifact)
    match validated:
        case AbstainProposal():
            return working
        case RecommendProposal() as proposal:
            start = _proposal_endpoint(working, proposal.subject)
            end = _proposal_endpoint(working, proposal.object)
            supplied = artifact.get("evidence", {})
            if not isinstance(supplied, Mapping):
                raise ValueError("proposal 'evidence' must be an object")
            cited = proposal.evidence
            references = (
                set(cited)
                | set(proposal.counterevidence)
                | set(proposal.context)
            )
            if not cited or references - set(supplied):
                raise ValueError("proposal requires evidence IDs present in the capture")
            record = evidence_record("proposal", artifact)
            identifier = str(record.props["id"])
            return working.apply(
                record,
                DeleteEdges("INFERRED_RELATIONSHIP", {"evidence_id": identifier}),
                UpsertEdge(
                    ("INFERRED_RELATIONSHIP", start, end, identifier),
                    "INFERRED_RELATIONSHIP",
                    start,
                    end,
                    {
                        "predicate": proposal.predicate,
                        "status": "inferred",
                        "evidence_id": identifier,
                    },
                ),
            )
        case _:
            assert_never(validated)


__all__ = ["apply_proposal"]
