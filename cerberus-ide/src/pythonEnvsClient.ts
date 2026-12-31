/** Fail-closed adapter over the forked ms-python.vscode-python-envs API (ADR-0020). */

import * as vscode from "vscode";

import {
  type FolderClassificationSource,
  type FolderPythonClassificationInput,
  type PythonEnvsOracleState,
  normalizeGatePath,
} from "./reflexGate.js";

const PYTHON_ENVS_EXTENSION_ID = "ms-python.vscode-python-envs";

interface RawFolderClassification {
  readonly folderUri: vscode.Uri;
  readonly folderName: string;
  readonly isPython: boolean;
  readonly source: FolderClassificationSource;
}

interface RawPythonEnvironment {
  readonly name?: string;
  readonly displayName?: string;
  readonly shortDisplayName?: string;
  readonly version?: string;
}

interface RawPythonEnvsApi {
  readonly getFolderClassifications?: () => readonly RawFolderClassification[];
  readonly onDidChangeFolderClassifications?: vscode.Event<
    readonly RawFolderClassification[]
  >;
  readonly getEnvironment?: (
    scope: vscode.Uri,
  ) => Promise<RawPythonEnvironment | undefined>;
  readonly onDidChangeEnvironment?: vscode.Event<unknown>;
}

export interface PythonEnvsSnapshot {
  readonly state: PythonEnvsOracleState;
  readonly classifications: readonly FolderPythonClassificationInput[];
}

export interface PythonEnvsClient extends vscode.Disposable {
  read(): PythonEnvsSnapshot;
  readonly onDidChange: vscode.Event<void>;
}

function formatEnvironmentLabel(
  env: RawPythonEnvironment | undefined,
): string | undefined {
  if (!env) {
    return undefined;
  }
  const label =
    env.shortDisplayName?.trim() ||
    env.displayName?.trim() ||
    env.name?.trim() ||
    (env.version?.trim() ? `Python ${env.version.trim()}` : "");
  return label || undefined;
}

function toInput(
  raw: RawFolderClassification,
  environmentLabel: string | undefined,
): FolderPythonClassificationInput {
  return {
    folderPath: raw.folderUri.fsPath,
    folderName: raw.folderName,
    isPython: raw.isPython,
    source: raw.source,
    environmentLabel,
  };
}

export function createPythonEnvsClient(): PythonEnvsClient {
  const emitter = new vscode.EventEmitter<void>();
  const envLabels = new Map<string, string | undefined>();
  const inFlightKeys = new Set<string>();
  let subscriptions: vscode.Disposable[] = [];
  let boundApi: RawPythonEnvsApi | undefined;
  let disposed = false;

  const scheduleEnvironmentLookups = (
    api: RawPythonEnvsApi,
    classifications: readonly RawFolderClassification[],
    force = false,
  ): void => {
    if (typeof api.getEnvironment !== "function") {
      return;
    }
    for (const raw of classifications) {
      if (!raw.isPython) {
        continue;
      }
      const key = normalizeGatePath(raw.folderUri.fsPath);
      if (!force && (envLabels.has(key) || inFlightKeys.has(key))) {
        continue;
      }
      if (inFlightKeys.has(key)) {
        continue;
      }
      inFlightKeys.add(key);
      void api
        .getEnvironment(raw.folderUri)
        .then((env) => {
          if (disposed) {
            return;
          }
          const next = formatEnvironmentLabel(env);
          const prev = envLabels.get(key);
          envLabels.set(key, next);
          if (next !== prev) {
            emitter.fire();
          }
        })
        .catch(() => {
          if (!disposed) {
            envLabels.set(key, undefined);
          }
        })
        .finally(() => {
          inFlightKeys.delete(key);
        });
    }
  };

  const ensureBound = (): RawPythonEnvsApi | undefined => {
    const ext = vscode.extensions.getExtension<RawPythonEnvsApi | undefined>(
      PYTHON_ENVS_EXTENSION_ID,
    );
    if (!ext || !ext.isActive) {
      return undefined;
    }
    const api = ext.exports;
    if (!api || typeof api.getFolderClassifications !== "function") {
      return undefined;
    }
    if (boundApi !== api) {
      for (const sub of subscriptions) {
        sub.dispose();
      }
      subscriptions = [];
      if (api.onDidChangeFolderClassifications) {
        subscriptions.push(
          api.onDidChangeFolderClassifications((updated) => {
            scheduleEnvironmentLookups(api, updated, true);
            emitter.fire();
          }),
        );
      }
      if (api.onDidChangeEnvironment) {
        subscriptions.push(
          api.onDidChangeEnvironment(() => {
            try {
              const current = api.getFolderClassifications?.() ?? [];
              scheduleEnvironmentLookups(api, current, true);
            } catch {
              // Fail closed; next read() will reflect current state.
            }
          }),
        );
      }
      boundApi = api;
    }
    return api;
  };

  return {
    onDidChange: emitter.event,
    read(): PythonEnvsSnapshot {
      const ext = vscode.extensions.getExtension<RawPythonEnvsApi | undefined>(
        PYTHON_ENVS_EXTENSION_ID,
      );
      if (!ext) {
        return { state: "unavailable", classifications: [] };
      }
      if (!ext.isActive) {
        return { state: "initializing", classifications: [] };
      }
      try {
        const api = ensureBound();
        if (!api?.getFolderClassifications) {
          return { state: "unavailable", classifications: [] };
        }
        const rawClassifications = api.getFolderClassifications();
        scheduleEnvironmentLookups(api, rawClassifications);
        return {
          state: "available",
          classifications: rawClassifications.map((raw) =>
            toInput(
              raw,
              envLabels.get(normalizeGatePath(raw.folderUri.fsPath)),
            ),
          ),
        };
      } catch {
        return { state: "unavailable", classifications: [] };
      }
    },
    dispose(): void {
      disposed = true;
      for (const sub of subscriptions) {
        sub.dispose();
      }
      subscriptions = [];
      emitter.dispose();
    },
  };
}
