import * as path from "node:path";

import { describe, expect, it } from "vitest";

import {
  OPEN_LOCATION_COMMAND_ID,
  parseOpenLocationUri,
  resolveSourceLocation,
} from "./location.js";

describe("resolveSourceLocation and parseOpenLocationUri", () => {
  const workspaceRoot = path.resolve("C:/Projects/Cerberus");

  it("resolves workspace-relative path and 1-based line/column to 0-based coordinates", () => {
    expect(OPEN_LOCATION_COMMAND_ID).toBe("cerberus.openLocation");

    const resolved = resolveSourceLocation(
      { path: "bench/cerberus_bench/reflex/cli/build.py", line: 42, column: 9 },
      [workspaceRoot],
    );
    expect(resolved).toEqual({
      filePath: path.resolve(
        workspaceRoot,
        "bench/cerberus_bench/reflex/cli/build.py",
      ),
      line: 42,
      column: 9,
      zeroBasedLine: 41,
      zeroBasedCharacter: 8,
    });
  });

  it("defaults missing line and column to 1 (0-based 0)", () => {
    const resolved = resolveSourceLocation({ path: "README.md" }, [
      workspaceRoot,
    ]);
    expect(resolved.line).toBe(1);
    expect(resolved.column).toBe(1);
    expect(resolved.zeroBasedLine).toBe(0);
    expect(resolved.zeroBasedCharacter).toBe(0);
  });

  it("parses /open URI queries and rejects invalid paths, routes, or coordinates", () => {
    const parsed = parseOpenLocationUri(
      "/open",
      "path=src/app.py&line=4&column=5",
      [workspaceRoot],
    );
    expect(parsed.filePath).toBe(path.resolve(workspaceRoot, "src/app.py"));
    expect(parsed.zeroBasedLine).toBe(3);
    expect(parsed.zeroBasedCharacter).toBe(4);

    expect(() =>
      resolveSourceLocation({ path: "../../outside.py", line: 1 }, [
        workspaceRoot,
      ]),
    ).toThrow(/escapes workspace root/);
    expect(() =>
      resolveSourceLocation({ path: "sample.py", line: 0 }, [workspaceRoot]),
    ).toThrow(/positive integer/);
    expect(() =>
      parseOpenLocationUri("/unknown", "path=a.py", [workspaceRoot]),
    ).toThrow(/unsupported URI route/);
    expect(() =>
      parseOpenLocationUri("/open", "line=2", [workspaceRoot]),
    ).toThrow(/missing required 'path'/);
  });
});
