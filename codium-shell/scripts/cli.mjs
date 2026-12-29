/** CLI entrypoints for codium-shell Moon tasks: doctor, bootstrap, sync, build. */

import { spawn, spawnSync } from "node:child_process";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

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

const THIS_DIR = path.dirname(fileURLToPath(import.meta.url));
const PROJECT_ROOT = path.resolve(THIS_DIR, "..");
const REPO_ROOT = path.resolve(PROJECT_ROOT, "..");

function parseArgs(argv) {
  const [command, ...rest] = argv;
  const flags = {
    cliOnly: false,
    dryRun: false,
    force: false,
    stage: undefined,
    target: undefined,
  };
  for (let i = 0; i < rest.length; i += 1) {
    const arg = rest[i];
    if (arg === "--dry-run") flags.dryRun = true;
    else if (arg === "--cli-only") flags.cliOnly = true;
    else if (arg === "--force") flags.force = true;
    else if (arg === "--target" && rest[i + 1]) {
      flags.target = rest[i + 1];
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
    return;
  }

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

  if (!fs.existsSync(path.join(targetDir, ".git"))) {
    const gitOpts = { cwd: targetDir, stdio: "inherit" };
    const init = spawnSync("git", ["init", "-q"], gitOpts);
    if (init.status !== 0) throw new Error("git init failed in vscodium dir");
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

function runRebrandScript(vscodiumDir, { dryRun = false } = {}) {
  const pythonExe = findPythonExe();
  if (!pythonExe) {
    throw new Error("Python executable not found for rebrand_cerberus.py");
  }
  const scriptPath = path.join(THIS_DIR, "rebrand_cerberus.py");
  const args = [scriptPath, "--vscodium-dir", vscodiumDir];
  if (dryRun) args.push("--dry-run");
  const res = spawnSync(pythonExe, args, { stdio: "inherit" });
  if (res.status !== 0) {
    throw new Error(
      `rebrand_cerberus.py failed with exit code ${String(res.status)}`,
    );
  }
}

function runSync(flags) {
  const vscodiumDir = resolveVscodiumDir({ repoRoot: REPO_ROOT });
  if (!fs.existsSync(path.join(vscodiumDir, "build.sh"))) {
    throw new Error(
      `VSCodium source tree not found at ${vscodiumDir}. Run 'moon run codium-shell:bootstrap' first.`,
    );
  }

  runRebrandScript(vscodiumDir, { dryRun: flags.dryRun });

  const srcProps = path.join(PROJECT_ROOT, "overlays", "no_spectre.props");
  const destProps = path.join(vscodiumDir, "build", "windows", "no_spectre.props");
  const cliScriptPath = path.join(vscodiumDir, "build_cli.sh");
  const buildScriptPath = path.join(vscodiumDir, "build.sh");

  console.log(`[codium-shell:sync] Syncing overlays into ${vscodiumDir}`);
  if (flags.dryRun) {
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

  const appRoot = path.join(vscodiumDir, "VSCode-win32-x64");
  if (syncExtensionPayload({ repoRoot: REPO_ROOT, appRoot })) {
    console.log(
      `[codium-shell:sync] Updated bundled cerberus-ide inside ${appRoot}`,
    );
  }
}

function runBuild(flags) {
  const vscodiumDir = resolveVscodiumDir({ repoRoot: REPO_ROOT });
  const report = runDoctor();
  if (report.items.some((item) => !item.ok)) {
    throw new Error("codium-shell:doctor failed prerequisites");
  }
  runSync(flags);

  const bashCmd = flags.cliOnly
    ? 'set -e; . version.sh; export VSCODE_ARCH="${VSCODE_ARCH:-x64}"; export OS_NAME="windows"; export APP_NAME="Cerberus"; cd vscode; . ../build_cli.sh'
    : "./dev/build.sh -s";

  if (flags.dryRun) {
    console.log(`[codium-shell:build] (dry-run) ${bashCmd} in ${vscodiumDir}`);
    return;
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

  const appRoot = path.join(vscodiumDir, "VSCode-win32-x64");
  if (syncExtensionPayload({ repoRoot: REPO_ROOT, appRoot })) {
    console.log(
      `[codium-shell:build] Updated bundled cerberus-ide inside ${appRoot}`,
    );
  }
}

function readExpectedNodeVersion(vscodiumDir) {
  const nvmrcPath = path.join(vscodiumDir, ".nvmrc");
  return fs.existsSync(nvmrcPath)
    ? fs.readFileSync(nvmrcPath, "utf-8").trim()
    : "24.18.0";
}

function runGulpTask(vscodeDir, gulpTask, { report, vscodiumDir, dryRun = false }) {
  const nodeExe = path.join(
    findNvmNodeDir(readExpectedNodeVersion(vscodiumDir)) ?? "",
    process.platform === "win32" ? "node.exe" : "node",
  );
  const resolvedNode = fs.existsSync(nodeExe) ? nodeExe : process.execPath;
  const gulpBin = path.join(vscodeDir, "node_modules", "gulp", "bin", "gulp.js");
  if (!fs.existsSync(gulpBin)) {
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
  syncUserPatchesInPlace(
    vscodeDir,
    path.join(PROJECT_ROOT, "overlays", "patches"),
    { dryRun: flags.dryRun },
  );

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
  default:
    console.error(
      "Usage: node scripts/cli.mjs <doctor|bootstrap|sync|pack-client|fingerprint|build>",
    );
    process.exit(2);
}
