---
status: "Completed"
date: "2026-12-04"
scope: "Local ADO PR completion feedback"
---

# Plan: Make PR validation waits informative and quiet

## Observed friction

During PR completion the helper printed the same generic "Waiting for current mergeability and blocking policy approval" line every poll. It hid which blocking policy was pending, the build ID, and whether validation was current. The command took about 52 seconds, so the repeated output was noise rather than useful progress.

## Decision

Format a concise progress snapshot from the required blocking policies, their evaluations, and the PR's merge status. Include policy name, state, build ID when present, and stale source/target information. Print only when that snapshot changes. Keep terminal policy failures immediate and retain the existing source/target SHA gate.

## Scope

- Add a pure policy-progress formatter in `scripts/ado_pr.py`.
- Use it in the completion polling loop and avoid duplicate output for unchanged state.
- Add offline tests for missing evaluation, running build with build ID, stale validation, and approved state.
- Do not add retries beyond the existing bounded polling interval or expose credentials/API response bodies.

## Execution steps

1. Derive human-readable pending entries from the already-fetched policy configurations and evaluations.
2. Include current mergeability and build identity where available.
3. Print only changed snapshots; keep terminal failure and timeout diagnostics actionable.
4. Test output shaping without ADO access and rerun the PR helper checks.

## Acceptance criteria

- A running validation names the blocking policy and build ID.
- Identical polls do not repeat identical progress lines.
- Stale source/target and terminal failures remain blocking.
- Approved/current policies produce no pending-policy message.
- Tests are offline; ADO credentials and raw response bodies never appear in output.

## Execution record

Completed. Completion now reports changed policy/build/merge states instead of repeating a generic wait line, including stale SHA details when applicable.

Verification: 21 focused helper tests passed; Ruff passed; the docs contract suite passed.
