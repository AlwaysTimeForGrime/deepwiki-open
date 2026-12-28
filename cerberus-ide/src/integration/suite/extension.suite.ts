import * as assert from "node:assert/strict";

import * as vscode from "vscode";

import { STATUS_COMMAND_ID } from "../../status.js";

const EXTENSION_QUALIFIED_ID = "cerberus.cerberus-ide";

suite("Cerberus IDE Extension Host", () => {
  test("activates cleanly inside VSCodium and registers cerberus.showStatus", async () => {
    const extension = vscode.extensions.getExtension(EXTENSION_QUALIFIED_ID);
    assert.ok(extension, `Extension ${EXTENSION_QUALIFIED_ID} not found`);

    await extension.activate();
    assert.equal(extension.isActive, true);

    const commands = await vscode.commands.getCommands(true);
    assert.ok(
      commands.includes(STATUS_COMMAND_ID),
      `${STATUS_COMMAND_ID} not registered`,
    );

    const folders = vscode.workspace.workspaceFolders ?? [];
    assert.equal(folders.length, 1);

    const status =
      await vscode.commands.executeCommand<string>(STATUS_COMMAND_ID);
    assert.ok(
      typeof status === "string" &&
        status.startsWith(
          `${EXTENSION_QUALIFIED_ID} ready (host ${vscode.version}, workspaces: 1)`,
        ),
      `Unexpected status string: ${String(status)}`,
    );
  });
});
