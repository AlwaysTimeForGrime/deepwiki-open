# Cerberus rename tasks

## Phase 1: Inventory

### Task 1: Classify active identities

- [x] Inventory current branding, package names, ADO identifiers, functional external references, local paths, and generated sources, including `deepwiki-bench` and case and separator variants.
- [x] Record intended action and consumer for each relevant category; flag uncertain runtime attribution.
- **Verify:** Compare the inventory with tracked source, configuration, and manifests; record limitations for untracked and external consumers.
- **Depends on:** None. **Likely files:** `README.md`, `package.json`, `api/pyproject.toml`, `myst.yml`. **Scope:** Small analysis slice; no implementation files changed.

### Task 2: Map documentation generation

- [x] Identify active source pages and generated outputs affected by project branding.
- [x] Confirm the documented regeneration commands for affected documentation.
- **Verify:** Compare the mapping with `docs/agent-workflow.myst.md` and the configured documentation tasks.
- **Depends on:** Task 1. **Likely files:** `scripts/generate_llms_txt.py`, `docs/moon.yml`. **Scope:** Small analysis slice; no implementation files changed.

### Checkpoint 1

- [x] Review classification and resolve any reference whose meaning remains uncertain before changing it; defer ADO identifiers and package/import target selection to their stated later tasks.

## Phase 2: Current branding

### Task 3: Rename the project introduction

- [x] Update the project-facing name in `README.md` and root `AGENTS.md` where it identifies this workstream.
- [x] Keep functional external references, environment identifiers, and historical records accurate.
- **Verify:** Read the changed context and check links and remaining name occurrences in those files.
- **Depends on:** Checkpoint 1. **Likely files:** `README.md`, `AGENTS.md`. **Scope:** Small.

### Task 4: Rename documentation presentation

- [x] Update the MyST site title, `api/README.md`, package descriptions, and current authored pages where they name this project, in batches of no more than five files.
- [x] Keep existing ADO project names, functional URLs, and historical ADR facts accurate.
- **Verify:** Inspect each changed context against the Task 1 classification; review the diff.
- **Depends on:** Checkpoint 1. **Likely files:** `myst.yml`, `api/README.md`, selected current `docs/*.myst.md` and manifests. **Scope:** Medium per batch; split as needed.

### Checkpoint 2

- [x] Review changed branding and confirm ADO integrations still point to their current names.

### Task 5: Regenerate and validate docs

- [x] Update the LLM index generator's project-facing title if appropriate; regenerate derived indexes from source.
- [x] Leave the deprecated `azure-openwiki.yml` and unrelated OpenWiki maintenance guidance outside the rename.
- **Verify:** Run `moon run docs:generate-llms`. Before `moon run root:docs`, inspect its `root:bench-lock` dependency and existing `bench/uv.lock` state: it runs `uv lock --refresh`. Avoid accepting unrelated lock changes; where safe, run the underlying checks with the existing locked environment, otherwise report the full contract as blocked or not run.
- **Depends on:** Checkpoint 2. **Likely files:** `scripts/generate_llms_txt.py`, `docs/llms.txt`, `docs/llms-full.txt`. **Scope:** Medium.

## Phase 3: Local package identities

### Task 6: Decide and map package renames

- [x] Use `cerberus` for the root npm package and `cerberus-api` for the API distribution. Keep `bench/` as the benchmark directory; use `cerberus-bench` for its distribution and CLI and `cerberus_bench` / `cerberus_bench_cli` for its imports.
- [x] Identify imports, consumers, environment assumptions, and corresponding lockfiles for each selected rename.
- **Verify:** Search tracked manifests, lockfiles, callers, and documentation; record any external consumers that remain unknown.
- **Depends on:** Task 5. **Likely files:** `package.json`, `api/pyproject.toml`, `bench/pyproject.toml`, corresponding lockfiles. **Scope:** Small analysis slice.

### Task 7: Rename the root npm package

- [x] Change the private root package name to `cerberus` and keep `package-lock.json` synchronized.
- [x] Preserve the private setting and development dependencies.
- **Verify:** Check root package and lockfile names agree; run `npm ci --ignore-scripts --no-audit --no-fund` if dependencies are available locally, and inspect that it makes no unintended changes.
- **Depends on:** Task 6. **Likely files:** `package.json`, `package-lock.json`. **Scope:** Small.

### Task 8: Rename the API distribution

- [x] Change the API Python distribution name to `cerberus-api` and update `api/uv.lock`.
- [x] Keep the Python import package and runtime environment names stable.
- **Verify:** Run the API lock consistency check and focused API package tests in the API environment.
- **Depends on:** Task 6. **Likely files:** `api/pyproject.toml`, `api/uv.lock`. **Scope:** Small.

### Task 9: Rename the benchmark core package

- [x] Rename `bench/deepwiki_bench/` to `bench/cerberus_bench/` and update package-local imports and package discovery metadata.
- [x] Keep the `bench/` project directory unchanged.
- **Verify:** Run focused core package tests after the source move; preserve data snapshots and historical records.
- **Depends on:** Task 6. **Likely files:** `bench/pyproject.toml`, files under the core package. **Scope:** Medium; divide source edits into reviewable batches.

### Task 10: Update core package consumers

- [x] Update benchmark tests and in-repository consumers to import `cerberus_bench`.
- [x] Update direct source-path references used by inference or tooling; preserve historical task notes and evidence snapshots.
- **Verify:** Run affected tests and search active source for obsolete import paths.
- **Depends on:** Task 9. **Likely files:** `bench/tests/*.py`, `inference/src/inference/bench.py`, selected tools. **Scope:** Medium; use subsystem batches.

### Checkpoint 3

- [x] Root npm and API distribution metadata are consistent; core benchmark imports pass focused checks.

### Task 11: Rename the benchmark CLI package

- [x] Rename `bench/deepwiki_bench_cli/` to `bench/cerberus_bench_cli/` and update its imports.
- [x] Set the distribution and console command name to `cerberus-bench`.
- **Verify:** Build or sync the benchmark environment and run CLI help/version checks.
- **Depends on:** Task 9. **Likely files:** `bench/pyproject.toml`, CLI package source, `bench/uv.lock`. **Scope:** Medium.

### Task 12a: Update CLI entrypoint tests

- [x] Update the CLI tests to use the `cerberus-bench` command and `cerberus_bench` module entry point.
- **Verify:** Run CLI help and version tests.
- **Depends on:** Task 11. **Likely files:** `bench/tests/test_cli.py`, `bench/tests/test_cli_entrypoint.py`. **Scope:** Small.

### Task 12b: Update remaining CLI package tests

- [x] Update test imports and package paths to `cerberus_bench_cli`.
- [x] Keep historical test data and environment variable names intact.
- **Verify:** Run CLI feature tests and package-layout guards.
- **Depends on:** Task 12a. **Likely files:** `bench/tests/test_cli_experiment.py`, `bench/tests/test_cli_run.py`, `bench/tests/test_cli_summary.py`, `bench/tests/test_no_legacy_modules.py`. **Scope:** Medium.

### Task 12c: Update current user documentation

- [x] Update active README and docs examples to use `bench/`, `cerberus-bench`, and new import names.
- [x] Preserve ADO identifiers, historical ADRs and implemented dated plans, archived/scratchpad material, and benchmark evidence snapshots.
- **Verify:** Search current authored docs for old command and import names; read each changed context.
- **Depends on:** Task 12b. **Likely files:** `README.md`, current `docs/plans/*.myst.md`, `docs/security-scanning.myst.md`. **Scope:** Medium.

### Task 12d: Update tooling references

- [x] Update Moon file groups and stale-module rules for the renamed package paths.
- **Verify:** Check all configured globs resolve to existing paths and run the stale-doc scan.
- **Depends on:** Task 12b. **Likely files:** `moon.yml`, `docs/moon.yml`, `scripts/sweep_stale_docs.py`. **Scope:** Small.

### Task 13: Regenerate and validate final documentation

- [x] Regenerate `docs/llms.txt` and `docs/llms-full.txt` from updated sources.
- [x] Ensure `tasks/` remains excluded from the MyST build.
- **Verify:** Run `moon run docs:generate-llms`, `moon run docs:check-generated`, and `moon run root:docs`; inspect benchmark lock changes and generated diff.
- **Depends on:** Tasks 7–12. **Likely files:** generated docs. **Scope:** Small.

## Phase 4: Local completion

### Task 14: Review the combined local rename

- [x] Review the full diff and explain remaining old-name matches as preserved identifiers, references, or historical content.
- [x] Confirm no ADO server or mirror modifications occurred.
- **Verify:** Run relevant package, CLI, and docs checks; record results and blockers.
- **Depends on:** Task 13 and checkpoint 3. **Likely files:** changed local files only. **Scope:** Small review slice.

### Checkpoint 4

- [x] Local work is reviewable, verification results are recorded, and deferred work is clearly identified.

## Phase 5: Deferred ADO work

### Task 15: Prepare a future cutover

- [ ] Only after the user resumes ADO work, re-inventory project and repository IDs, PRs, work items, policies, pipelines, integrations, permissions, and backup/recovery readiness.
- [ ] Prepare a concrete ordered cutover, rollback, and verification plan for review; distinguish project and repository renames and inspect the mirror separately.
- **Verify:** Compare the plan against live settings and the documented behavior of the installed server version; identify unresolved dependencies.
- **Depends on:** User instruction to resume ADO work. **Likely files:** cutover notes and affected configuration, to be determined. **Scope:** Small preparation slices; no server mutation in this task.

### Task 16: Execute and verify the future cutover

- [ ] Only when the user has authorized the concrete cutover, rename the chosen ADO entities and update their dependent integrations and local remotes.
- [ ] Compare IDs and baseline artifacts, test repository connectivity, CI, policies, and relevant workflows; follow the recovery procedure if verification fails.
- **Verify:** Record observed server state and each affected workflow's result; do not assume redirects, mirror synchronization, or rollback.
- **Depends on:** Task 15 and authorization for the cutover. **Likely files:** affected integration configuration, to be determined. **Scope:** Separate bounded changes per integration.
