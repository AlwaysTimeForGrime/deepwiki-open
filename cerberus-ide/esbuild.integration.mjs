import * as esbuild from "esbuild";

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
  entryPoints: [
    "src/integration/suite/index.ts",
    "src/integration/suite/extension.suite.ts",
  ],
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
