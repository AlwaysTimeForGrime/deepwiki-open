/** Shared pure helpers for Cerberus custom VSCodium build tasks. */

import { spawnSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import path from "node:path";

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
      fs.existsSync(path.join(appRoot, "bin", "cerberus-tunnel.exe"));
  }
  return payload;
}
