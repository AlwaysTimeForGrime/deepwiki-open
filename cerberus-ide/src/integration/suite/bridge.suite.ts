import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";

import * as vscode from "vscode";

import { GET_BRIDGE_URL_COMMAND_ID } from "../../bridgeServer.js";
import { type ResolvedSourceLocation } from "../../location.js";

const EXTENSION_QUALIFIED_ID = "cerberus.cerberus-ide";

suite("Cerberus IDE Loopback Bridge", () => {
  test("serves /health and jumps VSCodium cursor cleanly via POST /open", async () => {
    const extension = vscode.extensions.getExtension(EXTENSION_QUALIFIED_ID);
    assert.ok(extension);
    await extension.activate();

    const bridgeUrl = await vscode.commands.executeCommand<string>(
      GET_BRIDGE_URL_COMMAND_ID,
    );
    assert.match(bridgeUrl, /^http:\/\/127\.0\.0\.1:\d+$/);

    const health = await fetch(`${bridgeUrl}/health`);
    assert.equal(health.status, 200);
    const healthJson = (await health.json()) as {
      ok: boolean;
      extensionId: string;
      hostVersion: string;
    };
    assert.equal(healthJson.ok, true);
    assert.equal(healthJson.extensionId, EXTENSION_QUALIFIED_ID);
    assert.equal(healthJson.hostVersion, vscode.version);

    const workspaceFolder = vscode.workspace.workspaceFolders?.[0];
    assert.ok(workspaceFolder, "expected isolated test workspace folder");

    const scriptPath = path.join(
      workspaceFolder.uri.fsPath,
      "bridge_target.py",
    );
    fs.writeFileSync(
      scriptPath,
      [
        "def alpha() -> int:",
        "    return 10",
        "",
        "def beta(n: int) -> int:",
        "    return n * 2",
        "",
      ].join("\n"),
      "utf-8",
    );

    const openResp = await fetch(`${bridgeUrl}/open`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Origin: "http://localhost:5199",
      },
      body: JSON.stringify({ path: "bridge_target.py", line: 4, column: 6 }),
    });
    assert.equal(openResp.status, 200);
    const openBody = (await openResp.json()) as {
      ok: boolean;
      location: ResolvedSourceLocation;
    };
    assert.equal(openBody.ok, true);
    assert.equal(openBody.location.zeroBasedLine, 3);
    assert.equal(openBody.location.zeroBasedCharacter, 5);

    const editor = vscode.window.activeTextEditor;
    assert.ok(editor, "expected active text editor after POST /open");
    assert.equal(
      path.resolve(editor.document.uri.fsPath).toLowerCase(),
      path.resolve(scriptPath).toLowerCase(),
    );
    assert.equal(editor.selection.active.line, 3);
    assert.equal(editor.selection.active.character, 5);

    const badResp = await fetch(`${bridgeUrl}/open`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ path: "../../outside.py", line: 1 }),
    });
    assert.equal(badResp.status, 400);
  });
});
