import * as assert from "node:assert/strict";
import * as fs from "node:fs";
import * as path from "node:path";

import * as vscode from "vscode";

import {
  CAPTURE_ACTIVE_CELL_COMMAND_ID,
  type NotebookCellContext,
} from "../../notebookContext.js";

const EXTENSION_QUALIFIED_ID = "cerberus.cerberus-ide";

suite("Cerberus IDE Notebook Capture", () => {
  test("captures active .ipynb Python cell source, stdout, and error output inside VSCodium", async () => {
    const extension = vscode.extensions.getExtension(EXTENSION_QUALIFIED_ID);
    assert.ok(extension);
    await extension.activate();

    await vscode.commands.executeCommand("workbench.action.closeAllEditors");
    const emptyCapture = await vscode.commands.executeCommand<
      NotebookCellContext | undefined
    >(CAPTURE_ACTIVE_CELL_COMMAND_ID);
    assert.equal(emptyCapture, undefined);

    const workspaceFolder = vscode.workspace.workspaceFolders?.[0];
    assert.ok(workspaceFolder, "expected isolated test workspace folder");

    const notebookPath = path.join(workspaceFolder.uri.fsPath, "train.ipynb");
    const notebookJson = {
      nbformat: 4,
      nbformat_minor: 5,
      metadata: {
        language_info: { name: "python" },
      },
      cells: [
        {
          cell_type: "markdown",
          metadata: {},
          source: ["# ML Training Notebook\n"],
        },
        {
          cell_type: "code",
          execution_count: 2,
          metadata: {},
          source: ["loss = model(batch)\n", "print(loss)\n"],
          outputs: [
            {
              output_type: "stream",
              name: "stdout",
              text: ["epoch 1 loss=0.42\n"],
            },
            {
              output_type: "error",
              ename: "ValueError",
              evalue: "shape mismatch (8, 4)",
              traceback: [
                "\u001b[31mValueError\u001b[0m: shape mismatch (8, 4)",
                "  Cell In[2], line 1",
              ],
            },
          ],
        },
      ],
    };
    fs.writeFileSync(
      notebookPath,
      JSON.stringify(notebookJson, null, 2),
      "utf-8",
    );

    const document = await vscode.workspace.openNotebookDocument(
      vscode.Uri.file(notebookPath),
    );
    const editor = await vscode.window.showNotebookDocument(document);
    editor.selection = new vscode.NotebookRange(1, 2);

    const captured = await vscode.commands.executeCommand<
      NotebookCellContext | undefined
    >(CAPTURE_ACTIVE_CELL_COMMAND_ID);
    assert.ok(captured, "expected captured NotebookCellContext");
    assert.equal(captured.cellIndex, 1);
    assert.equal(captured.kind, "code");
    assert.equal(captured.languageId, "python");
    assert.equal(captured.source, "loss = model(batch)\nprint(loss)\n");
    assert.deepEqual(captured.textOutputs, ["epoch 1 loss=0.42"]);
    assert.ok(captured.error, "expected parsed notebook error summary");
    assert.equal(captured.error.name, "ValueError");
    assert.equal(captured.error.message, "shape mismatch (8, 4)");
    assert.ok(
      captured.error.stack.some((line) => line.includes("Cell In[2], line 1")),
    );
  });
});
