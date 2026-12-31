"""Versioned judge rubric loading and digesting."""

from __future__ import annotations

import hashlib
from importlib.resources import files

from cerberus_training.ports.diagnostics import JudgeCriterion

CRITERION_NAME = "rationale_grounded"
CRITERION_VERSION = "v1"


def load_judge_criterion(
    name: str = CRITERION_NAME,
    version: str = CRITERION_VERSION,
) -> JudgeCriterion:
    """Load the bundled rubric and compute its stable SHA-256 digest."""
    if name != CRITERION_NAME or version != CRITERION_VERSION:
        raise ValueError(f"unsupported judge criterion: {name}/{version}")
    rubric = (
        files("cerberus_training")
        .joinpath("resources")
        .joinpath("judge_rubrics")
        .joinpath("rationale_grounded.md")
        .read_text(encoding="utf-8")
        .strip()
    )
    digest = hashlib.sha256(rubric.encode("utf-8")).hexdigest()
    return JudgeCriterion(
        name=name,
        version=version,
        rubric=rubric,
        rubric_sha256=digest,
    )
