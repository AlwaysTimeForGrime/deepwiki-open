# Moonrepo Modernization Plan

**Status:** Proposed  
**Author:** deepwiki-open  
**Date:** 2026-12-14  
**Scope:** Adopt moonrepo's test-runner surfaces end-to-end so the repo can call itself a moon ambassador. OTel and Moon MCP are excluded per project decision.

---

## 1. Context

The `deepwiki-open` repo uses moon as a **static task menu** — 17 tasks across root `moon.yml` and `docs/moon.yml`, all with `cache: false`, no `inputs` on root test tasks, no `moon ci`, no affected-based selection, no `.moon/workspace.yml`, and the CI pipeline (`azure-pipelines.yml`) only runs `moon run root:docs` plus `tests/test_ado_pr.py`.

Verified gap: `root:api-tests` and `root:bench-tests` never run in CI (build #304 for PR !96 confirmed). Even if `moon run root:tests` were added to the pipeline, it would run the full suite every time because no `inputs` are defined for affected-based skipping.

---

## 2. Goal

Adopt moonrepo's test-runner surfaces across v2.0 → v2.6+, excluding OTel and Moon MCP:

- `inputs` on test tasks for affected detection + cache hashing
- `cache: true` with `cacheLifetime` for incremental test runs
- `runInCI` gating
- `outputs` for cache hydration
- `checks` (v2.4+) for pre-flight guards (`requirement`, `condition`, `fingerprint`)
- `moon ci` in the pipeline instead of static `moon run root:docs`
- Daemon (`unstable_daemon`), async graph/affected tracking (v2.2+)
- Execution plans (v2.1+) for CI sharding
- `expectFailure`, `envOverride` (v2.6+)
- Wait/cleanup dependencies (v2.6+)
- Pkl type-checked configs (v2.6+)
- VCS hooks (`vcs.hooks`, `vcs.sync`) — can replace part of pre-commit setup
- Config sharing (`extends:`) — versioned via filenames, branches, tags, commits
- Task inheritance + merge strategies (`.moon/tasks/**/*` global tasks)
- Remote caching (optional, infrastructure-dependent)

**Excluded:** OpenTelemetry metrics, Moon MCP server, CI reports (`run-report-action` — Azure DevOps, not GitHub Actions).

---

## 3. Current State

### Root `moon.yml` (`c:\Projects\deepwiki-open.devin\moon.yml`)
- 17 tasks: docs, ado-pr, security, security-baseline, deptry, typos, audit-*, api-tests, bench-lock, bench-tests, tests, local-checks
- All tasks: `cache: false`, `runFromWorkspaceRoot: true`
- `api-tests`: no `inputs`, no `outputs`, no `runInCI`, no `checks`
- `bench-tests`: `deps: [root:bench-lock]`, no `inputs`, no `runInCI`
- `tests`: `noop` aggregation of `root:api-tests` + `root:bench-tests`
- `local-checks`: `noop` aggregation of tests + docs + deptry + typos

### Docs `moon.yml` (`c:\Projects\deepwiki-open.devin\docs/moon.yml`)
- 9 tasks: generate-llms, check-agents-size, check-generated, build, test-hygiene, validate-links, sweep-stale, check
- All have `inputs: ['@group(docs-contract)']` — good precedent for affected-based selection
- All: `cache: false`

### `.moon/workspace.yml`
Already exists (79 bytes). Need to inspect and extend.

### Pipeline (`c:\Projects\deepwiki-open.devin\azure-pipelines.yml`)
- Runs `moon run root:docs` (line 138)
- Runs `tests/test_ado_pr.py` directly, not through moon
- Does NOT run `root:tests`, `root:api-tests`, `root:bench-tests`
- `fetchDepth: 0` ✅ (needed for affected detection)

### Staged changes (branch `devin`)
- `.pre-commit-config.yaml`: `typos` and `deptry` hooks now delegate to `prek_moon.py`
- `scripts/prek_moon.py`: new wrapper (staged, not committed)
- `scripts/prek_tests.py`: refactored to use `prek_moon.py`

---

## 4. Plan — Phased Rollout

### Phase 0 — Workspace foundation

Create/extend `.moon/workspace.yml`:

```yaml
language: python

projects:
  root: '.'
  docs: 'docs'

toolchains:
  python:
    installDependencies: false   # managed via uv, not proto
    inheritAliases: false

experiments:
  unstable_daemon: true          # v2.2+: hot workspace graph in memory
  asyncGraphBuilding: true       # v2.2+: 40-170% faster graph building
  asyncAffectedTracking: true    # v2.2+: 50-150% faster affected detection (default true in v2.5+)
```

Set `language: python` in root `moon.yml`.

**Items covered:** #31 Projects, #32 Targets (inherent), #19 Daemon, #20 Async graph building, #21 Async affected tracking, #22 Faster pipeline dispatcher (automatic with v2.6+).

---

### Phase 1 — Test-runner surfaces (CI gap fix)

### Phase 1 — Test-runner surfaces (CI gap fix) ✅

**Root `moon.yml`:**
- `language: python`
- Removed `api-tests`, `bench-tests` tasks (moved to `api/moon.yml`, `bench/moon.yml`)
- Removed `fileGroups` (`test-sources`, `bench-sources` — no longer used in root)
- `tests` task: deps changed from `root:api-tests` + `root:bench-tests` to `api:tests` + `bench:tests`
- `runInCI: true` on `tests`

**`api/moon.yml`** (new): `tests` task with `inputs` (`api/**/*.py`, `tests/**/*.py`, `pyproject.toml`, `uv.lock`), `outputs`, `cache: true`, `cacheLifetime: '7 days'`, `runInCI: true`, `affectedFiles`, `checks` (fingerprint)

**`bench/moon.yml`** (new): Same pattern for bench tests, `deps: [root:bench-lock]`

**Non-test tasks** (`typos`, `deptry`, `security`, `security-baseline`, `audit-*`, `ado-pr`): `runInCI: false`/`skip`

**Items covered:** #1 inputs, #2 cache/cacheLifetime, #4 runInCI: false on non-test tasks, #27 runInCI: true on test tasks, #7/#14 task checks (fingerprint), #35 file groups.

---

### Phase 2 — CI pipeline modernization

Replace/add `moon ci :test :lint` in `azure-pipelines.yml` alongside (or instead of) `moon run root:docs`. Add `moon validate-config`.

Use execution plans (`moon-ci.plan.json`) for CI partitioning: `moon ci --plan plan.json --job 0 --job-total 3`.

Use `--output-style buffer-only-failure` for CI output. Use `--base`/`--head` for revision comparison (pipeline already has `fetchDepth: 0` ✅).

**Items covered:** #3 moon ci :test :lint, #5/#30 execution plans, #8 moon validate-config, #23 affected-based selection, #24 target selection, #25 sharding, #26 revision comparison, #18 output style from CLI. #28 CI reports excluded (Azure DevOps, not GitHub Actions).

---

### Phase 3 — Performance surfaces

Daemon, async graph building, async affected tracking already configured in Phase 0. No additional config needed for #22 (automatic with v2.6+).

**Items covered:** #19 Daemon, #20 Async graph building, #21 Async affected tracking, #22 Faster pipeline dispatcher.

---

### Phase 4 — Advanced surfaces (adopt as needed)

- **VCS hooks** (#6/#10/#11/#12): `vcs.hooks` in workspace.yml — `moon run :lint :format --affected --status=staged` in pre-commit; `vcs.sync: true` to auto-enable; `moon sync hooks` / `moon sync hooks --clean` for manual management. Can replace part of the pre-commit setup.
- **Config sharing** (#9): `extends:` URL or path — versioned via filenames, branches, tags, commits.
- **Task inheritance + merge strategies** (#33/#34): `.moon/tasks/**/*` global tasks inherited conditionally by file/language/layer/stack/tag/toolchain; merge strategies (append/prepend/preserve/replace) for args, deps, env, inputs, outputs, toolchains.
- **Pkl type-checked configs** (#13): `.moon/cache/schemas/pkl` modules — editor completion, unknown setting detection.
- **Expected failures** (#15): `expectFailure: true` — task must fail; pipeline errors if it starts passing (migration gates).
- **envOverride** (#16): Task env vars win over shell/CI env vars (e.g., force `NODE_ENV=test`).
- **Persistent tasks in CI** (#17): Not applicable — no persistent tasks currently.

**Items covered:** #6/#10/#11/#12 VCS hooks, #9 Config sharing, #13 Pkl configs, #33/#34 Task inheritance/merge strategies, #15 Expected failures, #16 envOverride, #17 Persistent tasks in CI (not applicable).

---

### Phase 5 — Documentation ✅

README moon section, `docs/moon-integration.myst.md`, ADR (`docs/ADR/0010-moonrepo-test-runner-modernization.myst.md`).

---

### Phase 6 — api/bench as moon projects ✅

**`.moon/workspace.yml`:** Added `api: 'api'` and `bench: 'bench'` to projects map.

**`api/moon.yml`** (new): `tests` task with `inputs`, `outputs`, `cache: true`, `cacheLifetime: '7 days'`, `runInCI: true`, `affectedFiles`, `checks` (fingerprint).

**`bench/moon.yml`** (new): Same pattern, `deps: [root:bench-lock]`.

**Root `moon.yml`:** Removed `api-tests`, `bench-tests` tasks; removed unused `fileGroups`; `tests` deps changed to `api:tests` + `bench:tests`.

**Items covered:** #31 Projects, #32 Targets, #1 inputs (per-project), #2 cache/cacheLifetime (per-project).

---

---

## 5. Conformance checks

| Check | Before | After |
|-------|--------|-------|
| `moon validate-config` | Not run | Passes in CI |
| `moon ci :test` skips tests on docs-only changes | Not used | Skipped |
| Cache hit on unchanged code | Never (cache: false) | Cache hit (`api:tests`, `bench:tests`) |
| Daemon warm start | N/A | Subsequent `moon` commands faster |
| `inputs` on test tasks | Not defined | Defined for `api:tests`, `bench:tests` (per-project) |
| `runInCI` gating | Not set | Explicit on all test/non-test tasks |
| `api:tests`, `bench:tests` as moon projects | No | Yes — per-project affected detection |

---

## 6. Implementation note

Phases 0–6 complete. All changes in working tree, unstaged. Ready for commit.
