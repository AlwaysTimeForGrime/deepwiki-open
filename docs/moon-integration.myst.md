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

- **Projects**: `root` (repository root) and `docs` (documentation site)
- **Experiments**: `asyncGraphBuilding` and `asyncAffectedTracking` for faster task graph construction and affected detection
- **VCS hooks**: `pre-commit` hook configured in manual mode (run `moon sync hooks` to enable)

## Task overview

### Root project (`moon.yml`)

| Task | Description | CI? | Cache? |
|------|-------------|-----|--------|
| `root:docs` | Documentation contracts (router size, generated docs, MyST build/link) | Yes | No |
| `api:tests` | API test suite (pytest, `api/`) | Yes | Yes (7 days) |
| `bench:tests` | Benchmark test suite (pytest, `bench/`) | Yes | Yes (7 days) |
| `root:tests` | Aggregation of `api:tests` + `bench:tests` | Yes | No |
| `root:local-checks` | Aggregation of tests + docs + deptry + typos | No | No |
| `root:typos` | Source spellcheck | No (skip) | No |
| `root:deptry` | Dependency hygiene | No (skip) | No |
| `root:security` | Security scan | No | No |
| `root:security-baseline` | Security scan baseline | No | No |
| `root:ado-pr` | Azure DevOps PR create/status/complete | No | No |
| `root:audit-*` | Various audits (vulture, zizmor, git-sizer, rumdl, yamllint) | No | No |

### Docs project (`docs/moon.yml`)

| Task | Description | CI? | Cache? |
|------|-------------|-----|--------|
| `docs:generate-llms` | Generate `llms.txt` / `llms-full.txt` | Yes | No |
| `docs:check-agents-size` | AGENTS.md size and chain caps | Yes | No |
| `docs:check-generated` | Generated docs freshness | Yes | No |
| `docs:build` | MyST site build (`myst build`) | Yes | No |
| `docs:test-hygiene` | Documentation hygiene tests | Yes | No |
| `docs:validate-links` | Link checking | Yes | No |
| `docs:sweep-stale` | Sweep stale docs | Yes | No |
| `docs:check` | Aggregation of all docs checks | Yes | No |

## Affected-based CI

CI uses `moon ci :test :lint` instead of static `moon run` invocations. This means:

- Only tasks whose `inputs` intersect changed files are executed
- Dependencies and dependents of affected tasks are also run
- Test tasks (`api:tests`, `bench:tests`) declare explicit `inputs` (source files + lockfiles), so changing only docs skips the test suite
- Changed files are passed to test commands via `affectedFiles` (filter: `**/*.py`)
- Cache hits restore outputs without re-running (`cacheLifetime: 7 days`)

### CI pipeline (`azure-pipelines.yml`)

The pipeline runs two moon steps:

1. `moon run root:docs` — documentation contracts (always run)
2. `moon ci :test :lint --output-style buffer-only-failure` — affected test selection

## Local development

Install hooks once per clone:

```powershell
uv tool install prek
prek install --scope repo -t pre-commit -t commit-msg
prek run --all-files
```

Moon-managed hooks are configured in `.moon/workspace.yml` (manual mode). To enable:

```powershell
moon sync hooks
```

Validate configuration:

```powershell
moon validate-config
```

## Configuration files

| File | Purpose |
|------|---------|
| `.moon/workspace.yml` | Workspace-level config: projects, experiments, VCS hooks |
| `moon.yml` | Root project: task definitions, inputs, outputs, cache settings |
| `docs/moon.yml` | Docs project: documentation check tasks |
| `.pre-commit-config.yaml` | Pre-commit hooks (some delegate to moon via `prek_moon.py`) |

## Migration notes

- `cache: false` → `cache: true` on test tasks with `cacheLifetime: '7 days'`
- Added `inputs` to `api-tests` and `bench-tests` for affected-based selection
- Added `runInCI: false`/`skip` to non-test tasks (typos, deptry, security, audits)
- CI pipeline uses `moon ci :test :lint` instead of static `moon run root:tests`
- OTel and Moon MCP are not configured
