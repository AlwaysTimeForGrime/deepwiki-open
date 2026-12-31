/** Pure Node process supervisor & URL helpers for ``reflex.cli.service``. */

import { type ChildProcess, spawn } from "node:child_process";
import * as fs from "node:fs";
import * as path from "node:path";

export const START_REFLEX_SERVICE_COMMAND_ID = "cerberus.startReflexService";
export const STOP_REFLEX_SERVICE_COMMAND_ID = "cerberus.stopReflexService";

const BANNER_RE = /Reflex service at (http:\/\/127\.0\.0\.1:(\d+))/;
const DEFAULT_VIEWER_URL = "http://127.0.0.1:5199";

export interface ResolveBenchPythonOptions {
  readonly workspaceRoots?: readonly string[];
  readonly extensionPath?: string | undefined;
  readonly configuredPythonPath?: string | undefined;
  readonly env?: Readonly<Record<string, string | undefined>>;
  readonly platform?: NodeJS.Platform;
  readonly exists?: (candidate: string) => boolean;
}

export interface BenchRuntimePaths {
  readonly pythonPath: string;
  readonly benchRoot: string;
}

export interface BuildViewerUrlOptions {
  readonly viewerBaseUrl?: string | undefined;
  readonly ideBridgeUrl?: string | undefined;
  readonly serviceUrl?: string | undefined;
}

export interface StartReflexServiceOptions {
  readonly snapshotPath: string;
  readonly pythonPath: string;
  readonly cwd?: string | undefined;
  readonly port?: number | undefined;
  readonly startupTimeoutMs?: number | undefined;
  readonly env?: Readonly<Record<string, string | undefined>>;
  readonly commandArgs?: readonly string[];
}

export interface ReflexServiceHandle {
  readonly port: number;
  readonly url: string;
  readonly snapshotPath: string;
  readonly running: boolean;
  stop(): Promise<void>;
}

function inferExplicitBenchRuntime(
  rawOverride: string | undefined,
  workspaceRoots: readonly string[],
  pathOps: path.PlatformPath,
  exists: (candidate: string) => boolean,
): BenchRuntimePaths | undefined {
  const trimmed = rawOverride?.trim();
  if (!trimmed) {
    return undefined;
  }
  const candidates = pathOps.isAbsolute(trimmed)
    ? [trimmed]
    : workspaceRoots.length > 0
      ? workspaceRoots.map((root) => pathOps.resolve(root, trimmed))
      : [pathOps.resolve(trimmed)];
  for (const candidate of candidates) {
    if (exists(candidate)) {
      return {
        pythonPath: candidate,
        benchRoot: pathOps.resolve(pathOps.dirname(candidate), "..", ".."),
      };
    }
  }
  return undefined;
}

/**
 * Resolves the Reflex **host runtime** Python executable used to spawn
 * `python -m reflex.cli.{build,layout,service}` (preferring `reflex/.venv`).
 * Target workspace project environments come from `ms-python.vscode-python-envs`.
 */
export function resolveReflexHostPython(
  options: ResolveBenchPythonOptions = {},
): BenchRuntimePaths | undefined {
  return resolveBenchPython(options);
}

export function resolveBenchPython(
  options: ResolveBenchPythonOptions = {},
): BenchRuntimePaths | undefined {
  const env = options.env ?? process.env;
  const platform = options.platform ?? process.platform;
  const exists = options.exists ?? fs.existsSync;
  const pathOps = platform === "win32" ? path.win32 : path.posix;
  const workspaceRoots = options.workspaceRoots ?? [];
  const venvRelParts =
    platform === "win32"
      ? [".venv", "Scripts", "python.exe"]
      : [".venv", "bin", "python"];

  const fromConfig = inferExplicitBenchRuntime(
    options.configuredPythonPath,
    workspaceRoots,
    pathOps,
    exists,
  );
  if (fromConfig) {
    return fromConfig;
  }

  const fromEnv = inferExplicitBenchRuntime(
    env["CERBERUS_BENCH_PYTHON"],
    workspaceRoots,
    pathOps,
    exists,
  );
  if (fromEnv) {
    return fromEnv;
  }

  const reflexCandidates: string[] = [];
  const benchCandidates: string[] = [];
  const otherCandidates: string[] = [];
  for (const root of workspaceRoots) {
    const base = pathOps.basename(root).toLowerCase();
    reflexCandidates.push(pathOps.join(root, "reflex"));
    if (base === "reflex") {
      reflexCandidates.push(root);
    }
    benchCandidates.push(pathOps.join(root, "bench"));
    if (base === "bench") {
      benchCandidates.push(root);
    } else if (base !== "reflex") {
      otherCandidates.push(root);
    }
  }
  if (options.extensionPath) {
    reflexCandidates.push(
      pathOps.resolve(options.extensionPath, "..", "reflex"),
    );
    benchCandidates.push(pathOps.resolve(options.extensionPath, "..", "bench"));
  }
  const candidateBenchRoots = [
    ...reflexCandidates,
    ...benchCandidates,
    ...otherCandidates,
  ];

  for (const benchRoot of candidateBenchRoots) {
    const candidate = pathOps.join(benchRoot, ...venvRelParts);
    if (exists(candidate)) {
      return { pythonPath: candidate, benchRoot };
    }
  }
  return undefined;
}

export function resolveViewerBaseUrl(
  options: {
    readonly configuredViewerUrl?: string | undefined;
    readonly env?: Readonly<Record<string, string | undefined>>;
  } = {},
): string {
  const configured = options.configuredViewerUrl?.trim();
  const fromEnv = (options.env ?? process.env)["CERBERUS_VIEWER_URL"]?.trim();
  if (configured && configured !== DEFAULT_VIEWER_URL) {
    return configured;
  }
  return fromEnv || configured || DEFAULT_VIEWER_URL;
}

export function buildViewerUrl(options: BuildViewerUrlOptions = {}): string {
  const rawBase = options.viewerBaseUrl?.trim() || DEFAULT_VIEWER_URL;
  const parsed = new URL(rawBase);
  if (options.ideBridgeUrl?.trim()) {
    parsed.searchParams.set("ideBridge", options.ideBridgeUrl.trim());
  }
  if (options.serviceUrl?.trim()) {
    parsed.searchParams.set("svc", options.serviceUrl.trim());
  }
  return parsed.toString();
}

export async function startReflexService(
  options: StartReflexServiceOptions,
): Promise<ReflexServiceHandle> {
  const port = options.port ?? 0;
  if (!Number.isInteger(port) || port < 0 || port > 65535) {
    throw new Error(
      `port must be an integer between 0 and 65535 (got ${port})`,
    );
  }
  if (!options.snapshotPath.trim()) {
    throw new Error("snapshotPath must be non-empty");
  }
  const startupTimeoutMs = options.startupTimeoutMs ?? 15_000;
  const args = options.commandArgs
    ? [...options.commandArgs]
    : [
        "-m",
        "reflex.cli.service",
        "--snapshot",
        options.snapshotPath,
        "--port",
        String(port),
      ];

  const env: NodeJS.ProcessEnv = {
    ...(options.env ?? process.env),
    MIMALLOC_VERBOSE: "0",
  };
  const child: ChildProcess = spawn(options.pythonPath, args, {
    cwd: options.cwd,
    env,
    stdio: ["ignore", "pipe", "pipe"],
  });

  let exited = false;
  let exitCode: number | null = null;
  let stderrTail = "";
  let stdoutBuffer = "";

  const exitPromise = new Promise<void>((resolve) => {
    child.once("close", (code) => {
      exited = true;
      exitCode = code;
      resolve();
    });
  });

  child.stderr?.on("data", (chunk: Buffer) => {
    stderrTail = (stderrTail + chunk.toString("utf-8")).slice(-2000);
  });

  const banner = await new Promise<{ url: string; port: number }>(
    (resolve, reject) => {
      let settled = false;

      const finishError = (err: Error) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        if (!exited) {
          child.kill();
        }
        reject(err);
      };

      const timer = setTimeout(() => {
        finishError(
          new Error(
            `reflex service did not emit banner within ${startupTimeoutMs}ms: ${stderrTail}`,
          ),
        );
      }, startupTimeoutMs);

      child.once("error", (err) => finishError(err));
      child.once("close", (code) => {
        finishError(
          new Error(
            `reflex service exited (${String(code)}) before ready: ${stderrTail.trim()}`,
          ),
        );
      });

      child.stdout?.on("data", (chunk: Buffer) => {
        stdoutBuffer += chunk.toString("utf-8");
        const lines = stdoutBuffer.split(/\r?\n/);
        stdoutBuffer = lines.pop() ?? "";
        for (const line of lines) {
          const match = BANNER_RE.exec(line);
          if (match?.[1] && match[2]) {
            settled = true;
            clearTimeout(timer);
            resolve({ url: match[1], port: Number.parseInt(match[2], 10) });
            return;
          }
        }
      });
    },
  );

  return {
    port: banner.port,
    url: banner.url,
    snapshotPath: options.snapshotPath,
    get running(): boolean {
      return !exited && exitCode === null;
    },
    async stop(): Promise<void> {
      if (exited) {
        return;
      }
      child.kill();
      await Promise.race([
        exitPromise,
        new Promise<void>((resolve) => {
          setTimeout(() => {
            if (!exited) {
              child.kill("SIGKILL");
            }
            resolve();
          }, 3000);
        }),
      ]);
    },
  };
}
