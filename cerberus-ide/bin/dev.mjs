import { spawnSync } from "node:child_process";
import * as fs from "node:fs";
import * as path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const thisDir = path.dirname(fileURLToPath(import.meta.url));
const extensionDir = path.resolve(thisDir, "..");
const repoRoot = path.resolve(extensionDir, "..");

const rawArgs = process.argv.slice(2);
const skipSync = rawArgs.includes("--no-sync");
const positionalArgs = rawArgs.filter((arg) => arg !== "--no-sync");

const codiumSyncCli = path.join(repoRoot, "codium-shell", "scripts", "cli.mjs");
const vscodiumBuildSh = path.join(repoRoot, ".vscodium", "build.sh");
if (
  !skipSync &&
  fs.existsSync(codiumSyncCli) &&
  fs.existsSync(vscodiumBuildSh)
) {
  const syncRes = spawnSync(process.execPath, [codiumSyncCli, "sync"], {
    cwd: path.join(repoRoot, "codium-shell"),
    stdio: "inherit",
  });
  if (syncRes.status !== 0) {
    process.exit(syncRes.status ?? 1);
  }
}

const { launchDevEnvironment } = require(
  path.join(extensionDir, "dist", "devLauncher.cjs"),
);

const exitCode = await launchDevEnvironment({
  extensionDir,
  workspaceArg: positionalArgs[0],
});
process.exit(exitCode);
