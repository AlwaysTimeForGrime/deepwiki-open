import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";

import { afterEach, describe, expect, it } from "vitest";

import {
  BUILD_AND_SERVE_GRAPH_COMMAND_ID,
  buildGraphStageArgs,
  buildReflexGraph,
  defaultSnapshotPaths,
} from "./reflexBuild.js";

describe("reflexBuild helpers", () => {
  const tempDirs: string[] = [];

  afterEach(() => {
    while (tempDirs.length > 0) {
      const dir = tempDirs.pop();
      if (dir) {
        fs.rmSync(dir, { recursive: true, force: true });
      }
    }
  });

  it("derives snapshot paths and CLI stage arguments cleanly", () => {
    expect(BUILD_AND_SERVE_GRAPH_COMMAND_ID).toBe(
      "cerberus.buildAndServeGraph",
    );

    const paths = defaultSnapshotPaths("C:\\repo");
    expect(paths.baseSnapshotPath).toBe(
      path.join("C:\\repo", ".cerberus", "reflex-base.rl"),
    );
    expect(paths.targetSnapshotPath).toBe(
      path.join("C:\\repo", ".cerberus", "reflex-layout.rl"),
    );

    expect(
      buildGraphStageArgs("build", {
        workspaceRoot: "C:\\repo",
        baseSnapshotPath: paths.baseSnapshotPath,
        targetSnapshotPath: paths.targetSnapshotPath,
        lspScriptPath: "C:\\repo\\lsp.json",
        budget: 50,
      }),
    ).toEqual([
      "-m",
      "cerberus_bench.reflex.cli.build",
      "--root",
      "C:\\repo",
      "--target",
      paths.baseSnapshotPath,
      "--lsp-script",
      "C:\\repo\\lsp.json",
      "--budget",
      "50",
    ]);

    expect(
      buildGraphStageArgs("layout", {
        workspaceRoot: "C:\\repo",
        baseSnapshotPath: paths.baseSnapshotPath,
        targetSnapshotPath: paths.targetSnapshotPath,
      }),
    ).toEqual([
      "-m",
      "cerberus_bench.reflex.cli.layout",
      "--base",
      paths.baseSnapshotPath,
      "--target",
      paths.targetSnapshotPath,
    ]);
  });

  it("runs build then layout stages, streams logs, and handles errors and cancellation", async () => {
    const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "cerberus-build-test-"));
    tempDirs.push(tmp);

    const stages: string[] = [];
    const logs: string[] = [];
    const writeFileScript = (filePath: string, line: string) => [
      "-e",
      `const fs=require('node:fs'); fs.writeFileSync(${JSON.stringify(filePath)}, 'ok'); console.log(${JSON.stringify(line)});`,
    ];

    const expectedPaths = defaultSnapshotPaths(tmp);
    const result = await buildReflexGraph({
      workspaceRoot: tmp,
      pythonPath: process.execPath,
      buildCommandArgs: writeFileScript(
        expectedPaths.baseSnapshotPath,
        "built base",
      ),
      layoutCommandArgs: writeFileScript(
        expectedPaths.targetSnapshotPath,
        "built layout",
      ),
      onStage: (stage) => stages.push(stage),
      onLog: (line) => logs.push(line),
    });

    expect(result).toEqual(expectedPaths);
    expect(stages).toEqual(["build", "layout"]);
    expect(logs).toContain("built base");
    expect(logs).toContain("built layout");
    expect(fs.existsSync(expectedPaths.targetSnapshotPath)).toBe(true);

    await expect(
      buildReflexGraph({
        workspaceRoot: tmp,
        pythonPath: process.execPath,
        buildCommandArgs: [
          "-e",
          "console.error('scip-fail-sentinel'); process.exit(3);",
        ],
      }),
    ).rejects.toThrow(/build stage exited \(3\).*scip-fail-sentinel/);

    const controller = new AbortController();
    const pending = buildReflexGraph({
      workspaceRoot: tmp,
      pythonPath: process.execPath,
      buildCommandArgs: ["-e", "setTimeout(() => {}, 5000);"],
      signal: controller.signal,
    });
    setTimeout(() => controller.abort(), 50);
    await expect(pending).rejects.toThrow(/cancelled/i);
  });
});
