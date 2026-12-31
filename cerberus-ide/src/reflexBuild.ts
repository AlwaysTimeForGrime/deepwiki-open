/** Pure Node runner for ``reflex.cli.{build,layout}`` snapshot pipelines. */

import { type ChildProcess, spawn } from "node:child_process";
import { createHash } from "node:crypto";
import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

export const BUILD_AND_SERVE_GRAPH_COMMAND_ID = "cerberus.buildAndServeGraph";

export type ReflexBuildStage = "build" | "layout";

export interface SnapshotPaths {
  readonly baseSnapshotPath: string;
  readonly targetSnapshotPath: string;
}

export interface BuildStageArgOptions {
  readonly workspaceRoot: string;
  readonly baseSnapshotPath: string;
  readonly targetSnapshotPath: string;
  readonly lspScriptPath?: string | undefined;
  readonly budget?: number | undefined;
}

export interface BuildReflexGraphOptions {
  readonly workspaceRoot: string;
  readonly pythonPath: string;
  readonly cwd?: string | undefined;
  readonly baseSnapshotPath?: string | undefined;
  readonly targetSnapshotPath?: string | undefined;
  readonly lspScriptPath?: string | undefined;
  readonly budget?: number | undefined;
  readonly env?: Readonly<Record<string, string | undefined>> | undefined;
  readonly buildCommandArgs?: readonly string[] | undefined;
  readonly layoutCommandArgs?: readonly string[] | undefined;
  readonly onStage?: ((stage: ReflexBuildStage) => void) | undefined;
  readonly onLog?: ((line: string) => void) | undefined;
  readonly signal?: AbortSignal | undefined;
}

export interface ResolveCerberusDataDirOptions {
  readonly env?: Readonly<Record<string, string | undefined>> | undefined;
  readonly platform?: NodeJS.Platform | undefined;
  readonly homedir?: string | undefined;
}

export function resolveCerberusDataDir(
  options: ResolveCerberusDataDirOptions = {},
): string {
  const env = options.env ?? process.env;
  const platform = options.platform ?? process.platform;
  const override = env["CERBERUS_DATA_DIR"]?.trim();
  if (override) {
    return override;
  }
  const home = options.homedir ?? os.homedir();
  if (platform === "win32") {
    const localAppData = env["LOCALAPPDATA"]?.trim();
    return path.win32.join(
      localAppData || path.win32.join(home, "AppData", "Local"),
      "Cerberus",
    );
  }
  if (platform === "darwin") {
    return path.posix.join(home, "Library", "Application Support", "Cerberus");
  }
  const xdgDataHome = env["XDG_DATA_HOME"]?.trim();
  return path.posix.join(
    xdgDataHome || path.posix.join(home, ".local", "share"),
    "cerberus",
  );
}

export function workspaceCacheKey(
  workspaceRoot: string,
  platform: NodeJS.Platform = process.platform,
): string {
  const isWindows = platform === "win32";
  const pathOps = isWindows ? path.win32 : path.posix;
  let normalized = pathOps.normalize(workspaceRoot);
  if (isWindows) {
    normalized = normalized.replaceAll("/", "\\");
    if (normalized.length > 3 && normalized.endsWith("\\")) {
      normalized = normalized.slice(0, -1);
    }
    normalized = normalized.toLowerCase();
  } else if (normalized.length > 1 && normalized.endsWith("/")) {
    normalized = normalized.slice(0, -1);
  }
  const rawName = pathOps.basename(normalized) || "workspace";
  const slug =
    rawName
      .toLowerCase()
      .replace(/[^a-z0-9._-]+/g, "-")
      .replace(/^-+|-+$/g, "") || "workspace";
  const digest = createHash("sha256")
    .update(normalized)
    .digest("hex")
    .slice(0, 12);
  return `${slug}-${digest}`;
}

export function defaultSnapshotPaths(
  workspaceRoot: string,
  options: ResolveCerberusDataDirOptions = {},
): SnapshotPaths {
  const platform = options.platform ?? process.platform;
  const pathOps = platform === "win32" ? path.win32 : path.posix;
  const artifactsDir = pathOps.join(
    resolveCerberusDataDir(options),
    "reflex",
    workspaceCacheKey(workspaceRoot, platform),
  );
  return {
    baseSnapshotPath: pathOps.join(artifactsDir, "reflex-base.rl"),
    targetSnapshotPath: pathOps.join(artifactsDir, "reflex-layout.rl"),
  };
}

export function buildGraphStageArgs(
  stage: ReflexBuildStage,
  options: BuildStageArgOptions,
): string[] {
  if (stage === "build") {
    const args = [
      "-m",
      "reflex.cli.build",
      "--root",
      options.workspaceRoot,
      "--target",
      options.baseSnapshotPath,
    ];
    if (options.lspScriptPath?.trim()) {
      args.push("--lsp-script", options.lspScriptPath.trim());
    }
    if (options.budget !== undefined) {
      args.push("--budget", String(options.budget));
    }
    return args;
  }
  return [
    "-m",
    "reflex.cli.layout",
    "--base",
    options.baseSnapshotPath,
    "--target",
    options.targetSnapshotPath,
  ];
}

function forwardLines(
  chunk: Buffer,
  remainder: { value: string },
  onLine: ((line: string) => void) | undefined,
): void {
  if (!onLine) {
    return;
  }
  remainder.value += chunk.toString("utf-8");
  const lines = remainder.value.split(/\r?\n/);
  remainder.value = lines.pop() ?? "";
  for (const line of lines) {
    if (line.trim().length > 0) {
      onLine(line);
    }
  }
}

async function runBuildStage(options: {
  readonly stage: ReflexBuildStage;
  readonly pythonPath: string;
  readonly args: readonly string[];
  readonly cwd?: string | undefined;
  readonly env?: Readonly<Record<string, string | undefined>> | undefined;
  readonly onLog?: ((line: string) => void) | undefined;
  readonly signal?: AbortSignal | undefined;
}): Promise<void> {
  if (options.signal?.aborted) {
    throw new Error(`Reflex ${options.stage} stage cancelled`);
  }

  const env: NodeJS.ProcessEnv = {
    ...(options.env ?? process.env),
    MIMALLOC_VERBOSE: "0",
  };
  const child: ChildProcess = spawn(options.pythonPath, [...options.args], {
    cwd: options.cwd,
    env,
    stdio: ["ignore", "pipe", "pipe"],
  });

  await new Promise<void>((resolve, reject) => {
    let settled = false;
    let stderrTail = "";
    const stdoutRemainder = { value: "" };
    const stderrRemainder = { value: "" };

    const cleanup = () => {
      options.signal?.removeEventListener("abort", onAbort);
    };

    const fail = (err: Error) => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(err);
    };

    const onAbort = () => {
      child.kill();
      fail(new Error(`Reflex ${options.stage} stage cancelled`));
    };

    options.signal?.addEventListener("abort", onAbort, { once: true });

    child.stdout?.on("data", (chunk: Buffer) => {
      forwardLines(chunk, stdoutRemainder, options.onLog);
    });
    child.stderr?.on("data", (chunk: Buffer) => {
      stderrTail = (stderrTail + chunk.toString("utf-8")).slice(-2000);
      forwardLines(chunk, stderrRemainder, options.onLog);
    });

    child.once("error", (err) => fail(err));
    child.once("close", (code) => {
      if (stdoutRemainder.value.trim().length > 0) {
        options.onLog?.(stdoutRemainder.value);
      }
      if (stderrRemainder.value.trim().length > 0) {
        options.onLog?.(stderrRemainder.value);
      }
      if (settled) return;
      if (code === 0) {
        settled = true;
        cleanup();
        resolve();
        return;
      }
      fail(
        new Error(
          `Reflex ${options.stage} stage exited (${String(code)}): ${stderrTail.trim()}`,
        ),
      );
    });
  });
}

export async function buildReflexGraph(
  options: BuildReflexGraphOptions,
): Promise<SnapshotPaths> {
  const defaults = defaultSnapshotPaths(options.workspaceRoot, {
    env: options.env,
  });
  const baseSnapshotPath =
    options.baseSnapshotPath ?? defaults.baseSnapshotPath;
  const targetSnapshotPath =
    options.targetSnapshotPath ?? defaults.targetSnapshotPath;

  fs.mkdirSync(path.dirname(baseSnapshotPath), { recursive: true });
  fs.mkdirSync(path.dirname(targetSnapshotPath), { recursive: true });

  const stageArgsInput: BuildStageArgOptions = {
    workspaceRoot: options.workspaceRoot,
    baseSnapshotPath,
    targetSnapshotPath,
    lspScriptPath: options.lspScriptPath,
    budget: options.budget,
  };

  options.onStage?.("build");
  await runBuildStage({
    stage: "build",
    pythonPath: options.pythonPath,
    args:
      options.buildCommandArgs ?? buildGraphStageArgs("build", stageArgsInput),
    cwd: options.cwd,
    env: options.env,
    onLog: options.onLog,
    signal: options.signal,
  });

  options.onStage?.("layout");
  await runBuildStage({
    stage: "layout",
    pythonPath: options.pythonPath,
    args:
      options.layoutCommandArgs ??
      buildGraphStageArgs("layout", stageArgsInput),
    cwd: options.cwd,
    env: options.env,
    onLog: options.onLog,
    signal: options.signal,
  });

  return { baseSnapshotPath, targetSnapshotPath };
}
