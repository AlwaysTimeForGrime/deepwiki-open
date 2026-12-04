---
status: "Completed"
date: "2026-12-04"
scope: "ADO PR helper delivery and policy-wait feedback"
---

# Plan: Make slow ship stages visible

## Observed friction

During PR #11 delivery, the session showed generic `moon` runtime ticks through roughly 150 seconds before the helper's first PR/policy detail. The command may spend that time pushing, creating/looking up the PR, or waiting for required validation; the user has no stage label to identify what it is doing. Policy progress currently prints only when its summary changes, so a long unchanged queued/running state has no helper-level heartbeat.

## Decision

Improve visibility without changing operation order, polling cadence, timeout, merge policy, or authorization. Emit flushed stage messages before the topic push and before PR lookup/creation. While awaiting required policies, print a sparse heartbeat every 30 seconds if the state summary is unchanged; state changes continue to print immediately.

## Scope

- Add progress labels in `create_pr` before push and before PR lookup/creation.
- Replace change-only policy output with a formatter that prints state changes immediately and unchanged-state heartbeats at 30-second intervals.
- Add deterministic offline tests for immediate progress and heartbeat throttling.
- Document the progress behavior in `docs/azure-devops-mcp.myst.md`.
- No API, push, merge, or synchronization semantics change.

## Execution steps

1. Print flushed `Pushing topic branch...` before `git push`, followed by an active-PR lookup/creation label after the push.
2. Print each new policy summary immediately; if unchanged for 30 seconds, print a `Still waiting for ADO` heartbeat with elapsed time since the last update.
3. Test state-change reporting and that unchanged reports are suppressed before the heartbeat threshold and emitted at the threshold.
4. Document the visible stages, regenerate LLM indexes, and run focused tests, Ruff, and the docs contract.

## Acceptance criteria

- Long operations expose the current stage before they begin.
- Policy waits report state changes immediately and repeat unchanged status no more often than every 30 seconds.
- No changes to the 15-second poll cadence, timeout handling, policy evaluation, or merge behavior.
- Focused tests and docs checks pass.

## Execution record

Completed. The helper now prints push/PR lookup stages, announces policy checking, and emits unchanged-state wait heartbeats every 30 seconds. Poll cadence, timeout handling, and policy gates are unchanged.

Verification: 29 focused tests passed; Ruff passed; LLM indexes regenerated; `moon run root:docs` passed with 19 hygiene tests and 17 existing `langsmith` deprecation warnings.
