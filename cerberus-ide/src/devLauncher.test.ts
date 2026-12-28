import * as http from "node:http";
import * as path from "node:path";

import { afterEach, describe, expect, it } from "vitest";

import {
  DEFAULT_VIEWER_URL,
  buildDevLaunchConfig,
  probeUrl,
} from "./devLauncher.js";

describe("devLauncher helpers", () => {
  const servers: http.Server[] = [];

  afterEach(async () => {
    while (servers.length > 0) {
      const server = servers.pop();
      if (server) {
        server.closeAllConnections();
        await new Promise<void>((resolve) => server.close(() => resolve()));
      }
    }
  });

  it("builds isolated VSCodium dev launch configuration", () => {
    const extensionDir = path.resolve("C:/Projects/Cerberus/cerberus-ide");
    const defaultCfg = buildDevLaunchConfig({
      extensionDir,
      tempDir: path.resolve("C:/Temp"),
    });

    expect(defaultCfg.viewerUrl).toBe(DEFAULT_VIEWER_URL);
    expect(defaultCfg.viewerArgs).toEqual([
      "run",
      "dev",
      "--",
      "--host",
      "127.0.0.1",
    ]);
    expect(defaultCfg.reflexWebDir).toBe(
      path.resolve(extensionDir, "..", "reflex-web"),
    );
    expect(defaultCfg.workspacePath).toBe(path.resolve(extensionDir, ".."));
    expect(defaultCfg.vscodiumArgs).toContain(
      `--extensionDevelopmentPath=${extensionDir}`,
    );
    expect(defaultCfg.vscodiumArgs).toContain("--new-window");
    expect(defaultCfg.vscodiumArgs).toContain(
      `--user-data-dir=${path.join(path.resolve("C:/Temp"), "cerberus-ide-dev-profile")}`,
    );

    const customCfg = buildDevLaunchConfig({
      extensionDir,
      tempDir: path.resolve("C:/Temp"),
      workspaceArg: "bench",
      cwd: path.resolve("C:/Projects/Cerberus"),
    });
    expect(customCfg.workspacePath).toBe(
      path.resolve("C:/Projects/Cerberus", "bench"),
    );
  });

  it("probes whether the loopback viewer server is already reachable", async () => {
    const server = http.createServer((_req, res) => {
      res.statusCode = 200;
      res.end("ok");
    });
    servers.push(server);
    await new Promise<void>((resolve) =>
      server.listen(0, "127.0.0.1", () => resolve()),
    );
    const addr = server.address();
    if (typeof addr !== "object" || addr === null) {
      throw new Error("expected bound port");
    }

    const liveUrl = `http://127.0.0.1:${addr.port}`;
    expect(await probeUrl(liveUrl, 1000)).toBe(true);

    server.closeAllConnections();
    await new Promise<void>((resolve) => server.close(() => resolve()));
    expect(await probeUrl(liveUrl, 300)).toBe(false);
  });
});
