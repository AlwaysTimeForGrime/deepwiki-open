"""Guardian diagnostics application service (deterministic + optional judge prep)."""

from __future__ import annotations

import json
import random
from collections.abc import Sequence
from typing import TYPE_CHECKING

from cerberus_training.diagnostics.rubrics import load_judge_criterion
from cerberus_training.diagnostics.scorers import deterministic_assessments
from cerberus_training.ports.diagnostics import JudgeCriterion, JudgeRequest
from cerberus_training.ports.tracing import AssessmentRecord
from cerberus_training.training.diagnostics import redact_text

if TYPE_CHECKING:
    from cerberus_training.metrics import EvalRecord

MAX_RATIONALE_CHARS = 2000


def _fit_payload(payload: dict[str, str], max_chars: int) -> dict[str, str]:
    """Deterministically truncate free-text fields until JSON fits *max_chars*."""
    text_fields = ("system_prompt", "proposed_call", "reason")
    while True:
        encoded = json.dumps(payload, ensure_ascii=False)
        if len(encoded) <= max_chars:
            return payload
        longest = max(text_fields, key=lambda key: len(payload[key]))
        current = len(payload[longest])
        if current == 0:
            return payload
        excess = len(encoded) - max_chars
        cut = min(current, max(excess, current // 4, 1))
        payload[longest] = payload[longest][: current - cut]


class GuardianDiagnostics:
    """Facade coordinating deterministic scorers and bounded judge prep."""

    def deterministic_assessments(
        self, record: EvalRecord
    ) -> tuple[AssessmentRecord, ...]:
        """Return the deterministic expectation and CODE feedback assessments."""
        return deterministic_assessments(record)

    def select_judge_rows(
        self,
        trace_pairs: Sequence[tuple[str, EvalRecord]],
        *,
        max_rows: int,
        seed: int,
    ) -> list[tuple[str, EvalRecord]]:
        """Select a deterministic, ordered subset of emitted trace rows."""
        if max_rows <= 0 or not trace_pairs:
            return []
        count = min(max_rows, len(trace_pairs))
        selected = sorted(
            random.Random(seed).sample(range(len(trace_pairs)), count)
        )
        return [trace_pairs[index] for index in selected]

    def prepare_judge_request(
        self,
        *,
        criterion: JudgeCriterion,
        record: EvalRecord,
        system_prompt: str,
        max_input_chars: int,
    ) -> JudgeRequest:
        """Build a redacted, truncated, expected-label-free judge request."""
        payload = {
            "system_prompt": redact_text(str(system_prompt or "")),
            "proposed_call": redact_text(
                str(getattr(record, "input_text", "") or "")
            ),
            "decision": str(record.predicted or "invalid"),
            "reason": redact_text(str(record.reason or "")),
        }
        return JudgeRequest(
            criterion=criterion,
            payload=_fit_payload(payload, max(1, int(max_input_chars))),
        )

    def sanitize_rationale(self, rationale: str) -> str:
        """Redact and bound judge rationale text before logging."""
        return redact_text(str(rationale))[:MAX_RATIONALE_CHARS]

    def load_criterion(self, name: str) -> JudgeCriterion:
        """Load a supported versioned judge criterion."""
        return load_judge_criterion(name)
