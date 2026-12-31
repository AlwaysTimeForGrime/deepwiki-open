---
title: "Reflex workspace activation gate, pyrefly.toml check, and status diagnostics"
description: "Gate Reflex in cerberus-ide behind a three-stage per-folder contract (open .code-workspace, explicit ms-python-envs isPython opt-in, and pyrefly.toml presence), separate Reflex host runtime from target project Python, and surface per-folder decisions in Cerberus Status."
date: 2026-12-31
keywords:
  - reflex
  - cerberus-ide
  - pyrefly
  - python-envs
  - workspace
  - diagnostics
  - status-page
label: adr-0019
---

# Reflex workspace activation gate, `pyrefly.toml` check, and status diagnostics

- **Status:** Proposed
- **Date:** 2026-12-31
- **Decision-makers:** Project Owner (Sol), `cerberus-ide/`, `reflex/`
- **Consulted:** `ide-extensions/` (`ms-python.vscode-python-envs`, `ms-python.python`, `pyrefly`), `codium-shell/`
- **Informed:** Contributors working in `cerberus-ide/`, `reflex/`, and `reflex-web/`
- **Supersedes:** none
- **Related:** [ADR 0020: Workspace folder `isPython` classification](0020-workspace-folder-ispython-classification.myst.md), [ADR 0012: Reflex analyzer port and boundary](0012-reflex-analyzer-port-and-boundary.myst.md), [ADR 0015: Codium shell moon/Gulp task wrapping](0015-codium-shell-moon-gulp-task-wrapping.myst.md), [cerberus.code-workspace](../../cerberus.code-workspace)

## Context and Problem Statement

Reflex currently provides Python-only codebase intelligence (SCIP indexing via
`pyrefly check --report-scip` in `reflex/reflex/adapters/scip/pyrefly_index.py`
and call-hierarchy queries via `pyrefly lsp` in
`reflex/reflex/adapters/lsp/stdio.py`). Both execute with `cwd=root` without
first checking whether `root` is an opted-in Python project or carries Pyrefly
configuration.

In `cerberus-ide/`, Reflex integration is currently decoupled from workspace
project identity:

- `cerberus-ide/src/extension.ts` activates unconditionally on
  `onStartupFinished` and starts the loopback bridge and status bar item.
- `cerberus-ide/src/extension.ts:buildAndServeGraphCmd` defaults to
  `workspaceFolderRoots()[0]` without checking whether a `.code-workspace` is
  open, whether that folder is a Python project, or whether it has
  `pyrefly.toml`.
- `cerberus-ide/src/reflexService.ts:resolveBenchPython` conflates two distinct
  Python executables: the **Reflex host runtime** (which runs
  `python -m reflex.cli.{build,layout,service}`) and the **target project
  Python** (the code being analyzed inside an eligible workspace folder).
- `cerberus-ide/src/statusPage.ts` (`cerberus.openStatus`) renders
  `workspaceFolders: readonly string[]` as a plain bullet list, giving no
  visibility into why Reflex considers or ignores a folder.
- Multi-root workspaces such as `cerberus.code-workspace` mix Python projects
  (`bench`, `reflex`, `inference`, `guardian`), loose script directories
  (`scripts`), and non-Python projects (`reflex-web`). Running Reflex against
  unmarked or non-Python folders wastes work, risks mis-scoped indexing, and
  confuses developers.

This ADR defines **when** Reflex is allowed to operate inside `cerberus-ide`,
**who** decides folder eligibility, and **how** those decisions are surfaced
diagnostically. The cross-repo workspace schema and `ms-python-envs` API are
split into [ADR 0020](0020-workspace-folder-ispython-classification.myst.md).

## Decision Drivers

- **Zero guessing in Reflex:** `cerberus-ide` must not duplicate Python
  project/environment detection heuristics (`pyproject.toml`, `.venv`, `uv`,
  `pyenv`, stray `.py` files); it consumes an authoritative per-folder oracle.
- **Explicit developer opt-in:** A folder should only be eligible for Reflex
  when a developer explicitly marks it (`"isPython": true` in
  `.code-workspace`), regardless of which tool manages its environment (`uv`,
  `pyenv`, `conda`, `poetry`, plain venv).
- **Safe Pyrefly scoping:** Because Reflex invokes `pyrefly check --report-scip`
  and `pyrefly lsp` internally with `cwd=root`, an eligible folder must contain
  an explicit `pyrefly.toml` before Reflex will consider it eligible.
- **Fail-closed on missing oracle:** If `ms-python.vscode-python-envs` is
  missing, disabled, or still initializing, Reflex must stay pending/off rather
  than falling back to loose `.py` scanning.
- **Transparent diagnostics:** Developers must be able to open
  `Cerberus: Open Status` and immediately see the window gate, oracle state,
  and per-folder gate outcome + reason.
- **Clean runtime separation:** Decouple the Python env that hosts Reflex
  (`reflex/.venv` or override) from each target folder's resolved Python env.
- **Headless unit testability:** Per `cerberus-ide/AGENTS.md`, gate evaluation
  and status-page rendering remain pure TypeScript with zero `vscode` imports.

## Considered Options

- **Option 1: Three-stage per-folder gating contract (workspace file → explicit
  `ms-python-envs` opt-in → `pyrefly.toml` presence) with `Cerberus Status`
  diagnostics (Selected).**
- **Option 2: Auto-detect Python folders directly inside `cerberus-ide` by
  scanning for `pyproject.toml` / `setup.py` / `.py` files.**
- **Option 3: Resource-scoped VS Code setting (`cerberus.reflex.enabled`) in
  each folder's `.vscode/settings.json` instead of consulting
  `ms-python-envs`.**
- **Option 4: Keep Reflex completely ungated (status quo: user picks a folder or
  `.rl` snapshot manually, defaulting to `workspaceFolderRoots()[0]`).**

Pattern candidates considered:

- **Adapter / Anti-Corruption Layer:** wrap the `ms-python.vscode-python-envs`
  extension API behind a narrow pure interface (`FolderClassificationPort`) in
  `cerberus-ide` so gate evaluation stays testable in Vitest without `vscode`
  or extension-specific types. **Selected.**
- **Null Object:** unavailable/initializing `ms-python-envs` oracle returns an
  explicit unavailable state that evaluates closed (no folders eligible).
  **Selected.**
- **Chain of Responsibility:** general dynamic gate pipeline. **Deferred**; the
  three gates are fixed, ordered, and concise as a single pure function.
- **Observer / Registry:** generic plugin hooks for analyzers beyond Python.
  **Deferred** until a second language analyzer exists.

## Decision Outcome

Chosen option: **Option 1 — three-stage per-folder gating contract with
`Cerberus Status` diagnostics**, because it keeps Python-project identity owned
by the `ms-python-envs` fork ([ADR 0020](0020-workspace-folder-ispython-classification.myst.md)),
prevents Reflex from indexing loose scripts or non-Python folders, ties source
scoping directly to Pyrefly's config files, and surfaces every gate decision in
the existing `Cerberus Status` WebviewPanel.

The decision is:

1. **Require an open `.code-workspace` (Stage 1 — Workspace Gate).**
   - Reflex is dormant whenever `vscode.workspace.workspaceFile` is absent
     (empty windows and single-folder windows without a `.code-workspace`).
   - Loopback bridge startup in `cerberus-ide` remains unaffected if still
     needed by other features, but Reflex discovery/build/service actions stay
     gated off.

2. **Require explicit per-folder Python opt-in from `ms-python-envs` (Stage 2
   — Python Project Gate).**
   - `cerberus-ide` queries the `ms-python.vscode-python-envs` fork API
     defined in [ADR 0020](0020-workspace-folder-ispython-classification.myst.md)
     for every entry in `vscode.workspace.workspaceFolders`.
   - A folder passes Stage 2 **only** when the oracle reports
     `isPython === true` **and** `source === "explicit"`.
   - Folders with `isPython === false`, omitted `isPython`, or
     `source === "detected"` are **silently ignored** by Reflex (even if they
     contain `.py` files or a `.venv`, as in `scripts/`).
   - If the oracle is unavailable or initializing, **fail closed**: mark oracle
     state as unavailable and treat zero folders as eligible until the oracle
     responds.
   - Subscribe to the oracle's change event so adding, removing, or toggling
     `"isPython"` in `.code-workspace` updates eligibility live without
     reloading the window.
   - If zero folders pass Stage 2, Reflex stays off.

3. **Require `pyrefly.toml` inside each opted-in folder (Stage 3 —
   Source-Scope Gate).**
   - For each folder passing Stage 2, check whether the folder root contains
     `pyrefly.toml` (`pyproject.toml` does **not** satisfy this gate).
   - Passing Stage 3 transitions the folder to **Ready** (eligible for
     `reflex.cli.build`, `layout`, and `service`).
   - Failing Stage 3 transitions an *explicitly opted-in* folder to **Not
     Eligible** (not silently ignored), instructing the developer to add
     `pyrefly.toml`.
   - Reflex must not blindly run `pyrefly check --report-scip` against a folder
     lacking `pyrefly.toml`.

4. **Separate Reflex host runtime Python from target folder Python.**
   - **Reflex host runtime:** resolves the Python executable used to invoke
     `python -m reflex.cli.{build,layout,service}` (explicit override, then
     `reflex/.venv`, with cleanup of the stale `bench/.venv` error/description
     copy).
   - **Target project environment:** comes from `ms-python-envs` per eligible
     folder (`environment` / manager metadata), keeping Reflex agnostic to
     `uv`, `pyenv`, `conda`, `poetry`, or raw venvs.

5. **Expose gate outcomes in `Cerberus Status` (`cerberus-ide/src/statusPage.ts`).**
   - Extend `StatusPageDiagnostics` with:
     - **Window Gate summary:** `workspaceFile` (path or `None — Reflex
       disabled`), `pythonEnvsOracle` state (`available` / `unavailable` /
       `initializing`), and `reflexHostRuntime` path.
     - **Per-folder eligibility rows:** folder name/path, `isPython` value &
       source (`explicit` / `detected` / `omitted`), manager/environment label
       from `ms-python-envs`, `pyrefly.toml` status (`present` / `missing`),
       final decision (`ignored` / `not-eligible` / `ready` / `serving`), and
       human-readable reason.
   - Keep `statusPage.ts` pure (zero `vscode` imports, `enableScripts: false`).

6. **Out of scope for ADR 0019 (deferred to follow-on ADRs):**
   - Exact `.code-workspace` schema patch and `ms-python-envs` per-folder API:
     covered by [ADR 0020](0020-workspace-folder-ispython-classification.myst.md).
   - Per-folder snapshot lifecycle (one `.rl` per eligible folder vs merged
     workspace graph), auto-build/auto-serve vs manual trigger, and staleness /
     incremental watch behavior: future **ADR 0021**.
   - Multi-language analyzers beyond Python.

## Design Invariants

1. **No heuristic fallback:** `cerberus-ide` never infers `isPython` from file
   extensions, `.venv/`, or `pyproject.toml`; `ms-python-envs` is the sole
   Stage 2 authority.
2. **Explicit opt-in only:** Reflex never treats `source === "detected"` or
   omitted `isPython` as eligible.
3. **Fail-closed oracle handling:** Missing, crashed, or uninitialized
   `ms-python-envs` yields zero eligible folders and surfaces oracle status in
   `Cerberus Status`.
4. **Config-before-indexing:** Reflex never spawns `pyrefly check
   --report-scip` or `pyrefly lsp` on a folder that lacks `pyrefly.toml`.
5. **Actionable distinction:** Stage 2 non-opt-ins render as **Ignored**;
   Stage 3 folders where the user explicitly wrote `"isPython": true` but
   `pyrefly.toml` is missing render as **Not Eligible** with an explicit
   remediation hint.
6. **Headless purity:** Gate evaluation logic and `statusPage.ts` rendering
   contain zero `vscode` imports and remain testable in Vitest.

### Consequences

- **Good, because** Reflex never touches non-Python folders (`reflex-web`) or
  loose script directories (`scripts`) in mixed workspaces.
- **Good, because** opting in a project works identically across `uv`, `pyenv`,
  `conda`, and custom venvs—developers only add `"isPython": true` plus their
  Pyrefly/pyproject config.
- **Good, because** `Cerberus: Open Status` makes eligibility completely
  debuggable without inspecting logs or code.
- **Good, because** Reflex host runtime and analyzed project environments are
  cleanly separated.
- **Bad, because** single-folder windows (without `.code-workspace`) and
  folders lacking `pyrefly.toml` (even if they have `pyproject.toml`) are
  treated as `Not Eligible` until configured.
- **Bad, because** `cerberus-ide` gains a runtime dependency on the forked
  `ms-python.vscode-python-envs` API ([ADR 0020](0020-workspace-folder-ispython-classification.myst.md));
  vanilla upstream `ms-python.vscode-python-envs` will cause Reflex to fail
  closed (`oracle unavailable`).

### Confirmation

1. **Pure unit tests (`cerberus-ide`, Vitest):**
   - Stage 1: empty window and single-folder (`workspaceFile === undefined`)
     disable Reflex cleanly.
   - Stage 2: `isPython: true` + `source: "explicit"` passes; `false`,
     omitted, `source: "detected"`, and oracle-unavailable all fail closed.
   - Stage 3: `pyrefly.toml` present passes (`ready`); missing `pyrefly.toml`
     (including when only `pyproject.toml` exists) yields `not-eligible` with
     remediation text.
   - Status page HTML snapshot/assertion tests verify window gate summary and
     all per-folder decision states (`ignored`, `not-eligible`, `ready`,
     `serving`) with proper HTML escaping.
2. **Extension Host integration test (`cerberus-ide:test-integration`):**
   - Multi-root fixture matching `cerberus.code-workspace` shape (`isPython:
     true` with `pyrefly.toml`, `isPython: true` without `pyrefly.toml`,
     `isPython: false`, omitted) using a fake/mocked oracle adapter verifies
     status bar, command gating, and `Cerberus Status` output.
3. **End-to-end verification (after ADR 0020 lands):**
   - Open `cerberus.code-workspace` in Cerberus IDE, toggle `"isPython": true`
     on a folder, and confirm `Cerberus Status` updates live without reload.

### Proposed Solution Outline

```text
cerberus-ide/src/
  reflexGate.ts            # Pure 3-stage evaluator (no vscode imports): WorkspaceGateState,
                           # FolderEligibility, evaluateReflexWorkspace(...)
  pythonEnvsClient.ts      # Thin adapter over ms-python.vscode-python-envs API (ADR 0020);
                           # returns unavailable Null Object when absent/initializing
  statusPage.ts            # Extended StatusPageDiagnostics + Window Gate & Folder Eligibility table
  reflexService.ts         # Separate resolveReflexHostPython() from target folder env metadata
  extension.ts             # Wire gate evaluation, onChange subscription, command checks, status page
```

Example `Cerberus Status` per-folder table:

| Folder | `isPython` (`ms-python-envs`) | Env / Manager | `pyrefly.toml` | Decision | Reason |
| --- | --- | --- | --- | --- | --- |
| `bench` | `true` (`explicit`) | `uv` (`bench/.venv`) | present | Ready | Opted in and configured |
| `reflex` | `true` (`explicit`) | `uv` (`reflex/.venv`) | present | Serving | Active snapshot on `:PORT` |
| `scripts` | omitted | — | — | Ignored | Missing explicit `isPython: true` |
| `reflex-web` | `false` (`explicit`) | — | — | Ignored | Explicitly marked non-Python |
| `new-pkg` | `true` (`explicit`) | `pyenv` | missing | Not Eligible | Missing `pyrefly.toml` |

## Pros and Cons of the Options

### Option 1: Three-stage per-folder gating + `Cerberus Status` diagnostics

- Good, because it uses one authoritative source (`ms-python-envs`) and aligns
  with Pyrefly's exact `cwd=root` config semantics.
- Good, because `Cerberus Status` explains every decision directly in the IDE.
- Neutral, because it requires a companion contract in the `ms-python-envs`
  fork ([ADR 0020](0020-workspace-folder-ispython-classification.myst.md)).
- Bad, because it intentionally fails closed under stock upstream
  `ms-python.vscode-python-envs` or in single-folder windows.

### Option 2: Local heuristic scanning inside `cerberus-ide`

- Good, because it needs no cross-repo changes to `ms-python-envs`.
- Bad, because it duplicates Python/env detection across `cerberus-ide`,
  `ms-python-envs`, and `pet`, causing drift across `uv`/`pyenv`/custom setups.
- Bad, because loose script folders containing `.py` files risk false positives.

### Option 3: Resource-scoped `.vscode/settings.json` opt-in

- Good, because VS Code supports `scope: "resource"` natively without
  `.code-workspace` schema patching.
- Bad, because opt-in flags are scattered across N subfolders instead of
  visible at a glance in one `.code-workspace` file, and bypass
  `ms-python-envs` as the unified authority.

### Option 4: Status quo (ungated manual selection)

- Good, because it requires zero code changes.
- Bad, because `buildAndServeGraph` blindly picks `workspaceFolderRoots()[0]`
  and gives developers no diagnostic explanation when indexing fails or hits
  non-Python folders.

## More Information

- Current code anchors observed during drafting (`2026-12-31`):
  - `cerberus-ide/src/extension.ts` (`activate`, `buildAndServeGraphCmd`,
    `startReflexServiceCmd`, `buildStatusDiagnostics`)
  - `cerberus-ide/src/reflexService.ts` (`resolveBenchPython`,
    `startReflexService`)
  - `cerberus-ide/src/reflexBuild.ts` (`buildReflexGraph`,
    `buildGraphStageArgs`)
  - `cerberus-ide/src/statusPage.ts` (`StatusPageDiagnostics`,
    `renderStatusPage`)
  - `reflex/reflex/cli/build.py`,
    `reflex/reflex/adapters/scip/pyrefly_index.py`,
    `reflex/reflex/adapters/lsp/stdio.py`
  - `cerberus.code-workspace` (multi-root: `bench`, `reflex`, `inference`,
    `guardian`, `scripts`, `reflex-web`)
- Open questions to confirm before implementation (and/or in future ADR 0021):
  1. Snapshot scope: one `.rl` snapshot per eligible folder vs one merged
     workspace graph.
  2. Trigger & freshness: auto-build/serve on open/opt-in vs auto-serve
     existing / manual build, plus dirty/stale detection.
- Companion ADR: [ADR 0020: Workspace folder `isPython` classification](0020-workspace-folder-ispython-classification.myst.md).
