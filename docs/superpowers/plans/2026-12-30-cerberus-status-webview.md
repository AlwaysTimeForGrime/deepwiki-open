# Cerberus Status WebviewPanel Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a builtin singleton `Cerberus Status` editor-area `WebviewPanel` showing basic read-only diagnostics.

**Architecture:** A pure HTML renderer in `cerberus-ide/src/statusPage.ts` is fed a `StatusPageDiagnostics` snapshot from `extension.ts`; the extension opens or reveals one panel and refreshes its HTML on each invocation. No scripts, controls, or new extension process.

**Tech Stack:** TypeScript, VS Code Extension API (`WebviewPanel`), Vitest, Mocha Extension Host tests, esbuild.

**Spec:** [docs/superpowers/specs/2026-12-30-cerberus-status-webview-design.md](../specs/2026-12-30-cerberus-status-webview-design.md)

## Global Constraints

- Command id: `cerberus.openStatus`; title: `Cerberus: Open Status`; panel title: `Cerberus Status`.
- Do not change `cerberus.showStatus` or move diagnostics into the sidebar.
- No scripts, network calls, external assets, buttons, or settings in the page.
- Escape every diagnostic value before HTML insertion.
- Keep the renderer free of `vscode` imports so Vitest runs it in Node.

## Review Focus

- Workspace paths containing `&`, `<`, or quotes must render literally in the page, not as markup.
- Opening the command twice must reveal/refresh one tab, not create duplicates.
- Empty workspace and stopped Reflex/no notebook states must render cleanly without `undefined`.
- Long workspace paths or snapshot paths must wrap inside the status card, not overflow the page.
- The page must work in both U-Boat dark and light themes by using VS Code theme variables.

---

### Task 1: Pure Status Page Renderer

**Files:**
- Create: `cerberus-ide/src/statusPage.ts`
- Test: `cerberus-ide/src/statusPage.test.ts`

**Interfaces:**
- Produce: `OPEN_STATUS_COMMAND_ID`, `STATUS_PANEL_VIEW_TYPE`, `STATUS_PANEL_TITLE`, `ReflexDiagnostics`, `ActiveNotebookDiagnostics`, `StatusPageDiagnostics`, `escapeHtml(value: string): string`, `renderStatusPage(diagnostics: StatusPageDiagnostics): string`.

- [ ] Write failing Vitest assertions for constants, HTML escaping, populated diagnostics, empty workspace/stopped states, and absence of `<script`.
- [ ] Run `npm --prefix cerberus-ide run test -- src/statusPage.test.ts` and confirm failure because module is missing.
- [ ] Implement the diagnostics interfaces, escape helper, and read-only HTML renderer with restrictive CSP and theme-variable styles.
- [ ] Re-run the Vitest target and confirm all assertions pass.
- [ ] Commit renderer + tests.

### Task 2: Singleton Command and Extension Host Coverage

**Files:**
- Modify: `cerberus-ide/src/extension.ts`, `cerberus-ide/package.json`
- Test: `cerberus-ide/src/integration/suite/extension.suite.ts`

**Interfaces:**
- Consume: `OPEN_STATUS_COMMAND_ID`, `STATUS_PANEL_TITLE`, `renderStatusPage`, `StatusPageDiagnostics` from `./statusPage.js`.
- Produce: registered `cerberus.openStatus` command and a singleton `WebviewPanel`.

- [ ] Add the command contribution to `package.json`.
- [ ] Register `cerberus.openStatus` in `activate`, snapshot host/workspace/bridge/Reflex/notebook diagnostics, and open or reveal one panel with `enableScripts: false`.
- [ ] Extend the Extension Host suite to execute the command, assert one `Cerberus Status` tab, execute it again, assert still one tab.
- [ ] Run typecheck, lint, formatting check, unit tests, build, and Extension Host tests.
- [ ] Commit extension wiring and integration coverage.

### Task 3: Docs and Final Verification

**Files:**
- Modify: `docs/index.myst.md` (generated)

- [ ] Regenerate docs index and run docs generated/link/hygiene checks.
- [ ] Run `moon run cerberus-ide:tests`.
- [ ] Commit docs index with the feature changes.
