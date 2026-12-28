/** Interactive dev launcher: ensures reflex-web Vite (:5199) and boots VSCodium with the extension. */

import { type ChildProcess, spawn, spawnSync } from "node:child_process";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

import { findVSCodiumExecutable } from "./integration/vscodium.js";

export const DEFAULT_VIEWER_URL = "http://127.0.0.1:5199";

export interface BuildDevLaunchOptions {
  readonly extensionDir: string;
  readonly tempDir?: string | undefined;
  readonly workspaceArg?: string | undefined;
  readonly cwd?: string | undefined;
  readonly viewerUrl?: string | undefined;
}

export interface DevLaunchConfig {
  readonly extensionDir: string;
  readonly reflexWebDir: string;
  readonly workspacePath: string;
  readonly userDataDir: string;
  readonly viewerUrl: string;
  readonly viewerArgs: readonly string[];
  readonly vscodiumArgs: readonly string[];
}

export function buildDevLaunchConfig(
  options: BuildDevLaunchOptions,
): DevLaunchConfig {
  const extensionDir = path.resolve(options.extensionDir);
  const repoRoot = path.resolve(extensionDir, "..");
  const reflexWebDir = path.join(repoRoot, "reflex-web");
  const workspacePath = options.workspaceArg?.trim()
    ? path.resolve(options.cwd ?? repoRoot, options.workspaceArg.trim())
    : repoRoot;
  const userDataDir = path.join(
    options.tempDir ?? os.tmpdir(),
    "cerberus-ide-dev-profile",
  );
  const viewerUrl = options.viewerUrl?.trim() || DEFAULT_VIEWER_URL;
  const host = new URL(viewerUrl).hostname;

  return {
    extensionDir,
    reflexWebDir,
    workspacePath,
    userDataDir,
    viewerUrl,
    viewerArgs: ["run", "dev", "--", "--host", host],
    vscodiumArgs: [
      workspacePath,
      "--new-window",
      "--skip-welcome",
      "--skip-release-notes",
      `--extensionDevelopmentPath=${extensionDir}`,
      `--user-data-dir=${userDataDir}`,
    ],
  };
}

export async function probeUrl(url: string, timeoutMs = 750): Promise<boolean> {
  try {
    const response = await fetch(url, {
      signal: AbortSignal.timeout(timeoutMs),
    });
    return response.status < 500;
  } catch {
    return false;
  }
}

async function findRunningLoopbackViewer(
  viewerUrl: string,
): Promise<string | undefined> {
  if (await probeUrl(viewerUrl)) {
    return viewerUrl;
  }
  const parsed = new URL(viewerUrl);
  const altHost = parsed.hostname === "127.0.0.1" ? "localhost" : "127.0.0.1";
  const altUrl = `${parsed.protocol}//${altHost}${parsed.port ? `:${parsed.port}` : ""}`;
  return (await probeUrl(altUrl)) ? altUrl : undefined;
}

async function waitForViewer(
  url: string,
  child: ChildProcess,
  timeoutMs = 20_000,
): Promise<void> {
  let earlyExit: string | null = null;
  child.once("close", (code) => {
    earlyExit = `reflex-web exited (${String(code)}) before listening at ${url}`;
  });
  const deadline = Date.now() + timeoutMs;
  while (Date.now() < deadline) {
    if (earlyExit) {
      throw new Error(earlyExit);
    }
    if (await probeUrl(url, 750)) {
      return;
    }
    await new Promise((resolve) => setTimeout(resolve, 250));
  }
  throw new Error(`reflex-web viewer did not become ready at ${url}`);
}

function stopProcessTree(child: ChildProcess): void {
  if (child.killed || child.pid === undefined) {
    return;
  }
  if (process.platform === "win32") {
    spawnSync("taskkill", ["/pid", String(child.pid), "/T", "/F"], {
      stdio: "ignore",
    });
    return;
  }
  child.kill();
}

export async function launchDevEnvironment(options: {
  readonly extensionDir: string;
  readonly workspaceArg?: string | undefined;
}): Promise<number> {
  const cfg = buildDevLaunchConfig({
    extensionDir: options.extensionDir,
    workspaceArg: options.workspaceArg,
    cwd: process.cwd(),
  });

  const repoRoot = path.resolve(options.extensionDir, "..");
  const vscodiumExe = findVSCodiumExecutable({
    preferredRoots: [repoRoot],
  });
  if (!vscodiumExe) {
    throw new Error(
      "Could not locate Cerberus/VSCodium executable (set CERBERUS_EXECUTABLE_PATH or build .vscodium).",
    );
  }

  fs.mkdirSync(cfg.userDataDir, { recursive: true });

  let viewerChild: ChildProcess | null = null;
  let activeViewerUrl = await findRunningLoopbackViewer(cfg.viewerUrl);
  if (!activeViewerUrl) {
    console.log(
      `[cerberus-ide:dev] Starting reflex-web at ${cfg.viewerUrl}...`,
    );
    const npmCmd = process.platform === "win32" ? "npm.cmd" : "npm";
    viewerChild = spawn(npmCmd, [...cfg.viewerArgs], {
      cwd: cfg.reflexWebDir,
      stdio: ["ignore", "pipe", "pipe"],
      shell: process.platform === "win32",
      env: { ...process.env, MIMALLOC_VERBOSE: "0" },
    });
    viewerChild.stdout?.on("data", (chunk: Buffer) => {
      process.stdout.write(`[reflex-web] ${chunk.toString("utf-8")}`);
    });
    viewerChild.stderr?.on("data", (chunk: Buffer) => {
      process.stderr.write(`[reflex-web] ${chunk.toString("utf-8")}`);
    });
    try {
      await waitForViewer(cfg.viewerUrl, viewerChild);
    } catch (error) {
      stopProcessTree(viewerChild);
      throw error;
    }
    activeViewerUrl = cfg.viewerUrl;
  } else {
    console.log(
      `[cerberus-ide:dev] Reusing running viewer at ${activeViewerUrl}.`,
    );
  }

  console.log(
    `[cerberus-ide:dev] Launching Cerberus (${vscodiumExe}) on ${cfg.workspacePath}...`,
  );
  const ideChild = spawn(vscodiumExe, [...cfg.vscodiumArgs], {
    stdio: "inherit",
    env: {
      ...process.env,
      MIMALLOC_VERBOSE: "0",
      CERBERUS_VIEWER_URL: activeViewerUrl,
    },
  });

  const cleanupViewer = () => {
    if (viewerChild) {
      stopProcessTree(viewerChild);
      viewerChild = null;
    }
  };
  const onSignal = () => {
    if (!ideChild.killed) {
      ideChild.kill();
    }
    cleanupViewer();
  };
  process.once("SIGINT", onSignal);
  process.once("SIGTERM", onSignal);

  try {
    return await new Promise<number>((resolve, reject) => {
      ideChild.once("error", reject);
      ideChild.once("close", (code) => resolve(code ?? 0));
    });
  } finally {
    process.removeListener("SIGINT", onSignal);
    process.removeListener("SIGTERM", onSignal);
    cleanupViewer();
  }
}
