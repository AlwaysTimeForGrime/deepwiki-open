import * as assert from "node:assert/strict";

import * as vscode from "vscode";

import { STATUS_COMMAND_ID } from "../../status.js";
import {
  OPEN_STATUS_COMMAND_ID,
  STATUS_PANEL_TITLE,
} from "../../statusPage.js";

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

  test("cerberus.openStatus opens a singleton Cerberus Status tab", async () => {
    const extension = vscode.extensions.getExtension(EXTENSION_QUALIFIED_ID);
    assert.ok(extension, `Extension ${EXTENSION_QUALIFIED_ID} not found`);
    await extension.activate();

    const allTabs = () =>
      vscode.window.tabGroups.all.flatMap((group) => group.tabs);
    const statusTabs = () =>
      allTabs().filter((tab) => tab.label === STATUS_PANEL_TITLE);
    const waitForStatusTabCount = async (expected: number) => {
      const deadline = Date.now() + 3000;
      while (Date.now() < deadline) {
        if (statusTabs().length === expected) {
          return;
        }
        await new Promise((resolve) => setTimeout(resolve, 100));
      }
    };

    await vscode.commands.executeCommand(OPEN_STATUS_COMMAND_ID);
    await waitForStatusTabCount(1);
    assert.equal(statusTabs().length, 1, "status panel should open once");

    await vscode.commands.executeCommand(OPEN_STATUS_COMMAND_ID);
    assert.equal(
      statusTabs().length,
      1,
      "re-invoking openStatus should reveal the existing panel",
    );

    await vscode.commands.executeCommand("workbench.action.closeActiveEditor");
    await waitForStatusTabCount(0);
    assert.equal(statusTabs().length, 0, "status panel should close cleanly");

    await vscode.commands.executeCommand(OPEN_STATUS_COMMAND_ID);
    await waitForStatusTabCount(1);
    assert.equal(
      statusTabs().length,
      1,
      "re-invoking openStatus after dispose should open a new panel",
    );

    await vscode.commands.executeCommand("workbench.action.closeActiveEditor");
    await waitForStatusTabCount(0);
    assert.equal(statusTabs().length, 0, "reopened status panel should close");
  });
});
