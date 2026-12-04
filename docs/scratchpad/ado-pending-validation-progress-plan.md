---
status: "Completed"
date: "2026-12-04"
scope: "Local ADO PR validation progress reporting"
---

# Plan: Distinguish queued validation metadata from stale SHA results

## Observed friction

During PR #10, the first policy progress line described a queued build as having both a source-SHA mismatch and a target-SHA mismatch. The later progress line showed the build had just started. For a queued evaluation without commit metadata, those mismatch labels read like a stale-validation failure even though the hashes had not been reported yet.

## Decision

Keep the merge gate fail-closed. Change only the progress summary: if an evaluated Build policy has not reported source or target commit IDs, label the missing values as pending validation metadata; report an SHA mismatch only when ADO supplies a nonempty commit ID that differs from the current PR SHA. Approved evaluations with missing hashes remain blocked by the existing gate.

## Scope

- Update `policy_wait_summary` in `scripts/ado_pr.py`; do not weaken `blocking_policy_failures` or change merge behavior.
- Add an offline test for queued evaluation with missing hash metadata and retain tests proving genuine stale hashes are reported/blocked.
- Clarify the progress distinction in `docs/azure-devops-mcp.myst.md`.
- Regenerate LLM indexes and run the focused helper checks plus `moon run root:docs`.

## Execution steps

1. Aggregate absent source/target IDs into a `validation metadata pending` message.
2. Emit mismatch labels only for reported, nonempty IDs that differ from the current PR SHA.
3. Test queued/missing metadata, genuine stale metadata, and continued fail-closed approval behavior.
4. Update the ADO guide, regenerate generated indexes, and run tests, Ruff, and docs validation.

## Acceptance criteria

- Queued evaluations with absent commit IDs do not claim a SHA mismatch.
- Actual source/target hash mismatches remain visible and blocking.
- An approved evaluation missing hashes still cannot complete the PR.
- No ADO writes, policy bypasses, or changes to retry/poll behavior are introduced.
- Tests and generated-doc checks pass.

## Execution record

Completed. Queued progress now labels absent commit IDs as pending metadata, while reported hash mismatches remain visible and blocking checks are unchanged.

Verification: 28 focused helper tests passed; Ruff passed; LLM indexes regenerated; `moon run root:docs` passed with 19 hygiene tests and 17 existing `langsmith` deprecation warnings.
