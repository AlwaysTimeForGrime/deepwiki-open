import * as path from "node:path";

import { afterEach, describe, expect, it } from "vitest";

import {
  type ReflexServiceHandle,
  START_REFLEX_SERVICE_COMMAND_ID,
  STOP_REFLEX_SERVICE_COMMAND_ID,
  buildViewerUrl,
  resolveBenchPython,
  resolveViewerBaseUrl,
  startReflexService,
} from "./reflexService.js";

describe("reflexService helpers", () => {
  const handles: ReflexServiceHandle[] = [];

  afterEach(async () => {
    while (handles.length > 0) {
      const handle = handles.pop();
      if (handle) {
        await handle.stop();
      }
    }
  });

  it("resolves bench python and formats viewer URLs cleanly", () => {
    expect(START_REFLEX_SERVICE_COMMAND_ID).toBe("cerberus.startReflexService");
    expect(STOP_REFLEX_SERVICE_COMMAND_ID).toBe("cerberus.stopReflexService");

    const winExpected = path.win32.join(
      "C:\\repo\\bench",
      ".venv",
      "Scripts",
      "python.exe",
    );
    const found = resolveBenchPython({
      workspaceRoots: ["C:\\repo"],
      platform: "win32",
      env: {},
      exists: (candidate) => candidate === winExpected,
    });
    expect(found).toEqual({
      pythonPath: winExpected,
      benchRoot: "C:\\repo\\bench",
    });

    expect(
      resolveViewerBaseUrl({
        configuredViewerUrl: "http://127.0.0.1:5199",
        env: { CERBERUS_VIEWER_URL: "http://localhost:5199" },
      }),
    ).toBe("http://localhost:5199");
    expect(
      resolveViewerBaseUrl({
        configuredViewerUrl: "http://127.0.0.1:4173",
        env: { CERBERUS_VIEWER_URL: "http://localhost:5199" },
      }),
    ).toBe("http://127.0.0.1:4173");

    expect(
      buildViewerUrl({
        ideBridgeUrl: "http://127.0.0.1:54321",
        serviceUrl: "http://127.0.0.1:55123",
      }),
    ).toBe(
      "http://127.0.0.1:5199/?ideBridge=http%3A%2F%2F127.0.0.1%3A54321&svc=http%3A%2F%2F127.0.0.1%3A55123",
    );

    const customPython = path.win32.join(
      "C:\\custom\\venv",
      "Scripts",
      "python.exe",
    );
    expect(
      resolveBenchPython({
        workspaceRoots: ["C:\\repo"],
        platform: "win32",
        configuredPythonPath: customPython,
        env: {},
        exists: (candidate) =>
          candidate === customPython || candidate === winExpected,
      }),
    ).toEqual({
      pythonPath: customPython,
      benchRoot: "C:\\custom",
    });

    const relPython = path.win32.join(
      "C:\\repo",
      "bench-alt",
      ".venv",
      "Scripts",
      "python.exe",
    );
    expect(
      resolveBenchPython({
        workspaceRoots: ["C:\\repo"],
        platform: "win32",
        configuredPythonPath: "bench-alt\\.venv\\Scripts\\python.exe",
        env: {},
        exists: (candidate) => candidate === relPython,
      }),
    ).toEqual({
      pythonPath: relPython,
      benchRoot: "C:\\repo\\bench-alt",
    });

    const benchVenv = path.win32.join(
      "C:\\repo\\bench",
      ".venv",
      "Scripts",
      "python.exe",
    );
    const reflexVenv = path.win32.join(
      "C:\\repo\\reflex",
      ".venv",
      "Scripts",
      "python.exe",
    );
    expect(
      resolveBenchPython({
        workspaceRoots: ["C:\\repo\\bench", "C:\\repo\\reflex"],
        platform: "win32",
        env: {},
        exists: (candidate) =>
          candidate === benchVenv || candidate === reflexVenv,
      }),
    ).toEqual({
      pythonPath: reflexVenv,
      benchRoot: "C:\\repo\\reflex",
    });
  });

  it("captures service banner port and stops cleanly, surfacing early failures and timeouts", async () => {
    const serverScript = [
      "const http = require('node:http');",
      "const s = http.createServer((_req, res) => { res.end('ok'); });",
      "s.listen(0, '127.0.0.1', () => {",
      "  console.log('Reflex service at http://127.0.0.1:' + s.address().port);",
      "});",
      "process.on('SIGTERM', () => s.close(() => process.exit(0)));",
    ].join("\n");

    const handle = await startReflexService({
      snapshotPath: "demo.rl",
      pythonPath: process.execPath,
      commandArgs: ["-e", serverScript],
      startupTimeoutMs: 5000,
    });
    handles.push(handle);

    expect(handle.running).toBe(true);
    expect(handle.port).toBeGreaterThan(0);
    expect(handle.url).toBe(`http://127.0.0.1:${handle.port}`);

    await handle.stop();
    expect(handle.running).toBe(false);

    await expect(
      startReflexService({
        snapshotPath: "demo.rl",
        pythonPath: process.execPath,
        commandArgs: [
          "-e",
          "console.error('bad-rl-sentinel'); process.exit(2);",
        ],
        startupTimeoutMs: 5000,
      }),
    ).rejects.toThrow(/exited \(2\) before ready:.*bad-rl-sentinel/);

    await expect(
      startReflexService({
        snapshotPath: "demo.rl",
        pythonPath: process.execPath,
        commandArgs: ["-e", "setTimeout(() => {}, 5000);"],
        startupTimeoutMs: 150,
      }),
    ).rejects.toThrow(/did not emit banner within 150ms/);
  });
});
