import { describe, expect, it } from "vitest";

import {
  CAPTURE_ACTIVE_CELL_COMMAND_ID,
  extractNotebookCellContext,
} from "./notebookContext.js";

const encode = (value: string): Uint8Array => new TextEncoder().encode(value);

describe("extractNotebookCellContext", () => {
  it("extracts JSON notebook error, ANSI-stripped stack frames, and stdout outputs", () => {
    expect(CAPTURE_ACTIVE_CELL_COMMAND_ID).toBe("cerberus.captureActiveCell");

    const payload = JSON.stringify({
      name: "\u001b[31mValueError\u001b[0m",
      message: "shape mismatch (8, 4)",
      stack: [
        "Traceback (most recent call last):",
        "  \u001b[36mCell In[2], line 3\u001b[0m",
      ],
    });

    const result = extractNotebookCellContext({
      uri: "vscode-notebook-cell:/tmp/train.ipynb#ch0000001",
      notebookUri: "file:///tmp/train.ipynb",
      index: 1,
      kind: "code",
      languageId: "python",
      source: "loss = model(batch)\n",
      outputs: [
        {
          mime: "application/vnd.code.notebook.stdout",
          data: encode("epoch 1\n"),
        },
        { mime: "application/vnd.code.notebook.error", data: encode(payload) },
        { mime: "image/png", data: new Uint8Array([137, 80, 78, 71]) },
      ],
    });

    expect(result).toEqual({
      notebookUri: "file:///tmp/train.ipynb",
      cellUri: "vscode-notebook-cell:/tmp/train.ipynb#ch0000001",
      cellIndex: 1,
      kind: "code",
      languageId: "python",
      source: "loss = model(batch)\n",
      error: {
        name: "ValueError",
        message: "shape mismatch (8, 4)",
        stack: ["Traceback (most recent call last):", "  Cell In[2], line 3"],
      },
      textOutputs: ["epoch 1"],
    });
  });

  it("handles malformed error payloads gracefully and returns null when no error output exists", () => {
    const clean = extractNotebookCellContext({
      uri: "vscode-notebook-cell:/tmp/train.ipynb#ch0000000",
      notebookUri: "file:///tmp/train.ipynb",
      index: 0,
      kind: "code",
      languageId: "python",
      source: "print(42)",
      outputs: [{ mime: "text/plain", data: encode("42\n") }],
    });
    expect(clean.error).toBeNull();
    expect(clean.textOutputs).toEqual(["42"]);

    const broken = extractNotebookCellContext({
      uri: "vscode-notebook-cell:/tmp/train.ipynb#ch0000002",
      notebookUri: "file:///tmp/train.ipynb",
      index: 2,
      kind: "code",
      languageId: "python",
      source: "bad()",
      outputs: [
        {
          mime: "application/vnd.code.notebook.error",
          data: encode("not-json{"),
        },
      ],
    });
    expect(broken.error).toEqual({
      name: "NotebookError",
      message: "not-json{",
      stack: [],
    });
  });
});
