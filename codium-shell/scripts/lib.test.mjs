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
  computeClientFingerprint,
  readBuildEnvFile,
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

test("syncExtensionPayload copies themes recursively and prunes stale files", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "cerberus-theme-sync-"));
  try {
    const repoRoot = path.join(tmp, "repo");
    const ideDir = path.join(repoRoot, "cerberus-ide");
    fs.mkdirSync(path.join(ideDir, "dist"), { recursive: true });
    fs.mkdirSync(path.join(ideDir, "themes", "uboat", "icons"), {
      recursive: true,
    });
    fs.writeFileSync(
      path.join(ideDir, "package.json"),
      JSON.stringify({ name: "cerberus-ide", main: "./dist/extension.cjs" }),
    );
    fs.writeFileSync(path.join(ideDir, "dist", "extension.cjs"), "// bundle");
    fs.writeFileSync(
      path.join(ideDir, "themes", "uboat", "uboat-icon-theme.json"),
      "{}",
    );
    fs.writeFileSync(
      path.join(ideDir, "themes", "uboat", "icons", "cerberus.svg"),
      "<svg/>",
    );

    const appRoot = path.join(tmp, "vscodium", "VSCode-win32-x64");
    const destThemes = path.join(
      appRoot,
      "resources",
      "app",
      "extensions",
      "cerberus-ide",
      "themes",
      "uboat",
      "icons",
    );
    fs.mkdirSync(destThemes, { recursive: true });
    fs.writeFileSync(path.join(destThemes, "stale.svg"), "<svg/>");

    const synced = syncExtensionPayload({ repoRoot, appRoot });
    assert.equal(synced, true);
    assert.equal(
      fs.existsSync(path.join(destThemes, "stale.svg")),
      false,
      "stale file inside destination themes/ should be pruned",
    );
    assert.equal(
      fs.readFileSync(path.join(destThemes, "cerberus.svg"), "utf-8"),
      "<svg/>",
    );
    assert.equal(
      fs.readFileSync(
        path.join(path.dirname(destThemes), "uboat-icon-theme.json"),
        "utf-8",
      ),
      "{}",
    );
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("readBuildEnvFile parses quoted build.env values and computeClientFingerprint checks outputsPresent", () => {
  const parsed = readBuildEnvFile(
    'MS_TAG="1.143.1"\nBUILD_SOURCEVERSION="63fd74d67bc"\n# comment\n',
  );
  assert.equal(parsed.MS_TAG, "1.143.1");
  assert.equal(parsed.BUILD_SOURCEVERSION, "63fd74d67bc");

  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "cerberus-fp-test-"));
  try {
    const vscDir = path.join(tmp, ".vscodium");
    const overlaysDir = path.join(tmp, "overlays");
    fs.mkdirSync(path.join(vscDir, "vscode"), { recursive: true });
    fs.mkdirSync(overlaysDir, { recursive: true });
    fs.writeFileSync(path.join(overlaysDir, "a.patch"), "diff\n");

    const before = computeClientFingerprint({
      stage: "pack-client",
      vscodiumDir: vscDir,
      overlaysDir,
      nodeVersion: "24.18.0",
    });
    assert.equal(before.outputsPresent, false);

    const appOut = path.join(
      vscDir,
      "VSCode-win32-x64",
      "resources",
      "app",
      "out",
      "vs",
      "workbench",
    );
    fs.mkdirSync(appOut, { recursive: true });
    fs.mkdirSync(path.join(vscDir, "VSCode-win32-x64", "bin"), { recursive: true });
    fs.writeFileSync(path.join(vscDir, "VSCode-win32-x64", "Cerberus.exe"), "");
    fs.writeFileSync(path.join(vscDir, "VSCode-win32-x64", "bin", "cerberus-tunnel.exe"), "");
    fs.writeFileSync(path.join(appOut, "workbench.desktop.main.js"), "");

    const after = computeClientFingerprint({
      stage: "pack-client",
      vscodiumDir: vscDir,
      overlaysDir,
      nodeVersion: "24.18.0",
    });
    assert.equal(after.outputsPresent, true);
    assert.equal(after.overlays.length, 1);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});
