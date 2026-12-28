import * as path from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const thisDir = path.dirname(fileURLToPath(import.meta.url));
const extensionDir = path.resolve(thisDir, "..");

const { launchDevEnvironment } = require(
  path.join(extensionDir, "dist", "devLauncher.cjs"),
);

const exitCode = await launchDevEnvironment({
  extensionDir,
  workspaceArg: process.argv[2],
});
process.exit(exitCode);
