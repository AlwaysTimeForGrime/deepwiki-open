import { describe, expect, it } from "vitest";

import {
  OPEN_STATUS_COMMAND_ID,
  STATUS_PANEL_TITLE,
  STATUS_PANEL_VIEW_TYPE,
  escapeHtml,
  renderStatusPage,
  type StatusPageDiagnostics,
} from "./statusPage.js";

const populated: StatusPageDiagnostics = {
  capturedAt: "2026-12-30T12:00:00.000Z",
  extensionId: "cerberus.cerberus-ide",
  extensionVersion: "0.0.1",
  hostName: "Cerberus",
  hostVersion: "1.143.18726",
  platform: "win32",
  arch: "x64",
  workspaceFolders: ['C:\\Projects\\<ml> & "workspace"'],
  bridgeUrl: "http://127.0.0.1:43210",
  bridgePort: 43210,
  reflex: {
    running: true,
    port: 5199,
    serviceUrl: "http://127.0.0.1:5199",
    snapshotPath: 'C:\\Projects\\<ml> & "workspace"/graph.rl',
  },
  activeNotebook: {
    available: true,
    notebookUri: "file:///C:/Projects/ml/probe.ipynb",
    cellIndex: 2,
  },
};

const empty: StatusPageDiagnostics = {
  capturedAt: "2026-12-30T12:00:00.000Z",
  extensionId: "cerberus.cerberus-ide",
  extensionVersion: "0.0.1",
  hostName: "Cerberus",
  hostVersion: "1.143.18726",
  platform: "win32",
  arch: "x64",
  workspaceFolders: [],
  bridgeUrl: "http://127.0.0.1:43210",
  bridgePort: 43210,
  reflex: { running: false },
  activeNotebook: { available: false },
};

describe("Cerberus status page renderer", () => {
  it("exposes stable command and panel identifiers", () => {
    expect(OPEN_STATUS_COMMAND_ID).toBe("cerberus.openStatus");
    expect(STATUS_PANEL_VIEW_TYPE).toBe("cerberus.status");
    expect(STATUS_PANEL_TITLE).toBe("Cerberus Status");
  });

  it("escapes HTML-sensitive characters", () => {
    expect(escapeHtml(`<a href="x">'&'</a>`)).toBe(
      "&lt;a href=&quot;x&quot;&gt;&#39;&amp;&#39;&lt;/a&gt;",
    );
  });

  it("renders a populated read-only snapshot with escaped values", () => {
    const html = renderStatusPage(populated);

    expect(html).toContain("Cerberus Status");
    expect(html).toContain("cerberus.cerberus-ide");
    expect(html).toContain("1.143.18726");
    expect(html).toContain("http://127.0.0.1:43210");
    expect(html).toContain("Running");
    expect(html).toContain("http://127.0.0.1:5199");
    expect(html).toContain("file:///C:/Projects/ml/probe.ipynb");
    expect(html).toContain("Cell index");
    expect(html).toContain("&lt;ml&gt; &amp; &quot;workspace&quot;");
    expect(html).not.toContain("<ml>");
    expect(html).not.toContain("<script");
    expect(html).toContain(
      "Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline';",
    );
  });

  it("renders empty states without undefined values", () => {
    const html = renderStatusPage(empty);

    expect(html).toContain("Folders");
    expect(html).toContain(">0<");
    expect(html).toContain("None");
    expect(html).toContain("Stopped");
    expect(html).not.toContain("undefined");
  });

  it("renders Reflex gate summary and per-folder eligibility table", () => {
    const html = renderStatusPage({
      ...populated,
      reflex: {
        ...populated.reflex,
        hostRuntime:
          "C:\\Projects\\Cerberus\\reflex\\.venv\\Scripts\\python.exe",
      },
      gate: {
        workspaceActive: true,
        workspaceFilePath: "C:\\Projects\\Cerberus\\cerberus.code-workspace",
        oracleState: "available",
        canBuildOrServe: true,
        folders: [
          {
            folderPath: "C:\\Projects\\Cerberus\\bench",
            folderName: "bench",
            isPython: true,
            source: "explicit",
            environmentLabel: "uv",
            pyreflyTomlPresent: true,
            decision: "ready",
            reason: "Opted in with pyrefly.toml",
          },
          {
            folderPath: "C:\\Projects\\Cerberus\\new-pkg",
            folderName: "new-pkg",
            isPython: true,
            source: "explicit",
            pyreflyTomlPresent: false,
            decision: "not-eligible",
            reason: "Missing pyrefly.toml",
          },
          {
            folderPath: "C:\\Projects\\Cerberus\\scripts",
            folderName: "scripts",
            isPython: undefined,
            source: "omitted",
            pyreflyTomlPresent: false,
            decision: "ignored",
            reason: "Missing explicit isPython: true",
          },
        ],
        readyFolders: [],
      },
    });

    expect(html).toContain("cerberus.code-workspace");
    expect(html).toContain("Available");
    expect(html).toContain("Not Eligible");
    expect(html).toContain("Missing pyrefly.toml");
    expect(html).toContain("Ignored");
    expect(html).toContain("omitted");
    expect(html).toContain("Ready");
    expect(html).toContain("gate-table");
  });
});
