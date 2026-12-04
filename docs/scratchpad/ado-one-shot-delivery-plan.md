---
status: "Completed"
date: "2026-12-04"
scope: "Local ADO PR helper and workflow docs"
---

# Plan: Add an explicit one-command PR delivery path

## Observed friction

The branch-aware helper removed the PR-ID handoff, and `complete --sync-main` combines merge and pull. A normal authorized delivery still requires two Moon invocations after commit: `create` to push/open or reuse a PR, then `complete --sync-main` to wait for policies, merge, and sync `main`.

## Decision

Add an explicit `ship` command that pushes the current clean topic branch, creates or reuses its PR, waits for the existing blocking-policy/SHA checks, completes the PR, verifies the remote merge, and fast-forward syncs local `main`. Keep the review-first `create` → `status` → `complete --sync-main` path unchanged. `ship` itself means the user has authorized merge; it does not pause for an additional review prompt. Preserve branch retention and fail-closed policy behavior.

## Scope

- Add `ship` orchestration and CLI arguments to `scripts/ado_pr.py`.
- Reuse `create_pr` and `complete_pr`; do not duplicate ADO request logic or weaken preflight/verification.
- Make `ship` print the PR details from `create` before entering policy wait; if create fails, do not complete anything.
- Document `ship` as an optional authorized one-shot alongside the review-first flow.
- Add offline tests for parser options, delegation arguments, and create failure preventing completion.

## Execution steps

1. Add a `ship_pr` command that creates/reuses the PR, then calls the existing completion path with `sync_main=True` and the configured timeout.
2. Add `ship` CLI options for title, description, and timeout; wire command dispatch.
3. Update agent, human, and detailed ADO guides with both safe paths and their authorization semantics.
4. Regenerate LLM indexes and run focused tests, Ruff, Moon help, and `moon run root:docs`.

## Acceptance criteria

- One explicit command performs push/create-or-reuse, policy-gated merge, verified main sync, and final clean-state report.
- The separate review-first command sequence remains available and unchanged.
- A failed create never triggers completion; all existing SHA, policy, target, conflict, clean-tree, and fast-forward checks remain in force.
- The source branch is not deleted and no confirmation prompt is bypassed; invoking `ship` is the explicit merge authorization.
- Tests are offline and all docs/index checks pass.

## Execution record

Completed. Added `ship` to push and create/reuse the PR, print the PR details, wait on existing policy/SHA gates, merge, verify, and sync `main`. The review-first flow and retained source branch behavior remain unchanged.

Verification: 26 focused helper tests passed; Ruff passed; Moon `ship --help` passed; LLM indexes regenerated; `moon run root:docs` passed with 19 hygiene tests and 17 existing `langsmith` deprecation warnings.
