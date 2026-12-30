# Pylance Private Host-Gate Bypass and Environment-Selection Wait Design

**Status:** Approved (user: hardcode Pylance patch rule in tracked `ide-extensions` CLI; commit when green)

## Intent

Make Cerberus's private Pylance workflow work again on the Cerberus build only, and remove the
startup race where `ms-python.python` diagnoses/launches before the forked
`ms-python.vscode-python-envs` replies with a selected interpreter.

## Root Causes

- Pylance 2026.4.101 `dist/extension.bundle.js` disables its client API when
  `vscode.env.appName` is not an official VS Code name or the `vsda` module (`signer`,
  `validator`) is missing. Cerberus has `appName: "Cerberus"` and no `vsda`; activation returns
  a stub client with `_manager === undefined`, so `start()` no-ops and no LSP server spawns.
- `vscode-python-environments` `PythonEnvironmentApiImpl.getEnvironment` races resolution
  against a 1000 ms timeout and returns last-known/undefined.
- `vscode-python` `InterpreterService.getActiveInterpreter` races resolution against a 100 ms
  timeout and returns last-known/persisted/undefined.
- On Cerberus cold start, `python-envs` initial selection takes ~4 s; both short-circuits fire
  first and produce empty Pylance + "No Python environment is set" / invalid interpreter noise.

## Non-Goals

- Do not ship Pylance or the patch for other users; the private `.vsix` remains gitignored in
  `.extensions/private/`.
- Do not change `python-environment-tools` (PET).
- Do not bypass the server-side Pylance guard; it already passes under Electron 46 with the
  correct env/argv and is not version-based.

## Approach

### Pylance patch in tracked CLI

Hardcode one exact-match replacement rule in `ide-extensions/scripts/extensions_cli.py` for
`ms-python.vscode-pylance`: after unpacking, replace the activation gate condition in
`dist/extension.bundle.js` with `if(i=u.config,false)` so normal client startup runs. Fail
closed if the target file is missing or the condition does not occur exactly once. Apply only
in real sync (not dry-run). Unit-test with synthetic VSIX fixtures (patched, missing target,
stale pattern, dry-run).

### Wait for python-envs reply

- **environments fork:** add an `initialEnvironmentSelection` completion promise passed into
  `PythonEnvironmentApiImpl`; `getEnvironment` awaits it, then awaits
  `waitForEnvManager(...)` and returns `envManagers.getEnvironment(scope)` with no timeout
  fallback. Resolve it right after `applyInitialEnvironmentSelection(...)` succeeds and in the
  activation failure path so callers never hang. Move `shellStartupVarsMgr.initialize()` after
  selection to avoid self-deadlock (it calls `api.getEnvironment` during activation).
- **python fork:** remove the 100 ms race in `InterpreterService.getActiveInterpreter`; await
  the deduplicated resolution. Keep persistence/cache updates and the legacy/env-ext paths.
- Update both forks' unit tests to assert waiting behavior.

## Verification

- `ide-extensions` unit tests pass.
- `vscode-python-environments` and `vscode-python` targeted unit tests pass; rebuild both via
  `moon run ide-extensions:build`.
- `moon run ide-extensions:sync` patches Pylance and installs fork VSIXs; live probe in the
  packaged Cerberus app with a disposable workspace/profile (consent + explicit default
  interpreter) shows Pylance `getClient()` defined, server spawned, hover/document symbols
  returning `add`, and no "No Python environment is set" warnings or false invalid-interpreter
  diagnostic.
