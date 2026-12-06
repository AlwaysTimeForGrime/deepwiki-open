---
title: "Agentic Loop Friction: Investigation and Remediation Plan"
description: "Evidence-ranked plan to improve test discovery, environment setup, documentation checks, and ADO polling without weakening contracts."
keywords:
  - agentic-engineering
  - workflow
  - friction
  - measurement
  - plan
---
(agentic-loop-friction-plan)=
# Agentic Loop Friction: Investigation and Remediation Plan

```{note} Status
Plan and implementation record. This document records repository-visible workflow friction and code-level
optimization candidates. It does not claim that any candidate dominates normal
editing time; measure actual workflows before prioritizing performance work.
```

## Objective and guardrails

Reduce the time and uncertainty between an agent's change and trustworthy evidence.
The target loop includes environment setup, test discovery, local checks, CI feedback,
and authorized PR operations. Keep correctness, security, and the supplied worktree
intact while reducing avoidable steps.

- Do not remove, skip, or weaken a check to make the loop faster.
- Separate confirmed workflow defects from performance hypotheses.
- Measure representative end-to-end tasks, not just command microbenchmarks.
- Do not log prompts, source contents, credentials, environment-variable values, or
  full URLs in timing data.
- Preserve pre-existing user changes. Regenerate generated documentation only
  through its generator, and only when doing so will not overwrite user-owned edits.
- Keep ADO policy and evaluation reads fresh unless evidence and a safety review
  justify another contract.

## Evidence and uncertainty

The repository has confirmed workflow defects and measured command costs, but
still lacks a controlled, repeated end-to-end trace that attributes speedups.
The retrospective mixed-task trace appears in the measurement section below;
it is wall-clock evidence, not a pre-change control.

### Pre-remediation repository snapshot

The following bullets describe the state observed before the changes recorded
below; they are historical findings, not current behavior:

- `tests/README.md` described `tests/run_tests.py` as the all-tests entry point.
  That runner scanned only direct children of `tests/unit`, `tests/integration`,
  and `tests/api`; pytest discovery also included root-level and nested suites.
- The old `pytest.ini` used an unrecognized `[tool:pytest]` section and
  `--p`; the current file uses `[pytest]` and valid `-p` plugin syntax.
- The docs task pinned MyST 1.14.0 while the root Node lockfile installed
  1.15.0; the docs pin and hygiene assertion now match 1.15.0.
- Before remediation, each ADO policy poll rediscovered the project ID. The
  current client caches that stable ID while refreshing policy configuration
  and evaluations on every poll.
- `check_generated_docs.py` probes candidate Python interpreters before
  invoking the bench results generator; this conditional behavior remains.

### Performance hypotheses and current disposition

- API environment setup: moving documentation and development-only packages
  into the existing `dev` extra changes the default environment package set
  (dry-run: 61 packages would be removed), but clean-install and cold-sync time
  remain unmeasured.
- Documentation checks: the prior full task took about 3.9 seconds; the final
  docs contract passed in about 4.1 seconds. Keep its checks and interpreter
  probe; no evidence supports weakening them.
- ADO polling: stable project lookup was duplicated in the polling path and is
  now cached per client; no live ADO poll was measured.
- Git status: in the current Windows worktree, five `git status --porcelain`
  samples took 56–78 ms (median 57 ms). This invocation and working-tree state
  are not matched to the user's reported 500–600 ms or ~30 ms measurements.
- Pytest startup: the API environment auto-loaded the Phoenix pytest plugin even
  though repository tests use no Phoenix marks or fixtures. A controlled
  collect-only comparison and the executed config fix are recorded below.
- The mixed-task trace is one sample, not a median, spread, or causal comparison.
  Repeated end-to-end task traces are still needed before ranking general loop
  optimizations.

## Workstream 1: Make validation entry points trustworthy

**Problem.** Test instructions and actual discovery disagree, making it easy to run
an incomplete test set while believing it is complete.

**Plan.**

1. Inventory test files, pytest markers, required environments, external-service
   dependencies, and current CI coverage. Run collection separately in the API and
   benchmark environments so package boundaries remain explicit.
2. Decide whether `tests/run_tests.py` should be removed or retained as a compatibility
   wrapper. If retained, have it delegate to pytest and include exactly the documented
   targets; do not reimplement discovery with directory globs.
3. Publish a concise command matrix for API tests, benchmark tests, repository-tool
   tests, and docs contracts. Name the interpreter/environment for each command and
   identify network- or credential-dependent tests.
4. Add or update Moon tasks only where they make those commands easier to discover
   and keep local invocation identical to CI. State intentional CI exclusions rather
   than implying the full suite ran.
5. Update `tests/README.md` and any other caller-facing test guidance after the
   canonical commands are chosen.

**Acceptance evidence.** Every documented command collects the intended tests;
root-level and nested test files are either included or explicitly assigned to a
separate target; tests requiring credentials are clearly marked; CI reports exactly
which contracts it ran. No "all tests" command can silently omit suites.

### Avoid unused Phoenix pytest-plugin autoload

**Finding.** The API environment needs `arize-phoenix` at runtime, but its
`phoenix` pytest plugin was auto-loaded for a repository test tree that contains
no Phoenix marks or fixtures. The same 34-item collect-only command took
10.183s with autoload and 1.371s with `-p no:phoenix`.

**Plan.**

1. Confirm the plugin entry point and search the API, root, and bench tests for
   Phoenix marks or plugin-specific fixtures.
2. Compare collection for the same test selection with and without only the
   Phoenix plugin; retain the runtime dependency.
3. Put `-p no:phoenix` in pytest `addopts`, then verify collection counts and
   the complete offline API, bench, and docs checks.

**Acceptance evidence.** The plugin is absent from pytest's loaded plugin list,
the intended tests remain collected, and all repository local checks pass.

## Workstream 2: Measure and reduce API environment setup cost

**Pre-remediation concern.** The API project previously required documentation
and development packages alongside its provider SDKs. Those tools now live in
the `dev` extra; provider dependencies remain required. The package set shrank,
but clean-install latency has not been measured.

**Plan.**

1. Record clean-cache and warm-cache `uv sync --project api` wall time, resolved
   package count, and download/build time in a repeatable environment. Keep the
   measurements separate; a warm-cache result does not represent first setup.
2. Map every required dependency to runtime imports, supported provider features,
   documentation generation, tests, or lint/type-check tooling. Confirm lazy imports
   and configuration paths before changing dependency groups.
3. Move only dependencies proven to be development-, documentation-, or
   test-only into the existing `dev` extra or a narrowly named extra. Consider
   provider-specific extras only if the API's supported configuration contract can
   remain clear and a minimal install still fails safely for unavailable providers.
4. Update lockfiles and setup instructions together. Validate API startup, focused
   offline tests, and representative provider configurations after each dependency
   partition.

**Acceptance evidence.** A repeatable clean setup is measurably faster or smaller
than its baseline, and documented API capabilities still work. If the package audit
shows no safe reduction or setup time is immaterial, record that result and leave the
required dependencies unchanged.

## Workstream 3: Shorten the documentation feedback path without weakening it

**Problem.** The full docs target runs router-size, generated-doc, strict MyST/link,
and hygiene checks with caching disabled. In addition, the task's MyST version
(1.14.0) differs from the lockfile version (1.15.0). The generated-doc checker also
probes candidate Python interpreters, but its real cost is unknown.

**Plan.**

1. Time `docs:check-agents-size`, `docs:check-generated`, `docs:build`, and
   `docs:test-hygiene` separately, distinguishing cold and warm runs. Record which
   command dominates an ordinary docs edit and whether it is affected by NPM/Python
   setup.
2. Select one authoritative MyST version. Align the task command, `package.json`,
   and lockfile; verify that local and CI invoke the same executable and version.
3. If task timings show a useful fast path, document the smallest relevant task for
   iteration while retaining `root:docs` as the final full contract. Keep generation
   separate from freshness checking.
4. Measure how many interpreter candidates `find_bench_python` actually probes and
   the duration of the import test in the documented local and CI environments. Only
   simplify the probe if the common invocation can use its active interpreter
   without changing strict-mode behavior or the skip/fail contract.
5. Consider caching only after verifying complete task inputs and deterministic
   outputs. Do not set cache options merely to hide a slow or under-scoped check.

**Acceptance evidence.** A single MyST version is reported by local and CI builds;
all existing docs contracts still run in the final gate; an iterative path is faster
in measured practice and does not suppress relevant failures. Interpreter-probe or
cache changes require an observed reduction and unchanged pass/fail behavior.

## Workstream 4: Reduce repeated ADO polling work safely

**Problem candidate.** In `scripts/ado_pr.py`, each pending-policy pass fetches the
PR, then fetches policy configurations, project ID, and evaluations. The project ID
is stable for the client lifetime, but `project_id` performs a new request each time.
All these calls spawn separate `curl.exe` processes. The path is limited to explicit
ADO completion workflows; its impact on ordinary editing is unknown.

**Plan.**

1. Measure poll count, per-request wall time, process count, and total wait time on
   representative authorized `complete` runs. Log endpoint categories and durations
   only; never log credentials, request bodies, full URLs, or response content.
2. If project-ID lookup is material or plainly repeated during real waits, memoize
   that stable ID per `AdoClient`. Keep policy configuration and evaluation reads
   fresh so the merge gate continues to observe current policy state.
3. Add focused tests proving the ID is fetched once per client while policy and
   evaluation requests remain repeated as required. Preserve existing fail-closed
   behavior on missing or invalid policy state.
4. Treat persistent HTTP/NTLM connection reuse as a separate experiment. Require a
   security and compatibility review of credential handling, TLS pinning, and
   connection-bound authentication before changing the current curl boundary.

**Acceptance evidence.** A measured reduction in requests/processes and, if the
operation is a meaningful contributor, in end-to-end completion time; all current
policy freshness and refusal tests remain valid. If ADO waits dominate and local
request overhead is negligible, defer further optimization.

## Workstream 5: Add a minimal end-to-end measurement baseline

**Problem.** Without task-level traces, micro-optimizations cannot be ranked against
context gathering, tests, CI waits, retries, or rework.

**Plan.**

1. Define a small event schema: task category, phase, tool/command class, duration,
   call count, and success/failure. Use monotonic elapsed time and avoid recording
   prompts, source text, tokens, secrets, or user-identifying data.
2. Measure representative tasks across the relevant paths: a small API change, a
   docs-only change, a repository-tool change, and an ADO wait only when that
   workflow is actually exercised. Record local active time separately from external
   CI/ADO waiting time.
3. For each task class, record total wall time, time by phase, test/check duration,
   repeated status calls, retries, and rework. Compare like-for-like tasks and report
   medians and spread; do not combine unrelated task types into one speedup number.
4. Pair command-level results such as `git status` latency with the task trace to
   determine whether frequency makes them consequential. Preserve the original
   command as a correctness check; optimize call count or latency only when the
   end-to-end trace supports it.
5. Record the baseline and any later comparison in the repository's established
   results location, with environment and commit provenance. Keep a negative result
   if a candidate does not improve the loop.

**Acceptance evidence.** The repository can distinguish observed speedups from
hypotheses, show where time is spent in a representative loop, and detect quality or
validation regressions alongside latency changes.

## Priority and sequencing

1. Test discovery and caller-facing instructions were corrected first because
   they are confirmed correctness issues.
2. The planned task-level baseline was not captured before the environment,
   docs, and ADO changes. The later mixed-task trace is not a pre-change control;
   require a repeatable monotonic baseline before the next performance change.
3. MyST versions were aligned after the prior docs-task timing showed the
   safeguards were already inexpensive; no documentation checks were removed.
4. API dependency groups were audited and the default package set reduced, but
   clean/warm install time was not measured. Do not claim an install-speed
   improvement from the dry-run package delta.
5. The ADO project-ID cache was applied after source inspection and a mock test
   confirmed the poll path and fresh-evaluation boundary. No live ADO poll was
   run; persistent HTTP changes remain out of scope.


## Execution outcomes and decisions

### Validation entry points

- Corrected `pytest.ini` to use the recognized `[pytest]` section and put
  `-p no:logging` and `-p no:phoenix` inside `addopts`; the old standalone
  plugin line was not part of `addopts`.
- Replaced the incomplete `tests/run_tests.py` entry point with Moon tasks for
  the offline API suite, benchmark suite, aggregate tests, and full local
  checks. The API task keeps network and provider-calling tests opt-in.
- Kept the API runtime `arize-phoenix` dependency but disabled its unused
  pytest entry point. No repository tests use Phoenix markers or fixtures.
  Collect-only elapsed 10.183s with plugin autoload and 1.371s with
  `-p no:phoenix`, with 34 items collected in both runs. After the config
  change collection took 1.349s and the loaded-plugin list omitted Phoenix.
  This is a single controlled command sample, not an end-to-end task speedup.
- Added explicit API development dependencies to the `dev` extra and regenerated
  `api/uv.lock`. The default API sync now plans to remove 61 packages from the
  current environment; this is a package-set delta, not a measured clean-install
  time. The `dev` extra dry-run remains a no-op.
- Corrected the manual API smoke client's port: it follows `PORT`, defaulting
  to the API server's documented `8001` instead of its former hard-coded `8000`.
- Aligned the docs build's MyST CLI pin with the repository's installed
  `mystmd@1.15.0`. Kept the interpreter probe and task cache settings unchanged:
  the previously measured full documentation task was about 3.9 seconds, so
  there was no evidence that removing safeguards would improve the loop.

### ADO polling

- Cached the project ID per `AdoClient` instance. Policy configuration and
  evaluation requests remain fresh on every poll; only stable project discovery
  is reused. A mocked test covers that freshness boundary.
- No live ADO completion/poll was issued. Completion can merge a PR or otherwise
  change external state, and there was no specific PR authorization for that
  operation.

### Measurement schema and first observed trace

The minimal event record is:

```json
{
  "schema_version": 1,
  "task_id": "friction-remediation-2026-12-05",
  "task_category": "mixed-remediation",
  "phase": "map | implement | verify | openwiki-refresh",
  "tool_class": "shell | read-search | edit-write | mcp",
  "started_at_utc": "ISO-8601",
  "duration_ms": 0,
  "call_count": 0,
  "tool_errors": 0,
  "outcome": "success | partial | failed",
  "environment": "Windows 10 x64; uncommitted worktree"
}
```

Do not record prompts, source text, command arguments, tokens, secrets, or user
identifiers. A repeatable emitter should measure durations with
`time.perf_counter_ns()` and use UTC timestamps only for ordering.

One mixed remediation run was reconstructed from the agent session's UTC
timestamps and phase markers. This is wall-clock evidence, not a monotonic
instrumented trace:

| Phase | Elapsed | Agent tool calls | Tool errors |
|---|---:|---:|---:|
| Map | 3m 10s | 16 | 0 |
| Implement | 11m 07s | 28 | 1 bookkeeping call |
| Verify | 2m 46s | 13 | 1 check-tool error, corrected |
| OpenWiki refresh | 12m 19s | 77 | 1 claim submission, corrected |

Tracked phase intervals total 29m 21s. From the explicit execute instruction
to completion was 31m 50s; the remaining 2m 28s is setup/transition time not
assigned to a phase. The completed validation took 16.17s for
`moon run root:local-checks`: API 248 passed/2 deselected, bench 196 passed,
docs hygiene 19 passed, and the 23-page docs build succeeded. One
`git status` call occurred in the measured interval; its latency was not
captured. No ADO wait occurred.

### Monotonic command samples

The following command-level samples use the persistent agent Eval host's
monotonic `performance.now()` around subprocess execution. Only durations,
task categories, and test summaries were retained; command arguments and
outputs were not written to the trace.

The historical command-level samples above were captured with an in-session
wrapper; they predate the opt-in durable recorder
`scripts/langfuse_task_trace.py`. See the [Langfuse task tracing plan](langfuse-agentic-task-tracing-plan.myst.md)
for its usage, scope, and privacy contract. It does not automatically record
model reasoning, non-shell tools, or unwrapped external waits.

| Path | Command | Host elapsed | Result |
|---|---|---:|---|
| API validation | `moon run root:api-tests` | 14.927s | 248 passed, 2 deselected; pytest reported 3.06s |
| Docs validation | `moon run root:docs` | 4.350s | 19 hygiene tests passed; 23 pages built |
| Repository tool | `uv run --project api --locked --extra dev pytest tests/test_ado_pr.py` | 10.559s | 34 passed; pytest reported 0.10s |
| Same repository test, direct venv | `api/.venv/Scripts/python.exe -m pytest tests/test_ado_pr.py -q` | 10.342s | 34 passed; pytest reported 0.09s |
| API test collection, Phoenix enabled | `api/.venv/Scripts/python.exe -m pytest --collect-only -q tests/test_ado_pr.py` | 10.183s | 34 collected; pytest reported 0.03s |
| Same collection, explicit `-p no:phoenix` | `api/.venv/Scripts/python.exe -m pytest -p no:phoenix --collect-only -q tests/test_ado_pr.py` | 1.371s | 34 collected; pytest reported 0.03s |
| Collection after config change | `api/.venv/Scripts/python.exe -m pytest --collect-only -q tests/test_ado_pr.py` | 1.349s | 34 collected; Phoenix absent |
| Git status | 5 × `git status --porcelain` | median 57 ms; range 56–78 ms | Current worktree; command output discarded; not comparable to the user-reported baseline |

Disabling only Phoenix reduced this collection command by 8.812s (86.5%) in
one run. Python startup/import probes were 0.13–0.28s, so process startup alone
does not explain the observed collection delay. After the config change,
`moon run root:local-checks` passed in 9.594s: API 248 passed/2 deselected,
bench 196 passed, docs hygiene 19 passed, and 23 pages built.

Environment: Windows 10 x64; source revision `b4b1fa3256314102d00b8e64d1eeada135349102`;
worktree uncommitted. No CI/ADO wait occurred. These are single samples per
path, not task-class medians or complete task wall times.

`scripts/langfuse_task_trace.py` provides opt-in command-level spans when a
caller wraps a command and supplies its bounded task phase. It does not
automatically expose model reasoning, arbitrary external tool waits, or total
agent active time. The earlier archive-derived phase trace remains retrospective;
the command samples are single observations, not task-class medians. Repeated
task-class medians and a pre-change end-to-end control remain missing.

The phase trace was captured after the code optimizations, so it cannot serve
as the planned pre-change control; the earlier command-level timings are the
only pre-change measurements.

- Earlier command-level baselines: offline API tests, 247 passed in about
  3.1 seconds; benchmark tests, 196 passed in about 6.5 seconds; full docs
  checks, about 3.9 seconds.
- API environment setup was a dry-run only. A cold install was not timed, and
  no package installation was run against the user's existing environment.
- No live ADO completion/poll was issued. Completion can merge a PR or
  otherwise change external state, and there was no specific PR authorization.

## Related guidance

- [Agent workflow](../agent-workflow.myst.md)
- [Agentic engineering loop](../agentic-engineering-loop.myst.md)
- [Azure DevOps pilot baseline](../agentic-loop-baseline.myst.md)
- [Repository research philosophy](../../README.md#research-philosophy)
