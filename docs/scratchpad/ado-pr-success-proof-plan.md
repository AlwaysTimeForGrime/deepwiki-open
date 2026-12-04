---
status: "Completed"
date: "2026-12-04"
scope: "ADO reference and human PR workflow"
---

# Plan: Treat successful sync output as the final local proof

## Observed friction

After PR #8, `complete --sync-main` exited successfully and printed that local `main` matched fetched `origin/main` at `235adb19aed8` and the worktree was clean. I still ran a separate `git status` and `git log` command to reconfirm the exact same state. That was redundant tool traffic and added no new evidence.

## Decision

Document the helper's successful post-sync line as authoritative. Do not run a second `git status` or `git log` after successful `complete --sync-main` or `sync-main`, unless additional local operations occurred afterward. A nonzero exit or missing success line is not proof of synchronization; in that case, report the failure and investigate rather than assuming success.

## Scope

- Clarify the success contract in `docs/azure-devops-mcp.myst.md`.
- Clarify in `docs/human-workflow.myst.md` that successful helper output is the final local proof.
- Keep the human command sequence focused; no new command, Git mutation, or ADO API behavior.
- Regenerate generated LLM documentation and run `moon run root:docs`.

## Execution steps

1. Add the authoritative-success rule to the ADO helper reference and human workflow.
2. Preserve the existing clean-tree and SHA verification requirements; do not weaken helper checks.
3. Regenerate indexes and run the documentation contract.

## Acceptance criteria

- The docs distinguish successful confirmation from failure/uncertain completion.
- They explicitly discourage redundant `git status`/`git log` after confirmed sync.
- No Git/ADO helper behavior is changed and no state is reset or discarded.
- LLM indexes are fresh and `moon run root:docs` passes.

## Execution record

Completed. ADO and human guides now treat a zero exit plus the helper's sync confirmation as sufficient local proof; they discourage duplicate `git status`/`git log` unless later work occurs.

Verification: LLM indexes regenerated; `moon run root:docs` passed with 19 hygiene tests and 17 existing `langsmith` deprecation warnings.
