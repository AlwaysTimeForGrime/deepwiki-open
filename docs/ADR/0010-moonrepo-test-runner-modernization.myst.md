---
title: "Moonrepo test-runner modernization"
description: "Adopt moonrepo's test-runner surfaces for affected-based CI, smart caching, and task gating."
date: 2026-12-14
keywords:
  - moonrepo
  - moon
  - ci
  - affected
  - caching
  - task-runner
label: adr-0010
---

# Moonrepo test-runner modernization

- **Status:** Accepted
- **Decision owner:** deepwiki-open
- **Supersedes:** none

## Context and Problem Statement

The repository uses moonrepo as a static task menu: 17 tasks across root `moon.yml` and `docs/moon.yml`, all with `cache: false`, no `inputs` on root test tasks, no `moon ci`, and no affected-based selection. The CI pipeline (`azure-pipelines.yml`) only runs `moon run root:docs` plus `tests/test_ado_pr.py`. Build #304 for PR !96 confirmed that `root:api-tests` and `root:bench-tests` never run in CI. Even if `moon run root:tests` were added to the pipeline, it would run the full suite every time because no `inputs` are defined for affected-based skipping.

This means the CI pipeline has a significant coverage gap: API tests and benchmark tests are not validated on PRs, only documentation contracts and ADO PR helper unit tests are checked.

## Decision Drivers

- CI must run API and benchmark tests on PRs, but only when relevant files changed (to avoid wasted compute)
- Test results should be cached incrementally so unchanged code doesn't re-run
- Local commit-time gates and CI must use the same substantive checks
- The solution should use moon's native features rather than adding additional tooling

## Considered Options

- **Approach A: CI gap fix only** — Add `inputs`, `cache: true`, `runInCI` to test tasks; replace `moon run root:docs` with `moon ci :test :lint` in the pipeline; add `.moon/workspace.yml` experiments. Minimal change, fixes the verified gap.
- **Approach B: CI gap fix + performance surfaces** — Approach A plus daemon, async graph/affected tracking, execution plans for CI sharding.
- **Approach C: Full practical adoption** — Approach B plus task `checks`, `expectFailure`, `envOverride`, wait/cleanup dependencies, Pkl configs, VCS hooks, documentation, ADR.

## Decision Outcome

Chosen option: **Approach C**, because it provides the most complete adoption of moon's test-runner surfaces while staying within the boringly practical zone (no OTel, no Moon MCP). The additional surfaces (task checks, VCS hooks, execution plans, documentation) provide measurable benefit with low implementation cost, and documenting the decision in an ADR makes the architecture inspectable for future maintainers.

## Consequences

### Positive

- CI now runs `api-tests` and `bench-tests` on PRs when relevant files change
- Test tasks use smart caching (`cacheLifetime: '7 days'`), so unchanged code produces cache hits
- Non-test tasks (`typos`, `deptry`, `security`, audits) are excluded from CI (`runInCI: false`/`skip`), reducing CI compute
- Affected-based selection means docs-only changes skip the test suite entirely
- Moon MCP and OTel are excluded, keeping the scope focused on practical value

### Negative

- `inputs` must be maintained: new test directories or dependency files must be added to `inputs` or tests won't trigger on changes to them
- `cache: true` on test tasks means `.moon/cache/` grows over time; cache invalidation relies on `cacheLifetime` and input hash changes
- VCS hooks in `.moon/workspace.yml` are configured in manual mode; they must be explicitly enabled with `moon sync hooks` and do not conflict with the existing prek setup

## Confirmation

Compliance is confirmed by:

- `moon tasks` lists all 22 tasks with correct `runInCI` settings
- `moon task root:api-tests --json` shows `inputs`, `outputs`, `cache: true`, `cacheLifetime: '7 days'`, `affectedFiles`, and `checks` (fingerprint)
- `moon task root:bench-tests --json` shows the same
- `moon ci :test :lint` runs only affected test tasks in CI (skips when only docs change)
- `azure-pipelines.yml` contains both `moon run root:docs` and `moon ci :test :lint` steps
- README.md documents the moon task surface and affected-based CI behavior
- `docs/moon-integration.myst.md` provides the integration reference
- This ADR documents the decision

## Proposed Solution Outline

### Phase 0 — Workspace foundation

- `.moon/workspace.yml`: `asyncGraphBuilding`, `asyncAffectedTracking` experiments; `projects` map for root and docs

### Phase 1 — Test-runner surfaces (CI gap fix)

- `moon.yml`: `language: python`, `fileGroups` (`test-sources`, `bench-sources`)
- `api-tests`: `inputs`, `outputs`, `cache: true`, `cacheLifetime: '7 days'`, `runInCI: true`, `affectedFiles`, `checks` (fingerprint)
- `bench-tests`: Same treatment, keeping `deps: [root:bench-lock]`
- `tests`: `runInCI: true`
- `typos`, `deptry`: `runInCI: skip`; `security`, `security-baseline`, `audit-*`, `ado-pr`: `runInCI: false`

### Phase 2 — CI pipeline modernization

- `azure-pipelines.yml`: Add `moon ci :test :lint --output-style buffer-only-failure` step alongside `moon run root:docs`

### Phase 3 — Performance surfaces

- Daemon, async graph building, async affected tracking from Phase 0

### Phase 4 — Advanced surfaces

- VCS hooks (`vcs.hooks` in `.moon/workspace.yml`, manual mode)

### Phase 5 — Documentation

- README.md moon section updated
- `docs/moon-integration.myst.md` created
- This ADR (0010)

## More Information

- [Moonrepo documentation](https://moonrepo.dev/docs)
- [CI guide](https://moonrepo.dev/docs/guides/ci)
- [Cache concepts](https://moonrepo.dev/docs/concepts/cache)
- [Affected concepts](https://moonrepo.dev/docs/concepts/affected)
- [Task configuration](https://moonrepo.dev/docs/config/project)
- [Workspace configuration](https://moonrepo.dev/docs/config/workspace)
- [ADR 0002: Documentation hygiene](0002-documentation-hygiene.myst.md)
- [README.md — Moonrepo tasks](../../README.md#moonrepo-tasks)
- [docs/moon-integration.myst.md](../tooling/moon-integration.myst.md)
