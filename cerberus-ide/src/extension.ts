/** VSCodium extension host entrypoint. */

import * as vscode from "vscode";

import {
  CAPTURE_ACTIVE_CELL_COMMAND_ID,
  type NotebookCellContext,
  extractNotebookCellContext,
} from "./notebookContext.js";
import { STATUS_COMMAND_ID, formatExtensionStatus } from "./status.js";

export function activate(context: vscode.ExtensionContext): void {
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
  context.subscriptions.push(showStatus, captureActiveCell);
}

export function deactivate(): void {}
