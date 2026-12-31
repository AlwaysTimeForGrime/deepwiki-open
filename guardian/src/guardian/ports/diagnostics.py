"""Diagnostics ports for optional Guardian judge assessments."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class JudgeCriterion:
    """A versioned judge criterion with its rubric and SHA-256 digest."""

    name: str
    version: str
    rubric: str
    rubric_sha256: str


@dataclass(frozen=True)
class JudgeRequest:
    """Guardian-owned judge request with a pre-redacted, truncated payload."""

    criterion: JudgeCriterion
    payload: Mapping[str, str]


@dataclass(frozen=True)
class JudgeResult:
    """Judge output mapped to a boolean assessment value and rationale."""

    value: bool
    rationale: str


class JudgeError(RuntimeError):
    """Typed, redacted judge failure."""


class JudgePort(Protocol):
    """Guardian-owned optional judge contract."""

    def judge(self, request: JudgeRequest) -> JudgeResult:
        """Assess one pre-sanitized judge request."""
        ...
