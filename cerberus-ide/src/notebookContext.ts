/** Pure ML notebook cell & traceback extraction (free of ``vscode`` host imports). */

export const CAPTURE_ACTIVE_CELL_COMMAND_ID = "cerberus.captureActiveCell";

const ERROR_MIME = "application/vnd.code.notebook.error";
const STDERR_MIME = "application/vnd.code.notebook.stderr";
const STDOUT_MIME = "application/vnd.code.notebook.stdout";
const TEXT_PLAIN_MIME = "text/plain";

// Strip VT/ANSI SGR color codes common in IPython / PyTorch tracebacks.
const ANSI_ESCAPE_RE = /\u001b\[[0-9;]*[A-Za-z]/g;

export interface NotebookOutputInput {
  readonly mime: string;
  readonly data: Uint8Array;
}

export interface NotebookCellInput {
  readonly uri: string;
  readonly notebookUri: string;
  readonly index: number;
  readonly kind: "markup" | "code";
  readonly languageId: string;
  readonly source: string;
  readonly outputs: readonly NotebookOutputInput[];
}

export interface NotebookErrorSummary {
  readonly name: string;
  readonly message: string;
  readonly stack: readonly string[];
}

export interface NotebookCellContext {
  readonly notebookUri: string;
  readonly cellUri: string;
  readonly cellIndex: number;
  readonly kind: "markup" | "code";
  readonly languageId: string;
  readonly source: string;
  readonly error: NotebookErrorSummary | null;
  readonly textOutputs: readonly string[];
}

function stripAnsi(text: string): string {
  return text.replace(ANSI_ESCAPE_RE, "");
}

function decodeUtf8(bytes: Uint8Array): string {
  return new TextDecoder("utf-8", { fatal: false }).decode(bytes);
}

function parseErrorPayload(raw: Uint8Array): NotebookErrorSummary | null {
  const decoded = stripAnsi(decodeUtf8(raw)).trim();
  if (!decoded) {
    return null;
  }
  try {
    const parsed: unknown = JSON.parse(decoded);
    if (typeof parsed !== "object" || parsed === null) {
      return { name: "NotebookError", message: decoded, stack: [] };
    }
    const record = parsed as Record<string, unknown>;
    const name =
      typeof record["name"] === "string"
        ? stripAnsi(record["name"])
        : "NotebookError";
    const message =
      typeof record["message"] === "string" ? stripAnsi(record["message"]) : "";
    const rawStack = record["stack"];
    const stack = Array.isArray(rawStack)
      ? rawStack
          .filter((frame): frame is string => typeof frame === "string")
          .map(stripAnsi)
      : typeof rawStack === "string"
        ? stripAnsi(rawStack)
            .split(/\r?\n/)
            .filter((line) => line.length > 0)
        : [];
    return { name, message, stack };
  } catch {
    return { name: "NotebookError", message: decoded, stack: [] };
  }
}

export function extractNotebookCellContext(
  cell: NotebookCellInput,
): NotebookCellContext {
  let error: NotebookErrorSummary | null = null;
  const textOutputs: string[] = [];

  for (const item of cell.outputs) {
    if (item.mime === ERROR_MIME && error === null) {
      error = parseErrorPayload(item.data);
      continue;
    }
    if (
      item.mime === STDOUT_MIME ||
      item.mime === STDERR_MIME ||
      item.mime === TEXT_PLAIN_MIME
    ) {
      const text = stripAnsi(decodeUtf8(item.data)).trimEnd();
      if (text) {
        textOutputs.push(text);
      }
    }
  }

  return {
    notebookUri: cell.notebookUri,
    cellUri: cell.uri,
    cellIndex: cell.index,
    kind: cell.kind,
    languageId: cell.languageId,
    source: cell.source,
    error,
    textOutputs,
  };
}
