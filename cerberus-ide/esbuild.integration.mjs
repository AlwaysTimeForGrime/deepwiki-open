import * as fs from "node:fs";
import * as esbuild from "esbuild";

const suiteDir = "src/integration/suite";
const suiteEntryPoints = fs
  .readdirSync(suiteDir)
  .filter((name) => name === "index.ts" || name.endsWith(".suite.ts"))
  .sort()
  .map((name) => `${suiteDir}/${name}`);

await esbuild.build({
  entryPoints: ["src/integration/runTests.ts"],
  bundle: true,
  outfile: "dist-test/runTests.mjs",
  external: ["@vscode/test-electron"],
  format: "esm",
  platform: "node",
  target: "node22",
  sourcemap: true,
  logLevel: "info",
});

await esbuild.build({
  entryPoints: suiteEntryPoints,
  bundle: true,
  outdir: "dist-test/suite",
  outExtension: { ".js": ".cjs" },
  external: ["vscode", "mocha"],
  format: "cjs",
  platform: "node",
  target: "node20",
  sourcemap: true,
  logLevel: "info",
});
