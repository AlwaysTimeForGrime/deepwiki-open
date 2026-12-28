import * as esbuild from "esbuild";

await esbuild.build({
  entryPoints: ["src/extension.ts", "src/devLauncher.ts"],
  bundle: true,
  outdir: "dist",
  outExtension: { ".js": ".cjs" },
  external: ["vscode"],
  format: "cjs",
  platform: "node",
  target: "node22",
  sourcemap: true,
  logLevel: "info",
});
