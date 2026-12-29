/** Shared pure helpers for Cerberus custom VSCodium build tasks. */

import { spawnSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

export const BOOTSTRAP_PRESERVED_ENTRIES = Object.freeze([
  ".git",
  ".gitignore",
  "VSCode-win32-x64",
  "VSCode-win32-x64-e43-backup",
  "VSCode-win32-x64-e46",
  "stage-e46",
]);

export function isBootstrapPreservedEntry(entryName) {
  if (!entryName || typeof entryName !== "string") return false;
  if (BOOTSTRAP_PRESERVED_ENTRIES.includes(entryName)) return true;
  if (entryName.startsWith("VSCode-")) return true;
  return false;
}

export function cleanBootstrapTarget(targetDir) {
  if (!fs.existsSync(targetDir)) return [];
  const removed = [];
  for (const entry of fs.readdirSync(targetDir)) {
    if (isBootstrapPreservedEntry(entry)) continue;
    fs.rmSync(path.join(targetDir, entry), { recursive: true, force: true });
    removed.push(entry);
  }
  return removed;
}

/** Choose full vs skip-source dev/build.sh mode based on bootstrap/env state. */
export function selectDevBuildMode({ vscodiumDir }) {
  if (!vscodiumDir || typeof vscodiumDir !== "string") {
    throw new Error("selectDevBuildMode requires vscodiumDir path");
  }
  const hasVscodeGit = fs.existsSync(path.join(vscodiumDir, "vscode", ".git"));
  const hasBuildEnv = fs.existsSync(path.join(vscodiumDir, "dev", "build.env"));
  return hasVscodeGit && hasBuildEnv ? "skip-source" : "full";
}

/** Fail closed if dev/build.sh still contains broad unquoted VSCode* rm globs. */
export function assertScopedDevBuildCleanup(buildShText) {
  if (typeof buildShText !== "string") {
    throw new Error("assertScopedDevBuildCleanup requires build.sh text");
  }
  const lines = buildShText.split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    const trimmed = lines[i].trim();
    if (!trimmed || trimmed.startsWith("#")) continue;
    const isRmRf =
      /\brm\s+-[a-zA-Z]*r[a-zA-Z]*f\b/.test(trimmed) ||
      /\brm\s+-[a-zA-Z]*f[a-zA-Z]*r\b/.test(trimmed);
    if (isRmRf && /(?:^|\s)VSCode-?\*(?=\s|$|;)/.test(trimmed)) {
      throw new Error(
        `Refusing to run dev/build.sh with broad VSCode cleanup glob at line ${i + 1}: ${trimmed}`,
      );
    }
  }
}

export function buildVscodiumArchiveUrl(upstream) {
  const repo = upstream?.repo?.trim();
  const commit = upstream?.commit?.trim();
  if (!repo || !commit) {
    throw new Error("upstream.json must specify non-empty repo and commit");
  }
  return `https://github.com/${repo}/archive/${commit}.tar.gz`;
}

export function resolveVscodiumDir({
  repoRoot,
  env = process.env,
  exists = fs.existsSync,
}) {
  const override = env.CERBERUS_VSCODIUM_DIR?.trim();
  if (override) {
    return path.resolve(repoRoot, override);
  }
  const inRepo = path.join(repoRoot, ".vscodium");
  if (exists(inRepo)) {
    return inRepo;
  }
  const sibling = path.resolve(repoRoot, "..", "vscodium");
  if (exists(sibling)) {
    return sibling;
  }
  return inRepo;
}

export function buildCompactWindowsPath(entries) {
  const seen = new Set();
  const clean = [];
  for (const raw of entries) {
    const entry = raw?.trim();
    if (!entry) continue;
    const key = entry.toLowerCase();
    if (!seen.has(key)) {
      seen.add(key);
      clean.push(entry);
    }
  }
  return clean.join(";");
}

export function applyCliBuildOverrides(scriptText) {
  let next = scriptText.replace(
    /^export VSCODE_CLI_CFLAGS="\/guard:cf \/Qspectre"$/m,
    'export VSCODE_CLI_CFLAGS="/guard:cf"',
  );
  next = next.replace(
    /^  export VSCODE_CLI_CFLAGS="\/guard:cf \/Qspectre"$/m,
    '  export VSCODE_CLI_CFLAGS="/guard:cf"',
  );
  next = next.replace(
    /^mkdir openssl$/m,
    "rm -rf openssl\nmkdir -p openssl",
  );
  return next;
}

export function applyBuildSpectreHook(scriptText) {
  if (scriptText.includes("ForceImportBeforeCppProps")) {
    return scriptText;
  }
  const match = /^([ \t]*)export MAX_OLD_SPACE_SIZE=.*$/m.exec(scriptText);
  if (!match) {
    return scriptText;
  }
  const indent = match[1] ?? "";
  return scriptText.replace(
    match[0],
    [
      match[0],
      "",
      `${indent}if [[ "\${OS_NAME}" == "windows" ]]; then`,
      `${indent}  export ForceImportBeforeCppProps="$( cygpath -w "$( pwd )/build/windows/no_spectre.props" )"`,
      `${indent}fi`,
    ].join("\n"),
  );
}

export function syncExtensionPayload({ repoRoot, appRoot }) {
  const extensionsDir = path.join(appRoot, "resources", "app", "extensions");
  if (!fs.existsSync(extensionsDir)) {
    return false;
  }
  const srcRoot = path.join(repoRoot, "cerberus-ide");
  const pkgPath = path.join(srcRoot, "package.json");
  const bundlePath = path.join(srcRoot, "dist", "extension.cjs");
  if (!fs.existsSync(pkgPath) || !fs.existsSync(bundlePath)) {
    throw new Error(
      "cerberus-ide must be built before syncing into VSCodium (missing dist/extension.cjs)",
    );
  }
  const destRoot = path.join(extensionsDir, "cerberus-ide");
  fs.mkdirSync(path.join(destRoot, "dist"), { recursive: true });
  fs.copyFileSync(pkgPath, path.join(destRoot, "package.json"));
  fs.copyFileSync(bundlePath, path.join(destRoot, "dist", "extension.cjs"));
  const themesSrc = path.join(srcRoot, "themes");
  const themesDest = path.join(destRoot, "themes");
  fs.rmSync(themesDest, { recursive: true, force: true });
  if (fs.existsSync(themesSrc)) {
    fs.cpSync(themesSrc, themesDest, { recursive: true });
  }
  return true;
}

export function readBuildEnvFile(envText) {
  const result = {};
  for (const rawLine of envText.split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#")) continue;
    const eq = line.indexOf("=");
    if (eq <= 0) continue;
    const key = line.slice(0, eq).trim();
    let val = line.slice(eq + 1).trim();
    if (
      (val.startsWith('"') && val.endsWith('"')) ||
      (val.startsWith("'") && val.endsWith("'"))
    ) {
      val = val.slice(1, -1);
    }
    result[key] = val;
  }
  return result;
}

function sha256File(filePath) {
  const h = crypto.createHash("sha256");
  h.update(fs.readFileSync(filePath));
  return h.digest("hex");
}

function listFilesSorted(dirPath) {
  if (!fs.existsSync(dirPath)) return [];
  const results = [];
  const walk = (current) => {
    for (const entry of fs.readdirSync(current, { withFileTypes: true })) {
      const full = path.join(current, entry.name);
      if (entry.isDirectory()) {
        walk(full);
      } else if (entry.isFile()) {
        results.push(full);
      }
    }
  };
  walk(dirPath);
  results.sort();
  return results;
}

function isRelevantVscodePath(relPath) {
  const normalized = relPath.replace(/\\/g, "/");
  if (
    normalized.startsWith(".build/") ||
    normalized.startsWith("out") ||
    normalized.startsWith("cli/target/") ||
    normalized.startsWith("cli/openssl/") ||
    normalized.endsWith(".bak")
  ) {
    return false;
  }
  return (
    normalized.startsWith("src/") ||
    normalized.startsWith("build/") ||
    normalized.startsWith("resources/") ||
    normalized === "package.json" ||
    normalized === "gulpfile.mjs"
  );
}

export function fingerprintVscodeCheckout(vscodeDir) {
  if (!fs.existsSync(path.join(vscodeDir, "package.json"))) {
    return "missing";
  }
  const h = crypto.createHash("sha256");
  const head = spawnSync("git", ["rev-parse", "HEAD"], {
    cwd: vscodeDir,
    encoding: "utf-8",
  });
  h.update(`head:${head.status === 0 ? head.stdout.trim() : "no-head"}\n`);

  const status = spawnSync("git", ["status", "--porcelain=v1", "-z"], {
    cwd: vscodeDir,
  });
  if (status.status === 0) {
    const tokens = status.stdout.toString("latin1").split("\0");
    const entries = [];
    for (let i = 0; i < tokens.length; i += 1) {
      const line = tokens[i];
      if (!line) continue;
      const code = line.slice(0, 2);
      const rel = line.slice(3).replace(/\\/g, "/");
      if ((code.startsWith("R") || code.startsWith("C")) && i + 1 < tokens.length) {
        i += 1;
      }
      if (!isRelevantVscodePath(rel)) continue;
      entries.push([code, rel]);
    }
    entries.sort((a, b) => (a[0] + a[1]).localeCompare(b[0] + b[1]));
    for (const [code, rel] of entries) {
      h.update(`status:${code}:${rel}\n`);
      const target = path.join(vscodeDir, rel);
      if (!code.includes("D") && fs.existsSync(target) && fs.statSync(target).isFile()) {
        h.update(sha256File(target));
      }
    }
  }
  return h.digest("hex");
}

const REQUIRED_ELECTRON_MANIFEST_FIELDS = [
  "version",
  "arch",
  "nodeAbi",
  "chromeMajor",
  "chromeVersion",
  "nodeVersion",
  "nodeGypVersion",
  "checksumsFile",
];

const ELECTRON_HEADERS_DISTURL = "https://electronjs.org/headers";

export function readElectronManifest(projectRoot) {
  const manifestPath = path.join(projectRoot, "electron.json");
  if (!fs.existsSync(manifestPath)) {
    throw new Error(`Missing Electron manifest: ${manifestPath}`);
  }
  let raw;
  try {
    raw = JSON.parse(fs.readFileSync(manifestPath, "utf-8"));
  } catch (err) {
    throw new Error(
      `Invalid JSON in Electron manifest ${manifestPath}: ${err.message}`,
    );
  }
  if (!raw || typeof raw !== "object" || Array.isArray(raw)) {
    throw new Error(`Electron manifest ${manifestPath} must be a JSON object`);
  }

  const manifest = {};
  for (const field of REQUIRED_ELECTRON_MANIFEST_FIELDS) {
    const val = raw[field];
    if (typeof val !== "string" || val.trim().length === 0) {
      throw new Error(
        `Electron manifest ${manifestPath} must specify non-empty string "${field}"`,
      );
    }
    manifest[field] = val.trim();
  }
  if (typeof raw.msBuildId !== "string") {
    throw new Error(
      `Electron manifest ${manifestPath} must specify string "msBuildId" (may be "")`,
    );
  }
  manifest.msBuildId = raw.msBuildId;
  return manifest;
}

function updateNpmrcText(existingText, manifest) {
  const desired = {
    disturl: `disturl="${ELECTRON_HEADERS_DISTURL}"`,
    target: `target="${manifest.version}"`,
    arch: `arch="${manifest.arch}"`,
    ms_build_id: `ms_build_id="${manifest.msBuildId}"`,
  };
  const eol = existingText.includes("\r\n") ? "\r\n" : "\n";
  const hasContent = existingText.length > 0;
  const rawLines = hasContent ? existingText.split(/\r?\n/) : [];
  const hadTrailingNewline =
    hasContent && rawLines.length > 0 && rawLines[rawLines.length - 1] === "";
  if (hadTrailingNewline) {
    rawLines.pop();
  }

  const seen = new Set();
  const outLines = rawLines.map((line) => {
    const match = /^\s*(disturl|target|arch|ms_build_id)\s*=/.exec(line);
    if (!match) return line;
    const key = match[1];
    seen.add(key);
    return desired[key];
  });

  for (const key of ["disturl", "target"]) {
    if (!seen.has(key)) {
      outLines.push(desired[key]);
      seen.add(key);
    }
  }

  if (!seen.has("arch")) {
    const targetIdx = outLines.findIndex((l) => /^\s*target\s*=/.test(l));
    if (targetIdx >= 0) {
      outLines.splice(targetIdx + 1, 0, desired.arch);
    } else {
      outLines.push(desired.arch);
    }
    seen.add("arch");
  }

  if (!seen.has("ms_build_id")) {
    outLines.push(desired.ms_build_id);
    seen.add("ms_build_id");
  }

  return outLines.join(eol) + eol;
}

export function syncElectronOverlays({ projectRoot, vscodeDir, manifest }) {
  if (
    !manifest ||
    typeof manifest.version !== "string" ||
    !manifest.version.trim() ||
    typeof manifest.arch !== "string" ||
    !manifest.arch.trim() ||
    typeof manifest.msBuildId !== "string" ||
    typeof manifest.checksumsFile !== "string" ||
    !manifest.checksumsFile.trim()
  ) {
    throw new Error("syncElectronOverlays requires a validated Electron manifest");
  }

  const npmrcPath = path.join(vscodeDir, ".npmrc");
  const existingNpmrc = fs.existsSync(npmrcPath)
    ? fs.readFileSync(npmrcPath, "utf-8")
    : "";
  const nextNpmrc = updateNpmrcText(existingNpmrc, manifest);
  let npmrcUpdated = false;
  if (!fs.existsSync(npmrcPath) || nextNpmrc !== existingNpmrc) {
    fs.mkdirSync(vscodeDir, { recursive: true });
    fs.writeFileSync(npmrcPath, nextNpmrc, "utf-8");
    npmrcUpdated = true;
  }

  const srcChecksums = path.join(projectRoot, manifest.checksumsFile);
  if (!fs.existsSync(srcChecksums)) {
    throw new Error(`Missing Electron checksums file: ${srcChecksums}`);
  }
  const destChecksums = path.join(
    vscodeDir,
    "build",
    "checksums",
    "electron.txt",
  );
  const srcBytes = fs.readFileSync(srcChecksums);
  let checksumsUpdated = false;
  if (
    !fs.existsSync(destChecksums) ||
    !srcBytes.equals(fs.readFileSync(destChecksums))
  ) {
    fs.mkdirSync(path.dirname(destChecksums), { recursive: true });
    fs.writeFileSync(destChecksums, srcBytes);
    checksumsUpdated = true;
  }

  return {
    npmrcUpdated,
    checksumsUpdated,
    changed: npmrcUpdated || checksumsUpdated,
  };
}

function isDirEntry(parentDir, entry) {
  if (entry.isDirectory()) return true;
  if (entry.isSymbolicLink()) {
    try {
      return fs.statSync(path.join(parentDir, entry.name)).isDirectory();
    } catch {
      return false;
    }
  }
  return false;
}

export function findNativeAddonDirs(vscodeDir) {
  const nodeModulesDir = path.join(vscodeDir, "node_modules");
  if (!fs.existsSync(nodeModulesDir)) {
    return [];
  }
  const results = [];
  for (const entry of fs.readdirSync(nodeModulesDir, { withFileTypes: true })) {
    if (entry.name === ".bin" || !isDirEntry(nodeModulesDir, entry)) continue;
    const entryPath = path.join(nodeModulesDir, entry.name);
    if (entry.name.startsWith("@")) {
      for (const scoped of fs.readdirSync(entryPath, { withFileTypes: true })) {
        if (!isDirEntry(entryPath, scoped)) continue;
        const pkgDir = path.join(entryPath, scoped.name);
        if (fs.existsSync(path.join(pkgDir, "binding.gyp"))) {
          results.push(pkgDir);
        }
      }
    } else if (fs.existsSync(path.join(entryPath, "binding.gyp"))) {
      results.push(entryPath);
    }
  }
  results.sort();
  return results;
}

function packagedNodeModulesRoots(appRoot) {
  return [
    path.join(appRoot, "resources", "app", "node_modules.asar.unpacked"),
    path.join(appRoot, "resources", "app", "node_modules"),
  ];
}

function packagedConptyDirs(appRoot) {
  return packagedNodeModulesRoots(appRoot).map((root) =>
    path.join(root, "node-pty", "build", "Release", "conpty"),
  );
}

function hasPackagedConptyBinaries(appRoot) {
  return packagedConptyDirs(appRoot).some(
    (dir) =>
      fs.existsSync(path.join(dir, "conpty.dll")) &&
      fs.existsSync(path.join(dir, "OpenConsole.exe")),
  );
}

function collectPackagedNativeAddons(appRoot) {
  const found = new Set();
  for (const root of packagedNodeModulesRoots(appRoot)) {
    for (const filePath of listFilesSorted(root)) {
      if (filePath.toLowerCase().endsWith(".node")) {
        found.add(filePath);
      }
    }
  }
  return Array.from(found).sort();
}

const NATIVE_ADDON_PROBE_SCRIPT = [
  'const fs = require("node:fs");',
  "const files = process.argv.slice(1);",
  "for (const f of files) {",
  "  try { require(f); } catch (err) {",
  '    fs.writeSync(2, JSON.stringify({ failedModule: f, error: String((err && err.stack) || err) }) + "\\n");',
  "    process.exit(1);",
  "  }",
  "}",
  "fs.writeSync(1, JSON.stringify({",
  "  versions: {",
  "    electron: process.versions.electron,",
  "    chrome: process.versions.chrome,",
  "    node: process.versions.node,",
  "    modules: process.versions.modules,",
  "  },",
  "  loadedCount: files.length,",
  '}) + "\\n");',
  "process.exit(0);",
].join(" ");

export function verifyPackagedArtifacts({
  appRoot,
  expectedVersions,
  spawnFn = spawnSync,
}) {
  if (!appRoot || typeof appRoot !== "string") {
    throw new Error("verifyPackagedArtifacts requires appRoot path");
  }
  for (const key of ["version", "chromeVersion", "nodeVersion", "nodeAbi"]) {
    if (
      !expectedVersions ||
      typeof expectedVersions[key] !== "string" ||
      expectedVersions[key].trim().length === 0
    ) {
      throw new Error(
        `verifyPackagedArtifacts requires expectedVersions.${key}`,
      );
    }
  }

  const resolvedAppRoot = path.resolve(appRoot);

  const exePath = path.join(resolvedAppRoot, "Cerberus.exe");
  if (!fs.existsSync(exePath)) {
    throw new Error(`Missing packaged executable: ${exePath}`);
  }

  const extBundlePath = path.join(
    resolvedAppRoot,
    "resources",
    "app",
    "extensions",
    "cerberus-ide",
    "dist",
    "extension.cjs",
  );
  if (!fs.existsSync(extBundlePath)) {
    throw new Error(
      `Missing packaged cerberus-ide extension bundle: ${extBundlePath}`,
    );
  }

  const themePath = path.join(
    resolvedAppRoot,
    "resources",
    "app",
    "extensions",
    "cerberus-ide",
    "themes",
    "uboat",
    "uboat-icon-theme.json",
  );
  if (!fs.existsSync(themePath)) {
    throw new Error(`Missing packaged cerberus-ide theme: ${themePath}`);
  }

  const conptyDirs = packagedConptyDirs(resolvedAppRoot);
  const hasConptyDll = conptyDirs.some((dir) =>
    fs.existsSync(path.join(dir, "conpty.dll")),
  );
  if (!hasConptyDll) {
    throw new Error(
      `Missing packaged conpty.dll under ${conptyDirs.join(" or ")}`,
    );
  }
  const hasOpenConsole = conptyDirs.some((dir) =>
    fs.existsSync(path.join(dir, "OpenConsole.exe")),
  );
  if (!hasOpenConsole) {
    throw new Error(
      `Missing packaged OpenConsole.exe under ${conptyDirs.join(" or ")}`,
    );
  }
  if (!hasPackagedConptyBinaries(resolvedAppRoot)) {
    throw new Error(
      `Packaged conpty.dll and OpenConsole.exe must coexist in the same conpty directory (${conptyDirs.join(" or ")})`,
    );
  }

  const nodeFiles = collectPackagedNativeAddons(resolvedAppRoot);
  if (nodeFiles.length === 0) {
    throw new Error(
      `No native .node addons found under ${packagedNodeModulesRoots(resolvedAppRoot).join(" or ")}`,
    );
  }

  const res = spawnFn(
    exePath,
    ["-e", NATIVE_ADDON_PROBE_SCRIPT, "--", ...nodeFiles],
    {
      encoding: "utf-8",
      timeout: 60_000,
      env: {
        ...process.env,
        ELECTRON_RUN_AS_NODE: "1",
      },
    },
  );
  if (res?.error) {
    throw new Error(`Failed to execute ${exePath}: ${res.error.message}`);
  }
  if (res?.status !== 0 || res?.signal) {
    const detail = (res?.stderr || res?.stdout || "").trim();
    const reason = res?.signal
      ? `signal ${res.signal}`
      : `exit ${String(res?.status)}`;
    throw new Error(
      `Packaged native addon verification failed (${reason}): ${detail}`,
    );
  }

  const stdoutLines = String(res.stdout ?? "")
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  if (stdoutLines.length === 0) {
    throw new Error(
      `Packaged runtime verification produced no stdout from ${exePath}`,
    );
  }

  let parsed;
  try {
    parsed = JSON.parse(stdoutLines[stdoutLines.length - 1]);
  } catch (err) {
    throw new Error(
      `Failed to parse runtime verification JSON from ${exePath}: ${err.message}`,
    );
  }

  const versions = parsed?.versions;
  if (!versions || typeof versions !== "object") {
    throw new Error(
      `Runtime verification payload missing versions object from ${exePath}`,
    );
  }

  const checks = [
    ["electron", expectedVersions.version, versions.electron],
    ["chrome", expectedVersions.chromeVersion, versions.chrome],
    ["node", expectedVersions.nodeVersion, versions.node],
    ["modules", expectedVersions.nodeAbi, versions.modules],
  ];
  const mismatches = [];
  for (const [label, expected, actual] of checks) {
    if (actual !== expected) {
      mismatches.push(
        `${label} expected "${expected}", got "${String(actual)}"`,
      );
    }
  }
  if (mismatches.length > 0) {
    throw new Error(
      `Packaged Electron runtime version mismatch: ${mismatches.join("; ")}`,
    );
  }

  if (parsed.loadedCount !== nodeFiles.length) {
    throw new Error(
      `Packaged native addon load count mismatch: expected ${nodeFiles.length}, loaded ${String(parsed.loadedCount)}`,
    );
  }

  return {
    ok: true,
    nativeModulesCount: nodeFiles.length,
    versions: {
      electron: versions.electron,
      chrome: versions.chrome,
      node: versions.node,
      modules: versions.modules,
    },
  };
}

export function buildNativeRebuildArgs({ manifest, nodeGypBin }) {
  const version =
    typeof manifest?.version === "string" ? manifest.version.trim() : "";
  const arch = typeof manifest?.arch === "string" ? manifest.arch.trim() : "";
  const bin = typeof nodeGypBin === "string" ? nodeGypBin.trim() : "";
  if (!version) {
    throw new Error("buildNativeRebuildArgs requires non-empty manifest.version");
  }
  if (!arch) {
    throw new Error("buildNativeRebuildArgs requires non-empty manifest.arch");
  }
  if (!bin) {
    throw new Error("buildNativeRebuildArgs requires non-empty nodeGypBin");
  }
  return [
    bin,
    "rebuild",
    `--target=${version}`,
    `--arch=${arch}`,
    `--dist-url=${ELECTRON_HEADERS_DISTURL}`,
  ];
}

export function buildNativeRebuildEnv({
  baseEnv = process.env,
  propsPath,
  compactPath,
  pythonExe,
  manifest,
}) {
  const env = {
    ...baseEnv,
    npm_config_runtime: "electron",
    npm_config_disturl: ELECTRON_HEADERS_DISTURL,
  };
  if (manifest?.version) {
    env.npm_config_target = manifest.version;
  }
  if (manifest?.arch) {
    env.npm_config_arch = manifest.arch;
  }
  if (propsPath) {
    env.ForceImportBeforeCppProps = propsPath;
  }
  if (compactPath) {
    env.Path = compactPath;
    env.PATH = compactPath;
  }
  if (pythonExe) {
    env.NODE_GYP_FORCE_PYTHON = pythonExe;
  }
  return env;
}

export function assertCommandSucceeded(res, label) {
  if (res?.error) {
    throw new Error(`${label} failed to launch: ${res.error.message}`);
  }
  if (res?.signal) {
    throw new Error(`${label} terminated by signal ${res.signal}`);
  }
  if (res?.status !== 0) {
    throw new Error(`${label} failed with exit code ${String(res?.status)}`);
  }
}

export function checkBundledNodeGypVersion({ vscodeDir, expectedVersion }) {
  const gypDir = path.join(vscodeDir, "build", "npm", "gyp");
  const pkgPath = path.join(
    gypDir,
    "node_modules",
    "node-gyp",
    "package.json",
  );
  const nodeGypBin = path.join(
    gypDir,
    "node_modules",
    "node-gyp",
    "bin",
    "node-gyp.js",
  );
  let installedVersion = null;
  if (fs.existsSync(pkgPath)) {
    try {
      const pkg = JSON.parse(fs.readFileSync(pkgPath, "utf-8"));
      if (typeof pkg?.version === "string") {
        installedVersion = pkg.version.trim();
      }
    } catch {
      installedVersion = null;
    }
  }
  const ok =
    Boolean(expectedVersion) &&
    installedVersion === expectedVersion &&
    fs.existsSync(nodeGypBin);
  return {
    ok,
    installedVersion,
    gypDir,
    pkgPath,
    nodeGypBin,
  };
}

export function shouldSkipOptionalNativeAddon({
  vscodeDir,
  addonDir,
  lockPackages,
}) {
  if (!lockPackages || typeof lockPackages !== "object") return false;
  const relKey = path.relative(vscodeDir, addonDir).replace(/\\/g, "/");
  const entry = lockPackages[relKey];
  if (!entry || entry.optional !== true) return false;
  const hasBuildRelease = fs.existsSync(path.join(addonDir, "build", "Release"));
  const needsBuildcheck =
    fs.existsSync(path.join(addonDir, "buildcheck.js")) &&
    !fs.existsSync(path.join(addonDir, "buildcheck.gypi"));
  return !hasBuildRelease && needsBuildcheck;
}

export function collectRootNativeAddons(vscodeDir) {
  const found = new Set();
  for (const addonDir of findNativeAddonDirs(vscodeDir)) {
    const releaseDir = path.join(addonDir, "build", "Release");
    for (const filePath of listFilesSorted(releaseDir)) {
      if (filePath.toLowerCase().endsWith(".node")) {
        found.add(path.resolve(filePath));
      }
    }
  }
  return Array.from(found).sort();
}

export function verifyNativeAddonsWithElectron({
  electronExe,
  nodeFiles,
  expectedAbi,
  spawnFn = spawnSync,
}) {
  if (!electronExe || !fs.existsSync(electronExe)) {
    throw new Error(`Missing Electron executable for native verification: ${electronExe}`);
  }
  if (!expectedAbi || typeof expectedAbi !== "string") {
    throw new Error("verifyNativeAddonsWithElectron requires expectedAbi");
  }
  if (!Array.isArray(nodeFiles) || nodeFiles.length === 0) {
    throw new Error("No rebuilt root native .node addons found to verify");
  }

  const resolvedExe = path.resolve(electronExe);
  const resolvedFiles = nodeFiles.map((f) => path.resolve(f));
  const res = spawnFn(
    resolvedExe,
    ["-e", NATIVE_ADDON_PROBE_SCRIPT, "--", ...resolvedFiles],
    {
      encoding: "utf-8",
      timeout: 60_000,
      env: {
        ...process.env,
        ELECTRON_RUN_AS_NODE: "1",
      },
    },
  );
  if (res?.error) {
    throw new Error(`Failed to execute ${resolvedExe}: ${res.error.message}`);
  }
  if (res?.status !== 0 || res?.signal) {
    const detail = (res?.stderr || res?.stdout || "").trim();
    const reason = res?.signal
      ? `signal ${res.signal}`
      : `exit ${String(res?.status)}`;
    throw new Error(
      `Root native addon verification failed (${reason}): ${detail}`,
    );
  }

  const stdoutLines = String(res.stdout ?? "")
    .split(/\r?\n/)
    .map((line) => line.trim())
    .filter(Boolean);
  if (stdoutLines.length === 0) {
    throw new Error(`Native addon verification produced no stdout from ${resolvedExe}`);
  }

  let parsed;
  try {
    parsed = JSON.parse(stdoutLines[stdoutLines.length - 1]);
  } catch (err) {
    throw new Error(
      `Failed to parse native addon verification JSON from ${resolvedExe}: ${err.message}`,
    );
  }

  const actualAbi = parsed?.versions?.modules;
  if (actualAbi !== expectedAbi) {
    throw new Error(
      `Root Electron ABI mismatch: expected "${expectedAbi}", got "${String(actualAbi)}"`,
    );
  }
  if (parsed.loadedCount !== resolvedFiles.length) {
    throw new Error(
      `Root native addon load count mismatch: expected ${resolvedFiles.length}, loaded ${String(parsed.loadedCount)}`,
    );
  }

  return {
    ok: true,
    loadedCount: parsed.loadedCount,
    abi: actualAbi,
  };
}

export function computeClientFingerprint({
  stage,
  vscodiumDir,
  overlaysDir,
  nodeVersion,
}) {
  const vscodeDir = path.join(vscodiumDir, "vscode");
  const appRoot = path.join(vscodiumDir, "VSCode-win32-x64");
  const overlays = listFilesSorted(overlaysDir).map((f) => ({
    file: path.relative(overlaysDir, f).replace(/\\/g, "/"),
    sha256: sha256File(f),
  }));
  const payload = {
    stage,
    nodeVersion: nodeVersion ?? "unknown",
    vscodeSrc: fingerprintVscodeCheckout(vscodeDir),
    overlays,
  };
  if (stage === "pack-client") {
    payload.outputsPresent =
      fs.existsSync(path.join(appRoot, "Cerberus.exe")) &&
      fs.existsSync(
        path.join(
          appRoot,
          "resources",
          "app",
          "out",
          "vs",
          "workbench",
          "workbench.desktop.main.js",
        ),
      ) &&
      fs.existsSync(path.join(appRoot, "bin", "cerberus-tunnel.exe")) &&
      fs.existsSync(
        path.join(
          appRoot,
          "resources",
          "app",
          "extensions",
          "cerberus-ide",
          "dist",
          "extension.cjs",
        ),
      ) &&
      hasPackagedConptyBinaries(appRoot) &&
      collectPackagedNativeAddons(appRoot).length > 0;
  }
  return payload;
}
