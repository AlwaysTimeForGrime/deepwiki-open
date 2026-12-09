---
title: "Local Agent Task Tracing with Langfuse Lite"
description: "Plan and execution record for measuring repository task commands with privacy-bounded Langfuse traces."
keywords:
  - "langfuse"
  - "agentic-engineering"
  - "tracing"
  - "measurement"
---
(langfuse-agent-task-tracing-plan)=
# Local Agent Task Tracing with Langfuse Lite

```{note} Status
Plan and execution record. The command tracer is an optional local observability
sink; the repository's file-backed benchmark records remain canonical.
```

## Objective

Turn the repository's existing command-level timing schema into inspectable,
repeatable Langfuse traces. A command invocation is one trace; invocations using
the same task ID share a Langfuse session. This makes the slow or failed step in
a local validation task visible without turning Langfuse into a benchmark store
or instrumenting production API traffic.

## Repository evidence and scope

- [Agentic Loop Friction: Investigation and Remediation Plan](agentic-loop-friction-remediation-plan.myst.md)
  defines a metadata-only event schema and identifies the lack of a durable
  command recorder. It explicitly excludes prompts, source, command arguments,
  outputs, tokens, secrets, and user identifiers from timing data.
- The bench stores canonical benchmark records in its file-backed hierarchy
  ([ADR-0001](../ADR/0001-bench-results-hierarchy.myst.md)). Langfuse will not
  replace that record, generated indexes, or benchmark artifacts.
- The local Langfuse Lite instance supports traces and observations through the
  official Python SDK. Lite has no authentication and is intended for local
  experiments, not production or network exposure. See the
  [Langfuse Lite guide](https://langfuse.com/docs/langfuse-lite) and
  [trace best practices](https://langfuse.com/docs/observability/best-practices).
- This first slice records shell command measurements only. It cannot measure
  model reasoning, MCP calls, external waits not wrapped by the caller, or total
  agent active time.

## Hypothesis

A stable root observation per command, with a `tool` child, explicit task phase,
monotonic duration, outcome, and a task-scoped session ID provides enough
structure to compare local validation steps and inspect failures. It should
improve attribution without collecting sensitive command content.

## Data contract and privacy

- Use stable observation names; put task category and phase in bounded metadata.
- Keep command text/arguments, stdin, stdout/stderr, source contents, prompts,
  application credentials/environment values, and user identifiers out of
  Langfuse. Child-process output remains in the local terminal.
- The SDK adds its Langfuse public-key identifier to resource metadata
  (`pk-lf-local` by default for Lite). This identifier is not a secret; the
  secret key is never included in trace data.
- Record only schema version, phase/category, `tool_class`, UTC start time,
  `perf_counter_ns()` duration, call/error counts, exit code, and outcome.
- Use a caller-supplied non-identifying task ID as the session ID, or generate
  an ID per invocation when omitted.
- Default the SDK to `http://localhost:3000` and Lite's documented placeholder
  keys only when the corresponding variables are absent. Never override an
  explicitly configured Langfuse endpoint or credentials.
- Flush before process exit. Preserve the wrapped command's exit status.

## Implementation

1. Add Langfuse as an optional benchmark `observability` extra; do not add it to
   the API runtime or default benchmark installation.
2. Add a small command wrapper that creates a root task trace and nested command
   observation, measures elapsed time monotonically, and sends metadata only.
3. Document how to wrap local checks, group them by task ID, inspect the live
   trace, and understand the Lite server's local-only/security boundary.
4. Execute a successful repository check through the wrapper and a controlled
   nonzero command. Inspect the resulting Langfuse records to verify the
   hierarchy, exit status, timing, and absence of command arguments/output.

## Running and inspecting traces

Install the optional SDK through the repository's locked `uv` project and wrap
a local command:

```bash
uv run --project bench --extra observability python scripts/langfuse_task_trace.py \
  --task-id docs-validation-example \
  --task-category docs-only \
  --phase verify \
  -- moon run root:docs
```

Use the same non-identifying task ID for related commands to group their traces
in one Langfuse session. Command output remains in the local terminal. Inspect
the live Lite viewer or its observations API at
`http://localhost:3000/api/public/v2/observations`. The `langfuse-lite`
terminal reader uses a SQLite path relative to its current working directory;
use the API/viewer when the running server uses another database directory.

## Acceptance criteria

- The wrapper works against the running local Lite instance with the optional
  dependency and no API-key setup.
- Langfuse contains a named task trace and nested `tool` observation; repeated
  invocations with one task ID share a session.
- Duration is monotonic; successful and failed outcomes are distinguishable;
  the process exit code is unchanged.
- The trace contains no command, arguments, stdout/stderr, source, prompts,
  application secrets, or unrelated environment values. The SDK's non-secret
  Langfuse public-key identifier may appear in resource metadata.
- Existing API, benchmark, and docs contracts retain their current scope and
  semantics. No benchmark result or generated catalog is replaced.

## Execution record

Implementation and live trace audit completed:

- `uv lock --project bench` resolved the optional SDK to Langfuse 5.3.0.
- `tests/bench/test_legacy_offline_guards.py` passed: 2 tests.
- Session `langfuse-final-verification` contains a successful check trace
  (`a938e916fbf8337c039908ec2faf389a`) and a controlled failure trace
  (`dd0a1585fb7095ba2910367b1e316c81`). The check exited 0; the failure's
  exit code 17 was preserved and recorded at `ERROR`.
- The Lite viewer showed the expected root/`tool` hierarchy, duration and
  outcome metadata. The test command's output sentinel and command text were
  absent; the SDK's non-secret `pk-lf-local` identifier appeared in metadata.
- The running service was inspected through its viewer/API. The `uvx
  langfuse-lite` reader launched from the repository root did not find the
  service database because its default path is relative to the server's
  working directory.
