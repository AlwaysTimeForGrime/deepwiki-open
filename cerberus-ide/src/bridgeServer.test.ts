import * as path from "node:path";

import { afterEach, describe, expect, it } from "vitest";

import {
  type BridgeServerHandle,
  GET_BRIDGE_URL_COMMAND_ID,
  startBridgeServer,
} from "./bridgeServer.js";
import { type ResolvedSourceLocation } from "./location.js";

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
});
