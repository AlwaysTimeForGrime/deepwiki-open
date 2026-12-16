---
title: "Moonrepo Integration"
description: "Moonrepo task runner configuration, affected-based CI selection, and documentation hygiene."
keywords:
  - moonrepo
  - moon
  - task-runner
  - ci
  - affected
  - documentation-hygiene
---

# Moonrepo integration

This repository uses [moonrepo](https://moonrepo.dev/) as its task runner and monorepo management tool. Moon orchestrates the documentation hygiene checks, test execution, and PR workflow across the workspace.

## Workspace configuration

The `.moon/workspace.yml` file defines the workspace:

- **Projects**: `root`, `docs`, `api`, and `bench`
- **Experiments**: `asyncGraphBuilding` and `asyncAffectedTracking` for faster task graph construction and affected detection
- **VCS**: `defaultBranch: main`; hooks are registered in Git config by `moon run root:install-hooks` (no `vcs.hooks`)

## Task overview

### Root project (`moon.yml`)

| Task | Description | CI? | Cache? |
| ------ | ------------- | ----- | -------- |
| `root:docs` | Documentation contracts (router size, generated docs, MyST build/link) | Yes | No |
| `api:test-unit` | API unit test suite (pytest, `api/`) | Yes | Yes (7 days) |
| `bench:test-unit` | Benchmark unit test suite (pytest, `bench/`) | Yes | Yes (7 days) |
| `root:tests` | Aggregation of `api:tests` + `bench:tests` | Yes | No |
| `root:local-checks` | Aggregation of tests + docs + deptry + typos | No | No |
| `root:typos` | Source spellcheck | No (skip) | No |
| `root:deptry` | Dependency hygiene | No (skip) | No |
| `root:security` | Security scan | No | No |
| `root:security-baseline` | Security scan baseline | No | No |
| `root:ado-pr` | Azure DevOps PR create/status/complete | No | No |
| `root:audit-*` | Various audits (vulture, zizmor, git-sizer, rumdl, yamllint) | No | No |

`test-unit` is the fast offline suite; `test-integration` is a reserved no-op tier until integration tests exist; each project's `tests` task aggregates both. `pre-commit` runs affected `test-unit` on staged files, `pre-push` runs the cached `test-unit` tier, and `test-integration` runs manually or in CI.

### Docs project (`docs/moon.yml`)

| Task | Description | CI? | Cache? |
| ------ | ------------- | ----- | -------- |
| `docs:generate-llms` | Generate `llms.txt` / `llms-full.txt` | Yes | No |
| `docs:check-agents-size` | AGENTS.md size and chain caps | Yes | No |
| `docs:check-generated` | Generated docs freshness | Yes | No |
| `docs:build` | MyST site build (`myst build`) | Yes | No |
| `docs:test-hygiene` | Documentation hygiene tests | Yes | No |
| `docs:validate-links` | Link checking | Yes | No |
| `docs:sweep-stale` | Sweep stale docs | Yes | No |
| `docs:check` | Aggregation of all docs checks | Yes | No |

## Affected-based CI

The pipeline currently invokes `moon ci :test :lint`, which selects no tasks (known issue; the target-name fix is deferred). Locally, `moon ci :tests` runs affected tests. This means:

- Only tasks whose `inputs` intersect changed files are executed
- Dependencies and dependents of affected tasks are also run
- Test tasks (`api:test-unit`, `bench:test-unit`) declare explicit `inputs` (source files + lockfiles), so changing only docs skips the test suite
- Cache hits restore outputs without re-running (`cacheLifetime: 7 days`)

### CI pipeline (`azure-pipelines.yml`)

The pipeline runs two moon steps:

1. `moon run root:docs` — documentation contracts (always run)
2. `moon ci :test :lint --output-style buffer-only-failure` — currently a no-op; target-name fix is deferred

## Local development

Install hooks once per clone:

```powershell
moon run root:install-hooks
prek run --all-files
```

Validate configuration:

```powershell
moon validate-config
```

## Configuration files

| File | Purpose |
| ------ | --------- |
| `.moon/workspace.yml` | Workspace-level config: projects, experiments, default branch |
| `moon.yml` | Root project: task definitions, inputs, outputs, cache settings |
| `docs/moon.yml` | Docs project: documentation check tasks |
| `prek.toml` | Pre-commit hooks (some delegate to moon) |

## Migration notes

- `cache: false` → `cache: true` on test tasks with `cacheLifetime: '7 days'`
- Added `inputs` to `test-unit` for affected-based selection
- Added `runInCI: false`/`skip` to non-test tasks (typos, deptry, security, audits)
- CI pipeline still invokes `moon ci :test :lint` (a no-op; target-name fix deferred)
- OTel and Moon MCP are not configured
