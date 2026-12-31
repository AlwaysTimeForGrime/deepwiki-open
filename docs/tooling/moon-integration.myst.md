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

- **Projects**: `root`, `docs`, `bench`, `reflex`, `inference`, `training`, `reflex-web`, `cerberus-ide`, `codium-shell`, and `ide-extensions` (`api/` is not currently registered)
- **Experiments**: `asyncGraphBuilding` and `asyncAffectedTracking` for faster task graph construction and affected detection
- **VCS**: `defaultBranch: main`; hooks are registered in Git config by `moon run root:install-hooks` (no `vcs.hooks`)

## Task overview

### Root project (`moon.yml`)

| Task | Description | CI? | Cache? |
| ------ | ------------- | ----- | -------- |
| `root:docs` | Documentation contracts (router size, generated docs, MyST build/link) | Yes | No |
| `bench:test-unit` | Benchmark unit test suite (pytest, `bench/`) | Yes | Yes (7 days) |
| `reflex:test-unit` | Reflex unit test suite (pytest `-m "not slow"`, `reflex/`) | Yes | Yes (7 days) |
| `reflex:test-integration` | Reflex local E2E/integration test suite (pytest `-m "slow"`, `reflex/`) | Yes | Yes (7 days) |
| `reflex:typecheck` | Strict `pyrefly` typecheck across `reflex/` and strict Reflex test suites | Yes | Yes (7 days) |
| `training:test-unit` | Training unit test suite (pytest, `training/`) | Yes | Yes (7 days) |
| `reflex-web:tests` | Graph viewer unit (`vitest`) and E2E (`playwright`) suites | Yes | No |
| `cerberus-ide:tests` | IDE unit (`vitest`) and Extension Host E2E (`Cerberus.exe`) suites | Yes | No |
| `cerberus-ide:dev` | Build extensions, sync `.extensions/private/`, start `reflex-web`, and launch `Cerberus.exe` | No | No |
| `cerberus-ide:launch` | Fast launch (`reflex-web` + `Cerberus.exe`) skipping extension rebuilds | No | No |
| `codium-shell:tests` | Desktop overlay/rebrand tests (plus `doctor`, `bootstrap`, `rebrand`, `sync`, `pack-client`, `build`) | No | Partial |
| `ide-extensions:tests` | Fork/VSIX manager tests (plus `doctor`, `bootstrap`, `build`, `sync`) | No | Partial |
| `root:tests` | Aggregation of `bench:tests` + `reflex:tests` + `training:tests` + `cerberus-ide:tests` + `reflex-web:tests` | Yes | No |
| `root:local-checks` | Aggregation of tests + docs + deptry + typos | No | No |
| `root:typos` | Source spellcheck | No (skip) | No |
| `root:deptry` | Dependency hygiene | No (skip) | No |
| `root:security` | Security scan | No | No |
| `root:security-baseline` | Security scan baseline | No | No |
| `root:ado-pr` | Azure DevOps PR create/status/complete | No | No |
| `root:audit-*` | Various audits (vulture, zizmor, git-sizer, rumdl, yamllint) | No | No |

`test-unit` is the fast offline suite; `test-integration` runs browser/Extension Host/E2E suites where implemented; each project's `tests` task aggregates them. `pre-commit` runs affected `test-unit` on staged files, and `pre-push` runs the cached `test-unit` tier.

### Docs project (`docs/moon.yml`)

| Task | Description | CI? | Cache? |
| ------ | ------------- | ----- | -------- |
| `docs:generate-llms` | Regenerate `docs/index.myst.md` site map (`-- --with-llms` for local gitignored `llms*.txt`) | Yes | No |
| `docs:check-agents-size` | AGENTS.md size and chain caps | Yes | No |
| `docs:check-generated` | Site map freshness and zero tracked `llms*.txt` policy check | Yes | No |
| `docs:build` | MyST site build (`myst build`) | Yes | No |
| `docs:test-hygiene` | Documentation hygiene tests | Yes | No |
| `docs:validate-links` | Link checking | Yes | No |
| `docs:sweep-stale` | Sweep stale docs | Yes | No |
| `docs:check` | Aggregation of all docs checks | Yes | No |

## Affected-based CI

The pipeline currently invokes `moon ci :test :lint`, which selects no tasks (known issue; the target-name fix is deferred). Locally, `moon ci :tests` runs affected tests. This means:

- Only tasks whose `inputs` intersect changed files are executed
- Dependencies and dependents of affected tasks are also run
- Test tasks (`api:test-unit`, `bench:test-unit`, `reflex:test-unit`) declare explicit `inputs` (source files + lockfiles), so changing only docs skips the test suite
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
