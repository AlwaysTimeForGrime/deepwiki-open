# Cerberus Status WebviewPanel — Design

_Date: 2026-12-30_
_Status: Approved (minimal read-only diagnostics page; nothing more)_

## Goal

Give Cerberus a builtin, editor-area status report that does not consume
sidebar space and is quick to iterate on while the product direction settles.

## Approaches considered

- **Singleton `WebviewPanel` in `cerberus-ide` (selected):** opens as an
  editor tab like a document, requires no workbench patch or new extension,
  and keeps the page disposable while we learn what diagnostics matter.
- **Custom text editor (`CustomTextEditorProvider` + content provider):**
  adds file semantics (dirty state, save, workspace reopen) that we explicitly
  do not need for a read-only status snapshot.
- **Sidebar `WebviewView`:** occupies sidebar space, which is the problem this
  page is meant to avoid.
- **`codium-shell` workbench overlay:** gives full control over chrome but is
  coupled to upstream VSCodium updates and is disproportionate for an MVP.

## Scope

- Add builtin command `cerberus.openStatus` ("Cerberus: Open Status") to
  `cerberus-ide`.
- Open or reveal one singleton `WebviewPanel` titled **Cerberus Status** in the
  active editor column. Re-running the command refreshes and reveals it.
- Render a read-only snapshot of basic diagnostics:
  - host application name, host version, extension id/version, platform/arch
  - workspace folder count and paths
  - loopback bridge URL and port
  - Reflex service state, and when running: port, URL, snapshot path
  - active notebook context availability (notebook URI and cell index when
    available)
- Use VS Code theme CSS variables so the page follows U-Boat dark/light.
- Escape all diagnostic text before embedding in HTML.
- Keep the existing `cerberus.showStatus` notification command unchanged.

## Non-goals

- No buttons, settings editing, auto-refresh, timers, or background probes.
- No scripts, external resources, images, or network calls.
- No file persistence or custom document semantics.
- No Guardian/training, OpenCode, or GPU diagnostics in this pass.
- No workbench patch or new extension package.

## Security and test seams

- Renderer is a pure TypeScript module free of `vscode` imports and covered by
  Vitest (escaping, empty-state, present-state, CSP/no-script assertions).
- Panel is created with `enableScripts: false`; HTML carries a restrictive CSP
  and inline theme styles only.
- Extension Host test executes `cerberus.openStatus`, checks the tab exists,
  and verifies invoking it again keeps a single tab.

## Files

- Create: `cerberus-ide/src/statusPage.ts`, `cerberus-ide/src/statusPage.test.ts`
- Modify: `cerberus-ide/src/extension.ts`, `cerberus-ide/package.json`,
  `cerberus-ide/src/integration/suite/extension.suite.ts`
