/** Pure status bar and QuickPick formatting helpers for Reflex snapshot controls. */

import * as path from "node:path";

export const REFLEX_STATUS_MENU_COMMAND_ID = "cerberus.reflexMenu";
export const GET_REFLEX_STATUS_COMMAND_ID = "cerberus.getReflexStatus";
export const SNAPSHOT_INCLUDE_GLOB = "**/*.rl";
export const SNAPSHOT_EXCLUDE_GLOB =
  "**/{.venv,venv,node_modules,.git,dist,dist-test}/**";

export interface ReflexStatusBarState {
  readonly running: boolean;
  readonly port?: number | undefined;
  readonly snapshotPath?: string | undefined;
  readonly busy?: boolean | undefined;
}

export interface ReflexStatusBarPresentation {
  readonly text: string;
  readonly tooltip: string;
  readonly command: string;
}

export interface SnapshotCandidate {
  readonly fsPath: string;
  readonly displayPath: string;
}

export type SnapshotPickChoice =
  | { readonly kind: "snapshot"; readonly snapshotPath: string }
  | { readonly kind: "build" }
  | { readonly kind: "browse" };

export interface SnapshotQuickPickItem {
  readonly label: string;
  readonly description?: string;
  readonly detail?: string;
  readonly choice: SnapshotPickChoice;
}

export type ReflexMenuAction =
  "openViewer" | "copyServiceUrl" | "switchSnapshot" | "stopService";

export interface ReflexMenuQuickPickItem {
  readonly label: string;
  readonly description?: string;
  readonly action: ReflexMenuAction;
}

function fileBasename(filePath: string): string {
  return path.posix.basename(filePath.replaceAll("\\", "/"));
}

function displayDirname(displayPath: string): string {
  const dir = path.posix.dirname(displayPath.replaceAll("\\", "/"));
  return dir === "." ? "workspace root" : dir;
}

export function formatReflexStatusBar(
  state: ReflexStatusBarState,
): ReflexStatusBarPresentation {
  if (state.busy) {
    return {
      text: "$(loading~spin) Reflex: Starting...",
      tooltip: "Starting Reflex snapshot service...",
      command: REFLEX_STATUS_MENU_COMMAND_ID,
    };
  }
  if (state.running && state.port !== undefined && state.snapshotPath) {
    return {
      text: `$(pulse) Reflex :${state.port}`,
      tooltip: `Reflex service running at http://127.0.0.1:${state.port} (${fileBasename(state.snapshotPath)}) — click for actions`,
      command: REFLEX_STATUS_MENU_COMMAND_ID,
    };
  }
  return {
    text: "$(graph) Reflex: Off",
    tooltip: "Start Reflex snapshot service or pick a .rl file",
    command: REFLEX_STATUS_MENU_COMMAND_ID,
  };
}

export function buildSnapshotQuickPickItems(
  candidates: readonly SnapshotCandidate[],
): SnapshotQuickPickItem[] {
  const sorted = [...candidates].sort((a, b) =>
    a.displayPath.localeCompare(b.displayPath),
  );
  const items: SnapshotQuickPickItem[] = sorted.map((candidate) => ({
    label: fileBasename(candidate.fsPath),
    description: displayDirname(candidate.displayPath),
    detail: candidate.fsPath,
    choice: { kind: "snapshot", snapshotPath: candidate.fsPath },
  }));
  items.push({
    label: "$(tools) Build & Serve Workspace Graph...",
    description: "Index workspace and start Reflex service",
    choice: { kind: "build" },
  });
  items.push({
    label: "$(folder-opened) Browse for .rl snapshot...",
    description: "Open file picker",
    choice: { kind: "browse" },
  });
  return items;
}

export function buildRunningMenuItems(info: {
  readonly snapshotPath: string;
  readonly serviceUrl: string;
}): ReflexMenuQuickPickItem[] {
  return [
    {
      label: "$(link-external) Open Reflex Viewer",
      description: "Launch browser with IDE bridge",
      action: "openViewer",
    },
    {
      label: "$(copy) Copy Service URL",
      description: info.serviceUrl,
      action: "copyServiceUrl",
    },
    {
      label: "$(arrow-swap) Switch Snapshot...",
      description: `Current: ${fileBasename(info.snapshotPath)}`,
      action: "switchSnapshot",
    },
    {
      label: "$(debug-stop) Stop Reflex Service",
      description: info.serviceUrl,
      action: "stopService",
    },
  ];
}
