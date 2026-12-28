import * as fs from "node:fs";
import * as os from "node:os";
import * as path from "node:path";
import { fileURLToPath } from "node:url";

import { downloadAndUnzipVSCode, runTests } from "@vscode/test-electron";

import { findVSCodiumExecutable } from "./vscodium.js";

async function main(): Promise<void> {
  const thisDir = path.dirname(fileURLToPath(import.meta.url));
  const extensionDevelopmentPath = path.resolve(thisDir, "..");
  const extensionTestsPath = path.resolve(thisDir, "suite", "index.cjs");

  const tempRoot = fs.mkdtempSync(path.join(os.tmpdir(), "cerberus-ide-e2e-"));
  const workspaceDir = path.join(tempRoot, "workspace");
  const userDataDir = path.join(tempRoot, "user-data");
  const extensionsDir = path.join(tempRoot, "extensions");
  fs.mkdirSync(workspaceDir, { recursive: true });
  fs.mkdirSync(userDataDir, { recursive: true });
  fs.mkdirSync(extensionsDir, { recursive: true });

  const repoRoot = path.resolve(extensionDevelopmentPath, "..");
  const localVSCodium = findVSCodiumExecutable({
    preferredRoots: [repoRoot],
  });
  const vscodeExecutablePath =
    localVSCodium ?? (await downloadAndUnzipVSCode("stable"));

  try {
    await runTests({
      vscodeExecutablePath,
      extensionDevelopmentPath,
      extensionTestsPath,
      launchArgs: [
        workspaceDir,
        "--disable-extensions",
        "--skip-welcome",
        "--skip-release-notes",
        "--disable-workspace-trust",
        `--user-data-dir=${userDataDir}`,
        `--extensions-dir=${extensionsDir}`,
      ],
    });
  } finally {
    fs.rmSync(tempRoot, { recursive: true, force: true });
  }
}

main().catch((error: unknown) => {
  console.error("VSCodium extension host tests failed:", error);
  process.exit(1);
});
