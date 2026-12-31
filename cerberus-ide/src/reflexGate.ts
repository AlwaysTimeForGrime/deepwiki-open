/** Pure 3-stage Reflex workspace activation evaluator (no vscode imports). */

import * as fs from "node:fs";
import * as path from "node:path";

export type PythonEnvsOracleState =
  "available" | "unavailable" | "initializing";

export type FolderClassificationSource = "explicit" | "detected" | "none";

export type ReflexFolderDecision =
  "ignored" | "not-eligible" | "ready" | "serving";

export interface WorkspaceFolderInput {
  readonly fsPath: string;
  readonly name: string;
}

export interface FolderPythonClassificationInput {
  readonly folderPath: string;
  readonly folderName: string;
  readonly isPython: boolean;
  readonly source: FolderClassificationSource;
  readonly environmentLabel?: string | undefined;
}

export interface ReflexFolderGateResult {
  readonly folderPath: string;
  readonly folderName: string;
  readonly isPython: boolean | undefined;
  readonly source: FolderClassificationSource | "omitted";
  readonly environmentLabel?: string | undefined;
  readonly pyreflyTomlPresent: boolean;
  readonly decision: ReflexFolderDecision;
  readonly reason: string;
}

export interface ReflexWorkspaceGateResult {
  readonly workspaceActive: boolean;
  readonly workspaceFilePath?: string | undefined;
  readonly oracleState: PythonEnvsOracleState;
  readonly folders: readonly ReflexFolderGateResult[];
  readonly readyFolders: readonly ReflexFolderGateResult[];
  readonly canBuildOrServe: boolean;
}

export interface EvaluateReflexWorkspaceOptions {
  readonly workspaceFilePath?: string | undefined;
  readonly workspaceFolders: readonly WorkspaceFolderInput[];
  readonly oracleState: PythonEnvsOracleState;
  readonly classifications: readonly FolderPythonClassificationInput[];
  readonly activeServingFolderPath?: string | undefined;
  readonly hasPyreflyToml?: (folderPath: string) => boolean;
  readonly isWindows?: boolean;
}

export function normalizeGatePath(
  fsPath: string,
  isWindows = process.platform === "win32",
): string {
  const pathOps = isWindows ? path.win32 : path.posix;
  let normalized = pathOps.normalize(fsPath);
  if (isWindows) {
    normalized = normalized.replaceAll("/", "\\");
    if (normalized.length > 3 && normalized.endsWith("\\")) {
      normalized = normalized.slice(0, -1);
    }
    normalized = normalized.toLowerCase();
  } else if (normalized.length > 1 && normalized.endsWith("/")) {
    normalized = normalized.slice(0, -1);
  }
  return normalized;
}

function defaultHasPyreflyToml(folderPath: string): boolean {
  return fs.existsSync(path.join(folderPath, "pyrefly.toml"));
}

/**
 * Evaluates the 3-stage ADR-0019 Reflex gate across all workspace folders:
 *  1. `.code-workspace` file must be open (`workspaceFilePath` defined).
 *  2. `ms-python.vscode-python-envs` must report `isPython === true` and
 *     `source === "explicit"` (fail closed if oracle is unavailable/initializing).
 *  3. `pyrefly.toml` must exist at the folder root (`pyproject.toml` does not qualify).
 */
export function evaluateReflexWorkspace(
  options: EvaluateReflexWorkspaceOptions,
): ReflexWorkspaceGateResult {
  const isWindows = options.isWindows ?? process.platform === "win32";
  const hasPyreflyToml = options.hasPyreflyToml ?? defaultHasPyreflyToml;
  const workspaceFilePath = options.workspaceFilePath?.trim() || undefined;
  const workspaceActive = workspaceFilePath !== undefined;

  const classificationsByPath = new Map<
    string,
    FolderPythonClassificationInput
  >();
  for (const entry of options.classifications) {
    classificationsByPath.set(
      normalizeGatePath(entry.folderPath, isWindows),
      entry,
    );
  }

  const activeKey = options.activeServingFolderPath
    ? normalizeGatePath(options.activeServingFolderPath, isWindows)
    : undefined;

  const folders: ReflexFolderGateResult[] = options.workspaceFolders.map(
    (folder) => {
      const folderKey = normalizeGatePath(folder.fsPath, isWindows);
      const cls = classificationsByPath.get(folderKey);
      const baseMeta = {
        folderPath: folder.fsPath,
        folderName: folder.name,
        isPython: cls?.isPython,
        source: cls?.source ?? ("omitted" as const),
        environmentLabel: cls?.environmentLabel,
      };

      if (!workspaceActive) {
        return {
          ...baseMeta,
          pyreflyTomlPresent: false,
          decision: "ignored",
          reason: "No .code-workspace file open",
        };
      }

      if (options.oracleState === "unavailable") {
        return {
          ...baseMeta,
          pyreflyTomlPresent: false,
          decision: "ignored",
          reason: "ms-python-envs oracle unavailable (failing closed)",
        };
      }

      if (options.oracleState === "initializing") {
        return {
          ...baseMeta,
          pyreflyTomlPresent: false,
          decision: "ignored",
          reason: "ms-python-envs oracle initializing",
        };
      }

      if (!cls || cls.source !== "explicit") {
        return {
          ...baseMeta,
          pyreflyTomlPresent: false,
          decision: "ignored",
          reason: "Missing explicit isPython: true",
        };
      }

      if (!cls.isPython) {
        return {
          ...baseMeta,
          pyreflyTomlPresent: false,
          decision: "ignored",
          reason: "Explicitly marked non-Python (isPython: false)",
        };
      }

      const pyreflyTomlPresent = hasPyreflyToml(folder.fsPath);
      if (!pyreflyTomlPresent) {
        return {
          ...baseMeta,
          pyreflyTomlPresent: false,
          decision: "not-eligible",
          reason: "Missing pyrefly.toml",
        };
      }

      const isServing = activeKey !== undefined && folderKey === activeKey;
      return {
        ...baseMeta,
        pyreflyTomlPresent: true,
        decision: isServing ? "serving" : "ready",
        reason: isServing
          ? "Active Reflex snapshot service"
          : "Opted in with pyrefly.toml",
      };
    },
  );

  const readyFolders = folders.filter(
    (entry) => entry.decision === "ready" || entry.decision === "serving",
  );
  return {
    workspaceActive,
    workspaceFilePath,
    oracleState: options.oracleState,
    folders,
    readyFolders,
    canBuildOrServe:
      workspaceActive &&
      options.oracleState === "available" &&
      readyFolders.length > 0,
  };
}
