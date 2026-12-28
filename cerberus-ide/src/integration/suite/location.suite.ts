import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";

import * as vscode from "vscode";

import { createCerberusUriHandler } from "../../extension.js";
import {
  OPEN_LOCATION_COMMAND_ID,
  type ResolvedSourceLocation,
} from "../../location.js";

const EXTENSION_QUALIFIED_ID = "cerberus.cerberus-ide";

suite("Cerberus IDE Source Location Navigation", () => {
  test("opens a .py file at the requested 1-based line/column and rejects workspace escapes", async () => {
    const extension = vscode.extensions.getExtension(EXTENSION_QUALIFIED_ID);
    assert.ok(extension);
    await extension.activate();

    const workspaceFolder = vscode.workspace.workspaceFolders?.[0];
    assert.ok(workspaceFolder, "expected isolated test workspace folder");

    const samplePath = path.join(workspaceFolder.uri.fsPath, "sample.py");
    fs.writeFileSync(
      samplePath,
      [
        "def first() -> int:",
        "    return 1",
        "",
        "def target(value: int) -> int:",
        "    return value + 1",
        "",
      ].join("\n"),
      "utf-8",
    );

    const resolved =
      await vscode.commands.executeCommand<ResolvedSourceLocation>(
        OPEN_LOCATION_COMMAND_ID,
        { path: "sample.py", line: 4, column: 5 },
      );
    assert.equal(path.resolve(resolved.filePath), path.resolve(samplePath));
    assert.equal(resolved.zeroBasedLine, 3);
    assert.equal(resolved.zeroBasedCharacter, 4);

    const editor = vscode.window.activeTextEditor;
    assert.ok(editor, "expected active text editor");
    assert.equal(
      path.resolve(editor.document.uri.fsPath).toLowerCase(),
      path.resolve(samplePath).toLowerCase(),
    );
    assert.equal(editor.selection.active.line, 3);
    assert.equal(editor.selection.active.character, 4);

    // Verify URI handler routes vscodium://.../open queries to the exact cursor line.
    const uriHandler = createCerberusUriHandler();
    await uriHandler.handleUri(
      vscode.Uri.parse(
        "vscodium://cerberus.cerberus-ide/open?path=sample.py&line=5&column=3",
      ),
    );
    const updatedEditor = vscode.window.activeTextEditor;
    assert.ok(updatedEditor);
    assert.equal(updatedEditor.selection.active.line, 4);
    assert.equal(updatedEditor.selection.active.character, 2);

    await assert.rejects(
      async () =>
        vscode.commands.executeCommand(OPEN_LOCATION_COMMAND_ID, {
          path: "../../outside.py",
          line: 1,
        }),
      /escapes workspace root/,
    );
  });
});
