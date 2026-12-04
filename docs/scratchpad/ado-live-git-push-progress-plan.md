---
status: "Completed"
date: "2026-12-04"
scope: "ADO helper's topic-branch push"
---

# Plan: Surface Git progress during the topic push

## Observed friction

During PR #12, the one-shot run spent about 150 seconds in generic `moon` runtime ticks before PR and policy details appeared. The helper's `_git` wrapper captures both stdout and stderr for every subprocess, and the push does not force Git's progress meter. Consequently the longest external operation has no Git transfer diagnostics in the task output, even though the helper now labels the push stage.

## Decision

Stream only the topic `git push` stderr, and pass `--progress` so Git emits its transfer meter even when stderr is not a terminal. Keep stdout captured and keep the existing fully captured behavior for every other Git command. Preserve fail-closed behavior; push errors remain errors, with their stderr already visible in the task output.

## Scope

- Add an opt-in stderr-streaming mode to `_git` in `scripts/ado_pr.py`.
- Use it only for the topic push, with Git's `--progress` option.
- Add an offline test proving the push opts into streamed stderr and retains captured stdout; assert the helper uses the push-progress path.
- Document that push progress is surfaced; no change to PR, policy, merge, or sync operations.

## Execution steps

1. Branch `_git` subprocess options so default calls still capture both streams, while opted-in calls inherit stderr and capture stdout.
2. Invoke the topic push with `--progress` and streamed stderr.
3. Verify the streaming subprocess configuration and push invocation with mocked subprocess/client tests.
4. Update the ADO guide and plan record, regenerate LLM indexes, and run focused tests, Ruff, and `moon run root:docs`.

## Acceptance criteria

- Git's progress meter and push diagnostics flow to task stderr during the push, including in non-TTY execution.
- Non-push Git calls keep their current captured stdout/stderr error reporting.
- A failed push still raises `AdoError`; no merge or policy behavior changes.
- Focused tests and documentation checks pass.

## Execution record

Completed. Topic pushes now request Git's `--progress` meter and stream stderr; other Git invocations continue capturing both streams. Push failures remain fatal.

Verification: 31 focused tests passed; Ruff passed; LLM indexes regenerated; `moon run root:docs` passed with 19 hygiene tests and 17 existing `langsmith` deprecation warnings.
