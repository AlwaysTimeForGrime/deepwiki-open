/** VSCodium extension host entrypoint. */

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
import { STATUS_COMMAND_ID, formatExtensionStatus } from "./status.js";

function workspaceFolderRoots(): string[] {
  return (vscode.workspace.workspaceFolders ?? []).map(
    (folder) => folder.uri.fsPath,
  );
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
    (): NotebookCellContext | undefined => {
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
    },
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
  });
  const getBridgeUrl = vscode.commands.registerCommand(
    GET_BRIDGE_URL_COMMAND_ID,
    (): string => bridge.url,
  );
  context.subscriptions.push(
    showStatus,
    captureActiveCell,
    openLocation,
    uriHandler,
    getBridgeUrl,
    {
      dispose: () => {
        void bridge.close();
      },
    },
  );
}

export function deactivate(): void {}
