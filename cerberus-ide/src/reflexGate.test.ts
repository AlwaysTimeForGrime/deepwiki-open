import { describe, expect, it } from "vitest";

import {
  evaluateReflexWorkspace,
  normalizeGatePath,
  type FolderPythonClassificationInput,
  type WorkspaceFolderInput,
} from "./reflexGate.js";

const FOLDERS: readonly WorkspaceFolderInput[] = [
  { fsPath: "C:\\Projects\\Cerberus\\bench", name: "bench" },
  { fsPath: "C:\\Projects\\Cerberus\\reflex", name: "reflex" },
  { fsPath: "C:\\Projects\\Cerberus\\scripts", name: "scripts" },
  { fsPath: "C:\\Projects\\Cerberus\\reflex-web", name: "reflex-web" },
  { fsPath: "C:\\Projects\\Cerberus\\new-pkg", name: "new-pkg" },
];

const CLASSIFICATIONS: readonly FolderPythonClassificationInput[] = [
  {
    folderPath: "c:\\projects\\cerberus\\bench\\",
    folderName: "bench",
    isPython: true,
    source: "explicit",
    environmentLabel: "uv (bench/.venv)",
  },
  {
    folderPath: "C:\\Projects\\Cerberus\\reflex",
    folderName: "reflex",
    isPython: true,
    source: "explicit",
  },
  {
    folderPath: "C:\\Projects\\Cerberus\\scripts",
    folderName: "scripts",
    isPython: true,
    source: "detected",
  },
  {
    folderPath: "C:\\Projects\\Cerberus\\reflex-web",
    folderName: "reflex-web",
    isPython: false,
    source: "explicit",
  },
  {
    folderPath: "C:\\Projects\\Cerberus\\new-pkg",
    folderName: "new-pkg",
    isPython: true,
    source: "explicit",
  },
];

describe("evaluateReflexWorkspace", () => {
  it("disables Reflex when no .code-workspace file is open", () => {
    const result = evaluateReflexWorkspace({
      workspaceFilePath: undefined,
      workspaceFolders: FOLDERS,
      oracleState: "available",
      classifications: CLASSIFICATIONS,
      hasPyreflyToml: () => true,
      isWindows: true,
    });

    expect(result.workspaceActive).toBe(false);
    expect(result.canBuildOrServe).toBe(false);
    expect(result.readyFolders).toHaveLength(0);
    expect(result.folders.every((f) => f.decision === "ignored")).toBe(true);
    expect(result.folders[0]?.reason).toContain(".code-workspace");
  });

  it("fails closed when ms-python-envs oracle is unavailable or initializing", () => {
    for (const oracleState of ["unavailable", "initializing"] as const) {
      const result = evaluateReflexWorkspace({
        workspaceFilePath: "C:\\Projects\\Cerberus\\cerberus.code-workspace",
        workspaceFolders: FOLDERS,
        oracleState,
        classifications: CLASSIFICATIONS,
        hasPyreflyToml: () => true,
        isWindows: true,
      });

      expect(result.canBuildOrServe).toBe(false);
      expect(result.readyFolders).toHaveLength(0);
      expect(result.folders.every((f) => f.decision === "ignored")).toBe(true);
      expect(result.folders[0]?.reason).toContain(oracleState);
    }
  });

  it("evaluates all three stages strictly (explicit isPython: true + pyrefly.toml only)", () => {
    const pyreflySet = new Set([
      normalizeGatePath("C:\\Projects\\Cerberus\\bench", true),
      normalizeGatePath("C:\\Projects\\Cerberus\\reflex", true),
    ]);
    const result = evaluateReflexWorkspace({
      workspaceFilePath: "C:\\Projects\\Cerberus\\cerberus.code-workspace",
      workspaceFolders: FOLDERS,
      oracleState: "available",
      classifications: CLASSIFICATIONS,
      activeServingFolderPath: "C:\\Projects\\Cerberus\\reflex",
      hasPyreflyToml: (p) => pyreflySet.has(normalizeGatePath(p, true)),
      isWindows: true,
    });

    expect(result.workspaceActive).toBe(true);
    expect(result.canBuildOrServe).toBe(true);
    expect(result.readyFolders.map((f) => f.folderName)).toEqual([
      "bench",
      "reflex",
    ]);

    const byName = new Map(result.folders.map((f) => [f.folderName, f]));
    expect(byName.get("bench")?.decision).toBe("ready");
    expect(byName.get("bench")?.environmentLabel).toBe("uv (bench/.venv)");
    expect(byName.get("reflex")?.decision).toBe("serving");
    expect(byName.get("scripts")?.decision).toBe("ignored");
    expect(byName.get("scripts")?.source).toBe("detected");
    expect(byName.get("reflex-web")?.decision).toBe("ignored");
    expect(byName.get("reflex-web")?.source).toBe("explicit");
    expect(byName.get("new-pkg")?.decision).toBe("not-eligible");
    expect(byName.get("new-pkg")?.pyreflyTomlPresent).toBe(false);
    expect(byName.get("new-pkg")?.reason).toContain("pyrefly.toml");
  });

  it("treats omitted folders as ignored", () => {
    const result = evaluateReflexWorkspace({
      workspaceFilePath: "/repo/app.code-workspace",
      workspaceFolders: [{ fsPath: "/repo/plain", name: "plain" }],
      oracleState: "available",
      classifications: [],
      hasPyreflyToml: () => true,
      isWindows: false,
    });

    expect(result.canBuildOrServe).toBe(false);
    expect(result.folders[0]?.source).toBe("omitted");
    expect(result.folders[0]?.isPython).toBeUndefined();
    expect(result.folders[0]?.decision).toBe("ignored");
  });
});
