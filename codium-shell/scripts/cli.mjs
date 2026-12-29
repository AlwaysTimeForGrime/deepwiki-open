/** CLI entrypoints for codium-shell Moon tasks: doctor, bootstrap, sync, build, rebuild-native, stage-e46. */

import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

import {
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

const THIS_DIR = path.dirname(fileURLToPath(import.meta.url));
const PROJECT_ROOT = path.resolve(THIS_DIR, "..");
const REPO_ROOT = path.resolve(PROJECT_ROOT, "..");

function parseArgs(argv) {
  const [command, ...rest] = argv;
  const flags = {
    cliOnly: false,
    dryRun: false,
    force: false,
    skipVerify: false,
    root: undefined,
    stage: undefined,
    target: undefined,
  };
  for (let i = 0; i < rest.length; i += 1) {
    const arg = rest[i];
    if (arg === "--dry-run") flags.dryRun = true;
    else if (arg === "--cli-only") flags.cliOnly = true;
    else if (arg === "--force") flags.force = true;
    else if (arg === "--skip-verify") flags.skipVerify = true;
    else if (arg === "--target") {
      if (!rest[i + 1]) throw new Error("--target requires a path argument");
      flags.target = rest[i + 1];
      i += 1;
    } else if (arg === "--root") {
      if (!rest[i + 1]) throw new Error("--root requires a path argument");
      flags.root = rest[i + 1];
      i += 1;
    } else if (!arg.startsWith("-") && !flags.stage) {
      flags.stage = arg;
    }
  }
  return { command, flags };
}

function findWhere(exeName) {
  const res = spawnSync("where.exe", [exeName], { encoding: "utf-8" });
  if (res.status !== 0) return undefined;
  return res.stdout
    .split(/\r?\n/)
    .map((line) => line.trim())
    .find((line) => line.length > 0 && fs.existsSync(line));
}

function findPython311() {
  const uvDir = path.join(
    os.homedir(),
    "AppData",
    "Roaming",
    "uv",
    "python",
  );
  if (fs.existsSync(uvDir)) {
    for (const entry of fs.readdirSync(uvDir).sort().reverse()) {
      if (entry.startsWith("cpython-3.11.")) {
        const exe = path.join(uvDir, entry, "python.exe");
        if (fs.existsSync(exe)) return exe;
      }
    }
  }
  const proc = spawnSync("uv", ["python", "find", "3.11"], {
    encoding: "utf-8",
  });
  if (proc.status === 0) {
    const cand = proc.stdout.trim().split(/\r?\n/)[0]?.trim();
    if (cand && fs.existsSync(cand)) return cand;
  }
  return undefined;
}

function findNvmNodeDir(requiredVersion) {
  const nvmBase =
    process.env.NVM_HOME ||
    path.join(os.homedir(), "AppData", "Local", "Author Software", "nvm");
  const candidate = path.join(nvmBase, "installs", `v${requiredVersion}`);
  if (fs.existsSync(path.join(candidate, "node.exe"))) return candidate;
  const legacy = path.join(nvmBase, `v${requiredVersion}`);
  if (fs.existsSync(path.join(legacy, "node.exe"))) return legacy;
  return undefined;
}

function checkLongPathsEnabled() {
  if (process.platform !== "win32") return true;
  const res = spawnSync(
    "reg",
    [
      "query",
      "HKLM\\SYSTEM\\CurrentControlSet\\Control\\FileSystem",
      "/v",
      "LongPathsEnabled",
    ],
    { encoding: "utf-8" },
  );
  return res.status === 0 && /0x1\b/.test(res.stdout);
}

function collectDoctorChecks(vscodiumDir) {
  const nvmrcPath = path.join(vscodiumDir, ".nvmrc");
  const expectedNode = fs.existsSync(nvmrcPath)
    ? fs.readFileSync(nvmrcPath, "utf-8").trim()
    : "24.18.0";

  const nodeDir = findNvmNodeDir(expectedNode);
  const python311 = findPython311();
  const gitBash = "C:\\Program Files\\Git\\bin\\bash.exe";
  const cargoExe = findWhere("cargo.exe");
  const rustupExe = findWhere("rustup.exe");
  const jqExe = findWhere("jq.exe");
  const sevenZipExe = "C:\\Program Files\\7-Zip\\7z.exe";
  const longPaths = checkLongPathsEnabled();

  const stats = fs.statfsSync(REPO_ROOT);
  const freeGb = (Number(stats.bavail) * Number(stats.bsize)) / 1024 ** 3;

  const compactPath = buildCompactWindowsPath([
    nodeDir,
    "C:\\Program Files\\Git\\bin",
    python311 ? path.dirname(python311) : undefined,
    cargoExe ? path.dirname(cargoExe) : undefined,
    rustupExe ? path.dirname(rustupExe) : undefined,
    jqExe ? path.dirname(jqExe) : undefined,
    fs.existsSync(sevenZipExe) ? path.dirname(sevenZipExe) : undefined,
    "C:\\WINDOWS\\system32",
    "C:\\WINDOWS",
    "C:\\WINDOWS\\System32\\Wbem",
  ]);

  const items = [
    {
      name: `node (${expectedNode})`,
      ok: Boolean(nodeDir),
      detail: nodeDir ?? `missing (run: nvm install ${expectedNode})`,
    },
    {
      name: "python (3.11)",
      ok: Boolean(python311),
      detail: python311 ?? "missing (run: uv python install 3.11)",
    },
    {
      name: "git bash",
      ok: fs.existsSync(gitBash),
      detail: gitBash,
    },
    {
      name: "cargo",
      ok: Boolean(cargoExe),
      detail: cargoExe ?? "missing",
    },
    {
      name: "rustup",
      ok: Boolean(rustupExe),
      detail: rustupExe ?? "missing",
    },
    {
      name: "jq",
      ok: Boolean(jqExe),
      detail: jqExe ?? "missing",
    },
    {
      name: "7z",
      ok: fs.existsSync(sevenZipExe),
      detail: sevenZipExe,
    },
    {
      name: "LongPathsEnabled",
      ok: longPaths,
      detail: longPaths ? "0x1" : "disabled",
    },
    {
      name: "disk free",
      ok: freeGb >= 10,
      detail: `${freeGb.toFixed(2)} GB`,
    },
  ];

  return { items, compactPath, python311, gitBash };
}

function runDoctor() {
  const vscodiumDir = resolveVscodiumDir({ repoRoot: REPO_ROOT });
  const report = collectDoctorChecks(vscodiumDir);
  console.log(`vscodium target: ${vscodiumDir}`);
  for (const item of report.items) {
    console.log(
      `  [${item.ok ? "OK" : "FAIL"}] ${item.name.padEnd(18)} ${item.detail}`,
    );
  }
  console.log(`  compact PATH len: ${report.compactPath.length} chars`);
  if (report.items.some((item) => !item.ok)) {
    process.exitCode = 1;
  }
  return report;
}

async function extractVscodiumArchive(url, targetDir) {
  fs.mkdirSync(targetDir, { recursive: true });
  await new Promise((resolve, reject) => {
    const curl = spawn("curl.exe", ["-fsSL", url], {
      stdio: ["ignore", "pipe", "inherit"],
    });
    const tar = spawn(
      "tar.exe",
      ["-xz", "--strip-components=1", "-C", targetDir],
      { stdio: ["pipe", "inherit", "inherit"] },
    );

    curl.stdout.pipe(tar.stdin);
    curl.once("error", reject);
    tar.once("error", reject);

    let curlCode = null;
    let tarCode = null;
    const maybeDone = () => {
      if (curlCode === null || tarCode === null) return;
      if (curlCode !== 0 || tarCode !== 0) {
        reject(
          new Error(
            `bootstrap archive pipe failed (curl=${curlCode}, tar=${tarCode})`,
          ),
        );
      } else {
        resolve();
      }
    };
    curl.once("close", (code) => {
      curlCode = code ?? 1;
      tar.stdin.end();
      maybeDone();
    });
    tar.once("close", (code) => {
      tarCode = code ?? 1;
      maybeDone();
    });
  });
}

async function runBootstrap(flags) {
  const upstream = JSON.parse(
    fs.readFileSync(path.join(PROJECT_ROOT, "upstream.json"), "utf-8"),
  );
  const url = buildVscodiumArchiveUrl(upstream);
  const targetDir = flags.target
    ? path.resolve(flags.target)
    : resolveVscodiumDir({ repoRoot: REPO_ROOT });

  if (!flags.force && fs.existsSync(path.join(targetDir, "dev", "build.sh"))) {
    console.log(`[codium-shell:bootstrap] Already present at ${targetDir}`);
    return;
  }

  console.log(`[codium-shell:bootstrap] ${url} -> ${targetDir}`);
  if (flags.dryRun) {
    if (flags.force && fs.existsSync(targetDir)) {
      console.log(
        `[codium-shell:bootstrap] (dry-run) Would clean non-preserved entries in ${targetDir} while preserving VSCode-win32-x64-e43-backup, VSCode-win32-x64-e46, VSCode-win32-x64, stage-e46, .git, and .gitignore`,
      );
    }
    return;
  }

  if (flags.force && fs.existsSync(targetDir)) {
    const removed = cleanBootstrapTarget(targetDir);
    console.log(
      `[codium-shell:bootstrap] Cleaned ${removed.length} non-preserved entries in ${targetDir}`,
    );
  }

  await extractVscodiumArchive(url, targetDir);

  if (!fs.existsSync(path.join(targetDir, ".git"))) {
    const gitOpts = { cwd: targetDir, stdio: "inherit" };
    const init = spawnSync("git", ["init", "-q"], gitOpts);
    if (init.status !== 0) throw new Error("git init failed in vscodium dir");
    const excludePath = path.join(targetDir, ".git", "info", "exclude");
    fs.mkdirSync(path.dirname(excludePath), { recursive: true });
    fs.appendFileSync(excludePath, "\nstage-e46/\nVSCode-*\n", "utf-8");
    spawnSync("git", ["config", "user.name", "Cerberus"], gitOpts);
    spawnSync("git", ["config", "user.email", "cerberus@local"], gitOpts);
    spawnSync("git", ["add", "-A"], gitOpts);
    const commit = spawnSync(
      "git",
      ["commit", "-q", "-m", "chore: import upstream vscodium snapshot"],
      gitOpts,
    );
    if (commit.status !== 0) {
      throw new Error("git commit failed in vscodium dir");
    }
  }
}

function findPythonExe() {
  return findWhere("python.exe") ?? findPython311();
}

function runRebrandScript(vscodiumDir, { dryRun = false, appDir = undefined } = {}) {
  const pythonExe = findPythonExe();
  if (!pythonExe) {
    throw new Error("Python executable not found for rebrand_cerberus.py");
  }
  const scriptPath = path.join(THIS_DIR, "rebrand_cerberus.py");
  const args = [scriptPath, "--vscodium-dir", vscodiumDir];
  if (appDir) args.push("--app-dir", appDir);
  if (dryRun) args.push("--dry-run");
  const res = spawnSync(pythonExe, args, { stdio: "inherit" });
  if (res.status !== 0) {
    throw new Error(
      `rebrand_cerberus.py failed with exit code ${String(res.status)}`,
    );
  }
}

function syncVscodiumShellOverlays(vscodiumDir, { dryRun = false } = {}) {
  const srcProps = path.join(PROJECT_ROOT, "overlays", "no_spectre.props");
  const destProps = path.join(vscodiumDir, "build", "windows", "no_spectre.props");
  const cliScriptPath = path.join(vscodiumDir, "build_cli.sh");
  const buildScriptPath = path.join(vscodiumDir, "build.sh");

  console.log(`[codium-shell:sync] Syncing overlays into ${vscodiumDir}`);
  if (dryRun) {
    return;
  }

  fs.mkdirSync(path.dirname(destProps), { recursive: true });
  fs.copyFileSync(srcProps, destProps);

  const nextCli = applyCliBuildOverrides(
    fs.readFileSync(cliScriptPath, "utf-8"),
  );
  fs.writeFileSync(cliScriptPath, nextCli, "utf-8");

  const nextBuild = applyBuildSpectreHook(
    fs.readFileSync(buildScriptPath, "utf-8"),
  );
  fs.writeFileSync(buildScriptPath, nextBuild, "utf-8");
}

function runSync(flags) {
  const vscodiumDir = resolveVscodiumDir({ repoRoot: REPO_ROOT });
  if (!fs.existsSync(path.join(vscodiumDir, "build.sh"))) {
    throw new Error(
      `VSCodium source tree not found at ${vscodiumDir}. Run 'moon run codium-shell:bootstrap' first.`,
    );
  }

  runRebrandScript(vscodiumDir, { dryRun: flags.dryRun });
  syncVscodiumShellOverlays(vscodiumDir, { dryRun: flags.dryRun });

  // Ordering invariant: apply user patches (including 02-electron-46.patch) BEFORE
  // syncElectronOverlays so git apply never conflicts on .npmrc or build/checksums/electron.txt.
  const vscodeDir = path.join(vscodiumDir, "vscode");
  if (fs.existsSync(path.join(vscodeDir, ".git"))) {
    syncUserPatchesInPlace(
      vscodeDir,
      path.join(PROJECT_ROOT, "overlays", "patches"),
      { dryRun: flags.dryRun },
    );
    const manifest = readElectronManifest(PROJECT_ROOT);
    if (flags.dryRun) {
      console.log(
        `[codium-shell:sync] (dry-run) Would sync Electron ${manifest.version} overlays into ${vscodeDir}`,
      );
    } else {
      const overlayRes = syncElectronOverlays({
        projectRoot: PROJECT_ROOT,
        vscodeDir,
        manifest,
      });
      if (overlayRes.changed) {
        console.log(
          `[codium-shell:sync] Synced Electron ${manifest.version} overlays (npmrc=${overlayRes.npmrcUpdated}, checksums=${overlayRes.checksumsUpdated})`,
        );
      }
    }
  }

  if (flags.dryRun) {
    return;
  }

  const appRoot = path.join(vscodiumDir, "VSCode-win32-x64");
  if (syncExtensionPayload({ repoRoot: REPO_ROOT, appRoot })) {
    console.log(
      `[codium-shell:sync] Updated bundled cerberus-ide inside ${appRoot}`,
    );
  }
}

function runBuild(flags) {
  const vscodiumDir = resolveVscodiumDir({ repoRoot: REPO_ROOT });
  const appRoot = path.join(vscodiumDir, "VSCode-win32-x64");
  const report = runDoctor();
  if (report.items.some((item) => !item.ok)) {
    throw new Error("codium-shell:doctor failed prerequisites");
  }
  if (!flags.dryRun) {
    assertTargetNotLocked(appRoot);
  }
  runSync(flags);

  let mode = "cli-only";
  let bashCmd =
    'set -e; . version.sh; export VSCODE_ARCH="${VSCODE_ARCH:-x64}"; export OS_NAME="windows"; export APP_NAME="Cerberus"; cd vscode; . ../build_cli.sh';
  if (!flags.cliOnly) {
    mode = selectDevBuildMode({ vscodiumDir });
    bashCmd = mode === "full" ? "./dev/build.sh" : "./dev/build.sh -s";
    console.log(`[codium-shell:build] dev/build.sh mode=${mode}`);
  }

  if (flags.dryRun) {
    console.log(
      `[codium-shell:build] (dry-run) mode=${mode} cmd=${bashCmd} in ${vscodiumDir}`,
    );
    return;
  }

  if (!flags.cliOnly) {
    const devBuildPath = path.join(vscodiumDir, "dev", "build.sh");
    if (!fs.existsSync(devBuildPath)) {
      throw new Error(`Missing dev/build.sh at ${devBuildPath}`);
    }
    assertScopedDevBuildCleanup(fs.readFileSync(devBuildPath, "utf-8"));
  }

  const tempNpmrc = path.join(os.tmpdir(), "cerberus-vscodium-empty.npmrc");
  fs.writeFileSync(tempNpmrc, "", "utf-8");
  try {
    const res = spawnSync(report.gitBash, ["-c", bashCmd], {
      cwd: vscodiumDir,
      stdio: "inherit",
      env: {
        ...process.env,
        Path: report.compactPath,
        PATH: report.compactPath,
        SHOULD_BUILD_REH: "no",
        SHOULD_BUILD_REH_WEB: "no",
        NPM_CONFIG_USERCONFIG: tempNpmrc,
        NODE_GYP_FORCE_PYTHON: report.python311,
      },
    });
    if (res.status !== 0) {
      throw new Error(`VSCodium build failed with exit code ${String(res.status)}`);
    }
  } finally {
    fs.rmSync(tempNpmrc, { force: true });
  }

  if (syncExtensionPayload({ repoRoot: REPO_ROOT, appRoot })) {
    console.log(
      `[codium-shell:build] Updated bundled cerberus-ide inside ${appRoot}`,
    );
  }

  if (!flags.cliOnly) {
    const manifest = readElectronManifest(PROJECT_ROOT);
    const verified = verifyPackagedArtifacts({
      appRoot,
      expectedVersions: manifest,
    });
    console.log(
      `[codium-shell:build] Verified ${appRoot}: electron=${verified.versions.electron}, chrome=${verified.versions.chrome}, node=${verified.versions.node}, abi=${verified.versions.modules}, nativeAddons=${verified.nativeModulesCount}`,
    );
  }
}

function readExpectedNodeVersion(vscodiumDir) {
  const nvmrcPath = path.join(vscodiumDir, ".nvmrc");
  return fs.existsSync(nvmrcPath)
    ? fs.readFileSync(nvmrcPath, "utf-8").trim()
    : "24.18.0";
}

function resolveExpectedNodeExe(vscodiumDir) {
  const nodeExe = path.join(
    findNvmNodeDir(readExpectedNodeVersion(vscodiumDir)) ?? "",
    process.platform === "win32" ? "node.exe" : "node",
  );
  return fs.existsSync(nodeExe) ? nodeExe : process.execPath;
}

function runGulpTask(vscodeDir, gulpTask, { report, vscodiumDir, dryRun = false }) {
  const resolvedNode = resolveExpectedNodeExe(vscodiumDir);
  const gulpBin = path.join(vscodeDir, "node_modules", "gulp", "bin", "gulp.js");
  if (!dryRun && !fs.existsSync(gulpBin)) {
    throw new Error(
      `VS Code gulp binary not found at ${gulpBin}. Run 'moon run codium-shell:build' first.`,
    );
  }
  const buildEnvPath = path.join(vscodiumDir, "dev", "build.env");
  const buildEnv = fs.existsSync(buildEnvPath)
    ? readBuildEnvFile(fs.readFileSync(buildEnvPath, "utf-8"))
    : {};
  const propsPath = path.join(vscodiumDir, "build", "windows", "no_spectre.props");
  const env = {
    ...process.env,
    Path: report.compactPath,
    PATH: report.compactPath,
    MAX_OLD_SPACE_SIZE: "8192",
    NODE_OPTIONS: "--max-old-space-size=8192",
    VSCODE_PUBLISH_COUNTER: "1",
    VSCODE_SKIP_NODE_VERSION_CHECK: "yes",
    ...(buildEnv.BUILD_SOURCEVERSION
      ? { BUILD_SOURCEVERSION: buildEnv.BUILD_SOURCEVERSION }
      : {}),
    ...(process.platform === "win32" && fs.existsSync(propsPath)
      ? { ForceImportBeforeCppProps: propsPath }
      : {}),
  };

  const args = [
    "--experimental-strip-types",
    "--max-old-space-size=8192",
    gulpBin,
    gulpTask,
  ];
  console.log(`[codium-shell:${gulpTask}] ${resolvedNode} ${args.join(" ")}`);
  if (dryRun) return;

  const res = spawnSync(resolvedNode, args, {
    cwd: vscodeDir,
    stdio: "inherit",
    env,
  });
  if (res.status !== 0) {
    throw new Error(`gulp ${gulpTask} failed with exit code ${String(res.status)}`);
  }
}

function syncUserPatchesInPlace(vscodeDir, patchesDir, { dryRun = false } = {}) {
  const userDir = path.join(patchesDir, "user");
  if (!fs.existsSync(userDir)) return;
  const patches = fs
    .readdirSync(userDir)
    .filter((f) => f.endsWith(".patch"))
    .sort()
    .map((f) => path.join(userDir, f));

  for (const patchPath of patches) {
    const rev = spawnSync("git", ["apply", "--reverse", "--check", patchPath], {
      cwd: vscodeDir,
      stdio: "ignore",
    });
    if (rev.status === 0) continue;

    const fwd = spawnSync("git", ["apply", "--check", patchPath], {
      cwd: vscodeDir,
      encoding: "utf-8",
    });
    if (fwd.status !== 0) {
      throw new Error(
        `User patch ${path.basename(patchPath)} cannot be applied cleanly to ${vscodeDir}; run 'python codium-shell/scripts/rebrand_cerberus.py --reset-vscode && moon run codium-shell:build'.\n${fwd.stderr ?? ""}`,
      );
    }
    console.log(`[codium-shell:pack-client] Applying ${path.basename(patchPath)}`);
    if (!dryRun) {
      const applied = spawnSync("git", ["apply", patchPath], {
        cwd: vscodeDir,
        stdio: "inherit",
      });
      if (applied.status !== 0) {
        throw new Error(`git apply failed for ${patchPath}`);
      }
    }
  }
}

function assertTargetNotLocked(appRoot) {
  if (process.platform !== "win32" || !fs.existsSync(appRoot)) {
    return;
  }
  const escaped = appRoot.replace(/'/g, "''");
  const ps = `Get-Process -ErrorAction SilentlyContinue | Where-Object { $_.Path -and $_.Path.StartsWith('${escaped}', [System.StringComparison]::OrdinalIgnoreCase) } | Select-Object -ExpandProperty ProcessName -Unique`;
  const res = spawnSync("pwsh.exe", ["-NoProfile", "-Command", ps], {
    encoding: "utf-8",
  });
  const procs = (res.stdout ?? "")
    .split(/\r?\n/)
    .map((s) => s.trim())
    .filter(Boolean);
  if (procs.length > 0) {
    throw new Error(
      `Cannot repack ${appRoot} while processes are running (${procs.join(", ")}). Close Cerberus IDE and retry.`,
    );
  }
}

function runPackClient(flags) {
  const vscodiumDir = resolveVscodiumDir({ repoRoot: REPO_ROOT });
  const vscodeDir = path.join(vscodiumDir, "vscode");
  const appRoot = path.join(vscodiumDir, "VSCode-win32-x64");
  const report = collectDoctorChecks(vscodiumDir);
  if (report.items.some((item) => !item.ok)) {
    throw new Error("codium-shell:doctor failed prerequisites");
  }
  if (!flags.dryRun) {
    assertTargetNotLocked(appRoot);
  }
  runSync(flags);

  if (!fs.existsSync(path.join(vscodeDir, ".build", "extensions"))) {
    runGulpTask(vscodeDir, "vscode-min-prepack", {
      report,
      vscodiumDir,
      dryRun: flags.dryRun,
    });
  }
  runGulpTask(vscodeDir, "vscode-win32-x64-min-packing", {
    report,
    vscodiumDir,
    dryRun: flags.dryRun,
  });

  if (flags.dryRun) return;

  const prebuiltCli = path.join(
    vscodeDir,
    "cli",
    "target",
    "x86_64-pc-windows-msvc",
    "release",
    "code.exe",
  );
  const tunnelDest = path.join(appRoot, "bin", "cerberus-tunnel.exe");
  if (fs.existsSync(prebuiltCli)) {
    fs.mkdirSync(path.dirname(tunnelDest), { recursive: true });
    fs.copyFileSync(prebuiltCli, tunnelDest);
    console.log(`[codium-shell:pack-client] Restored ${tunnelDest}`);
  }

  runRebrandScript(vscodiumDir, { dryRun: false });
  if (syncExtensionPayload({ repoRoot: REPO_ROOT, appRoot })) {
    console.log(
      `[codium-shell:pack-client] Updated bundled cerberus-ide inside ${appRoot}`,
    );
  }

  const extCli = path.join(
    REPO_ROOT,
    "ide-extensions",
    "scripts",
    "extensions_cli.py",
  );
  if (report.python311 && fs.existsSync(extCli) && fs.existsSync(path.join(REPO_ROOT, ".extensions"))) {
    const pyExe = findPythonExe() ?? report.python311;
    const syncRes = spawnSync(pyExe, [extCli, "sync"], {
      cwd: path.join(REPO_ROOT, "ide-extensions"),
      stdio: "inherit",
    });
    if (syncRes.status !== 0) {
      throw new Error(`ide-extensions sync after pack-client failed (${String(syncRes.status)})`);
    }
  }
}

function runRebuildNative(flags) {
  if (flags.skipVerify && !flags.dryRun) {
    throw new Error(
      "--skip-verify is only allowed with --dry-run (native ABI verification cannot be bypassed in real runs)",
    );
  }
  const vscodiumDir = resolveVscodiumDir({ repoRoot: REPO_ROOT });
  const vscodeDir = flags.root
    ? path.resolve(flags.root)
    : path.join(vscodiumDir, "vscode");
  if (!fs.existsSync(vscodeDir)) {
    throw new Error(`VS Code source tree not found at ${vscodeDir}`);
  }

  const manifest = readElectronManifest(PROJECT_ROOT);
  const report = collectDoctorChecks(vscodiumDir);
  const resolvedNode = resolveExpectedNodeExe(path.dirname(vscodeDir));

  let gypCheck = checkBundledNodeGypVersion({
    vscodeDir,
    expectedVersion: manifest.nodeGypVersion,
  });
  if (!gypCheck.ok) {
    if (flags.dryRun) {
      throw new Error(
        `Bundled node-gyp version mismatch in ${gypCheck.gypDir}: expected ${manifest.nodeGypVersion}, got ${gypCheck.installedVersion ?? "missing"} (cannot bootstrap in --dry-run mode)`,
      );
    }
    console.log(
      `[codium-shell:rebuild-native] Bootstrapping bundled node-gyp@${manifest.nodeGypVersion} in ${gypCheck.gypDir} (found ${gypCheck.installedVersion ?? "missing"})`,
    );
    const npmCmd = process.platform === "win32" ? "npm.cmd" : "npm";
    const bootstrapRes = spawnSync(npmCmd, ["ci"], {
      cwd: gypCheck.gypDir,
      stdio: "inherit",
      shell: process.platform === "win32",
      env: {
        ...process.env,
        Path: report.compactPath,
        PATH: report.compactPath,
      },
    });
    assertCommandSucceeded(bootstrapRes, "bootstrap bundled node-gyp");
    gypCheck = checkBundledNodeGypVersion({
      vscodeDir,
      expectedVersion: manifest.nodeGypVersion,
    });
    if (!gypCheck.ok) {
      throw new Error(
        `Bundled node-gyp version mismatch after bootstrap in ${gypCheck.gypDir}: expected ${manifest.nodeGypVersion}, got ${gypCheck.installedVersion ?? "missing"}`,
      );
    }
  }

  const candidateProps = [
    path.join(path.dirname(vscodeDir), "build", "windows", "no_spectre.props"),
    path.join(PROJECT_ROOT, "overlays", "no_spectre.props"),
  ];
  const propsPath = candidateProps.find((p) => fs.existsSync(p));
  if (process.platform === "win32" && !propsPath) {
    throw new Error(
      `Missing no_spectre.props (checked ${candidateProps.join(", ")})`,
    );
  }

  const addonDirs = findNativeAddonDirs(vscodeDir);
  if (addonDirs.length === 0) {
    throw new Error(
      `No root native addon directories (binding.gyp) found under ${path.join(vscodeDir, "node_modules")}`,
    );
  }

  let lockPackages = null;
  const lockPath = path.join(vscodeDir, "package-lock.json");
  if (fs.existsSync(lockPath)) {
    try {
      lockPackages = JSON.parse(fs.readFileSync(lockPath, "utf-8")).packages ?? null;
    } catch {
      lockPackages = null;
    }
  }

  const rebuildArgs = buildNativeRebuildArgs({
    manifest,
    nodeGypBin: gypCheck.nodeGypBin,
  });
  const rebuildEnv = buildNativeRebuildEnv({
    baseEnv: process.env,
    propsPath,
    compactPath: report.compactPath,
    pythonExe: report.python311,
    manifest,
  });

  const prefix = flags.dryRun
    ? "[codium-shell:rebuild-native] (dry-run)"
    : "[codium-shell:rebuild-native]";
  console.log(
    `${prefix} Target Electron ${manifest.version} (${manifest.arch}, ABI ${manifest.nodeAbi}), node-gyp@${gypCheck.installedVersion}, ForceImportBeforeCppProps=${propsPath ?? "none"}`,
  );

  for (const addonDir of addonDirs) {
    const relName = path.relative(path.join(vscodeDir, "node_modules"), addonDir);
    if (shouldSkipOptionalNativeAddon({ vscodeDir, addonDir, lockPackages })) {
      console.log(`${prefix} Skipping unbuilt optional native addon: ${relName}`);
      continue;
    }
    console.log(`${prefix} ${relName}: ${resolvedNode} ${rebuildArgs.join(" ")}`);
    if (!flags.dryRun) {
      const res = spawnSync(resolvedNode, rebuildArgs, {
        cwd: addonDir,
        stdio: "inherit",
        env: rebuildEnv,
      });
      assertCommandSucceeded(res, `node-gyp rebuild (${relName})`);
    }
  }

  const postInstallPath = path.join(
    vscodeDir,
    "node_modules",
    "node-pty",
    "scripts",
    "post-install.js",
  );
  if (fs.existsSync(postInstallPath)) {
    console.log(`${prefix} Running node-pty post-install: ${resolvedNode} ${postInstallPath}`);
    if (!flags.dryRun) {
      const res = spawnSync(resolvedNode, [postInstallPath], {
        cwd: path.join(vscodeDir, "node_modules", "node-pty"),
        stdio: "inherit",
        env: rebuildEnv,
      });
      assertCommandSucceeded(res, "node-pty post-install.js");
    }
  }

  const electronExe = path.join(vscodeDir, ".build", "electron", "Cerberus.exe");
  if (!flags.skipVerify && fs.existsSync(electronExe)) {
    const nodeFiles = collectRootNativeAddons(vscodeDir);
    console.log(
      `${prefix} Verifying ${nodeFiles.length} root .node addons via ${electronExe} (ABI ${manifest.nodeAbi})`,
    );
    if (!flags.dryRun) {
      const verified = verifyNativeAddonsWithElectron({
        electronExe,
        nodeFiles,
        expectedAbi: manifest.nodeAbi,
      });
      console.log(
        `[codium-shell:rebuild-native] Verified ${verified.loadedCount} root .node addons cleanly (ABI ${verified.abi})`,
      );
    }
  } else if (flags.skipVerify) {
    console.log(`${prefix} Skipping root .node ABI verification (--skip-verify)`);
  } else {
    console.log(
      `${prefix} Electron binary not present at ${electronExe}; skipping root .node load check`,
    );
  }
}

async function runStageE46(flags) {
  const vscodiumDir = resolveVscodiumDir({ repoRoot: REPO_ROOT });
  const stageDir = path.join(vscodiumDir, "stage-e46");
  const stageVscodeDir = path.join(stageDir, "vscode");
  const stageBuildOutput = path.join(stageDir, "VSCode-win32-x64");
  const stagedAppRoot = path.join(vscodiumDir, "VSCode-win32-x64-e46");

  if (
    path.basename(stageDir) !== "stage-e46" ||
    path.basename(stagedAppRoot) !== "VSCode-win32-x64-e46"
  ) {
    throw new Error("Refusing stage-e46 cleanup outside isolated stage-e46 / VSCode-win32-x64-e46 paths");
  }

  const manifest = readElectronManifest(PROJECT_ROOT);
  const upstream = JSON.parse(
    fs.readFileSync(path.join(PROJECT_ROOT, "upstream.json"), "utf-8"),
  );
  const archiveUrl = buildVscodiumArchiveUrl(upstream);
  const report = collectDoctorChecks(vscodiumDir);
  if (report.items.some((item) => !item.ok)) {
    throw new Error("codium-shell:doctor failed prerequisites");
  }

  const prefix = flags.dryRun
    ? "[codium-shell:stage-e46] (dry-run)"
    : "[codium-shell:stage-e46]";
  console.log(
    `${prefix} Isolated Electron ${manifest.version} (Chromium ${manifest.chromeVersion}, Node ${manifest.nodeVersion}, ABI ${manifest.nodeAbi}) stage build`,
  );
  console.log(
    `${prefix} Stage workspace: ${stageDir} -> ${stagedAppRoot} (daily-driver vscode, VSCode-win32-x64, and VSCode-win32-x64-e43-backup untouched)`,
  );

  if (!flags.dryRun) {
    assertTargetNotLocked(stagedAppRoot);
  }

  // 1. Strictly scoped wipe of ONLY stage-e46 and VSCode-win32-x64-e46
  console.log(`${prefix} [1/11] Cleaning ONLY ${stageDir} and ${stagedAppRoot}`);
  if (!flags.dryRun) {
    fs.rmSync(stageDir, { recursive: true, force: true });
    fs.rmSync(stagedAppRoot, { recursive: true, force: true });
  }

  // 2. Clean VSCodium tarball extraction into stage-e46/
  console.log(`${prefix} [2/11] Extracting ${archiveUrl} -> ${stageDir}`);
  if (!flags.dryRun) {
    await extractVscodiumArchive(archiveUrl, stageDir);
  }

  // 3. Apply Cerberus overlays & rebrand to stage-e46/
  console.log(`${prefix} [3/11] Applying Cerberus rebrand and overlays in ${stageDir}`);
  if (!flags.dryRun) {
    runRebrandScript(stageDir, { dryRun: false });
    syncVscodiumShellOverlays(stageDir, { dryRun: false });
  }

  // 4. Run clean get_repo.sh + version.sh + prepare_vscode.sh (applies 01 & 02-electron-46.patch, installs node-gyp@13.2.0, runs npm ci)
  const prepareBashCmd = [
    "set -ex",
    'export APP_NAME="Cerberus"',
    'export ASSETS_REPOSITORY="cerberus/cerberus"',
    'export BINARY_NAME="cerberus"',
    'export CI_BUILD="no"',
    'export GH_REPO_PATH="cerberus/cerberus"',
    'export ORG_NAME="Cerberus"',
    'export DISABLE_UPDATE="yes"',
    'export OS_NAME="windows"',
    `export VSCODE_ARCH="${manifest.arch}"`,
    'export VSCODE_QUALITY="stable"',
    'export VSCODE_LATEST="no"',
    'export VSCODE_SKIP_NODE_VERSION_CHECK="yes"',
    'export MAX_OLD_SPACE_SIZE="8192"',
    'export NODE_OPTIONS="--max-old-space-size=8192"',
    ". get_repo.sh",
    ". version.sh",
    'echo "MS_TAG=\\"${MS_TAG}\\"" > dev/build.env',
    'echo "MS_COMMIT=\\"${MS_COMMIT}\\"" >> dev/build.env',
    'echo "RELEASE_VERSION=\\"${RELEASE_VERSION}\\"" >> dev/build.env',
    'echo "BUILD_SOURCEVERSION=\\"${BUILD_SOURCEVERSION}\\"" >> dev/build.env',
    ". prepare_vscode.sh",
  ].join("; ");
  console.log(`${prefix} [4/11] Running get_repo.sh + version.sh + prepare_vscode.sh in ${stageDir}`);
  if (!flags.dryRun) {
    const tempNpmrc = path.join(os.tmpdir(), "cerberus-stage-e46-empty.npmrc");
    fs.writeFileSync(tempNpmrc, "", "utf-8");
    try {
      const res = spawnSync(report.gitBash, ["-c", prepareBashCmd], {
        cwd: stageDir,
        stdio: "inherit",
        env: {
          ...process.env,
          Path: report.compactPath,
          PATH: report.compactPath,
          SHOULD_BUILD_REH: "no",
          SHOULD_BUILD_REH_WEB: "no",
          NPM_CONFIG_USERCONFIG: tempNpmrc,
          NODE_GYP_FORCE_PYTHON: report.python311,
        },
      });
      assertCommandSucceeded(res, "stage-e46 get_repo.sh + prepare_vscode.sh");
    } finally {
      fs.rmSync(tempNpmrc, { force: true });
    }
  }

  // 5. Verify/sync Electron overlays (.npmrc & build/checksums/electron.txt) AFTER patches
  console.log(`${prefix} [5/11] Syncing Electron ${manifest.version} overlays into ${stageVscodeDir}`);
  if (!flags.dryRun) {
    syncElectronOverlays({
      projectRoot: PROJECT_ROOT,
      vscodeDir: stageVscodeDir,
      manifest,
    });
  }

  // 6. Download Electron 46.0.0-beta.8 into stage-e46/vscode/.build/electron/
  const resolvedNode = resolveExpectedNodeExe(vscodiumDir);
  console.log(
    `${prefix} [6/11] Downloading Electron ${manifest.version} (${resolvedNode} build/lib/electron.ts ${manifest.arch})`,
  );
  if (!flags.dryRun) {
    const electronEnv = {
      ...process.env,
      Path: report.compactPath,
      PATH: report.compactPath,
      VSCODE_SKIP_NODE_VERSION_CHECK: "yes",
    };
    delete electronEnv.ELECTRON_SKIP_BINARY_DOWNLOAD;
    const electronRes = spawnSync(
      resolvedNode,
      ["build/lib/electron.ts", manifest.arch],
      {
        cwd: stageVscodeDir,
        stdio: "inherit",
        env: electronEnv,
      },
    );
    assertCommandSucceeded(electronRes, "stage-e46 electron download");
  }

  // 7. Rebuild native addons against Electron 46 headers & verify ABI 154 load
  console.log(`${prefix} [7/11] Running rebuild-native --root ${stageVscodeDir}`);
  if (!flags.dryRun) {
    runRebuildNative({
      ...flags,
      root: stageVscodeDir,
      skipVerify: false,
      dryRun: false,
    });
  }

  // 8. Execute production Gulp (core-ci + vscode-win32-x64-min)
  console.log(`${prefix} [8/11] Running gulp core-ci + vscode-win32-x64-min in ${stageVscodeDir}`);
  runGulpTask(stageVscodeDir, "core-ci", {
    report,
    vscodiumDir: stageDir,
    dryRun: flags.dryRun,
  });
  runGulpTask(stageVscodeDir, "vscode-win32-x64-min", {
    report,
    vscodiumDir: stageDir,
    dryRun: flags.dryRun,
  });

  // 9. Move <stage-e46>/VSCode-win32-x64 -> <vscodiumDir>/VSCode-win32-x64-e46
  console.log(`${prefix} [9/11] Moving ${stageBuildOutput} -> ${stagedAppRoot}`);
  if (!flags.dryRun) {
    if (!fs.existsSync(stageBuildOutput)) {
      throw new Error(
        `Expected staged Gulp output not found at ${stageBuildOutput}`,
      );
    }
    fs.renameSync(stageBuildOutput, stagedAppRoot);
  }

  // 10. Apply rebrand_cerberus.py branding & sync cerberus-ide + ide-extensions into VSCode-win32-x64-e46
  console.log(
    `${prefix} [10/11] Applying rebrand branding and syncing cerberus-ide + ide-extensions into ${stagedAppRoot}`,
  );
  if (!flags.dryRun) {
    runRebrandScript(stageDir, { dryRun: false, appDir: stagedAppRoot });
    const extSynced = syncExtensionPayload({
      repoRoot: REPO_ROOT,
      appRoot: stagedAppRoot,
    });
    if (!extSynced) {
      throw new Error(
        `Failed to sync cerberus-ide extension payload into ${stagedAppRoot}`,
      );
    }

    const extCli = path.join(
      REPO_ROOT,
      "ide-extensions",
      "scripts",
      "extensions_cli.py",
    );
    if (fs.existsSync(extCli) && fs.existsSync(path.join(REPO_ROOT, ".extensions"))) {
      const pyExe = findPythonExe() ?? report.python311;
      if (!pyExe) {
        throw new Error("Python executable not found for ide-extensions sync");
      }
      const syncRes = spawnSync(
        pyExe,
        [extCli, "sync", "--app-dir", stagedAppRoot],
        {
          cwd: path.join(REPO_ROOT, "ide-extensions"),
          stdio: "inherit",
        },
      );
      assertCommandSucceeded(syncRes, "ide-extensions sync (stage-e46)");
    }
  }

  // 11. Fail-closed verification of packaged artifacts, ABI 154, and native addons
  console.log(
    `${prefix} [11/11] Verifying packaged Electron ${manifest.version} artifacts in ${stagedAppRoot}`,
  );
  if (!flags.dryRun) {
    const verified = verifyPackagedArtifacts({
      appRoot: stagedAppRoot,
      expectedVersions: manifest,
    });
    console.log(
      `[codium-shell:stage-e46] Verified ${stagedAppRoot}: electron=${verified.versions.electron}, chrome=${verified.versions.chrome}, node=${verified.versions.node}, abi=${verified.versions.modules}, nativeAddons=${verified.nativeModulesCount}`,
    );
  }
}

function runFingerprint(flags) {
  const stage = flags.stage;
  if (stage !== "pack-client") {
    throw new Error("Usage: node scripts/cli.mjs fingerprint pack-client");
  }
  const vscodiumDir = resolveVscodiumDir({ repoRoot: REPO_ROOT });
  const payload = computeClientFingerprint({
    stage,
    vscodiumDir,
    overlaysDir: path.join(PROJECT_ROOT, "overlays"),
    nodeVersion: readExpectedNodeVersion(vscodiumDir),
  });
  console.log(JSON.stringify(payload));
}

const { command, flags } = parseArgs(process.argv.slice(2));
switch (command) {
  case "doctor":
    runDoctor();
    break;
  case "bootstrap":
    await runBootstrap(flags);
    break;
  case "sync":
    runSync(flags);
    break;
  case "pack-client":
    runPackClient(flags);
    break;
  case "fingerprint":
    runFingerprint(flags);
    break;
  case "build":
    runBuild(flags);
    break;
  case "rebuild-native":
    runRebuildNative(flags);
    break;
  case "stage-e46":
    await runStageE46(flags);
    break;
  default:
    console.error(
      "Usage: node scripts/cli.mjs <doctor|bootstrap|sync|pack-client|fingerprint|build|rebuild-native|stage-e46>",
    );
    process.exit(2);
}
