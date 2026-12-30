# Pylance Host-Gate Bypass and Environment-Selection Wait Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.

**Goal:** Patch the private Pylance activation gate during `ide-extensions` sync and make the forked Python extensions wait for python-envs to select an interpreter before diagnosing or starting Pylance.

**Architecture:** Hardcoded exact-match Pylance bundle patch applied after private VSIX unpack in `ide-extensions/scripts/extensions_cli.py`; an initial-selection readiness gate in `PythonEnvironmentApiImpl.getEnvironment`; removal of the 100 ms `InterpreterService.getActiveInterpreter` race. Unit tests cover each change, then live packaged app probe verifies Pylance LSP.

**Tech Stack:** Python `unittest` (`ide-extensions`), TypeScript/Mocha + npm/webpack (`vscode-python-environments`, `vscode-python`), Moonrepo, packaged Cerberus Electron app.

**Spec:** [docs/superpowers/specs/2026-12-29-pylance-host-gate-and-env-wait-design.md](../specs/2026-12-29-pylance-host-gate-and-env-wait-design.md)

## Global Constraints

- Pylance private VSIX stays gitignored under `.extensions/private/`; hardcode its patch rule in tracked CLI.
- Patch must fail closed if target file/pattern is absent or occurs != 1 time.
- No timeout fallback for `getEnvironment`/`getActiveInterpreter`; wait until python-envs selection settles.
- Resolve the selection readiness promise on activation error too so callers cannot hang.
- Do not touch `python-environment-tools` (PET) or user's existing `.vscode/settings.json` / `sample.ipynb`.

## Review Focus

- Pylance patch must not alter unrelated bundle bytes or silently pass on a newer Pylance version.
- `getEnvironment` must not deadlock with `shellStartupVarsMgr.initialize()` or activation.
- A user who denies discovery consent / has no interpreter must still get a settled undefined response rather than a hang.
- `getActiveInterpreter` must still de-duplicate concurrent resolutions and persist successful resolves.
- Re-sync with `--no-private` must remove Pylance cleanly and leave fork extensions intact.

---

### Task 1: Hardcoded Pylance Patch in `ide-extensions` Sync

**Files:**
- Modify: `ide-extensions/scripts/extensions_cli.py`
- Test: `ide-extensions/scripts/extensions_test.py`

**Interfaces:**
- Produces: `PRIVATE_EXTENSION_PATCHES` mapping extension id -> list of `(rel_path, old, new)`.
- Produces: `apply_private_extension_patches(ext_id: str, extension_dir: Path) -> list[str]`.
- `sync_extensions` result gains `"patched": ["ms-python.vscode-pylance"]` when real sync patches it.

- [x] **Step 1: Add failing tests** for patching synthetic Pylance bundle, missing target, missing pattern, and dry-run not modifying files; update existing private Pylance fixture to include exact gate bundle content.
- [x] **Step 2: Run `python -m unittest -v scripts/extensions_test.py` (workdir `ide-extensions`)**; expect FAIL on missing patch behavior.
- [x] **Step 3: Implement exact-match patch** in `sync_extensions` after unpack for ids in `PRIVATE_EXTENSION_PATCHES`; bytes read/write, count==1 check, clear ValueError/FileNotFoundError.
- [x] **Step 4: Re-run unit tests**; expect PASS.
- [x] **Step 5: Commit** `fix(ide-extensions): patch private Pylance host gate during sync`.

### Task 2: Wait for Initial Environment Selection in `vscode-python-environments`

**Files:**
- Modify: `.extensions/src/vscode-python-environments/src/extensionApi.ts`
- Modify: `.extensions/src/vscode-python-environments/src/extension.ts`
- Test: `.extensions/src/vscode-python-environments/src/test/extensionApi.unit.test.ts`

**Interfaces:**
- `PythonEnvironmentApiImpl` constructor and `setPythonApi(...)` gain trailing optional `initialEnvironmentSelection: Promise<void> = Promise.resolve()`.
- `getEnvironment(scope)` awaits `initialEnvironmentSelection`, then `waitForEnvManager(...)`, then returns `envManagers.getEnvironment(currentScope)` (no timeout).
- `extension.ts` creates `initialEnvironmentSelection = createDeferred<void>()`, passes its promise to `setPythonApi`, resolves it after `applyInitialEnvironmentSelection(...)` (and in catch), and moves `shellStartupVarsMgr.initialize()` after selection.

- [x] **Step 1: Replace timeout tests** in `extensionApi.unit.test.ts` with tests proving `getEnvironment` waits for a pending selection promise and for unresolved `envManagers.getEnvironment` instead of returning last-known; keep inline-script behavior implicit (always awaits).
- [x] **Step 2: Run targeted unit tests** `npm run compile-tests && npm run unittest -- --grep "getEnvironment"`; expect FAIL.
- [x] **Step 3: Implement readiness promise + await resolution** and reorder `shellStartupVarsMgr.initialize()`.
- [x] **Step 4: Run targeted tests + compile**; expect PASS.
- [x] **Step 5: Commit** in `.extensions/src/vscode-python-environments`.

### Task 3: Wait in `vscode-python` `getActiveInterpreter`

**Files:**
- Modify: `.extensions/src/vscode-python/src/client/interpreter/interpreterService.ts`
- Test: `.extensions/src/vscode-python/src/test/interpreters/interpreterService.unit.test.ts`

**Interfaces:**
- `getActiveInterpreter(resource?, options?)` returns the awaited deduplicated resolution result; no 100 ms race constants.

- [x] **Step 1: Rewrite `getActiveInterpreter` suite** to assert slow resolution returns the real interpreter after waiting, cold start never returns early undefined, concurrent calls dedupe, and successful resolution persists.
- [x] **Step 2: Run targeted test** `npm run compile && npx mocha --config ./build/.mocha.unittests.json --grep "getActiveInterpreter"` (or repo's equivalent); expect FAIL.
- [x] **Step 3: Remove 100 ms race** in `getActiveInterpreter`; keep in-flight map and persistence.
- [x] **Step 4: Re-run targeted tests**; expect PASS.
- [x] **Step 5: Commit** in `.extensions/src/vscode-python`.

### Task 4: Rebuild, Sync, Live Probe, Commit

**Files:**
- Modify: `ide-extensions/manifest.json` only if fork commits are pushed to the pinned fork remotes.
- Modify: `codium-shell/scripts/verify_packaged_suite/index.cjs` / `verify_packaged.mjs` only if needed to turn Gate 4 Pylance check into real LSP smoke (optional follow-up; not required for this fix).

- [x] **Step 1:** Run `moon run ide-extensions:tests`.
- [x] **Step 2:** Rebuild forks `moon run ide-extensions:build` and sync `moon run ide-extensions:sync`.
- [x] **Step 3:** Launch packaged Cerberus with temp workspace/profile (settings: discovery consent true + explicit interpreter) and probe extension; assert Pylance exports `getClient()` defined, hover/document symbols return `add`, and zero "No Python environment is set" warnings.
- [x] **Step 4:** Commit Cerberus tracked changes (`ide-extensions`, docs); report fork commits and whether manifest pins need bumping after pushing forks.
