/** Pure HTML renderer for the Cerberus Status WebviewPanel (no vscode imports). */

export const OPEN_STATUS_COMMAND_ID = "cerberus.openStatus";
export const STATUS_PANEL_VIEW_TYPE = "cerberus.status";
export const STATUS_PANEL_TITLE = "Cerberus Status";

export interface ReflexDiagnostics {
  readonly running: boolean;
  readonly port?: number | undefined;
  readonly serviceUrl?: string | undefined;
  readonly snapshotPath?: string | undefined;
}

export interface ActiveNotebookDiagnostics {
  readonly available: boolean;
  readonly notebookUri?: string | undefined;
  readonly cellIndex?: number | undefined;
}

export interface StatusPageDiagnostics {
  readonly capturedAt: string;
  readonly extensionId: string;
  readonly extensionVersion: string;
  readonly hostName: string;
  readonly hostVersion: string;
  readonly platform: string;
  readonly arch: string;
  readonly workspaceFolders: readonly string[];
  readonly bridgeUrl: string;
  readonly bridgePort: number;
  readonly reflex: ReflexDiagnostics;
  readonly activeNotebook: ActiveNotebookDiagnostics;
}

export function escapeHtml(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

function code(value: string): string {
  return `<code>${escapeHtml(value)}</code>`;
}

function row(label: string, valueHtml: string): string {
  return `<div class="row"><dt>${escapeHtml(label)}</dt><dd>${valueHtml}</dd></div>`;
}

function badge(label: string, kind: "ok" | "idle"): string {
  return `<span class="badge ${kind}">${escapeHtml(label)}</span>`;
}

function renderWorkspaceFolders(folders: readonly string[]): string {
  if (folders.length === 0) {
    return `<p class="empty">None</p>`;
  }
  const items = folders.map((folder) => `<li>${code(folder)}</li>`).join("");
  return `<ul class="paths">${items}</ul>`;
}

function renderReflex(reflex: ReflexDiagnostics): string {
  const rows: string[] = [
    row(
      "State",
      reflex.running ? badge("Running", "ok") : badge("Stopped", "idle"),
    ),
  ];
  if (reflex.running) {
    if (reflex.port !== undefined) {
      rows.push(row("Port", code(String(reflex.port))));
    }
    if (reflex.serviceUrl) {
      rows.push(row("Service URL", code(reflex.serviceUrl)));
    }
    if (reflex.snapshotPath) {
      rows.push(row("Snapshot path", code(reflex.snapshotPath)));
    }
  }
  return rows.join("");
}

function renderActiveNotebook(notebook: ActiveNotebookDiagnostics): string {
  if (!notebook.available) {
    return row("State", `<span class="muted">None</span>`);
  }
  const rows = [row("State", badge("Available", "ok"))];
  if (notebook.notebookUri) {
    rows.push(row("Notebook URI", code(notebook.notebookUri)));
  }
  if (notebook.cellIndex !== undefined) {
    rows.push(row("Cell index", code(String(notebook.cellIndex))));
  }
  return rows.join("");
}

export function renderStatusPage(diagnostics: StatusPageDiagnostics): string {
  const hostRows = [
    row("Application", escapeHtml(diagnostics.hostName)),
    row("Host version", code(diagnostics.hostVersion)),
    row("Extension", code(diagnostics.extensionId)),
    row("Extension version", code(diagnostics.extensionVersion)),
    row("Platform", code(diagnostics.platform)),
    row("Architecture", code(diagnostics.arch)),
  ].join("");
  const bridgeRows = [
    row("URL", code(diagnostics.bridgeUrl)),
    row("Port", code(String(diagnostics.bridgePort))),
  ].join("");

  return `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline';">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>${escapeHtml(STATUS_PANEL_TITLE)}</title>
<style>
  :root {
    color-scheme: light dark;
    --cerberus-bg: var(--vscode-editor-background, #10191e);
    --cerberus-card: var(--vscode-editorWidget-background, #152127);
    --cerberus-border: var(--vscode-panel-border, #3a474f);
    --cerberus-fg: var(--vscode-foreground, #e8e3de);
    --cerberus-muted: var(--vscode-descriptionForeground, #9d988f);
    --cerberus-accent: var(--vscode-textLink-foreground, #82a4c2);
    --cerberus-ok: var(--vscode-testing-iconPassed, #7dae8a);
    --cerberus-code-bg: var(--vscode-textCodeBlock-background, #0b1114);
  }
  * { box-sizing: border-box; }
  body {
    margin: 0;
    background: var(--cerberus-bg);
    color: var(--cerberus-fg);
    font-family: var(--vscode-font-family, "Segoe UI", system-ui, sans-serif);
    font-size: var(--vscode-font-size, 13px);
    line-height: 1.5;
  }
  main { max-width: 900px; margin: 0 auto; padding: 30px 28px 42px; }
  header { margin-bottom: 22px; padding-bottom: 16px; border-bottom: 1px solid var(--cerberus-border); }
  .eyebrow {
    color: var(--cerberus-accent);
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.14em;
    text-transform: uppercase;
    margin-bottom: 6px;
  }
  h1 { margin: 0 0 4px; font-size: 24px; font-weight: 650; }
  .subtitle { margin: 0; color: var(--cerberus-muted); font-size: 12px; }
  .grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(270px, 1fr));
    gap: 16px;
  }
  .card {
    background: var(--cerberus-card);
    border: 1px solid var(--cerberus-border);
    border-radius: 5px;
    padding: 15px 16px;
    min-width: 0;
  }
  .card h2 {
    margin: 0 0 12px;
    color: var(--cerberus-muted);
    font-size: 11px;
    font-weight: 700;
    letter-spacing: 0.12em;
    text-transform: uppercase;
  }
  dl { margin: 0; }
  .row {
    display: grid;
    grid-template-columns: minmax(105px, 0.8fr) minmax(0, 1.6fr);
    gap: 10px;
    padding: 5px 0;
    border-top: 1px solid color-mix(in srgb, var(--cerberus-border) 35%, transparent);
  }
  .row:first-child { border-top: 0; padding-top: 0; }
  dt { color: var(--cerberus-muted); }
  dd { margin: 0; min-width: 0; overflow-wrap: anywhere; }
  code {
    background: var(--cerberus-code-bg);
    border-radius: 3px;
    padding: 1px 5px;
    font-family: var(--vscode-editor-font-family, "Cascadia Code", Consolas, monospace);
    font-size: 0.94em;
    overflow-wrap: anywhere;
  }
  .paths { margin: 0; padding-left: 18px; }
  .paths li { overflow-wrap: anywhere; margin: 2px 0; }
  .empty, .muted { color: var(--cerberus-muted); }
  .empty { margin: 0; }
  .badge {
    display: inline-block;
    border: 1px solid var(--cerberus-border);
    border-radius: 3px;
    padding: 1px 7px;
    font-size: 11px;
    font-weight: 600;
  }
  .badge.ok { border-color: var(--cerberus-ok); color: var(--cerberus-ok); }
  .badge.idle { color: var(--cerberus-muted); }
  .section-note {
    margin: 10px 0 0;
    color: var(--cerberus-muted);
    font-size: 11px;
  }
</style>
</head>
<body>
<main>
  <header>
    <div class="eyebrow">Cerberus diagnostics</div>
    <h1>${escapeHtml(STATUS_PANEL_TITLE)}</h1>
    <p class="subtitle">Read-only snapshot · captured ${escapeHtml(diagnostics.capturedAt)}</p>
  </header>
  <div class="grid">
    <section class="card" aria-label="Host">
      <h2>Host</h2>
      <dl>${hostRows}</dl>
    </section>
    <section class="card" aria-label="Workspace">
      <h2>Workspace</h2>
      <dl>${row("Folders", code(String(diagnostics.workspaceFolders.length)))}</dl>
      ${renderWorkspaceFolders(diagnostics.workspaceFolders)}
    </section>
    <section class="card" aria-label="Loopback bridge">
      <h2>Loopback bridge</h2>
      <dl>${bridgeRows}</dl>
    </section>
    <section class="card" aria-label="Reflex service">
      <h2>Reflex service</h2>
      <dl>${renderReflex(diagnostics.reflex)}</dl>
    </section>
    <section class="card" aria-label="Active notebook">
      <h2>Active notebook</h2>
      <dl>${renderActiveNotebook(diagnostics.activeNotebook)}</dl>
    </section>
  </div>
</main>
</body>
</html>`;
}
