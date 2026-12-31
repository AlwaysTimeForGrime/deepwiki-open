---
title: "Workspace folder isPython classification via ms-python-envs fork"
description: "Add an optional tri-state folders[].isPython boolean to .code-workspace files, validate it in codium-shell, keep python-environment-tools (pet) policy-free, and expose a reactive per-folder classification API from ms-python.vscode-python-envs for ms-python.python and cerberus-ide."
date: 2026-12-31
keywords:
  - vscode-python-environments
  - codium-shell
  - ms-python
  - pet
  - code-workspace
  - isPython
  - multi-root
label: adr-0020
---

# Workspace folder `isPython` classification via `ms-python-envs` fork

- **Status:** Proposed
- **Date:** 2026-12-31
- **Decision-makers:** Project Owner (Sol)
- **Consulted:** `codium-shell/`, `ide-extensions/` (`vscode-python-environments`, `vscode-python`, `python-environment-tools`), `cerberus-ide/`
- **Informed:** Contributors working across Cerberus IDE and forked Python extensions
- **Supersedes:** none
- **Related:** [ADR 0019: Reflex workspace activation gate, Pyrefly config check, and status diagnostics](0019-reflex-workspace-activation-and-diagnostics.myst.md), [ADR 0015: Codium shell moon/Gulp task wrapping](0015-codium-shell-moon-gulp-task-wrapping.myst.md), [ide-extensions/manifest.json](../../ide-extensions/manifest.json)

## Context and Problem Statement

Mixed multi-root workspaces such as `cerberus.code-workspace` contain Python
projects managed by different tools (`uv`, `pyenv`, `conda`, `poetry`, raw
venvs), loose script folders (`scripts/`), and non-Python projects
(`reflex-web/`). Today, `ms-python.vscode-python-envs` exposes a
workspace-wide notion of whether Python is relevant rather than a per-folder
classification contract that distinguishes explicit developer intent from
heuristic detection.

Cerberus owns the entire vertical stack ([ide-extensions/manifest.json](../../ide-extensions/manifest.json)):

- `codium-shell/` (VSCodium fork)
- `AlwaysTimeForGrime/python-environment-tools` (`pet`)
- `AlwaysTimeForGrime/vscode-python-environments` (`ms-python.vscode-python-envs`)
- `AlwaysTimeForGrime/vscode-python` (`ms-python.python`)
- `cerberus-ide/` (host extension consuming Reflex)

Standard VS Code / VSCodium `.code-workspace` validation only permits
`{ path, name, uri }` inside `folders[]`; custom properties such as
`"isPython": true` trigger schema warnings and are not forwarded on
`vscode.WorkspaceFolder`. Without a single agreed ownership boundary, every
consumer (`ms-python.python`, `cerberus-ide`/Reflex, future `swe-*` tools)
would invent its own folder-detection heuristics.

## Decision Drivers

- **Single authority:** One extension (`ms-python.vscode-python-envs`) owns
  per-folder Python classification and manager/environment binding.
- **Manager-agnostic opt-in:** Developers declare `"isPython": true` once in
  `.code-workspace`, regardless of whether the folder uses `uv`, `pyenv`,
  `conda`, `poetry`, or a plain venv.
- **Keep `pet` pure:** `python-environment-tools` (`pet`) stays a fast,
  editor-agnostic environment discovery tool with zero `.code-workspace`
  policy logic.
- **Minimal VS Code API surface drift:** Avoid patching core
  `vscode.WorkspaceFolder` runtime types across Electron/VSCodium APIs when
  reading `workspaceFile` directly is simpler and keeps upgrades cheap.
- **Live updates without reload:** Editing `"isPython"` in `.code-workspace`
  updates consumers reactively.
- **Preserve strictness for consumers like Reflex:** Distinguish
  `source: "explicit"` from `source: "detected"` so strict consumers
  ([ADR 0019](0019-reflex-workspace-activation-and-diagnostics.myst.md)) can
  require explicit opt-in without breaking auto-detection for general Python
  editing.

## Considered Options

- **Option 1: Tri-state `folders[].isPython?: boolean` in `.code-workspace`,
  schema patch in `codium-shell/`, direct `workspaceFile` reader + per-folder
  API/event in `ms-python-envs`, pure `pet` (Selected).**
- **Option 2: Patch `vscode.WorkspaceFolder` runtime interface directly inside
  `codium-shell/` to carry `isPython`.**
- **Option 3: Push `.code-workspace` parsing down into `pet` (Rust binary).**
- **Option 4: Use per-folder `.vscode/settings.json` (`scope: "resource"`)
  instead of `.code-workspace` `folders[]`.**

Pattern candidates considered:

- **Adapter / Facade:** `ms-python-envs` wraps `workspaceFile` JSONC parsing
  and `pet` discovery behind one clean per-folder query + change-event API
  consumed by `ms-python.python` and `cerberus-ide`. **Selected.**
- **Observer (VS Code `Event`):** standard `vscode.EventEmitter` /
  `onDidChangeFolderClassifications` notifies downstream extensions when
  `workspaceFile` or folder membership changes. **Selected.**

## Decision Outcome

Chosen option: **Option 1**, because it gives developers the clean
one-line `"isPython": true` experience in `.code-workspace`, avoids widening
core VS Code extension-host runtime types, keeps `pet` policy-free, and lets
both `ms-python.python` and `cerberus-ide` share one authoritative per-folder
oracle.

The decision specifies ownership across the four repositories:

1. **`codium-shell/` — Schema validation only.**
   - Extend the `.code-workspace` JSON schema overlay to accept optional
     `"isPython": { "type": "boolean" }` on entries of `folders[]`.
   - Do **not** patch `vscode.WorkspaceFolder` runtime objects unless a future
     need justifies carrying VS Code API fork drift.

2. **`python-environment-tools` (`pet`) — Unchanged / policy-free.**
   - Remains strictly an environment discovery tool (`uv`, `pyenv`, `conda`,
     `poetry`, `venv`, system Pythons). It never parses `.code-workspace` or
     decides project eligibility.

3. **`ms-python.vscode-python-envs` — Authoritative per-folder oracle.**
   - Read and parse `vscode.workspace.workspaceFile` as JSONC (resolving
     relative `folders[].path` against the directory containing
     `workspaceFile`, matching case-insensitively on Windows).
   - Watch `vscode.workspace.workspaceFile` and
     `vscode.workspace.onDidChangeWorkspaceFolders`; re-evaluate and fire a
     change event on updates.
   - Apply **tri-state semantics** per folder:
     - `isPython: true` → `{ isPython: true, source: "explicit" }` (regardless
       of manager or files present; bind discovered environment from `pet` if
       available).
     - `isPython: false` → `{ isPython: false, source: "explicit" }` (hard
       exclusion even if `.py` files or `.venv` exist).
     - `isPython` omitted (`undefined`) → `{ isPython: <detected>, source:
       "detected" | "none" }` based on existing `ms-python-envs` detection.
   - Expose a small public extension API (exact TypeScript name finalized in
     `vscode-python-environments`):
     - `getFolderClassification(uri: vscode.Uri): FolderPythonClassification`
     - `getFolderClassifications(): readonly FolderPythonClassification[]`
     - `onDidChangeFolderClassifications: vscode.Event<readonly FolderPythonClassification[]>`
   - Shape of `FolderPythonClassification`:
     - `folderUri: vscode.Uri`
     - `folderName: string`
     - `isPython: boolean`
     - `source: "explicit" | "detected" | "none"`
     - `environment?: { executable?: string; manager?: string; displayName?: string }`

4. **`ms-python.python` — Consumer.**
   - Consult `ms-python-envs`'s per-folder classification where available so
     folders explicitly marked `isPython: false` skip unnecessary Python
     activation/discovery work.

5. **`cerberus-ide` (Reflex) — Strict consumer.**
   - Consumes the API per [ADR 0019](0019-reflex-workspace-activation-and-diagnostics.myst.md),
     filtering strictly to `isPython === true && source === "explicit"` and
     failing closed if the API is absent.

## Design Invariants

1. **Single authority:** Only `ms-python.vscode-python-envs` interprets
   `folders[].isPython` and resolves per-folder environment bindings.
2. **Tri-state fidelity:** Consumers can always distinguish explicit `true`,
   explicit `false`, and omitted (`detected` / `none`).
3. **Policy-free `pet`:** `pet` receives no `.code-workspace` flags or editor
   concepts.
4. **No silent crash on malformed JSONC:** If `workspaceFile` is temporarily
   invalid mid-edit, retain last valid classifications (or fail closed if none
   existed) and log a warning rather than throwing unhandled errors.
5. **Cross-platform path normalization:** Relative `folders[].path` resolution
   and URI matching handle Windows drive/casing differences cleanly.

### Consequences

- **Good, because** developers can see and toggle every folder's Python status
  in one place (`cerberus.code-workspace`).
- **Good, because** `ms-python.python` and `cerberus-ide` agree 100% on which
  folders are Python projects and which env backs each folder.
- **Good, because** keeping `pet` and `vscode.WorkspaceFolder` untouched keeps
  upstream rebases small in both `codium-shell/` and `pet`.
- **Bad, because** `ms-python-envs` adds a JSONC reader + watcher for
  `workspaceFile` and maintains a small public API contract consumed across
  repos.
- **Bad, because** stock upstream VS Code / `ms-python-envs` will not expose
  this API (acceptable because Cerberus targets its own packaged IDE shell;
  consumers fail closed per ADR 0019).

### Confirmation

1. **`vscode-python-environments` unit tests:**
   - JSONC parsing with comments/trailing commas, relative paths, Windows path
     casing, missing `workspaceFile` (single-folder window), and malformed
     mid-edit JSONC recovery.
   - Tri-state table: `true` → `explicit`, `false` → `explicit` veto,
     omitted → `detected`/`none`.
   - File watcher fires `onDidChangeFolderClassifications` when `isPython`
     changes.
2. **`codium-shell/` schema check:**
   - Opening `cerberus.code-workspace` with `"isPython": true` / `false`
     produces zero JSON schema warnings.
3. **Cross-extension smoke test:**
   - `ms-python.python` skips activation on `isPython: false` folder;
     `cerberus-ide` shows exact `source` and manager in `Cerberus Status`.

### Proposed Solution Outline

Example [cerberus.code-workspace](../../cerberus.code-workspace) excerpt:

```jsonc
{
  "folders": [
    { "path": "bench", "name": "bench", "isPython": true },
    { "path": "reflex", "name": "reflex", "isPython": true },
    { "path": "inference", "name": "inference", "isPython": true },
    { "path": "guardian", "name": "guardian", "isPython": true },
    { "path": "scripts", "name": "scripts" },
    { "path": "reflex-web", "name": "reflex-web", "isPython": false }
  ]
}
```

## Pros and Cons of the Options

### Option 1: `.code-workspace` `isPython` + `ms-python-envs` reader/API

- Good, because one centralized place declares folder identity with zero VS Code
  runtime API fork bloat and a policy-free `pet`.
- Bad, because it spans small coordinated changes across `codium-shell/`,
  `vscode-python-environments`, and `cerberus-ide`.

### Option 2: Patch `vscode.WorkspaceFolder` runtime types in `codium-shell/`

- Good, because extensions would read `folder.isPython` synchronously.
- Bad, because it widens core VS Code API surfaces and increases rebase cost
  every VSCodium upgrade.

### Option 3: Parse `.code-workspace` inside `pet`

- Good, because discovery and filtering would execute in one Rust call.
- Bad, because it couples an editor-agnostic CLI tool to VS Code workspace
  files.

### Option 4: Per-folder `.vscode/settings.json`

- Good, because it works in vanilla VS Code with zero schema changes.
- Bad, because declarations fragment across subfolders instead of sitting in
  `.code-workspace`.

## More Information

- Pinned fork repositories in [ide-extensions/manifest.json](../../ide-extensions/manifest.json):
  - `ms-python.vscode-python-envs` → `AlwaysTimeForGrime/vscode-python-environments` (`d6eaaadcde046b1d990cbcd76c39d16d91076c0d`)
  - `ms-python.python` → `AlwaysTimeForGrime/vscode-python` (`f1101dd00af57768e93bdcc9b4826069f4d2d3d1`)
  - `python-environment-tools` → `AlwaysTimeForGrime/python-environment-tools` (`161deda4e8775c836d13554733e6f5e5c775186e`)
- Consumer ADR: [ADR 0019: Reflex workspace activation gate, Pyrefly config check, and status diagnostics](0019-reflex-workspace-activation-and-diagnostics.myst.md).
