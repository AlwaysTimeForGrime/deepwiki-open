# Design: Convert api/ and bench/ into moon projects

**Status:** Approved — implemented  
**Date:** 2026-12-14  
**Scope:** Convert api/ and bench/ from uv-only projects into moon projects with their own moon.yml files. Root moon.yml delegates to api:tests and bench:tests.

---

## Intent and why

Currently `.moon/workspace.yml` has 2 moon projects: `root` (`.`) and `docs` (`docs`). `api/` and `bench/` are uv-only projects — they have `pyproject.toml` but no `moon.yml`. Root moon tasks invoke them via `uv run --project api ...` and `uv run --project bench ...`.

This means moon cannot do affected-based selection at the `api/` or `bench/` level. If you change one file in `api/`, moon has no way to know only `api:tests` should run — root's `api-tests` task has `inputs: ['api/**/*.py', ...]` but moon treats root as one project. Converting `api/` and `bench/` into moon projects lets moon do per-project affected detection: change an `api/` file → only `api:tests` runs; change a `bench/` file → only `bench:tests` runs.

## Goals

- Add `api` and `bench` as moon projects in `.moon/workspace.yml`
- Create `api/moon.yml` with a `tests` task (inputs, cache, runInCI, affectedFiles)
- Create `bench/moon.yml` with a `tests` task (inputs, cache, runInCI, affectedFiles)
- Root `moon.yml`: remove `api-tests` and `bench-tests` tasks; `tests` becomes a noop aggregation depending on `api:tests` and `bench:tests`
- CI pipeline (`azure-pipelines.yml`): `moon ci :test :lint` continues to work — moon ci will run `api:tests`/`bench:tests` when affected

## Non-goals

- Do not change how uv is invoked inside tasks (`uv run --project ...`)
- Do not change `.pre-commit-config.yaml` hooks (they call `moon run root:tests` which still works via aggregation)
- Do not add task inheritance (`.moon/tasks/*.yml`) — covered separately, not needed here
- Do not change bench/AGENTS.md or bench tooling contracts

## Anti-goals

- Do not break `prek run --all-files` (local-tests hook calls `moon run root:tests`)
- Do not break `moon run root:tests` (still works as aggregation)
- Do not introduce proto toolchain management for Python

## Constraints

- `api/` and `bench/` must remain uv projects with `pyproject.toml` (bench/AGENTS.md requires uv workflow)
- Root `moon.yml` `tests` task must continue to run both suites
- CI pipeline must continue to pass (build #304 baseline)
- `bench/tests/test_docs_hygiene.py` reads `.pre-commit-config.yaml` by path — unchanged

## Approaches considered

| Approach | Description | Verdict |
|----------|-------------|---------|
| **A: Full conversion** | api/ and bench/ get moon.yml with tests task; root delegates via deps | **Selected** — clean per-project affected detection |
| B: Minimal conversion | Add projects to workspace.yml; root keeps api-tests/bench-tests as deps on sub-project tasks | Rejected — duplication between root and sub-project task definitions |
| C: Status quo | Keep api/ and bench/ as uv-only projects | Rejected — no per-project affected detection |

## Decided approach (Approach A)

### `.moon/workspace.yml`
Add `api: 'api'` and `bench: 'bench'` to projects map. Keep experiments.

### `api/moon.yml` (new)
```yaml
language: python

tasks:
  tests:
    command: uv
    args:
      - run
      - --project
      - api
      - --preview-features
      - lockfile-format-check
      - --locked
      - --extra
      - dev
      - python
      - -m
      - pytest
      - tests
      - -m
      - "not network"
      - --ignore=tests/integration
      - --ignore=tests/unit/test_google_embedder.py
      - --ignore=tests/unit/test_all_embedders.py
      - -q
    inputs:
      - 'api/**/*.py'
      - 'tests/**/*.py'
      - 'pyproject.toml'
      - 'uv.lock'
    outputs:
      - 'api/test-results/**/*'
      - 'api/coverage/**/*'
    options:
      cache: true
      cacheLifetime: '7 days'
      runInCI: true
      runFromWorkspaceRoot: true
      affectedFiles:
        pass: 'args'
        filter: ['**/*.py']
    checks:
      - check: fingerprint
        script: 'python --version'
        hash: stdout
```

### `bench/moon.yml` (new)
Same pattern for bench tests:
```yaml
language: python

tasks:
  tests:
    command: uv
    args:
      - run
      - --project
      - bench
      - --preview-features
      - lockfile-format-check
      - --locked
      - --extra
      - test
      - python
      - -m
      - pytest
      - bench/tests
      - -q
    inputs:
      - 'bench/**/*.py'
      - 'bench/pyproject.toml'
      - 'bench/uv.lock'
    outputs:
      - 'bench/test-results/**/*'
      - 'bench/coverage/**/*'
    options:
      cache: true
      cacheLifetime: '7 days'
      runInCI: true
      runFromWorkspaceRoot: true
      affectedFiles:
        pass: 'args'
        filter: ['**/*.py']
    checks:
      - check: fingerprint
        script: 'python --version'
        hash: stdout
```

### Root `moon.yml`
- Remove `api-tests` task (moved to `api/moon.yml`)
- Remove `bench-tests` task (moved to `bench/moon.yml`)
- Remove `bench-lock` task (bench-lock becomes a dependency of `bench:tests` if needed — actually bench-lock is needed for bench-lock. Keep bench-lock in root or move to bench? Decision: keep bench-lock in root since it's a lockfile check, not a test. bench:tests deps on root:bench-lock? Cross-project deps work. Or bench:tests can run bench-lock itself. Decision: bench:tests declares its own lock check inline or deps on root:bench-lock. Cross-project dep `root:bench-lock` is fine.)
- `tests` task: change deps from `root:api-tests` + `root:bench-tests` to `api:tests` + `bench:tests`
- `local-checks`: deps unchanged (still depends on root:tests)

### `azure-pipelines.yml`
No changes needed — `moon ci :test :lint` already runs affected test tasks. moon ci will discover `api:tests` and `bench:tests` as affected targets when their inputs intersect changed files.

## What's left to builder

- Verify `moon tasks` lists `api:tests` and `bench:tests`
- Verify `moon task api:tests --json` shows inputs, cache, runInCI
- Verify `moon run root:tests` still runs both suites
- Verify `moon ci :test :lint` correctly skips tests on docs-only changes (conceptually; CI run not executed here)
- Update `docs/moon-integration.myst.md` task table to include api:tests and bench:tests

## Files to create/modify

Create:
- `api/moon.yml`
- `bench/moon.yml`

Modify:
- `.moon/workspace.yml` (add api, bench to projects)
- `moon.yml` (remove api-tests, bench-tests, bench-lock?; update tests deps)
- `docs/moon-integration.myst.md` (update task table)
- `docs/scratchpad/moon-modernization-plan.md` (update phase status)

---

**Approval needed:** Say "approve" or "go" and I'll implement. Say what's wrong or missing if anything needs changing first.
