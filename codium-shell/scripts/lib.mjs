/** Shared pure helpers for Cerberus custom VSCodium build tasks. */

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
  return true;
}
