import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import {
  applyBuildSpectreHook,
  applyCliBuildOverrides,
  buildCompactWindowsPath,
  buildVscodiumArchiveUrl,
  resolveVscodiumDir,
  syncExtensionPayload,
} from "./lib.mjs";

test("buildVscodiumArchiveUrl formats pinned GitHub commit tarball URL", () => {
  assert.equal(
    buildVscodiumArchiveUrl({
      repo: "VSCodium/vscodium",
      commit: "822731d026fbdad499a488542b56c96c08e9e68d",
    }),
    "https://github.com/VSCodium/vscodium/archive/822731d026fbdad499a488542b56c96c08e9e68d.tar.gz",
  );
});

test("resolveVscodiumDir respects env override, .vscodium, then sibling vscodium", () => {
  const repoRoot = "C:\\Projects\\Cerberus";
  assert.equal(
    resolveVscodiumDir({
      repoRoot,
      env: { CERBERUS_VSCODIUM_DIR: "D:\\custom\\vscodium" },
      exists: () => false,
    }),
    path.resolve("D:\\custom\\vscodium"),
  );

  assert.equal(
    resolveVscodiumDir({
      repoRoot,
      env: {},
      exists: (p) => p === path.join(repoRoot, ".vscodium"),
    }),
    path.join(repoRoot, ".vscodium"),
  );

  assert.equal(
    resolveVscodiumDir({
      repoRoot,
      env: {},
      exists: (p) => p === path.resolve(repoRoot, "..", "vscodium"),
    }),
    path.resolve(repoRoot, "..", "vscodium"),
  );

  assert.equal(
    resolveVscodiumDir({
      repoRoot,
      env: {},
      exists: () => false,
    }),
    path.join(repoRoot, ".vscodium"),
  );
});

test("buildCompactWindowsPath stays compact and drops duplicates", () => {
  const compact = buildCompactWindowsPath([
    "C:\\node24",
    "C:\\git\\bin",
    "C:\\node24",
    "",
    undefined,
    "C:\\Windows\\system32",
  ]);
  assert.equal(compact, "C:\\node24;C:\\git\\bin;C:\\Windows\\system32");
  assert.ok(compact.length < 500);
});

test("applyCliBuildOverrides and applyBuildSpectreHook transform idempotently", () => {
  const originalCli = [
    "npm pack @vscode/openssl-prebuilt@0.0.11",
    "mkdir openssl",
    "tar -xvzf x.tgz",
    'export VSCODE_CLI_CFLAGS="/guard:cf /Qspectre"',
  ].join("\n");
  const patchedCli = applyCliBuildOverrides(originalCli);
  assert.ok(patchedCli.includes("rm -rf openssl\nmkdir -p openssl"));
  assert.ok(patchedCli.includes('export VSCODE_CLI_CFLAGS="/guard:cf"'));
  assert.equal(applyCliBuildOverrides(patchedCli), patchedCli);

  const originalBuild = [
    'export MAX_OLD_SPACE_SIZE="${MAX_OLD_SPACE_SIZE:-8192}"',
    "",
    ". prepare_vscode.sh",
  ].join("\n");
  const patchedBuild = applyBuildSpectreHook(originalBuild);
  assert.ok(patchedBuild.includes("ForceImportBeforeCppProps"));
  assert.ok(patchedBuild.includes("no_spectre.props"));
  assert.equal(applyBuildSpectreHook(patchedBuild), patchedBuild);
});

test("syncExtensionPayload copies built cerberus-ide extension when app dir exists", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "cerberus-sync-test-"));
  try {
    const repoRoot = path.join(tmp, "repo");
    const ideDir = path.join(repoRoot, "cerberus-ide");
    fs.mkdirSync(path.join(ideDir, "dist"), { recursive: true });
    fs.writeFileSync(
      path.join(ideDir, "package.json"),
      JSON.stringify({ name: "cerberus-ide", main: "./dist/extension.cjs" }),
    );
    fs.writeFileSync(path.join(ideDir, "dist", "extension.cjs"), "// bundle");

    const appRoot = path.join(tmp, "vscodium", "VSCode-win32-x64");
    fs.mkdirSync(path.join(appRoot, "resources", "app", "extensions"), {
      recursive: true,
    });

    const synced = syncExtensionPayload({ repoRoot, appRoot });
    assert.equal(synced, true);
    const destDir = path.join(
      appRoot,
      "resources",
      "app",
      "extensions",
      "cerberus-ide",
    );
    assert.equal(
      fs.readFileSync(path.join(destDir, "dist", "extension.cjs"), "utf-8"),
      "// bundle",
    );
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});
