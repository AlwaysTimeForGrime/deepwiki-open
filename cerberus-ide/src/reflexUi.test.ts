import { describe, expect, it } from "vitest";

import {
  GET_REFLEX_STATUS_COMMAND_ID,
  REFLEX_STATUS_MENU_COMMAND_ID,
  SNAPSHOT_EXCLUDE_GLOB,
  SNAPSHOT_INCLUDE_GLOB,
  buildRunningMenuItems,
  buildSnapshotQuickPickItems,
  formatReflexStatusBar,
} from "./reflexUi.js";

describe("reflexUi helpers", () => {
  it("formats stopped, busy, and running status bar states", () => {
    expect(REFLEX_STATUS_MENU_COMMAND_ID).toBe("cerberus.reflexMenu");
    expect(GET_REFLEX_STATUS_COMMAND_ID).toBe("cerberus.getReflexStatus");
    expect(SNAPSHOT_INCLUDE_GLOB).toBe("**/*.rl");
    expect(SNAPSHOT_EXCLUDE_GLOB).toContain(".venv");
    expect(SNAPSHOT_EXCLUDE_GLOB).toContain("node_modules");

    expect(formatReflexStatusBar({ running: false })).toEqual({
      text: "$(graph) Reflex: Off",
      tooltip: "Start Reflex snapshot service or pick a .rl file",
      command: "cerberus.reflexMenu",
    });

    expect(formatReflexStatusBar({ running: false, busy: true })).toEqual({
      text: "$(loading~spin) Reflex: Starting...",
      tooltip: "Starting Reflex snapshot service...",
      command: "cerberus.reflexMenu",
    });

    expect(
      formatReflexStatusBar({
        running: true,
        port: 54321,
        snapshotPath: "C:\\repo\\bench\\laid-out.rl",
      }),
    ).toEqual({
      text: "$(pulse) Reflex :54321",
      tooltip:
        "Reflex service running at http://127.0.0.1:54321 (laid-out.rl) — click for actions",
      command: "cerberus.reflexMenu",
    });
  });

  it("builds sorted workspace .rl quick-pick items followed by Browse fallback", () => {
    const items = buildSnapshotQuickPickItems([
      {
        fsPath: "C:\\repo\\artifacts\\second.rl",
        displayPath: "artifacts/second.rl",
      },
      {
        fsPath: "C:\\repo\\top.rl",
        displayPath: "top.rl",
      },
    ]);

    expect(items).toEqual([
      {
        label: "second.rl",
        description: "artifacts",
        detail: "C:\\repo\\artifacts\\second.rl",
        choice: {
          kind: "snapshot",
          snapshotPath: "C:\\repo\\artifacts\\second.rl",
        },
      },
      {
        label: "top.rl",
        description: "workspace root",
        detail: "C:\\repo\\top.rl",
        choice: {
          kind: "snapshot",
          snapshotPath: "C:\\repo\\top.rl",
        },
      },
      {
        label: "$(tools) Build & Serve Workspace Graph...",
        description: "Index workspace and start Reflex service",
        choice: { kind: "build" },
      },
      {
        label: "$(folder-opened) Browse for .rl snapshot...",
        description: "Open file picker",
        choice: { kind: "browse" },
      },
    ]);
  });

  it("builds running-state action menu items", () => {
    const items = buildRunningMenuItems({
      snapshotPath: "/workspace/sub/laid-out.rl",
      serviceUrl: "http://127.0.0.1:54321",
    });

    expect(items.map((item) => item.action)).toEqual([
      "openViewer",
      "copyServiceUrl",
      "switchSnapshot",
      "stopService",
    ]);
    expect(items[2]?.description).toContain("laid-out.rl");
    expect(items[3]?.description).toBe("http://127.0.0.1:54321");
  });
});
