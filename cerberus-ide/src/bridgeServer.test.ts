import * as path from "node:path";

import { afterEach, describe, expect, it } from "vitest";

import {
  type BridgeServerHandle,
  GET_BRIDGE_URL_COMMAND_ID,
  startBridgeServer,
} from "./bridgeServer.js";
import { type ResolvedSourceLocation } from "./location.js";
import { type NotebookCellContext } from "./notebookContext.js";

describe("startBridgeServer", () => {
  const handles: BridgeServerHandle[] = [];

  afterEach(async () => {
    while (handles.length > 0) {
      const handle = handles.pop();
      if (handle) {
        await handle.close();
      }
    }
  });

  it("serves /health, dispatches valid /open requests, and rejects invalid/evil requests", async () => {
    expect(GET_BRIDGE_URL_COMMAND_ID).toBe("cerberus.getBridgeUrl");

    const workspaceRoot = path.resolve("C:/Projects/Cerberus");
    const opened: ResolvedSourceLocation[] = [];

    const bridge = await startBridgeServer({
      extensionId: "cerberus.cerberus-ide",
      hostVersion: "1.143.17232",
      getWorkspaceRoots: () => [workspaceRoot],
      onOpenLocation: async (location) => {
        opened.push(location);
        return location;
      },
    });
    handles.push(bridge);

    const health = await fetch(`${bridge.url}/health`);
    expect(health.status).toBe(200);
    expect(await health.json()).toEqual({
      ok: true,
      extensionId: "cerberus.cerberus-ide",
      hostVersion: "1.143.17232",
      port: bridge.port,
    });

    const preflight = await fetch(`${bridge.url}/open`, {
      method: "OPTIONS",
      headers: { Origin: "http://localhost:5199" },
    });
    expect(preflight.status).toBe(204);
    expect(preflight.headers.get("access-control-allow-origin")).toBe(
      "http://localhost:5199",
    );

    const blockedOrigin = await fetch(`${bridge.url}/health`, {
      headers: { Origin: "https://evil.example" },
    });
    expect(blockedOrigin.status).toBe(403);

    const openOk = await fetch(`${bridge.url}/open`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Origin: "http://localhost:5199",
      },
      body: JSON.stringify({
        path: "cerberus-ide/src/status.ts",
        line: 4,
        column: 2,
      }),
    });
    expect(openOk.status).toBe(200);
    const body = (await openOk.json()) as {
      ok: boolean;
      location: ResolvedSourceLocation;
    };
    expect(body.ok).toBe(true);
    expect(body.location.zeroBasedLine).toBe(3);
    expect(body.location.zeroBasedCharacter).toBe(1);
    expect(opened).toHaveLength(1);

    const escapeAttempt = await fetch(`${bridge.url}/open`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: "../../outside.py", line: 1 }),
    });
    expect(escapeAttempt.status).toBe(400);
  });

  it("serves active and inactive notebook context over GET /notebook", async () => {
    let activeCell: NotebookCellContext | undefined;

    const bridge = await startBridgeServer({
      extensionId: "cerberus.cerberus-ide",
      hostVersion: "1.143.17232",
      getWorkspaceRoots: () => [path.resolve("C:/Projects/Cerberus")],
      onOpenLocation: async (location) => location,
      onGetNotebookContext: () => activeCell,
    });
    handles.push(bridge);

    const idle = await fetch(`${bridge.url}/notebook`, {
      headers: { Origin: "http://127.0.0.1:5199" },
    });
    expect(idle.status).toBe(200);
    expect(idle.headers.get("access-control-allow-origin")).toBe(
      "http://127.0.0.1:5199",
    );
    expect(await idle.json()).toEqual({
      ok: true,
      active: false,
      context: null,
    });

    activeCell = {
      notebookUri: "file:///train.ipynb",
      cellUri: "vscode-notebook-cell:///train.ipynb#W1sZmlsZQ==",
      cellIndex: 1,
      kind: "code",
      languageId: "python",
      source: "loss = model(x)\n",
      error: { name: "RuntimeError", message: "CUDA OOM", stack: ["line 1"] },
      textOutputs: ["step 1"],
    };

    const busy = await fetch(`${bridge.url}/notebook`);
    expect(busy.status).toBe(200);
    expect(await busy.json()).toEqual({
      ok: true,
      active: true,
      context: activeCell,
    });
  });
});
