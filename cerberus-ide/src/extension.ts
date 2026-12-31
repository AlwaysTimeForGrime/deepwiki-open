/** VSCodium extension host entrypoint. */

import * as path from "node:path";

import * as vscode from "vscode";

import {
  type BridgeServerHandle,
  GET_BRIDGE_URL_COMMAND_ID,
  startBridgeServer,
} from "./bridgeServer.js";
import {
  OPEN_LOCATION_COMMAND_ID,
  type ResolvedSourceLocation,
  parseOpenLocationUri,
  resolveSourceLocation,
} from "./location.js";
import {
  CAPTURE_ACTIVE_CELL_COMMAND_ID,
  type NotebookCellContext,
  extractNotebookCellContext,
} from "./notebookContext.js";
import {
  type ReflexServiceHandle,
  START_REFLEX_SERVICE_COMMAND_ID,
  STOP_REFLEX_SERVICE_COMMAND_ID,
  buildViewerUrl,
  resolveReflexHostPython,
  resolveViewerBaseUrl,
  startReflexService,
} from "./reflexService.js";
import { createPythonEnvsClient } from "./pythonEnvsClient.js";
import {
  type ReflexWorkspaceGateResult,
  evaluateReflexWorkspace,
  normalizeGatePath,
} from "./reflexGate.js";
import {
  BUILD_AND_SERVE_GRAPH_COMMAND_ID,
  buildReflexGraph,
  resolveCerberusDataDir,
} from "./reflexBuild.js";
import {
  GET_REFLEX_STATUS_COMMAND_ID,
  REFLEX_STATUS_MENU_COMMAND_ID,
  SNAPSHOT_EXCLUDE_GLOB,
  SNAPSHOT_INCLUDE_GLOB,
  type SnapshotCandidate,
  type SnapshotPickChoice,
  buildRunningMenuItems,
  buildSnapshotQuickPickItems,
  formatReflexStatusBar,
} from "./reflexUi.js";
import { STATUS_COMMAND_ID, formatExtensionStatus } from "./status.js";
import {
  OPEN_STATUS_COMMAND_ID,
  STATUS_PANEL_TITLE,
  STATUS_PANEL_VIEW_TYPE,
  renderStatusPage,
  type StatusPageDiagnostics,
} from "./statusPage.js";

export interface StartReflexServiceInput {
  readonly snapshotPath?: string | undefined;
  readonly port?: number | undefined;
  readonly openBrowser?: boolean | undefined;
  readonly viewerBaseUrl?: string | undefined;
}

export interface BuildAndServeGraphInput {
  readonly workspaceRoot?: string | undefined;
  readonly baseSnapshotPath?: string | undefined;
  readonly targetSnapshotPath?: string | undefined;
  readonly lspScriptPath?: string | undefined;
  readonly budget?: number | undefined;
  readonly port?: number | undefined;
  readonly openBrowser?: boolean | undefined;
  readonly viewerBaseUrl?: string | undefined;
}

export interface StartedReflexServiceResult {
  readonly serviceUrl: string;
  readonly viewerUrl: string;
  readonly snapshotPath: string;
  readonly port: number;
}

export interface ReflexStatusSnapshot {
  readonly running: boolean;
  readonly port?: number | undefined;
  readonly serviceUrl?: string | undefined;
  readonly snapshotPath?: string | undefined;
  readonly statusBarText: string;
  readonly statusBarTooltip: string;
  readonly statusBarCommand: string | undefined;
  readonly discoveredSnapshots: readonly SnapshotCandidate[];
}

async function discoverWorkspaceSnapshots(): Promise<SnapshotCandidate[]> {
  const uris = await vscode.workspace.findFiles(
    SNAPSHOT_INCLUDE_GLOB,
    SNAPSHOT_EXCLUDE_GLOB,
    50,
  );
  return uris.map((uri) => ({
    fsPath: uri.fsPath,
    displayPath: vscode.workspace.asRelativePath(uri, false),
  }));
}

async function pickSnapshotChoice(): Promise<SnapshotPickChoice | undefined> {
  const candidates = await discoverWorkspaceSnapshots();
  const selected = await vscode.window.showQuickPick(
    buildSnapshotQuickPickItems(candidates),
    {
      placeHolder: "Select a Reflex .rl snapshot or build workspace graph",
      matchOnDescription: true,
      matchOnDetail: true,
    },
  );
  if (!selected) {
    return undefined;
  }
  if (selected.choice.kind !== "browse") {
    return selected.choice;
  }
  const picked = await vscode.window.showOpenDialog({
    canSelectMany: false,
    filters: { "Relate Snapshot": ["rl"] },
    openLabel: "Serve Reflex Snapshot",
  });
  const fsPath = picked?.[0]?.fsPath;
  return fsPath ? { kind: "snapshot", snapshotPath: fsPath } : undefined;
}

function workspaceFolderRoots(): string[] {
  return (vscode.workspace.workspaceFolders ?? []).map(
    (folder) => folder.uri.fsPath,
  );
}

function readExtensionVersion(context: vscode.ExtensionContext): string {
  const packageJson: { readonly version?: unknown } =
    context.extension.packageJSON;
  return typeof packageJson.version === "string"
    ? packageJson.version
    : "unknown";
}

function readCerberusSettings(): {
  readonly viewerUrl: string;
  readonly benchPython: string | undefined;
} {
  const config = vscode.workspace.getConfiguration("cerberus");
  const viewerUrl = resolveViewerBaseUrl({
    configuredViewerUrl: config.get<string>("viewerUrl"),
  });
  const benchPython = config.get<string>("benchPython")?.trim();
  return {
    viewerUrl,
    benchPython: benchPython || undefined,
  };
}

async function openResolvedLocation(
  resolved: ResolvedSourceLocation,
): Promise<ResolvedSourceLocation> {
  const document = await vscode.workspace.openTextDocument(
    vscode.Uri.file(resolved.filePath),
  );
  const position = new vscode.Position(
    resolved.zeroBasedLine,
    resolved.zeroBasedCharacter,
  );
  const selection = new vscode.Range(position, position);
  const editor = await vscode.window.showTextDocument(document, { selection });
  editor.revealRange(
    selection,
    vscode.TextEditorRevealType.InCenterIfOutsideViewport,
  );
  return resolved;
}

export function createCerberusUriHandler(): vscode.UriHandler {
  return {
    async handleUri(uri: vscode.Uri): Promise<void> {
      try {
        const resolved = parseOpenLocationUri(
          uri.path,
          uri.query,
          workspaceFolderRoots(),
        );
        await openResolvedLocation(resolved);
      } catch (error: unknown) {
        const message = error instanceof Error ? error.message : String(error);
        void vscode.window.showErrorMessage(`Cerberus URI error: ${message}`);
      }
    },
  };
}

function captureActiveNotebookContext(): NotebookCellContext | undefined {
  const editor = vscode.window.activeNotebookEditor;
  if (!editor) {
    return undefined;
  }
  const selection = editor.selections[0];
  if (!selection) {
    return undefined;
  }
  const cell = editor.notebook.cellAt(selection.start);
  return extractNotebookCellContext({
    uri: cell.document.uri.toString(),
    notebookUri: editor.notebook.uri.toString(),
    index: cell.index,
    kind: cell.kind === vscode.NotebookCellKind.Code ? "code" : "markup",
    languageId: cell.document.languageId,
    source: cell.document.getText(),
    outputs: cell.outputs.flatMap((output) =>
      output.items.map((item) => ({ mime: item.mime, data: item.data })),
    ),
  });
}

export async function activate(
  context: vscode.ExtensionContext,
): Promise<void> {
  const showStatus = vscode.commands.registerCommand(
    STATUS_COMMAND_ID,
    (): string => {
      const folders = vscode.workspace.workspaceFolders ?? [];
      const message = formatExtensionStatus({
        extensionId: context.extension.id,
        hostVersion: vscode.version,
        workspaceCount: folders.length,
      });
      void vscode.window.showInformationMessage(message);
      return message;
    },
  );
  const captureActiveCell = vscode.commands.registerCommand(
    CAPTURE_ACTIVE_CELL_COMMAND_ID,
    captureActiveNotebookContext,
  );
  const openLocation = vscode.commands.registerCommand(
    OPEN_LOCATION_COMMAND_ID,
    async (rawInput: unknown): Promise<ResolvedSourceLocation> => {
      const resolved = resolveSourceLocation(rawInput, workspaceFolderRoots());
      return openResolvedLocation(resolved);
    },
  );
  const uriHandler = vscode.window.registerUriHandler(
    createCerberusUriHandler(),
  );
  const bridge: BridgeServerHandle = await startBridgeServer({
    extensionId: context.extension.id,
    hostVersion: vscode.version,
    getWorkspaceRoots: workspaceFolderRoots,
    onOpenLocation: openResolvedLocation,
    onGetNotebookContext: captureActiveNotebookContext,
  });
  const getBridgeUrl = vscode.commands.registerCommand(
    GET_BRIDGE_URL_COMMAND_ID,
    (): string => bridge.url,
  );
  let activeReflexService: ReflexServiceHandle | null = null;
  let activeServingFolderPath: string | undefined;
  let statusPanel: vscode.WebviewPanel | undefined;
  const pythonEnvsClient = createPythonEnvsClient();
  const outputChannel = vscode.window.createOutputChannel("Cerberus Reflex");
  const statusBarItem = vscode.window.createStatusBarItem(
    vscode.StatusBarAlignment.Right,
    100,
  );

  const evaluateCurrentWorkspaceGate = (): ReflexWorkspaceGateResult => {
    const oracle = pythonEnvsClient.read();
    return evaluateReflexWorkspace({
      workspaceFilePath: vscode.workspace.workspaceFile?.fsPath,
      workspaceFolders: (vscode.workspace.workspaceFolders ?? []).map((f) => ({
        fsPath: f.uri.fsPath,
        name: f.name,
      })),
      oracleState: oracle.state,
      classifications: oracle.classifications,
      activeServingFolderPath,
    });
  };

  const syncStatusBar = (busy = false): void => {
    const presentation = formatReflexStatusBar({
      running: Boolean(activeReflexService?.running),
      port: activeReflexService?.port,
      snapshotPath: activeReflexService?.snapshotPath,
      busy,
    });
    statusBarItem.text = presentation.text;
    statusBarItem.tooltip = presentation.tooltip;
    statusBarItem.command = presentation.command;
  };

  const resolveConfiguredBenchRuntime = () => {
    const settings = readCerberusSettings();
    const benchRuntime = resolveReflexHostPython({
      workspaceRoots: workspaceFolderRoots(),
      extensionPath: context.extensionPath,
      configuredPythonPath: settings.benchPython,
    });
    if (!benchRuntime) {
      throw new Error(
        "could not locate Reflex host Python executable (reflex/.venv)",
      );
    }
    return { settings, benchRuntime };
  };

  const startServiceForSnapshot = async (
    snapshotPath: string,
    rawInput?: {
      readonly port?: number | undefined;
      readonly openBrowser?: boolean | undefined;
      readonly viewerBaseUrl?: string | undefined;
      readonly workspaceRoot?: string | undefined;
    },
  ): Promise<StartedReflexServiceResult> => {
    const { settings, benchRuntime } = resolveConfiguredBenchRuntime();
    syncStatusBar(true);
    try {
      if (activeReflexService) {
        await activeReflexService.stop();
        activeReflexService = null;
      }

      const handle = await startReflexService({
        snapshotPath,
        pythonPath: benchRuntime.pythonPath,
        cwd: benchRuntime.benchRoot,
        port: rawInput?.port,
      });
      activeReflexService = handle;
      activeServingFolderPath = rawInput?.workspaceRoot;

      const viewerUrl = buildViewerUrl({
        viewerBaseUrl: rawInput?.viewerBaseUrl ?? settings.viewerUrl,
        ideBridgeUrl: bridge.url,
        serviceUrl: handle.url,
      });
      if (rawInput?.openBrowser) {
        void vscode.env.openExternal(vscode.Uri.parse(viewerUrl));
      }

      return {
        serviceUrl: handle.url,
        viewerUrl,
        snapshotPath: handle.snapshotPath,
        port: handle.port,
      };
    } finally {
      syncStatusBar(false);
    }
  };

  syncStatusBar(false);
  statusBarItem.show();

  const stopReflexService = vscode.commands.registerCommand(
    STOP_REFLEX_SERVICE_COMMAND_ID,
    async (): Promise<void> => {
      const current = activeReflexService;
      activeReflexService = null;
      activeServingFolderPath = undefined;
      try {
        if (current) {
          await current.stop();
        }
      } finally {
        syncStatusBar(false);
      }
    },
  );

  const buildAndServeGraphCmd = vscode.commands.registerCommand(
    BUILD_AND_SERVE_GRAPH_COMMAND_ID,
    async (
      rawInput?: BuildAndServeGraphInput,
    ): Promise<StartedReflexServiceResult | undefined> => {
      const gate = evaluateCurrentWorkspaceGate();
      const explicitRoot = rawInput?.workspaceRoot?.trim();
      const workspaceRoot =
        explicitRoot || gate.readyFolders[0]?.folderPath || undefined;
      if (!gate.workspaceActive) {
        throw new Error(
          "open a .code-workspace file before building a Reflex graph",
        );
      }
      if (!workspaceRoot) {
        throw new Error(
          "no Reflex-eligible folder found (mark a folder isPython: true with pyrefly.toml; see Cerberus: Open Status)",
        );
      }
      const targetKey = normalizeGatePath(workspaceRoot);
      const folderGate = gate.folders.find(
        (entry) => normalizeGatePath(entry.folderPath) === targetKey,
      );
      if (
        !folderGate ||
        (folderGate.decision !== "ready" && folderGate.decision !== "serving")
      ) {
        const reason = folderGate
          ? `${folderGate.decision}: ${folderGate.reason}`
          : "folder is not in the open workspace";
        throw new Error(
          `Reflex cannot build ${workspaceRoot} (${reason}). See Cerberus: Open Status.`,
        );
      }

      const { benchRuntime } = resolveConfiguredBenchRuntime();
      syncStatusBar(true);
      try {
        const built = await vscode.window.withProgress(
          {
            location: vscode.ProgressLocation.Notification,
            title: "Cerberus: Building Reflex workspace graph",
            cancellable: true,
          },
          async (progress, token) => {
            const abortController = new AbortController();
            const cancelListener = token.onCancellationRequested(() => {
              abortController.abort();
            });
            try {
              return await buildReflexGraph({
                workspaceRoot,
                pythonPath: benchRuntime.pythonPath,
                cwd: benchRuntime.benchRoot,
                baseSnapshotPath: rawInput?.baseSnapshotPath,
                targetSnapshotPath: rawInput?.targetSnapshotPath,
                lspScriptPath: rawInput?.lspScriptPath,
                budget: rawInput?.budget,
                signal: abortController.signal,
                onStage: (stage) => {
                  progress.report({
                    message:
                      stage === "build"
                        ? "Indexing & building base snapshot..."
                        : "Computing hierarchical graph layout...",
                  });
                },
                onLog: (line) => {
                  outputChannel.appendLine(line);
                },
              });
            } finally {
              cancelListener.dispose();
            }
          },
        );

        return await startServiceForSnapshot(built.targetSnapshotPath, {
          ...rawInput,
          workspaceRoot,
        });
      } finally {
        syncStatusBar(false);
      }
    },
  );

  const startReflexServiceCmd = vscode.commands.registerCommand(
    START_REFLEX_SERVICE_COMMAND_ID,
    async (
      rawInput?: StartReflexServiceInput,
    ): Promise<StartedReflexServiceResult | undefined> => {
      let snapshotPath = rawInput?.snapshotPath?.trim();
      if (!snapshotPath) {
        const choice = await pickSnapshotChoice();
        if (!choice) {
          return undefined;
        }
        if (choice.kind === "build") {
          return vscode.commands.executeCommand<
            StartedReflexServiceResult | undefined
          >(BUILD_AND_SERVE_GRAPH_COMMAND_ID, rawInput);
        }
        if (choice.kind !== "snapshot") {
          return undefined;
        }
        snapshotPath = choice.snapshotPath;
      } else if (!path.isAbsolute(snapshotPath)) {
        const root = workspaceFolderRoots()[0];
        snapshotPath = root
          ? path.resolve(root, snapshotPath)
          : path.resolve(snapshotPath);
      }

      return startServiceForSnapshot(snapshotPath, rawInput);
    },
  );

  const reflexMenu = vscode.commands.registerCommand(
    REFLEX_STATUS_MENU_COMMAND_ID,
    async (): Promise<void> => {
      const current = activeReflexService;
      if (!current?.running) {
        await vscode.commands.executeCommand(START_REFLEX_SERVICE_COMMAND_ID, {
          openBrowser: true,
        });
        return;
      }
      const picked = await vscode.window.showQuickPick(
        buildRunningMenuItems({
          snapshotPath: current.snapshotPath,
          serviceUrl: current.url,
        }),
        { placeHolder: `Reflex service active at ${current.url}` },
      );
      if (!picked) {
        return;
      }
      switch (picked.action) {
        case "openViewer": {
          const settings = readCerberusSettings();
          const viewerUrl = buildViewerUrl({
            viewerBaseUrl: settings.viewerUrl,
            ideBridgeUrl: bridge.url,
            serviceUrl: current.url,
          });
          void vscode.env.openExternal(vscode.Uri.parse(viewerUrl));
          break;
        }
        case "copyServiceUrl":
          await vscode.env.clipboard.writeText(current.url);
          break;
        case "switchSnapshot":
          await vscode.commands.executeCommand(
            START_REFLEX_SERVICE_COMMAND_ID,
            { openBrowser: false },
          );
          break;
        case "stopService":
          await vscode.commands.executeCommand(STOP_REFLEX_SERVICE_COMMAND_ID);
          break;
      }
    },
  );

  const getReflexStatus = vscode.commands.registerCommand(
    GET_REFLEX_STATUS_COMMAND_ID,
    async (): Promise<ReflexStatusSnapshot> => {
      const current = activeReflexService;
      const commandId =
        typeof statusBarItem.command === "string"
          ? statusBarItem.command
          : statusBarItem.command?.command;
      const tooltip =
        typeof statusBarItem.tooltip === "string"
          ? statusBarItem.tooltip
          : (statusBarItem.tooltip?.value ?? "");
      return {
        running: Boolean(current?.running),
        port: current?.port,
        serviceUrl: current?.url,
        snapshotPath: current?.snapshotPath,
        statusBarText: statusBarItem.text,
        statusBarTooltip: tooltip,
        statusBarCommand: commandId,
        discoveredSnapshots: await discoverWorkspaceSnapshots(),
      };
    },
  );

  const buildStatusDiagnostics = (): StatusPageDiagnostics => {
    const notebook = captureActiveNotebookContext();
    const settings = readCerberusSettings();
    const hostRuntime = resolveReflexHostPython({
      workspaceRoots: workspaceFolderRoots(),
      extensionPath: context.extensionPath,
      configuredPythonPath: settings.benchPython,
    })?.pythonPath;
    return {
      capturedAt: new Date().toISOString(),
      extensionId: context.extension.id,
      extensionVersion: readExtensionVersion(context),
      hostName: vscode.env.appName,
      hostVersion: vscode.version,
      platform: process.platform,
      arch: process.arch,
      workspaceFolders: workspaceFolderRoots(),
      bridgeUrl: bridge.url,
      bridgePort: bridge.port,
      reflex: {
        running: Boolean(activeReflexService?.running),
        port: activeReflexService?.port,
        serviceUrl: activeReflexService?.url,
        snapshotPath: activeReflexService?.snapshotPath,
        hostRuntime,
        dataDir: resolveCerberusDataDir(),
      },
      activeNotebook: notebook
        ? {
            available: true,
            notebookUri: notebook.notebookUri,
            cellIndex: notebook.cellIndex,
          }
        : { available: false },
      gate: evaluateCurrentWorkspaceGate(),
    };
  };
  const refreshOpenStatusPanel = (): void => {
    if (statusPanel) {
      statusPanel.webview.html = renderStatusPage(buildStatusDiagnostics());
    }
  };
  const onOracleChange = pythonEnvsClient.onDidChange(() => {
    syncStatusBar(false);
    refreshOpenStatusPanel();
  });
  const onFoldersChange = vscode.workspace.onDidChangeWorkspaceFolders(() => {
    syncStatusBar(false);
    refreshOpenStatusPanel();
  });
  const openStatus = vscode.commands.registerCommand(
    OPEN_STATUS_COMMAND_ID,
    (): void => {
      const html = renderStatusPage(buildStatusDiagnostics());
      if (statusPanel) {
        statusPanel.webview.html = html;
        statusPanel.reveal(vscode.ViewColumn.Active);
        return;
      }
      const panel = vscode.window.createWebviewPanel(
        STATUS_PANEL_VIEW_TYPE,
        STATUS_PANEL_TITLE,
        vscode.ViewColumn.Active,
        { enableScripts: false, retainContextWhenHidden: false },
      );
      statusPanel = panel;
      panel.webview.html = html;
      panel.onDidDispose(() => {
        if (statusPanel === panel) {
          statusPanel = undefined;
        }
      });
    },
  );

  context.subscriptions.push(
    showStatus,
    openStatus,
    captureActiveCell,
    openLocation,
    uriHandler,
    getBridgeUrl,
    pythonEnvsClient,
    onOracleChange,
    onFoldersChange,
    outputChannel,
    statusBarItem,
    startReflexServiceCmd,
    buildAndServeGraphCmd,
    stopReflexService,
    reflexMenu,
    getReflexStatus,
    {
      dispose: () => {
        void activeReflexService?.stop();
        void bridge.close();
      },
    },
  );
}

export function deactivate(): void {}
