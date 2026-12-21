# Pyrefly Monorepo Fork Project Lifecycle & Live Sidebar Design

Status: proposed, 2026-12-18

## Goal

Evolve the local `cerberus.pyrefly-monorepo` fork into a self-managing, uv-project-aware
Pyrefly extension with an activity-bar view that displays live server/project/settings state.
Remove the uv-monorepo fork's ownership of Pyrefly.

## Requirements

- Pyrefly fork uses Python Environments ("Python Envs") projects as the common monorepo
  project model; it does not inspect or call the uv-monorepo fork.
- Project mode starts at most one project-bound `pyrefly lsp` server for the active uv
  project. A uv project is a Python Environments project whose root contains `uv.lock`.
- Switching to a non-uv project or file stops the server. Switching uv projects stops the old
  server before starting the new one. The server's `cwd`, `workspaceFolder`, interpreter,
  `VIRTUAL_ENV`, and `PATH` belong to that project.
- `pyrefly.lifecycleMode`:
  - `auto` (default): project mode when any Python Environments project has `uv.lock`,
    otherwise standalone. Preserves upstream-style single-root workspaces/tests.
  - `project`: project mode even if no uv project exists (server stays stopped).
  - `standalone`: existing single-window upstream lifecycle.
  - Legacy `managed` is accepted as an alias for `project`.
- Every fork stays independent: no fork references another fork's extension id or settings.
  Concurrent checkers are allowed; VS Code handles their independent LSP clients.
- Activity-bar container `pyrefly` with webview view `pyrefly.panel` shows:
  - server state, active project, root, interpreter/venv, version, launch command/args, error;
  - project list with uv eligibility, environment, and active/skipped/idle status;
  - every effective Pyrefly-related setting value and source scope
    (Default/User/Workspace/Folder);
  - actions: restart, stop/start, show logs, open setting; live updates.
- `uv-monorepo` keeps only uv concerns. Its Pyrefly controller, `uvMonorepo.pyrefly.*`
  settings, and experimental LSP tab are removed.

## Existing assets to adapt (not runtime dependencies)

From `uv-monorepo`:

- `src/envsMap.ts` → pure `environment-info.ts` helpers (`venvPathFromEnvironment`,
  `venvPythonPath`).
- `src/pythonEnvs.ts` → pattern for Python Environments API access and change events.
- `src/pyreflyController.ts` → serialized stop-before-start lifecycle pattern, inverted so
  Pyrefly owns it.
- `src/lspSettings.ts` / `src/uvSidebarProvider.ts` → setting-source resolution and
  sidebar card/dot/badge visual patterns.
- `scripts/test-unit.mjs` → pattern for pure unit tests where applicable.

## Compatibility

- Existing standalone behavior, `pyrefly.restartClient`, infer command, venv ignore
  middleware, language client startup, and extension tests remain valid.
- Existing test fixtures explicitly use `pyrefly.lifecycleMode: "standalone"` (or have no
  `uv.lock`, so `auto` falls back to standalone).
- `cerberus.code-workspace` sets `pyrefly.lifecycleMode: "project"` explicitly.
- No commits or pushes during implementation.
