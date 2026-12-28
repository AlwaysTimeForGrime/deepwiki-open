/** VSCodium extension host entrypoint. */

import * as vscode from "vscode";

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
  context.subscriptions.push(showStatus);
}

export function deactivate(): void {}
