---
status: "Completed"
date: "2026-12-04"
scope: "Local ADO PR CLI"
---

# Plan: Remove PR-ID handoff and combine authorized sync

## Observed friction

`create` prints a PR ID that must be copied into `status` and `complete`. After completion, a separate `sync-main` invocation is needed. The successful exercise needed no manual PR selection: there was exactly one active PR for the current topic branch, and the user explicitly requested both merge and main synchronization.

## Decision

Make the PR ID optional for `status` and `complete`. When omitted, resolve exactly one active PR from the current topic branch to `main`; fail closed on `main`, no match, or ambiguity. Add an explicit `--sync-main` option to `complete` so an authorized merge can also switch to `main` and fast-forward pull. Keep `create`, `complete`, and synchronization as deliberate commands; do not add an implicit merge to `create`.

## Scope

- Update `scripts/ado_pr.py` argument resolution and completion.
- Preflight a clean worktree before a completion that requests local synchronization, so a dirty tree cannot be discovered only after the remote merge.
- Update command examples in the ADO, agent, and human workflow guides.
- Add offline tests for unique, missing, and ambiguous active PR resolution and sync preconditions.

## Execution steps

1. Add a single PR resolver that accepts an explicit ID or derives one from the current topic branch.
2. Make `status` and `complete` accept an omitted ID and preserve explicit-ID behavior.
3. Add `complete --sync-main`; only sync after ADO reports completion and `main` is verified at the merge commit.
4. Keep main-target, current-SHA, required-policy, and clean-worktree checks fail-closed.
5. Update documentation and regenerate LLM indexes.

## Acceptance criteria

- No PR ID copy is needed when the current topic branch has one active PR.
- No match, multiple matches, or execution from `main` without an ID fail before any ADO write.
- `--sync-main` checks local cleanliness before requesting completion and syncs only after verified merge.
- Existing explicit-ID command usage remains compatible.
- Offline tests cover resolver and preflight behavior; docs and Moon wiring pass.

## Execution record

Completed. `status` and `complete` resolve a unique active PR from the current topic branch when no ID is supplied. `complete --sync-main` preflights cleanliness and syncs only after remote merge verification.

Verification: 21 focused helper tests passed; Ruff passed; Moon CLI help confirmed optional IDs and `--sync-main`.
