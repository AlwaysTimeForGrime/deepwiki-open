---
status: "Completed"
date: "2026-12-04"
scope: "Agent-facing ADO PR instructions"
---

# Plan: Align agent commands with the current PR helper

## Observed friction

`docs/agent-workflow.myst.md` still shows `status <pr-id>`, `complete <pr-id>`, and a separate `sync-main` command. The helper and human/ADO guides now support branch-based PR resolution and `complete --sync-main`. An agent following its own guide would copy an ID and split merge/sync into extra calls unnecessarily.

## Decision

Make the agent workflow use the current helper contract: create, inspect with `status` on the current topic branch, then explicitly run `complete --sync-main` when merge is authorized. Explain that status/complete accept explicit IDs when branch inference is unavailable, and point to the ADO guide for full fail-closed behavior.

## Scope

- Update the Azure DevOps command example and its explanation in `docs/agent-workflow.myst.md`.
- Preserve the explicit authorization boundary for push, merge, and sync.
- Do not change helper behavior or remove standalone `sync-main` from the detailed reference.

## Execution steps

1. Replace the stale explicit-ID/four-command example with the branch-aware three-command sequence.
2. Explain optional PR IDs and keep `complete` an explicit merge action.
3. Regenerate LLM indexes and run `moon run root:docs`.

## Acceptance criteria

- Agent command examples match the implemented optional-ID and `--sync-main` CLI.
- Status inspection remains available before authorized completion.
- The helper's standalone sync path remains documented in the detailed ADO reference.
- Generated documentation is fresh and docs checks pass.

## Execution record

Completed. Agent instructions now use branch-based `status` and `complete --sync-main`, retain optional explicit PR IDs, and preserve merge authorization.

Verification: LLM indexes regenerated; `moon run root:docs` passed with 19 hygiene tests and 17 existing `langsmith` deprecation warnings.
