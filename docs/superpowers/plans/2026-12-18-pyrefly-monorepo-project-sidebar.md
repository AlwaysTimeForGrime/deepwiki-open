# Pyrefly Monorepo Project Lifecycle & Live Sidebar Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make `cerberus.pyrefly-monorepo` self-manage one project-bound Pyrefly server on uv projects via Python Environments, add a live Pyrefly activity-bar sidebar, and remove Pyrefly ownership from `uv-monorepo`.

**Architecture:** Pyrefly owns its own lifecycle and UI. It reads projects/environments/events from `ms-python.vscode-python-envs`, filters to roots containing `uv.lock`, selects the active project from the active Python file, and serializes stop-before-start server swaps. A webview sidebar renders live server, project, and effective-settings state from pure view-state helpers. No runtime dependency on `cerberus.uv-manager-monorepo`.

**Tech Stack:** TypeScript, VS Code Extension API, `@vscode/python-environments`, `vscode-languageclient`, esbuild, Mocha/vscode-test.

**Spec:** `C:\Projects\Cerberus\docs\superpowers\specs\2026-12-18-pyrefly-monorepo-project-sidebar-design.md`

## Global Constraints

- Work in `C:\Projects\pyrefly-extension` (`cerberus.pyrefly-monorepo`) and `C:\Projects\uv-manager-monorepo`.
- Do not commit or push; leave changes uncommitted for review.
- No runtime dependency or extension-id checks between Pyrefly and uv-monorepo. Pyrefly must never reference `cerberus.uv-manager-monorepo` or `uvMonorepo.*`.
- In project mode, at most one Pyrefly server exists; only projects with `uv.lock` are eligible.
- `pyrefly.lifecycleMode` values: `auto` (default), `project`, `standalone`; legacy `managed` aliases `project`.
- `auto` selects `project` iff at least one Python Environments project has `uv.lock`; otherwise `standalone`.
- Setting source precedence in the sidebar: folder > workspace > user > default.
- Keep standalone behavior and existing tests working. Test fixtures that expect an automatic server use `pyrefly.lifecycleMode: "standalone"`.
- No new runtime npm dependencies; reuse/adapt pure code from uv-monorepo as source copies.

## Review Focus

1. **Active Python file belongs to a non-uv project while a uv server is running** → stop the server; do not keep the previous uv server alive. Covered in Task 4 tests.
2. **Rapid project switches (A→B→C before starts finish)** → one serialized lifecycle; every start is preceded by stop; final state is C only. Covered in Task 4 tests.
3. **`uv.lock` is created/removed while the extension is running** → project eligibility updates; removed lock stops active server. Covered in Task 4 file-watcher test and Task 1 marker tests.
4. **Active project environment changes (or inactive project environment changes)** → active environment change restarts the server with new interpreter; inactive change does not restart. Covered in Task 4 tests.
5. **Python Environments unavailable, or workspace has no uv projects** → workspace-folder/interpreter fallback preserves standalone/upstream behavior; explicit `project` mode stays stopped with no uv projects. Covered in Tasks 1 and 3 tests.

---

### Task 1: Pure uv project and selection helpers

**Files:**

- Create: `src/uv-project.ts`
- Test: `src/test/uv-project.test.ts`

**Interfaces:**

- Consumes: none.
- Produces:

```ts
export interface CandidateProject {
  root: string;
  name: string;
  isUvProject: boolean;
}
export type ProjectSelectionReason =
  | "active-project"
  | "active-not-uv"
  | "first-uv-project"
  | "no-projects"
  | "no-uv-projects";
export interface ProjectSelection {
  project?: CandidateProject;
  reason: ProjectSelectionReason;
}
export type ResolvedLifecycleMode = "project" | "standalone";

export function isUvProject(
  root: string,
  exists?: (filePath: string) => boolean,
): boolean;
export function selectUvProject(
  projects: readonly CandidateProject[],
  activeFile: string | undefined,
  platform?: NodeJS.Platform,
): ProjectSelection;
export function resolveLifecycleMode(
  configured: string | undefined,
  projects: readonly CandidateProject[],
): ResolvedLifecycleMode;
```

Rules:

- `isUvProject(root)` is true iff `path.join(root, "uv.lock")` exists (injectable `exists` for tests).
- `selectUvProject`: if `activeFile` is inside a candidate (deepest containing root, case-insensitive on win32), return it when `isUvProject`, else `{reason: "active-not-uv"}`. If `activeFile` is outside all candidates/undefined, return first `isUvProject` candidate (`first-uv-project`), else `no-uv-projects` (or `no-projects` when list empty). Sibling prefix paths (`/repo/api` vs `/repo/api2`) must not match.
- `resolveLifecycleMode`: `standalone` → `standalone`; `project` or `managed` → `project`; `auto`/undefined/unknown → `project` iff any candidate has `isUvProject`, else `standalone`.

- [ ] **Step 1: Write failing tests** in `src/test/uv-project.test.ts` using Mocha `test` + `assert.strictEqual/deepStrictEqual`:
  - `isUvProject returns true only when uv.lock exists` (test with real temp dir + `uv.lock`, and pyproject-only dir → false).
  - `selectUvProject follows active file into the deepest project` (projects `[/repo/api, /repo/api2]`, active `/repo/api/src/a.py` → `api`; sibling `/repo/api2/a.py` → `api2`).
  - `selectUvProject stops for an active non-uv project` (active in non-uv project → `project === undefined`, `reason === "active-not-uv"`).
  - `selectUvProject falls back to the first uv project when no active file matches`.
  - `resolveLifecycleMode auto requires a uv project` (`auto` + no uv → `standalone`; `auto` + uv → `project`; `project` + none → `project`; `managed` → `project`; `standalone` → `standalone`).
- [ ] **Step 2: Run tests and verify failure**

  Run: `npm run check-types`
  Expected: FAIL with missing module/exports for `../uv-project` before implementation.

- [ ] **Step 3: Implement `src/uv-project.ts`** with the exact exports above; use `path.resolve`, platform-aware case folding, and containment via `path.relative` (empty or non-`..`).
- [ ] **Step 4: Run verification**

  Run: `npm run check-types && npm run compile`
  Expected: PASS (both commands exit 0).
- [ ] **Step 5: Run the extension test label if available**

  Run: `npm run test -- --label single-root` (or `npx vscode-test --label single-root` if npm script forwards args)
  Expected: existing tests + new pure tests pass; do not commit.

---

### Task 2: Pure environment-to-target helpers

**Files:**

- Create: `src/environment-info.ts`
- Test: `src/test/environment-info.test.ts`

**Interfaces:**

- Consumes: none.
- Produces:

```ts
export interface ApiEnvironmentLike {
  readonly environmentPath?: {readonly fsPath: string};
  readonly sysPrefix?: string;
  readonly execInfo?: {
    readonly run?: {readonly executable?: string};
  };
}
export interface EnvironmentInfo {
  pythonPath?: string;
  venvPath?: string;
}
export function venvPythonPath(
  venvPath: string,
  platform?: NodeJS.Platform,
): string;
export function venvPathFromEnvironment(
  env: ApiEnvironmentLike | undefined,
  exists?: (filePath: string) => boolean,
): string | undefined;
export function environmentInfoFromApi(
  env: ApiEnvironmentLike | undefined,
): EnvironmentInfo;
```

Rules:

- `venvPythonPath`: `Scripts/python.exe` on win32, `bin/python` elsewhere (use `path.win32`/`path.posix` based on passed platform).
- `venvPathFromEnvironment`: normalize candidate `environmentPath.fsPath`, `sysPrefix`, `execInfo.run.executable`; return the venv directory containing `pyvenv.cfg`. If an interpreter path is under `<venv>/Scripts` or `<venv>/bin`, return the grandparent. Return undefined for non-venv interpreters.
- `environmentInfoFromApi`: `venvPath = venvPathFromEnvironment(env)`; `pythonPath = env?.execInfo?.run?.executable ?? (venvPath ? venvPythonPath(venvPath) : undefined)`; return only defined fields.

- [ ] **Step 1: Write failing tests** in `src/test/environment-info.test.ts`:
  - `venvPythonPath picks Scripts/python.exe on Windows and bin/python elsewhere` (exact string equality).
  - `venvPathFromEnvironment resolves venv directory, interpreter path, and sysPrefix` using temporary dirs with `pyvenv.cfg`.
  - `venvPathFromEnvironment rejects a system interpreter` (temp dir with python file but no `pyvenv.cfg` → undefined).
  - `environmentInfoFromApi derives pythonPath from executable or venv`.
- [ ] **Step 2: Run and fail**

  Run: `npm run check-types`
  Expected: FAIL missing `../environment-info`.

- [ ] **Step 3: Implement `src/environment-info.ts`** (adapt the path/candidate logic from `C:\Projects\uv-manager-monorepo\src\envsMap.ts`, no runtime import).
- [ ] **Step 4: Verify** `npm run check-types && npm run compile` → PASS.

---

### Task 3: Python Environments project/environment bridge

**Files:**

- Modify: `src/python-environment.ts`
- Modify: `src/test/python-environment.test.ts`
- Modify: `src/test/helpers.ts` if needed

**Interfaces:**

- Consumes: `environmentInfoFromApi`, `venvPathFromEnvironment` from `src/environment-info.ts`.
- Produces additions to `PythonEnvironment`:

```ts
export interface PythonProjectInfo {
  name: string;
  root: string;
}
// existing: getInterpreterPath(uri?), onDidChangeInterpreter(callback)
async getProjects(): Promise<PythonProjectInfo[]>;
async getProjectForUri(uri: vscode.Uri): Promise<PythonProjectInfo | undefined>;
async getEnvironmentForUri(uri: vscode.Uri): Promise<EnvironmentInfo | undefined>;
async onDidChangeProjects(callback: () => void): Promise<vscode.Disposable>;
async onDidChangeEnvironment(callback: () => void): Promise<vscode.Disposable>;
```

Implementation decisions:

- Extend the internal provider abstraction (`PythonEnvironments.api()` preferred, `PythonExtension` fallback) to expose the five operations.
- Python Environments provider:
  - `getProjects`: `api.getPythonProjects().map(p => ({name: p.name, root: p.uri.fsPath}))`.
  - `getProjectForUri`: `api.getPythonProject(uri)` mapped or undefined.
  - `getEnvironmentForUri`: `api.getEnvironment(uri)` → `environmentInfoFromApi(env)`.
  - Events: subscribe `api.onDidChangePythonProjects` and `api.onDidChangeEnvironment` when functions exist; dispose cleanly.
- `ms-python.python` fallback provider:
  - projects from `vscode.workspace.workspaceFolders` (`name`, `uri.fsPath`); project for URI via `workspace.getWorkspaceFolder(uri)`.
  - environment from existing `getActiveEnvironmentPath(uri)` (`path` as `pythonPath`; derive `venvPath` from path via `venvPathFromEnvironment` only if a `pyvenv.cfg` exists at the candidate root; else undefined).
  - `onDidChangeProjects` via `vscode.workspace.onDidChangeWorkspaceFolders`; `onDidChangeEnvironment` via existing active environment path event.
- Preserve existing behavior when Python Environments API exports no API or rejects: fall through to legacy provider; log only existing expected messages.
- Existing `getInterpreterPath` and `onDidChangeInterpreter` continue to work.

- [ ] **Step 1: Add failing tests** to `src/test/python-environment.test.ts` (using existing fake API pattern):
  - `getProjects and getProjectForUri use Python Environments projects` (fake `getPythonProjects`/`getPythonProject`, assert mapped roots/names and file URI resolves project).
  - `getEnvironmentForUri maps pythonPath and venvPath from Python Environments` (fake env with `environmentPath`/`execInfo`/`sysPrefix`).
  - `event helpers subscribe and dispose Python Environments events` (fake events increment/dispose).
  - `falls back to workspace folders and active environment path without Python Environments API` (existing fallback setup; assert projects from workspace folders and environment python path).
- [ ] **Step 2: Run and fail**

  Run: `npm run check-types`
  Expected: FAIL missing methods/exports.

- [ ] **Step 3: Implement bridge changes** in `src/python-environment.ts`; keep provider resolution memoized and dynamic extension-change handling intact.
- [ ] **Step 4: Verify** `npm run check-types && npm run compile` → PASS.

---

### Task 4: Pyrefly project lifecycle controller

**Files:**

- Create: `src/project-controller.ts`
- Test: `src/test/project-controller.test.ts`
- Modify: `src/test/helpers.ts` (fake PythonEnvironment factory)

**Interfaces:**

- Consumes: `PythonEnvironment` project/env/event methods, `selectUvProject`, `isUvProject`, `ProjectSelectionReason`.
- Produces:

```ts
export interface PyreflyProjectTarget {
  root: string;
  venv?: string;
  pythonPath?: string;
}
export type ProjectServerPhase = "stopped" | "starting" | "running" | "error";
export interface ProjectServerStatus {
  phase: ProjectServerPhase;
  activeRoot?: string;
  projectName?: string;
  pythonPath?: string;
  venvPath?: string;
  selectionReason?: ProjectSelectionReason;
  lastError?: string;
}
export interface ProjectControllerDeps {
  pythonEnv: Pick<
    PythonEnvironment,
    "getProjects" | "getProjectForUri" | "getEnvironmentForUri" |
    "onDidChangeProjects" | "onDidChangeEnvironment"
  >;
  startServer: (target: PyreflyProjectTarget) => Promise<void>;
  stopServer: () => Promise<void>;
  isUvProject?: (root: string) => boolean;
  getActivePythonFile?: () => string | undefined;
  debounceMs?: number;
  log?: (line: string) => void;
  onDidChange?: () => void;
}
export class PyreflyProjectController implements vscode.Disposable {
  constructor(deps: ProjectControllerDeps);
  getStatus(): ProjectServerStatus;
  initialize(): Promise<void>;
  refresh(): Promise<void>;
  restart(): Promise<void>;
  stop(): Promise<void>;
  dispose(): void;
}
```

Rules:

- Default `getActivePythonFile`: active editor document `languageId === "python"` and `uri.scheme === "file"` → `uri.fsPath`, else undefined.
- `initialize()` subscribes: `pythonEnv.onDidChangeProjects`, `pythonEnv.onDidChangeEnvironment`, `vscode.window.onDidChangeActiveTextEditor` (only Python file changes), workspace folder changes, and a `createFileSystemWatcher("**/{uv.lock,pyproject.toml}")` whose create/change/delete events trigger debounced refresh. Call `refresh()` once at end.
- All operations serialize through a promise queue. `refresh()` reads projects via `pythonEnv.getProjects()`, maps `isUvProject` (default `isUvProject` from Task 1), selects with Task 1 `selectUvProject`, and:
  - no selected project → `stopServer()` if running; status stopped with `selectionReason`; clear active root.
  - selected root equals current running root → keep server, but check environment via `getEnvironmentForUri(Uri.file(root))`; if `pythonPath`/`venvPath` changed, restart (stop then start) with new target.
  - selected root differs → stop current if running, then resolve env, set phase starting, build `PyreflyProjectTarget` from root/venv/pythonPath, call `startServer`; on success phase running and set active root/name/env; on throw phase error with `lastError`, clear active root, log.
- `restart()` stops then refreshes selection (starting selected server); `stop()` calls `stopServer`, clears active root/status stopped/selection reason, fires `onDidChange`.
- Environment-change event: refresh only if changed URI maps to current active root; do not restart for inactive project env changes.
- Always fire `onDidChange` after state changes; `dispose` disposes listeners/watchers/timers and calls `stopServer` if active (cancellation-safe).

- [ ] **Step 1: Write failing tests** in `src/test/project-controller.test.ts` using fake `pythonEnv` and arrays recording `start`/`stop` calls:
  - `starts once for the uv project of the active Python file` (fake projects `[guardian(uv), api(uv), docs(not uv)]`, active `/repo/guardian/src/a.py`, env `{venvPath, pythonPath}` → start called once with `{root:"/repo/guardian", venv, pythonPath}`, status phase `running`).
  - `stops when the active file belongs to a non-uv project` (after start, switch active file to docs; stop called; status stopped; reason `active-not-uv`).
  - `switches uv projects with stop before start` (active A then B → recorded calls `["start:A","stop:A","start:B"]` or start/stop sequence with stop before second start; status activeRoot B).
  - `serializes rapid refreshes so only the final project is running` (deferred `startServer` promise; call refresh A/B rapidly; resolve all; assert stop-before-start ordering and final activeRoot B, no two starts without intervening stop).
  - `restarts only when the active project's environment changes` (fake env change for B while A active → no calls; env change for A → stop then start with new pythonPath).
  - `records startup errors in status` (startServer rejects; status phase error and `lastError` contains message).
- [ ] **Step 2: Run and fail** (`npm run check-types`) because `../project-controller` missing.
- [ ] **Step 3: Implement `src/project-controller.ts`** with a serialized queue, debounce timer, watchers, and the exact interfaces above.
- [ ] **Step 4: Verify** `npm run check-types && npm run compile` → PASS.
- [ ] **Step 5: Run extension tests**

  Run: `npm run test -- --label single-root`
  Expected: existing suite still green; new project-controller tests pass.

---

### Task 5: Pure live view-state helpers

**Files:**

- Create: `src/view-state.ts`
- Test: `src/test/view-state.test.ts`

**Interfaces:**

- Consumes: `ProjectServerPhase` type from `src/project-controller.ts`.
- Produces:

```ts
export type ConfigSource = "default" | "user" | "workspace" | "folder";
export interface InspectLike {
  defaultValue?: unknown;
  globalValue?: unknown;
  workspaceValue?: unknown;
  workspaceFolderValue?: unknown;
}
export interface SettingsReader {
  get(key: string): unknown;
  inspect(key: string): InspectLike | undefined;
}
export interface SettingRow {
  key: string;
  label: string;
  value: string;
  source: ConfigSource;
}
export interface ProjectRow {
  root: string;
  name: string;
  isUvProject: boolean;
  pythonPath?: string;
  venvPath?: string;
  status: "active" | "idle" | "skipped";
}
export interface ServerView {
  phase: ProjectServerPhase;
  root?: string;
  projectName?: string;
  pythonPath?: string;
  venvPath?: string;
  version?: string;
  command?: string;
  args?: string[];
  lifecycleMode: "project" | "standalone";
  lastError?: string;
  selectionReason?: string;
}
export interface PyreflyPanelState {
  server: ServerView;
  projects: ProjectRow[];
  settings: SettingRow[];
}
export const PYREFLY_SETTING_ROWS: readonly {key: string; label: string}[];
export function sourceFromInspect(info: InspectLike | undefined): ConfigSource;
export function formatSettingValue(value: unknown): string;
export function buildSettingRows(reader: SettingsReader): SettingRow[];
```

`PYREFLY_SETTING_ROWS` must include exactly these keys/labels:

- `pyrefly.lifecycleMode` — Lifecycle mode
- `pyrefly.lspPath` — LSP path
- `pyrefly.pyreflyExecutable` — Executable
- `pyrefly.lspArguments` — LSP arguments
- `pyrefly.trace.server` — LSP trace
- `python.pyrefly.typeCheckingMode` — Type checking mode
- `python.pyrefly.disableTypeErrors` — Disable type errors
- `python.pyrefly.disableLanguageServices` — Disable language services
- `python.pyrefly.disabledLanguageServices` — Disabled services
- `python.pyrefly.configPath` — Config path
- `python.pyrefly.referencesCodeLens` — References code lens
- `python.pyrefly.runnableCodeLens` — Runnable code lens
- `python.pyrefly.streamDiagnostics` — Stream diagnostics
- `python.pyrefly.syncNotebooks` — Sync notebooks
- `python.analysis.diagnosticMode` — Diagnostic mode

Formatting rules: `undefined` → `"unset"`, booleans → `"true"/"false"`, strings → raw string, numbers → `String`, arrays/objects → single-line `JSON.stringify`; `sourceFromInspect` checks folder → workspace → user → default (`workspaceFolderValue !== undefined`, etc.).

- [ ] **Step 1: Write failing tests** `src/test/view-state.test.ts`:
  - `sourceFromInspect uses folder > workspace > user > default`.
  - `formatSettingValue renders primitives, arrays, objects, and unset`.
  - `buildSettingRows returns every declared Pyrefly setting with effective value and source` (fake reader asserting exact key list and one inspected value from folder).
  - `buildSettingRows reads raw values via reader.get` (e.g. `false`, `["lsp","--indexing-mode","none"]`).
- [ ] **Step 2: Run and fail** (`npm run check-types`).
- [ ] **Step 3: Implement `src/view-state.ts`** pure (no `vscode` import).
- [ ] **Step 4: Verify** `npm run check-types && npm run compile` → PASS.

---

### Task 6: Activity-bar view provider and manifest contributions

**Files:**

- Create: `src/pyrefly-view.ts`
- Create: `images/pyrefly-activity.svg`
- Modify: `package.json`
- Modify: `src/test/packaging.test.ts`

**Interfaces:**

- Consumes: `PyreflyPanelState` from `src/view-state.ts`.
- Produces:

```ts
export interface PyreflyPanelActions {
  restart(): Promise<void>;
  stop(): Promise<void>;
  start(): Promise<void>;
  showLogs(): void;
}
export function renderPyreflyHtml(cspSource: string, nonce: string): string;
export class PyreflyPanelProvider implements vscode.WebviewViewProvider, vscode.Disposable {
  constructor(
    private readonly getState: () => Promise<PyreflyPanelState>,
    private readonly actions: PyreflyPanelActions,
  );
  resolveWebviewView(webviewView: vscode.WebviewView): void;
  refresh(): Promise<void>;
  dispose(): void;
}
```

Implementation:

- `package.json` contributions:
  - `contributes.viewsContainers.activitybar`: add `{ "id": "pyrefly", "title": "Pyrefly", "icon": "images/pyrefly-activity.svg" }`.
  - `contributes.views`: add `"pyrefly": [{ "id": "pyrefly.panel", "name": "Pyrefly", "type": "webview" }]`.
  - `activationEvents`: add `"onView:pyrefly.panel"`.
  - Create a simple monochrome 24x24 `images/pyrefly-activity.svg`.
- `renderPyreflyHtml`: HTML with CSP (`default-src 'none'; style-src ${cspSource}; script-src 'nonce-${nonce}'`), inline CSS/JS using nonce. Required DOM IDs/actions: `server-card`, `projects-list`, `settings-list`, `data-action="restart"`, `data-action="stop"`, `data-action="start"`, `data-action="showLogs"`, `data-action="refresh"`, `data-open-setting="<key>"`.
- On `resolveWebviewView`, store view, set `webview.options = {enableScripts: true}`, set html, handle messages from webview: `ready`/`refresh` → send current state; `restart`/`stop`/`start`/`showLogs` → call action; `openSetting` with `key` → execute `workbench.action.openSettings` with query `@id:${key}`.
- `refresh()` obtains latest `getState()` with a generation guard (ignore stale async responses) and posts `{type:"state", state}` to all live views; tolerate closed/disposed views.
- UI content: server phase pill + root/project/interpreter/venv/version/launch command+args/error; projects rows showing uv/skipped/idle/active and interpreter; settings rows with value + source badge and clickable setting link; buttons for restart/stop/start/logs/refresh.

- [ ] **Step 1: Add failing manifest/HTML tests** to `src/test/packaging.test.ts`:
  - `contributes the Pyrefly activity-bar container and webview view` — `packageJSON.contributes.viewsContainers.activitybar` contains id `pyrefly`; `views.pyrefly[0]` has id `pyrefly.panel` and type `webview`; `activationEvents` includes `onView:pyrefly.panel`.
  - In a new `src/test/pyrefly-view.test.ts` (or same file): `renderPyreflyHtml includes the live state and action hooks` — assert output contains `id="server-card"`, `id="projects-list"`, `id="settings-list"`, `data-action="restart"`, `data-action="stop"`, `data-action="start"`, `data-action="showLogs"`, `data-action="refresh"`, `data-open-setting="`.
- [ ] **Step 2: Run and fail** (`npm run check-types` / tests fail missing manifest/view/renderer).
- [ ] **Step 3: Implement** SVG, `package.json` contributions, and `src/pyrefly-view.ts`. Copy visual card/dot/badge patterns from `C:\Projects\uv-manager-monorepo\src\uvSidebarProvider.ts` (independent file, no runtime import).
- [ ] **Step 4: Verify** `npm run check-types && npm run compile` → PASS; run targeted tests if harness supports; otherwise `npm run test -- --label single-root` must pass.

---

### Task 7: Wire self-managed lifecycle, settings mode, and sidebar

**Files:**

- Modify: `src/extension.ts`
- Modify: `package.json` (`pyrefly.lifecycleMode` enum/description)
- Modify: `src/status-bar.ts` comment only (remove `startProject` wording if stale)
- Modify: `src/test/startup-settings/workspaces.mjs` (add `pyrefly.lifecycleMode: "standalone"`)
- Modify: `src/test/fixtures/failed-start/.vscode/settings.json` (add `"pyrefly.lifecycleMode": "standalone"`)
- Modify: `src/test/packaging.test.ts` (assert lifecycle enum contains auto/project/standalone)

**Interfaces:**

- Consumes: Tasks 1-6.
- Produces: `PyreflyExtensionApi` with `TestHooks` only (remove `startProject`, `stopProject`, `restartProject`, `getActiveProject`, `isProjectManaged` exports; no uv-monorepo checks). `PyreflyProjectTarget` moves to `src/project-controller.ts`.

Implementation decisions:

- Remove `managedMode`/`activeProject` project-target API and `vscode.extensions.getExtension('cerberus.uv-manager-monorepo')`.
- Rename existing `startManagedProject`/`stopManagedProject`/`restartManagedProject` internals to `startProjectServer(target: PyreflyProjectTarget)` / `stopProjectServer()`; do not mutate lifecycle/mode state there; start must propagate failure to controller.
- At activation:
  - Resolve mode:

    ```ts
    const configured = vscode.workspace.getConfiguration('pyrefly').get<string>('lifecycleMode', 'auto');
    const projects = await pythonEnv.getProjects();
    const lifecycleMode = resolveLifecycleMode(
      configured,
      projects.map(p => ({...p, isUvProject: isUvProject(p.root)})),
    );
    ```

  - If `standalone`: preserve existing automatic single-window start, interpreter-change restart, and `pyrefly.lspPath`/`pyreflyExecutable`/`pyrefly.lspArguments` restart behavior.
  - If `project`: do not auto-start standalone client; instantiate `PyreflyProjectController` with `pythonEnv`, `startProjectServer`, `stopProjectServer`, `log: line => outputChannel.appendLine(line)`, and `onDidChange` refreshing the panel + status bar; `await controller.initialize()`.
  - `package.json` `pyrefly.lifecycleMode` enum `["auto","project","standalone"]`, default `"auto"`; descriptions: auto chooses project when workspace has a uv project else standalone; project runs only for uv projects; standalone is legacy single-window.
  - On configuration change affecting `pyrefly.lifecycleMode`: log "Reload window to apply lifecycleMode changes", refresh panel; all other config changes (`python.pyrefly.*`, `pyrefly.lspPath|pyreflyExecutable|lspArguments|trace.server`, `python.analysis.*`) notify running client (existing DidChangeConfiguration) and, in project mode, call `controller.restart()` when launch-affecting settings change; refresh panel.
  - Active editor/environment/project changes drive controller; remove duplicate old interpreter listener work in project mode (keep in standalone).
- Panel state builder (in `extension.ts` or helper):
  - `server`: controller status in project mode; in standalone derive phase from client state (`State.Running`/`Starting`/`Stopped`), root = active workspace folder if any, version = `client.initializeResult?.serverInfo?.version`, command/args = `launchSpec`, lifecycleMode.
  - `projects`: `await pythonEnv.getProjects()` → map `isUvProject`, env via `getEnvironmentForUri(Uri.file(root))`, status active when root matches server root, skipped when !uv, else idle.
  - `settings`: `buildSettingRows` with reader for `vscode.workspace.getConfiguration(undefined, activeRootUri ?? activeEditorUri)`: `get(key)`, `inspect(key)`.
  - Register `vscode.window.registerWebviewViewProvider('pyrefly.panel', provider, {webviewOptions:{retainContextWhenHidden:true}})`; push `provider.refresh()` on: active editor changes, config changes, projects/environments events, controller changes, file watcher for `uv.lock`/`pyproject.toml`/`pyrefly.toml`.
- Infer command (`pyrefly.infer`):
  - In project mode, if no active uv project root, show error `No active uv project for Pyrefly.`; use active root as cwd. In standalone keep current workspace folder cwd behavior.
- Clean up activation return object to `{restartIfLaunchSpecChanged, clientState, currentCommand}` (plus any test hooks needed) and remove `isProjectManaged`/`startProject`/... exports.
- Update test fixtures listed above; verify existing tests still pass.

- [ ] **Step 1: Add/adjust failing tests** first:
  - In `src/test/packaging.test.ts`: `lifecycle mode exposes auto, project, standalone with default auto` (enum exact, default `auto`).
  - In `src/test/uv-project.test.ts` (Task 1 already covers `resolveLifecycleMode`; add cases for `configured: "managed"`).
  - Fixture settings changes are config edits (no dedicated test unless `workspaces.mjs` asserted? packaging test not).
- [ ] **Step 2: Run and fail** (`npm run check-types` / tests fail packaging enum before manifest edit).
- [ ] **Step 3: Implement `src/extension.ts` wiring**, manifest config update, fixture edits; preserve existing commands (`pyrefly.restartClient`, `pyrefly.infer`, docstring, code lens, hover) and standalone flow.
- [ ] **Step 4: Verify** `npm run check-types && npm run compile` → PASS.
- [ ] **Step 5: Run tests** `npm run test -- --label single-root` and `--label multi-root`; both must pass.
- [ ] **Step 6: Update README fork section** in `README.md` to describe project mode, Python Environments discovery, `uv.lock` eligibility, activity-bar sidebar, no uv-monorepo dependency, and lifecycle modes.
- [ ] **Step 7: Verify packaging** `npx vsce package --no-dependencies` (or the existing local VSIX packaging command) produces `pyrefly-monorepo-0.0.1.vsix`; do not commit.

---

### Task 8: Remove Pyrefly ownership and experimental LSP tab from uv-monorepo

**Files:**

- Delete: `src/pyreflyController.ts`, `src/pyreflyTarget.ts`, `src/lspSettings.ts`, `src/lspSchema.ts`, `src/typeCheckers.ts`
- Delete tests: `src/test/pyreflyTarget.test.ts`, `src/test/lspSchema.test.ts`, `src/test/typeCheckers.test.ts`
- Modify: `src/extension.ts`, `src/uvSidebarProvider.ts`, `package.json`, `src/test/webviewMarkup.test.ts`, `readme.md`, `docs/architecture.md`, `docs/project-discovery.md`
- Modify workspace config: `C:\Projects\Cerberus\cerberus.code-workspace` (remove `uvMonorepo.pyrefly.enabled`; add `"pyrefly.lifecycleMode": "project"`; keep other settings)

**Interfaces:**

- Consumes: none from Pyrefly fork.
- Produces: uv-monorepo compiles without any `pyreflyController` / `LspSettingsService` / `typeCheckers` references; `webviewMarkup.test.ts` asserts no `tab-lsp` / `panel-lsp` UI remains.

Implementation:

- In `src/extension.ts`: remove Pyrefly controller import/construction/`projects.onDidChange` scheduling/`_provider.ensureLspDefaults()`/LSP config listener branches; construct `UvSidebarProvider` with only `(context.extensionUri, projects, scripts)` (or preserve optional arg removed); keep compact Pylint score unaffected.
- In `src/uvSidebarProvider.ts`: remove `LspSettingsService` import, `_lsp` field, all `Lsp*` message cases, `refreshLsp`/`ensureLspDefaults` methods, LSP tab/panel HTML markup (`id="tab-lsp"`, `id="panel-lsp"`, subpages, LSP CSS/JS block), and `loaded.lsp` handling; ensure remaining tabs work.
- `package.json`: remove `uvMonorepo.pyrefly.enabled` and `uvMonorepo.pyrefly.extensionId` settings; remove any `uvMonorepo` commands tied to Pyrefly? none; keep `pylint.showScoreInStatusBar` and Pylint score.
- Update docs: remove Pyrefly controller/lifecycle claims from uv-manager README/architecture/project-discovery; state Pyrefly is owned by its own fork.
- Update `webviewMarkup.test.ts`: remove obsolete LSP UI hook test (or replace with `does not contribute the retired LSP tab` asserting no `tab-lsp`/`panel-lsp` and no `LspSettingsService`). Keep inline script parse and escaping tests.
- Workspace config edit: remove `uvMonorepo.pyrefly.enabled`; add `pyrefly.lifecycleMode: "project"`.

- [ ] **Step 1: Add failing/adjusted test** in `src/test/webviewMarkup.test.ts`: assert provider source does not include `data-lsp-page`/`panel-lsp`/`LspSettingsService`; currently fails.
- [ ] **Step 2: Run unit tests** `npm run test:unit` → FAIL on obsolete test expectation/new assertion.
- [ ] **Step 3: Remove files and refactor** `src/extension.ts` and `src/uvSidebarProvider.ts`; update package.json and docs/workspace config.
- [ ] **Step 4: Verify** in `C:\Projects\uv-manager-monorepo`:
  - `npm run check-types` → PASS
  - `npm run lint` → PASS
  - `npm run test:unit` → PASS (all remaining unit tests; confirm deleted tests removed from count)
  - `npm run package:vsix` → PASS (new VSIX built)
- [ ] **Step 5: Do not install yet** (Task 9 installs both together).

---

### Task 9: Integration build, install, and manual verification

**Files:**

- Build artifacts: `C:\Projects\pyrefly-extension\pyrefly-monorepo-0.0.1.vsix`, `C:\Projects\uv-manager-monorepo\uv-manager-monorepo-1.4.0.vsix`
- No source files (only verification), unless failures require returning to owning task.

- [ ] **Step 1: Verify builds and tests**
  - Pyrefly fork: `npm run check-types`, `npm run compile`, `npx vsce package --no-dependencies` (or existing packaging command) → VSIX exists with updated `dist` and `images/pyrefly-activity.svg`.
  - uv-monorepo: `npm run check-types`, `npm run lint`, `npm run test:unit`, `npm run package:vsix` → all exit 0.
- [ ] **Step 2: Verify checkpoints remain safe** (do not overwrite pre-experiment checkpoint at `C:\Projects\_checkpoints\2026-12-18-pre-python-envs-api` or earlier pyrefly checkpoint; old `pyrefly-monorepo-0.0.1.vsix` in checkpoint remains available for rollback).
- [ ] **Step 3: Install both VSIXs into Devin Next**
  - `devin-desktop-next.cmd --install-extension C:\Projects\pyrefly-extension\pyrefly-monorepo-0.0.1.vsix --force`
  - `devin-desktop-next.cmd --install-extension C:\Projects\uv-manager-monorepo\uv-manager-monorepo-1.4.0.vsix --force`
  - Tell user to reload/restart Devin Next.
- [ ] **Step 4: Manual smoke checklist**
  1. Activity bar shows **Pyrefly** icon; view shows server state, project list (guardian/api/bench/inference uv, docs/scripts non-uv), and all settings with source badges.
  2. Open `guardian/src/guardian/cli.py` → exactly one `pyrefly.exe lsp --indexing-mode none` process, active root `...\guardian`, Python 3.12 `.venv`; view shows Running + active project.
  3. Open a file in `api` → old process gone/replaced by one rooted at `...\api` with Python 3.14; only one Pyrefly process.
  4. Open `docs` or `scripts` file → Pyrefly server stops; view shows stopped with active-not-uv reason.
  5. Change `python.pyrefly.typeCheckingMode` in workspace settings → view updates source/value live without reload; restarting via view uses new launch settings.
  6. Open Settings action from a row opens VS Code settings filtered to that setting.
  7. uv-monorepo sidebar no longer has an LSP tab/Pyrefly card; its uv actions and compact Pylint score still work.
  8. Standalone escape hatch: with `"pyrefly.lifecycleMode": "standalone"`, reload and verify legacy single-window Pyrefly start/restart still works; restore `"project"` afterward.

---

## Self-Review Notes

- Spec coverage: project model from Python Environments, uv-only eligibility, single server lifecycle, activity-bar view, settings source display, uv-monorepo decoupling, and rollback/testing are all mapped to Tasks 1-9.
- Type consistency: `CandidateProject` (Task 1), `EnvironmentInfo` (Task 2), `PythonProjectInfo` (Task 3), `PyreflyProjectTarget`/`ProjectServerStatus` (Task 4), `PyreflyPanelState` (Task 5), and provider interfaces (Task 6) use consistent field names (`root`, `venvPath`, `pythonPath`, `phase`, `activeRoot`).
- Review Focus tests are assigned: non-uv stop (Task 4), rapid switches (Task 4), uv.lock watcher/eligibility (Tasks 1/4), active vs inactive env change (Task 4), fallback/no-uv mode (Tasks 1/3).
- User preference: no commit/push steps; all steps end in verification only.
