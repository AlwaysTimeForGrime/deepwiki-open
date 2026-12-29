import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import {
  BOOTSTRAP_PRESERVED_ENTRIES,
  applyBuildSpectreHook,
  applyCliBuildOverrides,
  assertCommandSucceeded,
  assertScopedDevBuildCleanup,
  buildCompactWindowsPath,
  buildNativeRebuildArgs,
  buildNativeRebuildEnv,
  buildVscodiumArchiveUrl,
  checkBundledNodeGypVersion,
  cleanBootstrapTarget,
  collectRootNativeAddons,
  computeClientFingerprint,
  findNativeAddonDirs,
  isBootstrapPreservedEntry,
  readBuildEnvFile,
  readElectronManifest,
  resolveVscodiumDir,
  selectDevBuildMode,
  shouldSkipOptionalNativeAddon,
  syncElectronOverlays,
  syncExtensionPayload,
  verifyNativeAddonsWithElectron,
  verifyPackagedArtifacts,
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

    const appRoot = path.join(vscDir, "VSCode-win32-x64");
    const appOut = path.join(
      appRoot,
      "resources",
      "app",
      "out",
      "vs",
      "workbench",
    );
    const extDist = path.join(
      appRoot,
      "resources",
      "app",
      "extensions",
      "cerberus-ide",
      "dist",
    );
    const conptyDir = path.join(
      appRoot,
      "resources",
      "app",
      "node_modules.asar.unpacked",
      "node-pty",
      "build",
      "Release",
      "conpty",
    );
    const nativeAddonPath = path.join(
      appRoot,
      "resources",
      "app",
      "node_modules.asar.unpacked",
      "node-pty",
      "build",
      "Release",
      "conpty.node",
    );
    fs.mkdirSync(appOut, { recursive: true });
    fs.mkdirSync(path.join(appRoot, "bin"), { recursive: true });
    fs.writeFileSync(path.join(appRoot, "Cerberus.exe"), "");
    fs.writeFileSync(path.join(appRoot, "bin", "cerberus-tunnel.exe"), "");
    fs.writeFileSync(path.join(appOut, "workbench.desktop.main.js"), "");

    // Missing extension bundle, conpty binaries, and .node addons -> must fail closed.
    assert.equal(
      computeClientFingerprint({
        stage: "pack-client",
        vscodiumDir: vscDir,
        overlaysDir,
        nodeVersion: "24.18.0",
      }).outputsPresent,
      false,
    );

    fs.mkdirSync(extDist, { recursive: true });
    fs.writeFileSync(path.join(extDist, "extension.cjs"), "// bundle");
    // Still missing conpty.dll, OpenConsole.exe, and .node -> false.
    assert.equal(
      computeClientFingerprint({
        stage: "pack-client",
        vscodiumDir: vscDir,
        overlaysDir,
        nodeVersion: "24.18.0",
      }).outputsPresent,
      false,
    );

    fs.mkdirSync(conptyDir, { recursive: true });
    fs.writeFileSync(path.join(conptyDir, "conpty.dll"), "");
    fs.writeFileSync(nativeAddonPath, "");
    // Still missing OpenConsole.exe -> false.
    assert.equal(
      computeClientFingerprint({
        stage: "pack-client",
        vscodiumDir: vscDir,
        overlaysDir,
        nodeVersion: "24.18.0",
      }).outputsPresent,
      false,
    );

    fs.writeFileSync(path.join(conptyDir, "OpenConsole.exe"), "");
    const after = computeClientFingerprint({
      stage: "pack-client",
      vscodiumDir: vscDir,
      overlaysDir,
      nodeVersion: "24.18.0",
    });
    assert.equal(after.outputsPresent, true);
    assert.equal(after.overlays.length, 1);

    // Removing the only .node file must flip outputsPresent back to false.
    fs.rmSync(nativeAddonPath);
    assert.equal(
      computeClientFingerprint({
        stage: "pack-client",
        vscodiumDir: vscDir,
        overlaysDir,
        nodeVersion: "24.18.0",
      }).outputsPresent,
      false,
    );
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("readElectronManifest validates required fields and allows empty string msBuildId", () => {
  const projectRoot = path.resolve(import.meta.dirname, "..");
  const realManifest = readElectronManifest(projectRoot);
  assert.equal(realManifest.version, "46.0.0-beta.8");
  assert.equal(realManifest.arch, "x64");
  assert.equal(realManifest.msBuildId, "");
  assert.equal(realManifest.nodeAbi, "154");
  assert.equal(realManifest.chromeMajor, "160");
  assert.equal(realManifest.chromeVersion, "160.0.8195.45");
  assert.equal(realManifest.nodeVersion, "26.15.1");
  assert.equal(realManifest.nodeGypVersion, "13.2.0");
  assert.equal(
    realManifest.checksumsFile,
    "overlays/checksums/electron-46.0.0-beta.8.txt",
  );

  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "cerberus-manifest-test-"));
  try {
    assert.throws(() => readElectronManifest(tmp), /electron\.json/i);

    const writeManifest = (obj) =>
      fs.writeFileSync(path.join(tmp, "electron.json"), JSON.stringify(obj));

    writeManifest({ ...realManifest, version: "   " });
    assert.throws(() => readElectronManifest(tmp), /version/i);

    writeManifest({ ...realManifest, nodeAbi: "" });
    assert.throws(() => readElectronManifest(tmp), /nodeAbi/i);

    const { msBuildId: _omitted, ...withoutMsBuildId } = realManifest;
    writeManifest(withoutMsBuildId);
    assert.throws(() => readElectronManifest(tmp), /msBuildId/i);

    writeManifest({ ...realManifest, msBuildId: null });
    assert.throws(() => readElectronManifest(tmp), /msBuildId/i);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("syncElectronOverlays idempotently updates .npmrc and copies checksums", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "cerberus-e46-sync-"));
  try {
    const projectRoot = path.join(tmp, "codium-shell");
    const vscodeDir = path.join(tmp, "vscode");
    const checksumsRel = "overlays/checksums/electron-46.0.0-beta.8.txt";
    fs.mkdirSync(path.join(projectRoot, "overlays", "checksums"), {
      recursive: true,
    });
    fs.mkdirSync(vscodeDir, { recursive: true });
    fs.writeFileSync(
      path.join(projectRoot, checksumsRel),
      "abc123 *electron-v46.0.0-beta.8-win32-x64.zip\n",
    );
    fs.writeFileSync(
      path.join(vscodeDir, ".npmrc"),
      [
        'disturl="https://old.example/headers"',
        'target="43.7.7"',
        'ms_build_id="15743441"',
        'runtime="electron"',
        'build_from_source="true"',
        "",
      ].join("\r\n"),
    );

    const manifest = {
      version: "46.0.0-beta.8",
      arch: "x64",
      msBuildId: "",
      nodeAbi: "154",
      chromeMajor: "160",
      chromeVersion: "160.0.8195.45",
      nodeVersion: "26.15.1",
      nodeGypVersion: "13.2.0",
      checksumsFile: checksumsRel,
    };

    const first = syncElectronOverlays({ projectRoot, vscodeDir, manifest });
    assert.equal(first.changed, true);
    assert.equal(first.npmrcUpdated, true);
    assert.equal(first.checksumsUpdated, true);

    const updatedNpmrc = fs.readFileSync(
      path.join(vscodeDir, ".npmrc"),
      "utf-8",
    );
    assert.equal(
      updatedNpmrc,
      [
        'disturl="https://electronjs.org/headers"',
        'target="46.0.0-beta.8"',
        'arch="x64"',
        'ms_build_id=""',
        'runtime="electron"',
        'build_from_source="true"',
        "",
      ].join("\r\n"),
    );
    assert.equal(
      fs.readFileSync(
        path.join(vscodeDir, "build", "checksums", "electron.txt"),
        "utf-8",
      ),
      "abc123 *electron-v46.0.0-beta.8-win32-x64.zip\n",
    );

    const second = syncElectronOverlays({ projectRoot, vscodeDir, manifest });
    assert.equal(second.changed, false);
    assert.equal(second.npmrcUpdated, false);
    assert.equal(second.checksumsUpdated, false);

    // Creating .npmrc from scratch writes all four Electron keys in canonical order.
    const freshVscodeDir = path.join(tmp, "vscode-fresh");
    const created = syncElectronOverlays({
      projectRoot,
      vscodeDir: freshVscodeDir,
      manifest,
    });
    assert.equal(created.changed, true);
    assert.equal(
      fs.readFileSync(path.join(freshVscodeDir, ".npmrc"), "utf-8"),
      [
        'disturl="https://electronjs.org/headers"',
        'target="46.0.0-beta.8"',
        'arch="x64"',
        'ms_build_id=""',
        "",
      ].join("\n"),
    );

    assert.throws(
      () =>
        syncElectronOverlays({
          projectRoot,
          vscodeDir,
          manifest: { ...manifest, checksumsFile: "overlays/checksums/missing.txt" },
        }),
      /checksums/i,
    );
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("findNativeAddonDirs finds root unscoped and scoped binding.gyp dirs sorted", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "cerberus-addons-test-"));
  try {
    assert.deepEqual(findNativeAddonDirs(tmp), []);

    const nm = path.join(tmp, "node_modules");
    const nodePty = path.join(nm, "node-pty");
    const parcelWatcher = path.join(nm, "@parcel", "watcher");
    const vscodeSqlite = path.join(nm, "@vscode", "sqlite3");
    const pureJs = path.join(nm, "semver");
    const nestedAddon = path.join(nodePty, "node_modules", "nested-native");

    for (const dir of [nodePty, parcelWatcher, vscodeSqlite, pureJs, nestedAddon]) {
      fs.mkdirSync(dir, { recursive: true });
    }
    fs.writeFileSync(path.join(nodePty, "binding.gyp"), "{}");
    fs.writeFileSync(path.join(parcelWatcher, "binding.gyp"), "{}");
    fs.writeFileSync(path.join(vscodeSqlite, "binding.gyp"), "{}");
    fs.writeFileSync(path.join(nestedAddon, "binding.gyp"), "{}");

    const found = findNativeAddonDirs(tmp);
    assert.deepEqual(
      found,
      [parcelWatcher, vscodeSqlite, nodePty].sort(),
    );
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("verifyPackagedArtifacts validates all packaged outputs, ABI, and native addon loading", () => {
  const expectedVersions = {
    version: "46.0.0-beta.8",
    chromeVersion: "160.0.8195.45",
    nodeVersion: "26.15.1",
    nodeAbi: "154",
  };

  function makePackagedTree(root, { unpacked = true } = {}) {
    const nmBase = unpacked ? "node_modules.asar.unpacked" : "node_modules";
    const extDir = path.join(
      root,
      "resources",
      "app",
      "extensions",
      "cerberus-ide",
    );
    const conptyDir = path.join(
      root,
      "resources",
      "app",
      nmBase,
      "node-pty",
      "build",
      "Release",
      "conpty",
    );
    const watcherDir = path.join(
      root,
      "resources",
      "app",
      nmBase,
      "@parcel",
      "watcher",
      "build",
      "Release",
    );
    fs.mkdirSync(path.join(extDir, "dist"), { recursive: true });
    fs.mkdirSync(path.join(extDir, "themes", "uboat"), { recursive: true });
    fs.mkdirSync(conptyDir, { recursive: true });
    fs.mkdirSync(watcherDir, { recursive: true });

    fs.writeFileSync(path.join(root, "Cerberus.exe"), "");
    fs.writeFileSync(path.join(extDir, "dist", "extension.cjs"), "// bundle");
    fs.writeFileSync(
      path.join(extDir, "themes", "uboat", "uboat-icon-theme.json"),
      "{}",
    );
    fs.writeFileSync(path.join(conptyDir, "conpty.dll"), "");
    fs.writeFileSync(path.join(conptyDir, "OpenConsole.exe"), "");
    fs.writeFileSync(path.join(path.dirname(conptyDir), "conpty.node"), "");
    fs.writeFileSync(path.join(watcherDir, "watcher.node"), "");
  }

  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "cerberus-verify-test-"));
  try {
    const appRoot = path.join(tmp, "VSCode-win32-x64");
    makePackagedTree(appRoot, { unpacked: true });

    let capturedCall = null;
    const okSpawn = (cmd, args, opts) => {
      capturedCall = { cmd, args, opts };
      return {
        status: 0,
        stdout: JSON.stringify({
          versions: {
            electron: "46.0.0-beta.8",
            chrome: "160.0.8195.45",
            node: "26.15.1",
            modules: "154",
          },
          loadedCount: 2,
        }),
        stderr: "",
      };
    };

    const result = verifyPackagedArtifacts({
      appRoot,
      expectedVersions,
      spawnFn: okSpawn,
    });
    assert.equal(result.ok, true);
    assert.equal(result.nativeModulesCount, 2);
    assert.equal(result.versions.modules, "154");
    assert.equal(capturedCall.cmd, path.join(appRoot, "Cerberus.exe"));
    assert.equal(capturedCall.opts.env.ELECTRON_RUN_AS_NODE, "1");
    assert.equal(
      capturedCall.args.filter((a) => a.endsWith(".node")).length,
      2,
    );

    // Also succeeds when native addons live directly under resources/app/node_modules.
    const flatAppRoot = path.join(tmp, "VSCode-flat");
    makePackagedTree(flatAppRoot, { unpacked: false });
    const flatResult = verifyPackagedArtifacts({
      appRoot: flatAppRoot,
      expectedVersions,
      spawnFn: okSpawn,
    });
    assert.equal(flatResult.ok, true);
    assert.equal(flatResult.nativeModulesCount, 2);

    // Wrong ABI must throw.
    assert.throws(
      () =>
        verifyPackagedArtifacts({
          appRoot,
          expectedVersions,
          spawnFn: () => ({
            status: 0,
            stdout: JSON.stringify({
              versions: {
                electron: "46.0.0-beta.8",
                chrome: "160.0.8195.45",
                node: "26.15.1",
                modules: "148",
              },
              loadedCount: 2,
            }),
            stderr: "",
          }),
        }),
      /154.*148|modules/i,
    );

    // Native module load failure (non-zero exit) must throw.
    assert.throws(
      () =>
        verifyPackagedArtifacts({
          appRoot,
          expectedVersions,
          spawnFn: () => ({
            status: 1,
            stdout: "",
            stderr: '{"failedModule":"conpty.node","error":"NODE_MODULE_VERSION mismatch"}',
          }),
        }),
      /NODE_MODULE_VERSION mismatch|conpty\.node/i,
    );

    // Missing conpty.dll must throw before spawning.
    const missingConpty = path.join(tmp, "missing-conpty");
    makePackagedTree(missingConpty);
    fs.rmSync(
      path.join(
        missingConpty,
        "resources",
        "app",
        "node_modules.asar.unpacked",
        "node-pty",
        "build",
        "Release",
        "conpty",
        "conpty.dll",
      ),
    );
    assert.throws(
      () =>
        verifyPackagedArtifacts({
          appRoot: missingConpty,
          expectedVersions,
          spawnFn: () => {
            throw new Error("should not spawn when conpty.dll is missing");
          },
        }),
      /conpty\.dll/i,
    );

    // Missing OpenConsole.exe must throw.
    const missingOpenConsole = path.join(tmp, "missing-openconsole");
    makePackagedTree(missingOpenConsole);
    fs.rmSync(
      path.join(
        missingOpenConsole,
        "resources",
        "app",
        "node_modules.asar.unpacked",
        "node-pty",
        "build",
        "Release",
        "conpty",
        "OpenConsole.exe",
      ),
    );
    assert.throws(
      () =>
        verifyPackagedArtifacts({
          appRoot: missingOpenConsole,
          expectedVersions,
          spawnFn: okSpawn,
        }),
      /OpenConsole\.exe/i,
    );

    // Missing extension bundle must throw.
    const missingExt = path.join(tmp, "missing-ext");
    makePackagedTree(missingExt);
    fs.rmSync(
      path.join(
        missingExt,
        "resources",
        "app",
        "extensions",
        "cerberus-ide",
        "dist",
        "extension.cjs",
      ),
    );
    assert.throws(
      () =>
        verifyPackagedArtifacts({
          appRoot: missingExt,
          expectedVersions,
          spawnFn: okSpawn,
        }),
      /extension\.cjs/i,
    );

    // Missing uboat theme must throw.
    const missingTheme = path.join(tmp, "missing-theme");
    makePackagedTree(missingTheme);
    fs.rmSync(
      path.join(
        missingTheme,
        "resources",
        "app",
        "extensions",
        "cerberus-ide",
        "themes",
        "uboat",
        "uboat-icon-theme.json",
      ),
    );
    assert.throws(
      () =>
        verifyPackagedArtifacts({
          appRoot: missingTheme,
          expectedVersions,
          spawnFn: okSpawn,
        }),
      /uboat-icon-theme\.json/i,
    );

    // Zero .node files must throw.
    const noNative = path.join(tmp, "no-native");
    makePackagedTree(noNative);
    fs.rmSync(
      path.join(
        noNative,
        "resources",
        "app",
        "node_modules.asar.unpacked",
        "node-pty",
        "build",
        "Release",
        "conpty.node",
      ),
    );
    fs.rmSync(
      path.join(
        noNative,
        "resources",
        "app",
        "node_modules.asar.unpacked",
        "@parcel",
        "watcher",
        "build",
        "Release",
        "watcher.node",
      ),
    );
    assert.throws(
      () =>
        verifyPackagedArtifacts({
          appRoot: noNative,
          expectedVersions,
          spawnFn: okSpawn,
        }),
      /\.node/i,
    );

    // Missing Cerberus.exe must throw.
    const missingExe = path.join(tmp, "missing-exe");
    makePackagedTree(missingExe);
    fs.rmSync(path.join(missingExe, "Cerberus.exe"));
    assert.throws(
      () =>
        verifyPackagedArtifacts({
          appRoot: missingExe,
          expectedVersions,
          spawnFn: okSpawn,
        }),
      /Cerberus\.exe/i,
    );

    // Relative appRoot must resolve to absolute exePath and absolute .node paths
    // so require(f) inside Cerberus.exe never fails with Cannot find module, and
    // spawnFn receives timeout: 60_000.
    const relAppRoot = path.relative(process.cwd(), appRoot);
    assert.equal(path.isAbsolute(relAppRoot), false);
    capturedCall = null;
    const relResult = verifyPackagedArtifacts({
      appRoot: relAppRoot,
      expectedVersions,
      spawnFn: okSpawn,
    });
    assert.equal(relResult.ok, true);
    assert.equal(path.isAbsolute(capturedCall.cmd), true);
    assert.equal(capturedCall.cmd, path.resolve(appRoot, "Cerberus.exe"));
    assert.equal(capturedCall.opts.timeout, 60_000);
    const passedNodeArgs = capturedCall.args.filter((a) =>
      a.toLowerCase().endsWith(".node"),
    );
    assert.equal(passedNodeArgs.length, 2);
    for (const arg of passedNodeArgs) {
      assert.equal(
        path.isAbsolute(arg),
        true,
        `expected absolute .node path, got: ${arg}`,
      );
    }

    // Uppercase .NODE extension is detected case-insensitively.
    const upperNodeRoot = path.join(tmp, "upper-node");
    makePackagedTree(upperNodeRoot);
    const upperAddon = path.join(
      upperNodeRoot,
      "resources",
      "app",
      "node_modules.asar.unpacked",
      "node-pty",
      "build",
      "Release",
      "EXTRA.NODE",
    );
    fs.writeFileSync(upperAddon, "");
    const upperResult = verifyPackagedArtifacts({
      appRoot: upperNodeRoot,
      expectedVersions,
      spawnFn: (cmd, args, opts) => {
        capturedCall = { cmd, args, opts };
        return {
          status: 0,
          stdout: JSON.stringify({
            versions: {
              electron: "46.0.0-beta.8",
              chrome: "160.0.8195.45",
              node: "26.15.1",
              modules: "154",
            },
            loadedCount: 3,
          }),
          stderr: "",
        };
      },
    });
    assert.equal(upperResult.nativeModulesCount, 3);

    // Signal termination must throw with signal details.
    assert.throws(
      () =>
        verifyPackagedArtifacts({
          appRoot,
          expectedVersions,
          spawnFn: () => ({
            status: null,
            signal: "SIGTERM",
            stdout: "",
            stderr: "",
          }),
        }),
      /SIGTERM/i,
    );

    // Omitted, non-numeric, or mismatched loadedCount must fail closed.
    const validVersions = {
      electron: "46.0.0-beta.8",
      chrome: "160.0.8195.45",
      node: "26.15.1",
      modules: "154",
    };
    for (const badPayload of [
      { versions: validVersions },
      { versions: validVersions, loadedCount: "2" },
      { versions: validVersions, loadedCount: null },
      { versions: validVersions, loadedCount: 1 },
    ]) {
      assert.throws(
        () =>
          verifyPackagedArtifacts({
            appRoot,
            expectedVersions,
            spawnFn: () => ({
              status: 0,
              stdout: JSON.stringify(badPayload),
              stderr: "",
            }),
          }),
        /load count/i,
      );
    }
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("bootstrap preserved entries protect E43 backup, E46 staged, and VSCode-* siblings", () => {
  assert.ok(BOOTSTRAP_PRESERVED_ENTRIES.includes("VSCode-win32-x64-e43-backup"));
  assert.ok(BOOTSTRAP_PRESERVED_ENTRIES.includes("VSCode-win32-x64-e46"));
  assert.ok(BOOTSTRAP_PRESERVED_ENTRIES.includes("VSCode-win32-x64"));
  assert.ok(BOOTSTRAP_PRESERVED_ENTRIES.includes("stage-e46"));
  assert.ok(BOOTSTRAP_PRESERVED_ENTRIES.includes(".git"));
  assert.ok(BOOTSTRAP_PRESERVED_ENTRIES.includes(".gitignore"));

  assert.equal(isBootstrapPreservedEntry("VSCode-win32-x64-e43-backup"), true);
  assert.equal(isBootstrapPreservedEntry("VSCode-win32-x64-e46"), true);
  assert.equal(isBootstrapPreservedEntry("VSCode-custom-snapshot"), true);
  assert.equal(isBootstrapPreservedEntry("stage-e46"), true);
  assert.equal(isBootstrapPreservedEntry(".git"), true);
  assert.equal(isBootstrapPreservedEntry("dev"), false);
  assert.equal(isBootstrapPreservedEntry("build.sh"), false);

  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "cerberus-bootstrap-clean-"));
  try {
    for (const dir of [
      "VSCode-win32-x64-e43-backup",
      "VSCode-win32-x64-e46",
      "VSCode-win32-x64",
      "stage-e46",
      ".git",
      "dev",
    ]) {
      fs.mkdirSync(path.join(tmp, dir), { recursive: true });
    }
    fs.writeFileSync(path.join(tmp, ".gitignore"), "VSCode*\n");
    fs.writeFileSync(path.join(tmp, "build.sh"), "#!/bin/bash\n");
    fs.writeFileSync(
      path.join(tmp, "VSCode-win32-x64-e43-backup", "Cerberus.exe"),
      "backup",
    );

    const removed = cleanBootstrapTarget(tmp);
    assert.deepEqual(removed.sort(), ["build.sh", "dev"]);
    assert.equal(fs.existsSync(path.join(tmp, "build.sh")), false);
    assert.equal(fs.existsSync(path.join(tmp, "dev")), false);
    assert.equal(
      fs.existsSync(
        path.join(tmp, "VSCode-win32-x64-e43-backup", "Cerberus.exe"),
      ),
      true,
    );
    assert.equal(fs.existsSync(path.join(tmp, "VSCode-win32-x64-e46")), true);
    assert.equal(fs.existsSync(path.join(tmp, "VSCode-win32-x64")), true);
    assert.equal(fs.existsSync(path.join(tmp, "stage-e46")), true);
    assert.equal(fs.existsSync(path.join(tmp, ".git")), true);
    assert.equal(fs.existsSync(path.join(tmp, ".gitignore")), true);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("buildNativeRebuildArgs, buildNativeRebuildEnv, and assertCommandSucceeded enforce Electron 46 rebuild flags", () => {
  const manifest = {
    version: "46.0.0-beta.8",
    arch: "x64",
    nodeAbi: "154",
    nodeGypVersion: "13.2.0",
  };
  const nodeGypBin = "C:\\repo\\.vscodium\\vscode\\build\\npm\\gyp\\node_modules\\node-gyp\\bin\\node-gyp.js";
  const args = buildNativeRebuildArgs({ manifest, nodeGypBin });
  assert.deepEqual(args, [
    nodeGypBin,
    "rebuild",
    "--target=46.0.0-beta.8",
    "--arch=x64",
    "--dist-url=https://electronjs.org/headers",
  ]);

  assert.throws(
    () => buildNativeRebuildArgs({ manifest: { ...manifest, version: "" }, nodeGypBin }),
    /version/i,
  );
  assert.throws(
    () => buildNativeRebuildArgs({ manifest: { ...manifest, arch: "" }, nodeGypBin }),
    /arch/i,
  );
  assert.throws(
    () => buildNativeRebuildArgs({ manifest, nodeGypBin: "" }),
    /nodeGypBin/i,
  );

  const env = buildNativeRebuildEnv({
    baseEnv: { EXISTING: "1" },
    propsPath: "C:\\repo\\.vscodium\\build\\windows\\no_spectre.props",
    compactPath: "C:\\node;C:\\git\\bin",
    pythonExe: "C:\\python311\\python.exe",
    manifest,
  });
  assert.equal(env.EXISTING, "1");
  assert.equal(
    env.ForceImportBeforeCppProps,
    "C:\\repo\\.vscodium\\build\\windows\\no_spectre.props",
  );
  assert.equal(env.npm_config_runtime, "electron");
  assert.equal(env.npm_config_target, "46.0.0-beta.8");
  assert.equal(env.npm_config_arch, "x64");
  assert.equal(env.npm_config_disturl, "https://electronjs.org/headers");
  assert.equal(env.NODE_GYP_FORCE_PYTHON, "C:\\python311\\python.exe");
  assert.equal(env.PATH, "C:\\node;C:\\git\\bin");
  assert.equal(env.Path, "C:\\node;C:\\git\\bin");

  assert.doesNotThrow(() => assertCommandSucceeded({ status: 0 }, "rebuild"));
  assert.throws(
    () => assertCommandSucceeded({ status: 1 }, "node-gyp rebuild (node-pty)"),
    /node-gyp rebuild \(node-pty\).*1/i,
  );
  assert.throws(
    () => assertCommandSucceeded({ status: null, signal: "SIGKILL" }, "rebuild"),
    /SIGKILL/i,
  );
  assert.throws(
    () => assertCommandSucceeded({ error: new Error("ENOENT") }, "rebuild"),
    /ENOENT/i,
  );
});

test("checkBundledNodeGypVersion, collectRootNativeAddons, shouldSkipOptionalNativeAddon, and verifyNativeAddonsWithElectron", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "cerberus-rebuild-helpers-"));
  try {
    const gypPkgDir = path.join(
      tmp,
      "build",
      "npm",
      "gyp",
      "node_modules",
      "node-gyp",
    );
    assert.equal(
      checkBundledNodeGypVersion({ vscodeDir: tmp, expectedVersion: "13.2.0" }).ok,
      false,
    );

    fs.mkdirSync(path.join(gypPkgDir, "bin"), { recursive: true });
    fs.writeFileSync(
      path.join(gypPkgDir, "package.json"),
      JSON.stringify({ name: "node-gyp", version: "11.2.0" }),
    );
    fs.writeFileSync(path.join(gypPkgDir, "bin", "node-gyp.js"), "");
    const mismatch = checkBundledNodeGypVersion({
      vscodeDir: tmp,
      expectedVersion: "13.2.0",
    });
    assert.equal(mismatch.ok, false);
    assert.equal(mismatch.installedVersion, "11.2.0");

    fs.writeFileSync(
      path.join(gypPkgDir, "package.json"),
      JSON.stringify({ name: "node-gyp", version: "13.2.0" }),
    );
    const matched = checkBundledNodeGypVersion({
      vscodeDir: tmp,
      expectedVersion: "13.2.0",
    });
    assert.equal(matched.ok, true);
    assert.equal(matched.installedVersion, "13.2.0");

    // Root native addon discovery + prebuilds exclusion + optional cpu-features skip
    const nodePtyDir = path.join(tmp, "node_modules", "node-pty");
    const bufferutilDir = path.join(tmp, "node_modules", "bufferutil");
    const cpuFeaturesDir = path.join(tmp, "node_modules", "cpu-features");
    fs.mkdirSync(path.join(nodePtyDir, "build", "Release"), { recursive: true });
    fs.mkdirSync(path.join(bufferutilDir, "build", "Release"), { recursive: true });
    fs.mkdirSync(path.join(bufferutilDir, "prebuilds", "darwin-arm64"), { recursive: true });
    fs.mkdirSync(cpuFeaturesDir, { recursive: true });

    fs.writeFileSync(path.join(nodePtyDir, "binding.gyp"), "{}");
    fs.writeFileSync(path.join(nodePtyDir, "build", "Release", "conpty.node"), "");
    fs.writeFileSync(path.join(bufferutilDir, "binding.gyp"), "{}");
    fs.writeFileSync(path.join(bufferutilDir, "build", "Release", "bufferutil.node"), "");
    fs.writeFileSync(
      path.join(bufferutilDir, "prebuilds", "darwin-arm64", "bufferutil.node"),
      "",
    );
    fs.writeFileSync(path.join(cpuFeaturesDir, "binding.gyp"), "{}");
    fs.writeFileSync(path.join(cpuFeaturesDir, "buildcheck.js"), "");

    const rootNodes = collectRootNativeAddons(tmp);
    assert.deepEqual(
      rootNodes,
      [
        path.join(bufferutilDir, "build", "Release", "bufferutil.node"),
        path.join(nodePtyDir, "build", "Release", "conpty.node"),
      ].sort(),
    );

    const lockPackages = {
      "node_modules/cpu-features": { optional: true },
      "node_modules/node-pty": { optional: false },
    };
    assert.equal(
      shouldSkipOptionalNativeAddon({
        vscodeDir: tmp,
        addonDir: cpuFeaturesDir,
        lockPackages,
      }),
      true,
    );
    assert.equal(
      shouldSkipOptionalNativeAddon({
        vscodeDir: tmp,
        addonDir: nodePtyDir,
        lockPackages,
      }),
      false,
    );

    const electronExe = path.join(tmp, ".build", "electron", "Cerberus.exe");
    fs.mkdirSync(path.dirname(electronExe), { recursive: true });
    fs.writeFileSync(electronExe, "");

    const verified = verifyNativeAddonsWithElectron({
      electronExe,
      nodeFiles: rootNodes,
      expectedAbi: "154",
      spawnFn: () => ({
        status: 0,
        stdout: JSON.stringify({
          versions: { modules: "154", electron: "46.0.0-beta.8" },
          loadedCount: 2,
        }),
        stderr: "",
      }),
    });
    assert.equal(verified.ok, true);
    assert.equal(verified.loadedCount, 2);

    assert.throws(
      () =>
        verifyNativeAddonsWithElectron({
          electronExe,
          nodeFiles: rootNodes,
          expectedAbi: "154",
          spawnFn: () => ({
            status: 0,
            stdout: JSON.stringify({
              versions: { modules: "148" },
              loadedCount: 2,
            }),
            stderr: "",
          }),
        }),
      /154.*148|ABI/i,
    );

    assert.throws(
      () =>
        verifyNativeAddonsWithElectron({
          electronExe,
          nodeFiles: rootNodes,
          expectedAbi: "154",
          spawnFn: () => ({
            status: 1,
            stdout: "",
            stderr: "conpty.node failed",
          }),
        }),
      /conpty\.node failed/i,
    );
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("selectDevBuildMode covers all four combinations of vscode/.git and dev/build.env", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "cerberus-build-mode-"));
  try {
    const vscDir = path.join(tmp, ".vscodium");
    fs.mkdirSync(vscDir, { recursive: true });

    // 1. Both missing -> "full"
    assert.equal(selectDevBuildMode({ vscodiumDir: vscDir }), "full");

    // 2. vscode/.git present, dev/build.env missing -> "full"
    fs.mkdirSync(path.join(vscDir, "vscode", ".git"), { recursive: true });
    assert.equal(selectDevBuildMode({ vscodiumDir: vscDir }), "full");

    // 3. vscode/.git missing, dev/build.env present -> "full"
    fs.rmSync(path.join(vscDir, "vscode"), { recursive: true, force: true });
    fs.mkdirSync(path.join(vscDir, "dev"), { recursive: true });
    fs.writeFileSync(path.join(vscDir, "dev", "build.env"), 'MS_TAG="1.143.1"\n');
    assert.equal(selectDevBuildMode({ vscodiumDir: vscDir }), "full");

    // 4. Both present -> "skip-source"
    fs.mkdirSync(path.join(vscDir, "vscode", ".git"), { recursive: true });
    assert.equal(selectDevBuildMode({ vscodiumDir: vscDir }), "skip-source");
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("assertScopedDevBuildCleanup rejects broad VSCode globs and accepts rebranded scoped cleanup", () => {
  for (const broadLine of [
    "rm -rf vscode* VSCode*",
    "  rm -rf vscode* VSCode*",
    "rm -rf vscode-* VSCode-*",
    "    rm -rf vscode-* VSCode-*",
    "  rm -rf VSCode-*",
  ]) {
    assert.throws(
      () => assertScopedDevBuildCleanup(`#!/usr/bin/env bash\n${broadLine}\n`),
      /broad|VSCode/i,
      `Expected broad cleanup line to throw: ${broadLine}`,
    );
  }

  const scoped = [
    "#!/usr/bin/env bash",
    "# previously: rm -rf vscode* VSCode*",
    'if [[ "${SKIP_SOURCE}" == "no" ]]; then',
    '  rm -rf vscode "vscode-${VSCODE_QUALITY}" "vscode-${VSCODE_QUALITY}-min" vscode-insiders*',
    "else",
    '  if [[ "${SKIP_ASSETS}" != "no" ]]; then',
    '    rm -rf "vscode-${VSCODE_QUALITY}" "vscode-${VSCODE_QUALITY}-min" vscode-insiders*',
    "  fi",
    "fi",
  ].join("\n");
  assert.doesNotThrow(() => assertScopedDevBuildCleanup(scoped));
});
