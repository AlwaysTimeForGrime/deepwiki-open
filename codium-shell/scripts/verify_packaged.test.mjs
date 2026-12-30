import assert from "node:assert/strict";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import test from "node:test";

import { readElectronManifest, verifyPackagedArtifacts } from "./lib.mjs";
import {
  ALL_VERIFIED_EXTENSIONS,
  CORE_REQUIRED_EXTENSIONS,
  PRIVATE_EXTENSIONS,
  assertGate4Parity,
  assertLogFilesCaptured,
  assertNoBlockedVsCodeFileRequests,
  buildIsolatedElectronEnv,
  collectBundledExtensionIds,
  evaluateExtensionInventory,
  formatVerificationSummary,
  hasExtensionId,
  parseVerifyArgs,
  scanLogsForMissingApiProposals,
} from "./verify_packaged.mjs";

test("parseVerifyArgs validates required --exe, strict --profile, and optional --e43-exe", () => {
  const pub = parseVerifyArgs([
    "--exe",
    "C:\\app\\Cerberus.exe",
    "--profile",
    "public-ci",
  ]);
  assert.deepEqual(pub, {
    exePath: "C:\\app\\Cerberus.exe",
    profile: "public-ci",
    e43ExePath: undefined,
  });

  const rel = parseVerifyArgs([
    "--exe=C:\\e46\\Cerberus.exe",
    "--profile=release",
    "--e43-exe=C:\\e43\\Cerberus.exe",
  ]);
  assert.deepEqual(rel, {
    exePath: "C:\\e46\\Cerberus.exe",
    profile: "release",
    e43ExePath: "C:\\e43\\Cerberus.exe",
  });

  const relSpace = parseVerifyArgs([
    "--profile",
    "release",
    "--exe",
    "C:\\e46\\Cerberus.exe",
    "--e43-exe",
    "C:\\e43\\Cerberus.exe",
  ]);
  assert.deepEqual(relSpace, {
    exePath: "C:\\e46\\Cerberus.exe",
    profile: "release",
    e43ExePath: "C:\\e43\\Cerberus.exe",
  });

  // Missing --exe fails closed
  assert.throws(
    () => parseVerifyArgs(["--profile", "public-ci"]),
    /--exe/i,
  );

  // Missing --profile fails closed
  assert.throws(
    () => parseVerifyArgs(["--exe", "C:\\app\\Cerberus.exe"]),
    /--profile/i,
  );

  // Invalid --profile fails closed
  for (const bad of ["ci", "dev", "prod", "PUBLIC-CI", ""]) {
    assert.throws(
      () =>
        parseVerifyArgs([
          "--exe",
          "C:\\app\\Cerberus.exe",
          "--profile",
          bad,
        ]),
      /profile/i,
    );
  }

  // Missing flag value fails closed
  assert.throws(
    () => parseVerifyArgs(["--exe", "--profile", "release"]),
    /--exe/i,
  );
  assert.throws(
    () =>
      parseVerifyArgs([
        "--exe",
        "C:\\app\\Cerberus.exe",
        "--profile",
        "release",
        "--e43-exe",
      ]),
    /--e43-exe/i,
  );

  // Unknown flag or stray positional fails closed
  assert.throws(
    () =>
      parseVerifyArgs([
        "--exe",
        "C:\\app\\Cerberus.exe",
        "--profile",
        "public-ci",
        "--unknown-flag",
      ]),
    /unknown/i,
  );
  assert.throws(
    () =>
      parseVerifyArgs([
        "--exe",
        "C:\\app\\Cerberus.exe",
        "--profile",
        "public-ci",
        "extra-positional",
      ]),
    /unexpected/i,
  );
});

test("collectBundledExtensionIds scans valid extension package.json dirs and supports case-insensitive lookup", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "cerberus-ext-scan-"));
  try {
    // Non-existent extensions dir returns empty Set
    assert.equal(collectBundledExtensionIds(tmp).size, 0);

    const extRoot = path.join(tmp, "resources", "app", "extensions");
    fs.mkdirSync(extRoot, { recursive: true });

    const writeExt = (dirName, pkgObj) => {
      const dir = path.join(extRoot, dirName);
      fs.mkdirSync(dir, { recursive: true });
      if (pkgObj !== undefined) {
        fs.writeFileSync(
          path.join(dir, "package.json"),
          typeof pkgObj === "string" ? pkgObj : JSON.stringify(pkgObj),
        );
      }
    };

    writeExt("cerberus-ide", { publisher: "cerberus", name: "cerberus-ide" });
    writeExt("ms-python.python", { publisher: "ms-python", name: "python" });
    writeExt("TypeScriptTeam.native-preview", {
      publisher: "TypeScriptTeam",
      name: "native-preview",
    });
    // Invalid entries that must be ignored
    writeExt("no-package-json", undefined);
    writeExt("bad-json", "{ not json");
    writeExt("missing-publisher", { name: "only-name" });
    writeExt("missing-name", { publisher: "only-pub" });
    writeExt("empty-publisher", { publisher: "   ", name: "x" });
    fs.writeFileSync(path.join(extRoot, "stray-file.txt"), "ignore me");

    const ids = collectBundledExtensionIds(tmp);
    assert.ok(ids instanceof Set);
    assert.equal(ids.size, 3);
    assert.equal(ids.has("cerberus.cerberus-ide"), true);
    assert.equal(ids.has("ms-python.python"), true);
    assert.equal(ids.has("TypeScriptTeam.native-preview"), true);

    assert.equal(hasExtensionId(ids, "TypeScriptTeam.native-preview"), true);
    assert.equal(hasExtensionId(ids, "typescriptteam.native-preview"), true);
    assert.equal(hasExtensionId(ids, "TYPESCRIPTTEAM.NATIVE-PREVIEW"), true);
    assert.equal(hasExtensionId(ids, "ms-python.vscode-pylance"), false);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("evaluateExtensionInventory enforces public-ci SKIPPED semantics vs release hard FAIL", () => {
  assert.deepEqual(CORE_REQUIRED_EXTENSIONS, [
    "cerberus.cerberus-ide",
    "ms-python.python",
    "ms-python.vscode-python-envs",
  ]);
  assert.deepEqual(PRIVATE_EXTENSIONS, [
    "ms-python.vscode-pylance",
    "TypeScriptTeam.native-preview",
  ]);
  assert.equal(ALL_VERIFIED_EXTENSIONS.length, 5);

  // public-ci with only core extensions: private extensions are SKIPPED, NEVER in passedIds
  const pubCoreOnly = evaluateExtensionInventory({
    presentIds: new Set([
      "cerberus.cerberus-ide",
      "ms-python.python",
      "ms-python.vscode-python-envs",
    ]),
    profile: "public-ci",
  });
  assert.deepEqual(pubCoreOnly.passedIds, [
    "cerberus.cerberus-ide",
    "ms-python.python",
    "ms-python.vscode-python-envs",
  ]);
  assert.deepEqual(pubCoreOnly.skippedIds, [
    "ms-python.vscode-pylance",
    "TypeScriptTeam.native-preview",
  ]);
  assert.deepEqual(pubCoreOnly.missingRequiredIds, []);
  for (const skipped of pubCoreOnly.skippedIds) {
    assert.equal(
      pubCoreOnly.passedIds.includes(skipped),
      false,
      `Skipped extension ${skipped} must NEVER appear in passedIds`,
    );
  }

  // public-ci with 1 private extension present (case-insensitive match)
  const pubPartial = evaluateExtensionInventory({
    presentIds: new Set([
      "cerberus.cerberus-ide",
      "ms-python.python",
      "ms-python.vscode-python-envs",
      "typescriptteam.native-preview",
    ]),
    profile: "public-ci",
  });
  assert.deepEqual(pubPartial.passedIds, [
    "cerberus.cerberus-ide",
    "ms-python.python",
    "ms-python.vscode-python-envs",
    "TypeScriptTeam.native-preview",
  ]);
  assert.deepEqual(pubPartial.skippedIds, ["ms-python.vscode-pylance"]);
  assert.deepEqual(pubPartial.missingRequiredIds, []);

  // public-ci with missing core extension -> hard FAIL
  assert.throws(
    () =>
      evaluateExtensionInventory({
        presentIds: new Set(["cerberus.cerberus-ide", "ms-python.python"]),
        profile: "public-ci",
      }),
    /ms-python\.vscode-python-envs/i,
  );

  // release with all 5 present (case-insensitive native-preview) -> PASS
  const relFull = evaluateExtensionInventory({
    presentIds: new Set([
      "cerberus.cerberus-ide",
      "ms-python.python",
      "ms-python.vscode-python-envs",
      "ms-python.vscode-pylance",
      "typescriptteam.native-preview",
    ]),
    profile: "release",
  });
  assert.deepEqual(relFull.passedIds, [
    "cerberus.cerberus-ide",
    "ms-python.python",
    "ms-python.vscode-python-envs",
    "ms-python.vscode-pylance",
    "TypeScriptTeam.native-preview",
  ]);
  assert.deepEqual(relFull.skippedIds, []);
  assert.deepEqual(relFull.missingRequiredIds, []);

  // release with missing Pylance -> hard FAIL
  assert.throws(
    () =>
      evaluateExtensionInventory({
        presentIds: new Set([
          "cerberus.cerberus-ide",
          "ms-python.python",
          "ms-python.vscode-python-envs",
          "TypeScriptTeam.native-preview",
        ]),
        profile: "release",
      }),
    /ms-python\.vscode-pylance/i,
  );

  // release with missing TypeScriptTeam.native-preview -> hard FAIL
  assert.throws(
    () =>
      evaluateExtensionInventory({
        presentIds: new Set([
          "cerberus.cerberus-ide",
          "ms-python.python",
          "ms-python.vscode-python-envs",
          "ms-python.vscode-pylance",
        ]),
        profile: "release",
      }),
    /TypeScriptTeam\.native-preview/i,
  );

  // Invalid profile fails closed
  assert.throws(
    () =>
      evaluateExtensionInventory({
        presentIds: new Set(ALL_VERIFIED_EXTENSIONS),
        profile: "invalid-profile",
      }),
    /profile/i,
  );
});

test("scanLogsForMissingApiProposals catches our 5 extensions and ignores unrelated upstream noise", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "cerberus-log-audit-"));
  try {
    const nested = path.join(tmp, "window1", "exthost");
    fs.mkdirSync(nested, { recursive: true });
    fs.writeFileSync(
      path.join(nested, "exthost.log"),
      [
        "2026-12-29 [info] Extension host started",
        "2026-12-29 [warning] Via 'product.json#extensionEnabledApiProposals' extension 'github.vscode-pull-request-github' wants API proposal 'contribShareMenu' but that proposal DOES NOT EXIST.",
        "2026-12-29 [error] Extension 'unrelated.other' wants API proposal 'fooBar' but that proposal DOES NOT EXIST.",
      ].join("\n"),
    );

    // Upstream github noise only -> 0 violations
    const clean = scanLogsForMissingApiProposals(tmp, ALL_VERIFIED_EXTENSIONS);
    assert.deepEqual(clean, []);

    // Add violation for one of our 5 verified extensions (case-insensitive)
    fs.writeFileSync(
      path.join(tmp, "main.log"),
      [
        "2026-12-29 [error] Extension 'ms-python.vscode-pylance' wants API proposal 'chatParticipantPrivate' but that proposal DOES NOT EXIST.",
        "2026-12-29 [warning] Via 'product.json#extensionEnabledApiProposals' extension 'typescriptteam.native-preview' wants API proposal 'experimentalTs' but that proposal DOES NOT EXIST.",
      ].join("\n"),
    );

    const violations = scanLogsForMissingApiProposals(
      tmp,
      ALL_VERIFIED_EXTENSIONS,
    );
    assert.equal(violations.length, 2);
    assert.equal(violations[0].extensionId, "ms-python.vscode-pylance");
    assert.equal(violations[0].proposalName, "chatParticipantPrivate");
    assert.equal(violations[1].extensionId, "typescriptteam.native-preview");
    assert.equal(violations[1].proposalName, "experimentalTs");

    // Also detects violations passed via extraLogText (captured stdout/stderr)
    const fromStdout = scanLogsForMissingApiProposals(
      path.join(tmp, "nonexistent-dir"),
      ALL_VERIFIED_EXTENSIONS,
      "Extension 'cerberus.cerberus-ide' wants API proposal 'fakeProposal' but that proposal DOES NOT EXIST.",
    );
    assert.equal(fromStdout.length, 1);
    assert.equal(fromStdout[0].extensionId, "cerberus.cerberus-ide");
    assert.equal(fromStdout[0].proposalName, "fakeProposal");
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("formatVerificationSummary prints SKIPPED (never PASS) for absent private extensions in public-ci and PASS for TypeScript LSP smoke", () => {
  const text = formatVerificationSummary({
    profile: "public-ci",
    exePath: "C:\\staged\\Cerberus.exe",
    e43ExePath: undefined,
    gate1: {
      status: "PASS",
      nativeModulesCount: 5,
      versions: {
        electron: "46.0.0-beta.8",
        chrome: "160.0.8195.45",
        node: "26.15.1",
        modules: "154",
      },
      inventory: {
        passedIds: [
          "cerberus.cerberus-ide",
          "ms-python.python",
          "ms-python.vscode-python-envs",
        ],
        skippedIds: [
          "ms-python.vscode-pylance",
          "TypeScriptTeam.native-preview",
        ],
        missingRequiredIds: [],
      },
    },
    gate2: {
      status: "PASS",
      terminalPid: 12345,
      webviewUserAgent: "Mozilla/5.0 Chrome/160.0.8195.45",
    },
    gate3: {
      status: "PASS",
      mode: "same-version",
    },
    gate4: {
          mlGoldenPath: {
        status: "PASS",
        debugpyVersion: "2026.7.0-dev",
        debugStarted: true,
        debugMarkerValue: "2",
        notebookType: "jupyter-notebook",
        notebookCells: 2,
        pyprojectPresent: true,
        elapsedMs: 900,
      },
          pyreflyLspSmoke: {
        status: "PASS",
        symbol: "cerberus_probe",
        languageId: "python",
        elapsedMs: 1400,
        hoverCount: 1,
        diagnosticCount: 1,
        serverProcessCount: 1,
      },
      status: "PASS",
      extensions: {
        "cerberus.cerberus-ide": { status: "PASS" },
        "ms-python.python": { status: "PASS" },
        "ms-python.vscode-python-envs": { status: "PASS" },
        "ms-python.vscode-pylance": {
          status: "SKIPPED",
          reason: "absent in public-ci",
        },
        "TypeScriptTeam.native-preview": {
          status: "SKIPPED",
          reason: "absent in public-ci",
        },
      },
      lspSmoke: {
        status: "PASS",
        symbol: "cerberusProbe",
        languageId: "typescript",
        elapsedMs: 1250,
      },
      pylanceLspSmoke: {
        status: "SKIPPED",
        reason: "absent in public-ci",
      },
      apiProposalViolations: [],
    },
  });

  assert.match(text, /\[SKIPPED\].*ms-python\.vscode-pylance/);
  assert.match(text, /\[SKIPPED\].*TypeScriptTeam\.native-preview/);
  assert.match(text, /\[SKIPPED\].*Pylance LSP smoke/i);
  assert.match(text, /\[PASS\].*LSP smoke.*typescript.*cerberusProbe/i);
  assert.match(text, /\[PASS\].*Pyrefly LSP smoke.*python.*cerberus_probe/i);
  assert.match(text, /\[PASS\].*ML golden path.*debugpy/i);
  assert.doesNotMatch(text, /\[PASS\].*ms-python\.vscode-pylance/);
  assert.doesNotMatch(text, /\[PASS\].*TypeScriptTeam\.native-preview/);
});

test("formatVerificationSummary prints PASS for all 5 extensions, TypeScript LSP smoke, and Pylance LSP smoke in release profile", () => {
  const text = formatVerificationSummary({
    profile: "release",
    exePath: "C:\\staged\\Cerberus.exe",
    e43ExePath: "C:\\e43\\Cerberus.exe",
    gate1: {
      status: "PASS",
      nativeModulesCount: 5,
      versions: {
        electron: "46.0.0-beta.8",
        chrome: "160.0.8195.45",
        node: "26.15.1",
        modules: "154",
      },
      inventory: {
        passedIds: [...ALL_VERIFIED_EXTENSIONS],
        skippedIds: [],
        missingRequiredIds: [],
      },
    },
    gate2: {
      status: "PASS",
      terminalPid: 54321,
      webviewUserAgent: "Mozilla/5.0 Chrome/160.0.8195.45",
    },
    gate3: {
      status: "PASS",
      mode: "e43-to-e46-and-cold-restart",
    },
    gate4: {
          mlGoldenPath: {
        status: "PASS",
        debugpyVersion: "2026.7.0-dev",
        debugStarted: true,
        debugMarkerValue: "2",
        notebookType: "jupyter-notebook",
        notebookCells: 2,
        pyprojectPresent: true,
        elapsedMs: 900,
      },
          pyreflyLspSmoke: {
        status: "PASS",
        symbol: "cerberus_probe",
        languageId: "python",
        elapsedMs: 1400,
        hoverCount: 1,
        diagnosticCount: 1,
        serverProcessCount: 1,
      },
      status: "PASS",
      extensions: {
        "cerberus.cerberus-ide": { status: "PASS", version: "0.1.0" },
        "ms-python.python": { status: "PASS", version: "2026.4.0" },
        "ms-python.vscode-python-envs": { status: "PASS", version: "1.0.0" },
        "ms-python.vscode-pylance": { status: "PASS", version: "2026.4.102" },
        "TypeScriptTeam.native-preview": { status: "PASS", version: "0.2026.0" },
      },
      lspSmoke: {
        status: "PASS",
        symbol: "cerberusProbe",
        languageId: "typescript",
        elapsedMs: 900,
      },
      pylanceLspSmoke: {
        status: "PASS",
        symbol: "cerberus_probe",
        languageId: "python",
        elapsedMs: 2100,
        hoverCount: 1,
        serverProcessCount: 1,
      },
      apiProposalViolations: [],
    },
  });

  for (const id of ALL_VERIFIED_EXTENSIONS) {
    assert.match(text, new RegExp(`\\[PASS\\].*${id.replace(/\./g, "\\.")}`));
  }
  assert.match(text, /\[PASS\].*LSP smoke.*typescript.*cerberusProbe/i);
  assert.match(text, /\[PASS\].*Pylance LSP smoke.*python.*cerberus_probe/i);
  assert.match(text, /\[PASS\].*Pyrefly LSP smoke.*python.*cerberus_probe/i);
  assert.match(text, /\[PASS\].*ML golden path.*debugpy/i);
  assert.doesNotMatch(text, /\[SKIPPED\]/);
});

test("Gate 1 fail-closed integration: verifyPackagedArtifacts + evaluateExtensionInventory reject bad ABI, missing conpty, missing .node, or missing payload", () => {
  const projectRoot = path.resolve(import.meta.dirname, "..");
  const manifest = readElectronManifest(projectRoot);
  assert.equal(manifest.nodeAbi, "154");

  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "cerberus-gate1-fc-"));
  try {
    const appRoot = path.join(tmp, "VSCode-win32-x64-e46");
    const extRoot = path.join(appRoot, "resources", "app", "extensions");
    const cerbDir = path.join(extRoot, "cerberus-ide");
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
    fs.mkdirSync(path.join(cerbDir, "dist"), { recursive: true });
    fs.mkdirSync(path.join(cerbDir, "themes", "uboat"), { recursive: true });
    fs.mkdirSync(conptyDir, { recursive: true });
    fs.writeFileSync(path.join(appRoot, "Cerberus.exe"), "");
    fs.writeFileSync(
      path.join(cerbDir, "package.json"),
      JSON.stringify({ publisher: "cerberus", name: "cerberus-ide" }),
    );
    fs.writeFileSync(path.join(cerbDir, "dist", "extension.cjs"), "// ok");
    fs.writeFileSync(
      path.join(cerbDir, "themes", "uboat", "uboat-icon-theme.json"),
      "{}",
    );
    fs.writeFileSync(path.join(conptyDir, "conpty.dll"), "");
    fs.writeFileSync(path.join(conptyDir, "OpenConsole.exe"), "");
    fs.writeFileSync(path.join(path.dirname(conptyDir), "conpty.node"), "");

    // Wrong ABI (!== "154") fails closed
    assert.throws(
      () =>
        verifyPackagedArtifacts({
          appRoot,
          expectedVersions: manifest,
          spawnFn: () => ({
            status: 0,
            stdout: JSON.stringify({
              versions: {
                electron: manifest.version,
                chrome: manifest.chromeVersion,
                node: manifest.nodeVersion,
                modules: "148",
              },
              loadedCount: 1,
            }),
            stderr: "",
          }),
        }),
      /154.*148|modules/i,
    );

    // Valid artifacts + missing Python extensions fail closed in inventory check
    const artifactResult = verifyPackagedArtifacts({
      appRoot,
      expectedVersions: manifest,
      spawnFn: () => ({
        status: 0,
        stdout: JSON.stringify({
          versions: {
            electron: manifest.version,
            chrome: manifest.chromeVersion,
            node: manifest.nodeVersion,
            modules: manifest.nodeAbi,
          },
          loadedCount: 1,
        }),
        stderr: "",
      }),
    });
    assert.equal(artifactResult.ok, true);

    const presentIds = collectBundledExtensionIds(appRoot);
    assert.throws(
      () => evaluateExtensionInventory({ presentIds, profile: "public-ci" }),
      /ms-python\.python/i,
    );
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("buildIsolatedElectronEnv scrubs VS Code/Electron host leak vars while preserving safe vars and applying overrides", () => {
  const baseEnv = {
    PATH: "C:\\Windows\\System32",
    TEMP: "C:\\Temp",
    ELECTRON_RUN_AS_NODE: "1",
    VSCODE_DEV: "1",
    NODE_ENV: "development",
    VSCODE_CLI: "1",
    VSCODE_PORTABLE: "D:\\portable-code",
    VSCODE_APPDATA: "C:\\Users\\user\\AppData\\Roaming",
    VSCODE_EXTENSIONS: "C:\\Users\\user\\.vscode\\extensions",
    VSCODE_IPC_HOOK: "\\\\.\\pipe\\vscode-ipc",
    VSCODE_IPC_HOOK_CLI: "\\\\.\\pipe\\vscode-cli",
    VSCODE_LOGS: "C:\\Users\\user\\logs",
    VSCODE_NLS_CONFIG: '{"locale":"en"}',
    ELECTRON_NO_ASAR: "1",
    vscode_portable: "D:\\lowercase-portable",
  };

  const isolated = buildIsolatedElectronEnv(baseEnv, {
    ELECTRON_ENABLE_LOGGING: "1",
    CERBERUS_VERIFY_PHASE: "verify-all",
  });

  // Safe vars & overrides preserved
  assert.equal(isolated.PATH, "C:\\Windows\\System32");
  assert.equal(isolated.TEMP, "C:\\Temp");
  assert.equal(isolated.ELECTRON_ENABLE_LOGGING, "1");
  assert.equal(isolated.CERBERUS_VERIFY_PHASE, "verify-all");

  // All 12 hazardous env vars (including mixed-case duplicates) scrubbed
  const scrubbedKeys = [
    "ELECTRON_RUN_AS_NODE",
    "VSCODE_DEV",
    "NODE_ENV",
    "VSCODE_CLI",
    "VSCODE_PORTABLE",
    "VSCODE_APPDATA",
    "VSCODE_EXTENSIONS",
    "VSCODE_IPC_HOOK",
    "VSCODE_IPC_HOOK_CLI",
    "VSCODE_LOGS",
    "VSCODE_NLS_CONFIG",
    "ELECTRON_NO_ASAR",
    "vscode_portable",
  ];
  for (const key of scrubbedKeys) {
    assert.equal(
      Object.prototype.hasOwnProperty.call(isolated, key),
      false,
      `Expected ${key} to be scrubbed from isolated Electron env`,
    );
  }

  // Does not mutate caller baseEnv
  assert.equal(baseEnv.VSCODE_PORTABLE, "D:\\portable-code");
});

test("assertGate4Parity enforces bundled extension activation parity and LSP smoke PASS under both public-ci and release", () => {
  // Clean pass when all Gate 1 passedIds match Gate 4 PASS and lspSmoke PASS (public-ci with absent privates)
  assert.doesNotThrow(() =>
    assertGate4Parity({
      inventory: {
        passedIds: [
          "cerberus.cerberus-ide",
          "ms-python.python",
          "ms-python.vscode-python-envs",
        ],
        skippedIds: [
          "ms-python.vscode-pylance",
          "TypeScriptTeam.native-preview",
        ],
        missingRequiredIds: [],
      },
      gate4: {
            mlGoldenPath: {
        status: "PASS",
        debugpyVersion: "2026.7.0-dev",
        debugStarted: true,
        debugMarkerValue: "2",
        notebookType: "jupyter-notebook",
        notebookCells: 2,
        pyprojectPresent: true,
        elapsedMs: 900,
      },
            pyreflyLspSmoke: {
        status: "PASS",
        symbol: "cerberus_probe",
        languageId: "python",
        elapsedMs: 1400,
        hoverCount: 1,
        diagnosticCount: 1,
        serverProcessCount: 1,
      },
        extensions: {
          "cerberus.cerberus-ide": { status: "PASS" },
          "ms-python.python": { status: "PASS" },
          "ms-python.vscode-python-envs": { status: "PASS" },
          "ms-python.vscode-pylance": { status: "SKIPPED" },
          "TypeScriptTeam.native-preview": { status: "SKIPPED" },
        },
        lspSmoke: {
          status: "PASS",
          symbol: "cerberusProbe",
          languageId: "typescript",
        },
        pylanceLspSmoke: {
          status: "SKIPPED",
          reason: "absent in public-ci",
        },
      },
    }),
  );

  // Clean pass when all 5 bundled + both LSP smokes PASS (release)
  assert.doesNotThrow(() =>
    assertGate4Parity({
      inventory: {
        passedIds: [...ALL_VERIFIED_EXTENSIONS],
        skippedIds: [],
        missingRequiredIds: [],
      },
      gate4: {
            mlGoldenPath: {
        status: "PASS",
        debugpyVersion: "2026.7.0-dev",
        debugStarted: true,
        debugMarkerValue: "2",
        notebookType: "jupyter-notebook",
        notebookCells: 2,
        pyprojectPresent: true,
        elapsedMs: 900,
      },
            pyreflyLspSmoke: {
        status: "PASS",
        symbol: "cerberus_probe",
        languageId: "python",
        elapsedMs: 1400,
        hoverCount: 1,
        diagnosticCount: 1,
        serverProcessCount: 1,
      },
        extensions: {
          "cerberus.cerberus-ide": { status: "PASS" },
          "ms-python.python": { status: "PASS" },
          "ms-python.vscode-python-envs": { status: "PASS" },
          "ms-python.vscode-pylance": { status: "PASS" },
          "TypeScriptTeam.native-preview": { status: "PASS" },
        },
        lspSmoke: {
          status: "PASS",
          symbol: "cerberusProbe",
          languageId: "typescript",
        },
        pylanceLspSmoke: {
          status: "PASS",
          symbol: "cerberus_probe",
          languageId: "python",
        },
      },
    }),
  );

  // Bundled private extension silently degraded to SKIPPED in Gate 4 -> must FAIL
  assert.throws(
    () =>
      assertGate4Parity({
        inventory: {
          passedIds: [
            "cerberus.cerberus-ide",
            "ms-python.python",
            "ms-python.vscode-python-envs",
            "TypeScriptTeam.native-preview",
          ],
          skippedIds: ["ms-python.vscode-pylance"],
          missingRequiredIds: [],
        },
        gate4: {
              mlGoldenPath: {
        status: "PASS",
        debugpyVersion: "2026.7.0-dev",
        debugStarted: true,
        debugMarkerValue: "2",
        notebookType: "jupyter-notebook",
        notebookCells: 2,
        pyprojectPresent: true,
        elapsedMs: 900,
      },
              pyreflyLspSmoke: {
        status: "PASS",
        symbol: "cerberus_probe",
        languageId: "python",
        elapsedMs: 1400,
        hoverCount: 1,
        diagnosticCount: 1,
        serverProcessCount: 1,
      },
          extensions: {
            "cerberus.cerberus-ide": { status: "PASS" },
            "ms-python.python": { status: "PASS" },
            "ms-python.vscode-python-envs": { status: "PASS" },
            "ms-python.vscode-pylance": { status: "SKIPPED" },
            "TypeScriptTeam.native-preview": { status: "SKIPPED" },
          },
          lspSmoke: {
            status: "PASS",
            symbol: "cerberusProbe",
            languageId: "typescript",
          },
          pylanceLspSmoke: {
            status: "SKIPPED",
            reason: "absent in public-ci",
          },
        },
      }),
    /TypeScriptTeam\.native-preview/i,
  );

  // Bundled Pylance failed activation in release -> must FAIL
  assert.throws(
    () =>
      assertGate4Parity({
        inventory: {
          passedIds: [...ALL_VERIFIED_EXTENSIONS],
          skippedIds: [],
          missingRequiredIds: [],
        },
        gate4: {
              mlGoldenPath: {
        status: "PASS",
        debugpyVersion: "2026.7.0-dev",
        debugStarted: true,
        debugMarkerValue: "2",
        notebookType: "jupyter-notebook",
        notebookCells: 2,
        pyprojectPresent: true,
        elapsedMs: 900,
      },
              pyreflyLspSmoke: {
        status: "PASS",
        symbol: "cerberus_probe",
        languageId: "python",
        elapsedMs: 1400,
        hoverCount: 1,
        diagnosticCount: 1,
        serverProcessCount: 1,
      },
          extensions: {
            "cerberus.cerberus-ide": { status: "PASS" },
            "ms-python.python": { status: "PASS" },
            "ms-python.vscode-python-envs": { status: "PASS" },
            "ms-python.vscode-pylance": { status: "FAIL" },
            "TypeScriptTeam.native-preview": { status: "PASS" },
          },
          lspSmoke: {
            status: "PASS",
            symbol: "cerberusProbe",
            languageId: "typescript",
          },
          pylanceLspSmoke: {
            status: "PASS",
            symbol: "cerberus_probe",
            languageId: "python",
          },
        },
      }),
    /ms-python\.vscode-pylance/i,
  );

  // Missing or non-PASS lspSmoke fails closed under public-ci
  for (const badLspSmoke of [
    undefined,
    { status: "SKIPPED" },
    { status: "FAIL", reason: "timeout" },
  ]) {
    assert.throws(
      () =>
        assertGate4Parity({
          inventory: {
            passedIds: [
              "cerberus.cerberus-ide",
              "ms-python.python",
              "ms-python.vscode-python-envs",
            ],
            skippedIds: [
              "ms-python.vscode-pylance",
              "TypeScriptTeam.native-preview",
            ],
            missingRequiredIds: [],
          },
          gate4: {
                mlGoldenPath: {
        status: "PASS",
        debugpyVersion: "2026.7.0-dev",
        debugStarted: true,
        debugMarkerValue: "2",
        notebookType: "jupyter-notebook",
        notebookCells: 2,
        pyprojectPresent: true,
        elapsedMs: 900,
      },
                pyreflyLspSmoke: {
        status: "PASS",
        symbol: "cerberus_probe",
        languageId: "python",
        elapsedMs: 1400,
        hoverCount: 1,
        diagnosticCount: 1,
        serverProcessCount: 1,
      },
            extensions: {
              "cerberus.cerberus-ide": { status: "PASS" },
              "ms-python.python": { status: "PASS" },
              "ms-python.vscode-python-envs": { status: "PASS" },
              "ms-python.vscode-pylance": { status: "SKIPPED" },
              "TypeScriptTeam.native-preview": { status: "SKIPPED" },
            },
            lspSmoke: badLspSmoke,
            pylanceLspSmoke: {
              status: "SKIPPED",
              reason: "absent in public-ci",
            },
          },
        }),
      /lspSmoke|LSP smoke/i,
    );
  }

  // Missing or non-PASS lspSmoke fails closed under release
  assert.throws(
    () =>
      assertGate4Parity({
        inventory: {
          passedIds: [...ALL_VERIFIED_EXTENSIONS],
          skippedIds: [],
          missingRequiredIds: [],
        },
        gate4: {
              mlGoldenPath: {
        status: "PASS",
        debugpyVersion: "2026.7.0-dev",
        debugStarted: true,
        debugMarkerValue: "2",
        notebookType: "jupyter-notebook",
        notebookCells: 2,
        pyprojectPresent: true,
        elapsedMs: 900,
      },
              pyreflyLspSmoke: {
        status: "PASS",
        symbol: "cerberus_probe",
        languageId: "python",
        elapsedMs: 1400,
        hoverCount: 1,
        diagnosticCount: 1,
        serverProcessCount: 1,
      },
          extensions: {
            "cerberus.cerberus-ide": { status: "PASS" },
            "ms-python.python": { status: "PASS" },
            "ms-python.vscode-python-envs": { status: "PASS" },
            "ms-python.vscode-pylance": { status: "PASS" },
            "TypeScriptTeam.native-preview": { status: "PASS" },
          },
          lspSmoke: { status: "FAIL" },
          pylanceLspSmoke: {
            status: "PASS",
            symbol: "cerberus_probe",
            languageId: "python",
          },
        },
      }),
    /lspSmoke|LSP smoke/i,
  );

  // Bundled Pylance present but LSP smoke missing or non-PASS fails closed
  for (const badPylanceSmoke of [
    undefined,
    { status: "SKIPPED" },
    { status: "FAIL", reason: "server exited" },
  ]) {
    assert.throws(
      () =>
        assertGate4Parity({
          inventory: {
            passedIds: [...ALL_VERIFIED_EXTENSIONS],
            skippedIds: [],
            missingRequiredIds: [],
          },
          gate4: {
                mlGoldenPath: {
        status: "PASS",
        debugpyVersion: "2026.7.0-dev",
        debugStarted: true,
        debugMarkerValue: "2",
        notebookType: "jupyter-notebook",
        notebookCells: 2,
        pyprojectPresent: true,
        elapsedMs: 900,
      },
                pyreflyLspSmoke: {
        status: "PASS",
        symbol: "cerberus_probe",
        languageId: "python",
        elapsedMs: 1400,
        hoverCount: 1,
        diagnosticCount: 1,
        serverProcessCount: 1,
      },
            extensions: {
              "cerberus.cerberus-ide": { status: "PASS" },
              "ms-python.python": { status: "PASS" },
              "ms-python.vscode-python-envs": { status: "PASS" },
              "ms-python.vscode-pylance": { status: "PASS" },
              "TypeScriptTeam.native-preview": { status: "PASS" },
            },
            lspSmoke: {
              status: "PASS",
              symbol: "cerberusProbe",
              languageId: "typescript",
            },
            pylanceLspSmoke: badPylanceSmoke,
          },
        }),
      /pylanceLspSmoke|Pylance LSP smoke/i,
    );
  }

  // Public-ci without Pylance must report pylanceLspSmoke SKIPPED, never PASS or missing
  for (const wrongPylanceSmoke of [
    undefined,
    { status: "PASS", symbol: "cerberus_probe", languageId: "python" },
    { status: "FAIL", reason: "unexpected" },
  ]) {
    assert.throws(
      () =>
        assertGate4Parity({
          inventory: {
            passedIds: [
              "cerberus.cerberus-ide",
              "ms-python.python",
              "ms-python.vscode-python-envs",
            ],
            skippedIds: [
              "ms-python.vscode-pylance",
              "TypeScriptTeam.native-preview",
            ],
            missingRequiredIds: [],
          },
          gate4: {
                mlGoldenPath: {
        status: "PASS",
        debugpyVersion: "2026.7.0-dev",
        debugStarted: true,
        debugMarkerValue: "2",
        notebookType: "jupyter-notebook",
        notebookCells: 2,
        pyprojectPresent: true,
        elapsedMs: 900,
      },
                pyreflyLspSmoke: {
        status: "PASS",
        symbol: "cerberus_probe",
        languageId: "python",
        elapsedMs: 1400,
        hoverCount: 1,
        diagnosticCount: 1,
        serverProcessCount: 1,
      },
            extensions: {
              "cerberus.cerberus-ide": { status: "PASS" },
              "ms-python.python": { status: "PASS" },
              "ms-python.vscode-python-envs": { status: "PASS" },
              "ms-python.vscode-pylance": { status: "SKIPPED" },
              "TypeScriptTeam.native-preview": { status: "SKIPPED" },
            },
            lspSmoke: {
              status: "PASS",
              symbol: "cerberusProbe",
              languageId: "typescript",
            },
            pylanceLspSmoke: wrongPylanceSmoke,
          },
        }),
      /pylanceLspSmoke|Pylance LSP smoke/i,
    );
  }

  // Missing or non-PASS Pyrefly smoke fails closed under both profiles
  for (const badPyreflySmoke of [
    undefined,
    { status: "FAIL", reason: "bundled pyrefly missing" },
    { status: "SKIPPED" },
  ]) {
    assert.throws(
      () =>
        assertGate4Parity({
          inventory: {
            passedIds: [
              "cerberus.cerberus-ide",
              "ms-python.python",
              "ms-python.vscode-python-envs",
            ],
            skippedIds: [
              "ms-python.vscode-pylance",
              "TypeScriptTeam.native-preview",
            ],
            missingRequiredIds: [],
          },
          gate4: {
                mlGoldenPath: {
        status: "PASS",
        debugpyVersion: "2026.7.0-dev",
        debugStarted: true,
        debugMarkerValue: "2",
        notebookType: "jupyter-notebook",
        notebookCells: 2,
        pyprojectPresent: true,
        elapsedMs: 900,
      },
            extensions: {
              "cerberus.cerberus-ide": { status: "PASS" },
              "ms-python.python": { status: "PASS" },
              "ms-python.vscode-python-envs": { status: "PASS" },
              "ms-python.vscode-pylance": { status: "SKIPPED" },
              "TypeScriptTeam.native-preview": { status: "SKIPPED" },
            },
            lspSmoke: {
              status: "PASS",
              symbol: "cerberusProbe",
              languageId: "typescript",
            },
            pylanceLspSmoke: {
              status: "SKIPPED",
              reason: "absent in public-ci",
            },
            pyreflyLspSmoke: badPyreflySmoke,
          },
        }),
      /pyreflyLspSmoke|Pyrefly LSP smoke/i,
    );
  }

  // Missing or non-PASS ML golden path fails closed
  for (const badGoldenPath of [
    undefined,
    { status: "FAIL", reason: "debugpy did not run" },
    { status: "SKIPPED" },
  ]) {
    assert.throws(
      () =>
        assertGate4Parity({
          inventory: {
            passedIds: [
              "cerberus.cerberus-ide",
              "ms-python.python",
              "ms-python.vscode-python-envs",
            ],
            skippedIds: [
              "ms-python.vscode-pylance",
              "TypeScriptTeam.native-preview",
            ],
            missingRequiredIds: [],
          },
          gate4: {
            extensions: {
              "cerberus.cerberus-ide": { status: "PASS" },
              "ms-python.python": { status: "PASS" },
              "ms-python.vscode-python-envs": { status: "PASS" },
              "ms-python.vscode-pylance": { status: "SKIPPED" },
              "TypeScriptTeam.native-preview": { status: "SKIPPED" },
            },
            lspSmoke: {
              status: "PASS",
              symbol: "cerberusProbe",
              languageId: "typescript",
            },
            pylanceLspSmoke: {
              status: "SKIPPED",
              reason: "absent in public-ci",
            },
            pyreflyLspSmoke: {
              status: "PASS",
              symbol: "cerberus_probe",
              languageId: "python",
            },
            mlGoldenPath: badGoldenPath,
          },
        }),
      /mlGoldenPath|ML golden path/i,
    );
  }
});

test("assertNoBlockedVsCodeFileRequests passes on clean logs and fails closed on Chromium 160 worker regression signatures", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "cerberus-worker-logs-"));
  try {
    const nested = path.join(tmp, "window1", "renderer");
    fs.mkdirSync(nested, { recursive: true });
    fs.writeFileSync(
      path.join(nested, "renderer.log"),
      "2026-12-29 [info] Editor worker initialized cleanly\n",
    );
    fs.writeFileSync(
      path.join(tmp, "main.txt"),
      "2026-12-29 [info] Main process ready\n",
    );
    // Non-log/txt files are ignored
    fs.writeFileSync(
      path.join(tmp, "ignored.json"),
      JSON.stringify({ note: "Blocked vscode-file request" }),
    );

    assert.doesNotThrow(() =>
      assertNoBlockedVsCodeFileRequests(tmp, "clean stdout\n"),
    );

    // Fails closed when extraText contains Blocked vscode-file request
    assert.throws(
      () =>
        assertNoBlockedVsCodeFileRequests(
          tmp,
          "[error] Blocked vscode-file request vscode-file://vscode-app/out/vs/editor/common/services/editorWebWorkerMain.js",
        ),
      /Blocked vscode-file request/i,
    );

    // Fails closed when extraText contains Failed to fetch dynamically imported module
    assert.throws(
      () =>
        assertNoBlockedVsCodeFileRequests(
          tmp,
          "TypeError: Failed to fetch dynamically imported module: vscode-file://vscode-app/out/vs/editor/common/services/editorWebWorkerMain.js",
        ),
      /Failed to fetch dynamically imported module/i,
    );

    // Fails closed when nested .log file contains Blocked vscode-file request
    const blockedLogPath = path.join(nested, "main.log");
    fs.writeFileSync(
      blockedLogPath,
      "2026-12-29 [error] Blocked vscode-file request vscode-file://vscode-app/out/vs/workbench/services/textMate/browser/backgroundTokenization/worker/textMateTokenizationWorker.workerMain.js\n",
    );
    assert.throws(
      () => assertNoBlockedVsCodeFileRequests(tmp),
      /Blocked vscode-file request.*main\.log/is,
    );
    fs.rmSync(blockedLogPath, { force: true });

    // Fails closed when .txt file contains Failed to fetch dynamically imported module
    fs.writeFileSync(
      path.join(tmp, "worker-err.txt"),
      "Error: Failed to fetch dynamically imported module: vscode-file://vscode-app/out/worker.js\n",
    );
    assert.throws(
      () => assertNoBlockedVsCodeFileRequests(tmp),
      /Failed to fetch dynamically imported module.*worker-err\.txt/is,
    );
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test("assertLogFilesCaptured fails closed when --logsPath contains zero log files", () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), "cerberus-empty-logs-"));
  try {
    assert.throws(() => assertLogFilesCaptured(tmp), /no log files/i);
    assert.throws(
      () => assertLogFilesCaptured(path.join(tmp, "missing-dir")),
      /no log files/i,
    );

    const nested = path.join(tmp, "window1");
    fs.mkdirSync(nested, { recursive: true });
    fs.writeFileSync(path.join(nested, "exthost.log"), "ok\n");
    assert.equal(assertLogFilesCaptured(tmp), 1);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});
