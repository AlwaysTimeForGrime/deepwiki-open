/** Pure source-location and URI parser (free of ``vscode`` host imports). */

import * as path from "node:path";

export const OPEN_LOCATION_COMMAND_ID = "cerberus.openLocation";

export interface OpenLocationInput {
  readonly path: string;
  readonly line?: number | undefined;
  readonly column?: number | undefined;
}

export interface ResolvedSourceLocation {
  readonly filePath: string;
  readonly line: number;
  readonly column: number;
  readonly zeroBasedLine: number;
  readonly zeroBasedCharacter: number;
}

function parseCoordinate(raw: unknown, name: "line" | "column"): number {
  if (raw === undefined || raw === null) {
    return 1;
  }
  if (typeof raw !== "number" || !Number.isInteger(raw) || raw < 1) {
    throw new Error(`${name} must be a positive integer (got ${String(raw)})`);
  }
  return raw;
}

function parseQueryCoordinate(
  raw: string | null,
  name: "line" | "column",
): number {
  if (raw === null || raw.trim() === "") {
    return 1;
  }
  const trimmed = raw.trim();
  if (!/^\d+$/.test(trimmed)) {
    throw new Error(`${name} must be a positive integer (got ${raw})`);
  }
  const value = Number.parseInt(trimmed, 10);
  if (!Number.isSafeInteger(value) || value < 1) {
    throw new Error(`${name} must be a positive integer (got ${raw})`);
  }
  return value;
}

function isWithinRoot(rootPath: string, candidatePath: string): boolean {
  const relative = path.relative(rootPath, candidatePath);
  return (
    relative === "" ||
    (!relative.startsWith("..") &&
      relative !== ".." &&
      !path.isAbsolute(relative))
  );
}

export function resolveSourceLocation(
  input: unknown,
  workspaceRoots: readonly string[],
): ResolvedSourceLocation {
  if (typeof input !== "object" || input === null) {
    throw new Error("location payload must be an object");
  }
  const record = input as Record<string, unknown>;
  const rawPath = record["path"];
  if (typeof rawPath !== "string") {
    throw new Error("location path must be a non-empty string");
  }
  const trimmedPath = rawPath.trim();
  if (!trimmedPath || trimmedPath.includes("\0")) {
    throw new Error("location path must be a non-empty string");
  }

  const line = parseCoordinate(record["line"], "line");
  const column = parseCoordinate(record["column"], "column");

  let filePath: string;
  if (path.isAbsolute(trimmedPath)) {
    filePath = path.normalize(trimmedPath);
  } else {
    const primaryRoot = workspaceRoots[0];
    if (!primaryRoot) {
      throw new Error("relative location requires an open workspace folder");
    }
    const normalizedRoot = path.resolve(primaryRoot);
    filePath = path.resolve(normalizedRoot, trimmedPath);
    if (!isWithinRoot(normalizedRoot, filePath)) {
      throw new Error(`location path escapes workspace root: ${trimmedPath}`);
    }
  }

  return {
    filePath,
    line,
    column,
    zeroBasedLine: line - 1,
    zeroBasedCharacter: column - 1,
  };
}

export function parseOpenLocationUri(
  uriPath: string,
  query: string,
  workspaceRoots: readonly string[],
): ResolvedSourceLocation {
  const normalizedRoute =
    uriPath.endsWith("/") && uriPath.length > 1
      ? uriPath.slice(0, -1)
      : uriPath;
  if (normalizedRoute !== "/open") {
    throw new Error(`unsupported URI route: ${uriPath}`);
  }
  const params = new URLSearchParams(query);
  const rawPath = params.get("path");
  if (!rawPath) {
    throw new Error("URI query missing required 'path' parameter");
  }
  const line = parseQueryCoordinate(params.get("line"), "line");
  const column = parseQueryCoordinate(params.get("column"), "column");
  return resolveSourceLocation({ path: rawPath, line, column }, workspaceRoots);
}
