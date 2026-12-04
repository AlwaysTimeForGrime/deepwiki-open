---
status: "Completed"
date: "2026-12-04"
scope: "Local ADO PR merge and main synchronization"
---

# Plan: Preflight and prove local `main` synchronization

## Observed friction

The previous `complete --sync-main` succeeded, but its output only showed the completed PR. I ran a separate `git status` and `git log` to confirm that local `main` had actually advanced and the worktree was clean. The helper also checks cleanliness before the remote merge, but it does not check that local `main` can fast-forward; a divergence could therefore be discovered only after the PR is already merged.

## Decision

When `--sync-main` is requested, verify before any ADO write that the worktree is clean and local `main` is an ancestor of freshly fetched `origin/main`. Reuse that safe preflight for standalone synchronization. After `git pull --ff-only`, verify `HEAD` equals the fetched `FETCH_HEAD`, verify the worktree remains clean, and print the synchronized SHA and clean state.

## Scope

- Add a local fast-forward preflight in `scripts/ado_pr.py` using `git fetch origin main` and `git merge-base --is-ancestor main FETCH_HEAD`.
- Call the preflight before `complete --sync-main` can request remote completion; retain a second preflight in standalone `sync-main`.
- Verify post-pull `HEAD == FETCH_HEAD` and clean status before reporting success.
- Update `docs/azure-devops-mcp.myst.md` and `docs/human-workflow.myst.md` to describe the fail-closed preflight and explicit success output.
- Add offline tests for divergence rejection before ADO access, successful sync reporting, and mismatch rejection.

## Execution steps

1. Implement a small preflight that checks cleanliness, fetches `main`, and rejects a non-fast-forward local state without changing the worktree.
2. Run it before merge when `--sync-main` is set and before standalone sync.
3. After pull, compare local `HEAD` to `FETCH_HEAD`, recheck cleanliness, and print a concise confirmation.
4. Test all preflight and post-pull paths with mocked Git/ADO calls; update guides and regenerate LLM indexes.
5. Run focused helper tests, Ruff, Moon CLI smoke checks, and `moon run root:docs`.

## Acceptance criteria

- Diverged or missing local `main` fails before any ADO merge request.
- Successful sync reports the local `main` SHA and clean-worktree state.
- A post-pull mismatch fails rather than falsely reporting success.
- No reset, stash, rebase, branch deletion, or policy bypass is introduced.
- Tests are offline; docs/index checks pass.

## Execution record

Completed. The helper now checks local fast-forward viability before an authorized remote merge, verifies `HEAD` against `FETCH_HEAD` after pull, rechecks cleanliness, and prints the synchronized SHA.

Verification: 24 focused tests passed; Ruff passed; Moon `sync-main --help` passed; LLM indexes regenerated; `moon run root:docs` passed with 19 hygiene tests. Existing dependency deprecation warnings remain.
