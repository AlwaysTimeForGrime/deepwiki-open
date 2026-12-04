---
status: "Completed"
date: "2026-12-04"
scope: "ADO helper push diagnostics ordering"
---

# Plan: Preserve chronology in push progress output

## Observed friction

In PR #14's completed `ship` output, the final `Local main synchronized` confirmation appeared before the Git push's `Enumerating objects` and `Writing objects` diagnostics. The push had already happened; its stderr was simply emitted as a separate stream and presented after helper stdout. That makes a successful operation look out of order and weakens the previous live-progress improvement.

## Decision

For the topic push only, route Git stderr to the helper's stdout stream while continuing to capture Git stdout. This gives the task runner one ordered output stream for stage messages and the Git progress meter. Keep all other Git calls fully captured and keep push failures fatal.

## Scope

- Set `stderr=sys.stdout` in `_git`'s opt-in streaming branch.
- Update the error fallback to refer to streamed Git output.
- Test the exact subprocess stream wiring and retain push-failure coverage.
- Clarify in the ADO guide that push diagnostics share the helper output stream.
- Regenerate LLM indexes and run focused tests, Ruff, and `moon run root:docs`.

## Execution steps

1. Merge push stderr into the helper's stdout stream, preserving captured push stdout.
2. Assert that the opt-in branch directs stderr to `sys.stdout` and doesn't capture it.
3. Update the user-facing progress description and this plan's execution record.
4. Regenerate generated docs and validate the docs contract.

## Acceptance criteria

- Git progress and helper progress share one stream, preserving operation order in task output.
- Non-push Git commands retain captured stdout/stderr.
- Push failures still raise `AdoError` with streamed diagnostics available.
- Focused tests and docs checks pass.

## Execution record

Completed. Topic-push stderr now shares the helper's stdout stream, preserving its order relative to stage/policy messages; other Git calls remain captured.

Verification: 31 focused tests passed; Ruff passed; LLM indexes regenerated; `moon run root:docs` passed with 19 hygiene tests and 17 existing `langsmith` deprecation warnings.
