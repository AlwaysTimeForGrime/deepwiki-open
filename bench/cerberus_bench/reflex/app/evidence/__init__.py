"""Snapshot-backed runtime evidence capture and binding."""

from .analyzers import (
    apply_analyzer_evidence,
    bind_analyzer_evidence,
    indexed_source_snapshot,
    materialized_claim_id,
    path_matches,
)
from .binding import evidence_record, require_revision, revision_of, require_stamped
from .capture import (
    apply_evidence,
    apply_proposal,
    apply_signatures,
    apply_trace,
    capture,
    capture_artifact,
    indexed_python_files,
    manifest_fingerprint,
    source_fingerprint,
    source_fingerprints,
    working_copy,
)
from .signatures import audit_arity
from .validate import (
    PROPOSAL_ENDPOINT_LABELS,
    validate_proposal_artifact,
    validate_signatures_artifact,
    validate_trace_artifact,
)

__all__ = [
    "PROPOSAL_ENDPOINT_LABELS",
    "apply_analyzer_evidence",
    "apply_evidence",
    "apply_proposal",
    "apply_signatures",
    "apply_trace",
    "audit_arity",
    "bind_analyzer_evidence",
    "capture",
    "capture_artifact",
    "evidence_record",
    "indexed_python_files",
    "indexed_source_snapshot",
    "manifest_fingerprint",
    "materialized_claim_id",
    "path_matches",
    "require_revision",
    "require_stamped",
    "revision_of",
    "source_fingerprint",
    "source_fingerprints",
    "validate_proposal_artifact",
    "validate_signatures_artifact",
    "validate_trace_artifact",
    "working_copy",
]
