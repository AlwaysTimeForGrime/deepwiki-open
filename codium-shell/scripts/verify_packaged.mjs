/**
 * Four-Gate Packaged Regression Harness for Cerberus Desktop (Electron 46 / Chromium 160).
 *
 * Gates:
 *   1. Fail-Closed ABI & Packaged Artifacts (native .node ABI 154, ConPTY binaries, extension inventory)
 *   2. Runtime Matrix (process.versions, Webview Chrome UA + postMessage, ConPTY terminal PID, watcher, clipboard)
 *   3. SecretStorage Continuity (Launch 1 write [optional --e43-exe] -> Launch 2 decrypt+write -> Launch 3 cold restart)
 *   4. 5-Extension Activation, Proposed API Log Audit, Worker Request Audit, TypeScript LSP Smoke, Pylance LSP Smoke & Pyrefly LSP Smoke
 *
 * Profiles:
 *   --profile public-ci : Core 3 extensions, TypeScript LSP smoke & Pyrefly LSP smoke required; missing private extensions marked [SKIPPED], never [PASS].
 *   --profile release   : All 5 extensions, TypeScript LSP smoke, Pylance LSP smoke (symbol/hover + server process), and Pyrefly LSP smoke strictly required (hard FAIL if absent).
 */

import { spawnSync } from "node:child_process";
import crypto from "node:crypto";
import fs from "node:fs";
import os from "node:os";
import path from "node:path";
import { DatabaseSync } from "node:sqlite";
import { fileURLToPath } from "node:url";

import { readElectronManifest, verifyPackagedArtifacts } from "./lib.mjs";

const THIS_DIR = path.dirname(fileURLToPath(import.meta.url));
const PROJECT_ROOT = path.resolve(THIS_DIR, "..");
const PROBE_EXT_DIR = path.join(THIS_DIR, "verify_packaged_probe");

export const VALID_PROFILES = Object.freeze(["public-ci", "release"]);

export const CORE_REQUIRED_EXTENSIONS = Object.freeze([
  "cerberus.cerberus-ide",
  "ms-python.python",
  "ms-python.vscode-python-envs",
]);

export const PRIVATE_EXTENSIONS = Object.freeze([
  "ms-python.vscode-pylance",
  "TypeScriptTeam.native-preview",
]);

export const ALL_VERIFIED_EXTENSIONS = Object.freeze([
  ...CORE_REQUIRED_EXTENSIONS,
  ...PRIVATE_EXTENSIONS,
]);

const API_PROPOSAL_MISSING_RE =
  /extension\s+'([^']+)'\s+wants API proposal\s+'([^']+)'\s+but that proposal DOES NOT EXIST/i;

const WORKER_REGRESSION_PATTERNS = Object.freeze([
  {
    name: "Blocked vscode-file request",
    regex: /Blocked vscode-file request/i,
  },
  {
    name: "Failed to fetch dynamically imported module",
    regex: /Failed to fetch dynamically imported module/i,
  },
]);

const SCRUBBED_ELECTRON_ENV_KEYS = Object.freeze([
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
]);

const SCRUBBED_ELECTRON_ENV_KEYS_LOWER = new Set(
  SCRUBBED_ELECTRON_ENV_KEYS.map((k) => k.toLowerCase()),
);

export function buildIsolatedElectronEnv(baseEnv = process.env, overrides = {}) {
  const env = {};
  for (const [key, value] of Object.entries(baseEnv || {})) {
    if (SCRUBBED_ELECTRON_ENV_KEYS_LOWER.has(key.toLowerCase())) {
      continue;
    }
    env[key] = value;
  }
  return {
    ...env,
    ...overrides,
  };
}

function readFlagValue(argv, index, flagName) {
  const next = argv[index + 1];
  if (typeof next !== "string" || next.length === 0 || next.startsWith("-")) {
    throw new Error(`${flagName} requires a non-empty value`);
  }
  return next;
}

export function parseVerifyArgs(argv) {
  if (!Array.isArray(argv)) {
    throw new Error("parseVerifyArgs expects an argv array");
  }

  let exePath;
  let profile;
  let e43ExePath;

  for (let i = 0; i < argv.length; i += 1) {
    const arg = argv[i];
    if (arg === "--exe") {
      exePath = readFlagValue(argv, i, "--exe");
      i += 1;
    } else if (arg.startsWith("--exe=")) {
      const val = arg.slice("--exe=".length);
      if (!val) throw new Error("--exe requires a non-empty value");
      exePath = val;
    } else if (arg === "--profile") {
      profile = readFlagValue(argv, i, "--profile");
      i += 1;
    } else if (arg.startsWith("--profile=")) {
      const val = arg.slice("--profile=".length);
      if (!val) throw new Error("--profile requires a non-empty value");
      profile = val;
    } else if (arg === "--e43-exe") {
      e43ExePath = readFlagValue(argv, i, "--e43-exe");
      i += 1;
    } else if (arg.startsWith("--e43-exe=")) {
      const val = arg.slice("--e43-exe=".length);
      if (!val) throw new Error("--e43-exe requires a non-empty value");
      e43ExePath = val;
    } else if (arg.startsWith("-")) {
      throw new Error(`Unknown flag: ${arg}`);
    } else {
      throw new Error(`Unexpected positional argument: ${arg}`);
    }
  }

  if (!exePath || !exePath.trim()) {
    throw new Error("Missing required flag: --exe <path>");
  }
  if (!profile || !VALID_PROFILES.includes(profile)) {
    throw new Error(
      `Invalid or missing --profile "${String(profile ?? "")}". Expected one of: ${VALID_PROFILES.join(", ")}`,
    );
  }
  if (e43ExePath !== undefined && !e43ExePath.trim()) {
    throw new Error("--e43-exe requires a non-empty path");
  }

  return {
    exePath: exePath.trim(),
    profile,
    e43ExePath: e43ExePath ? e43ExePath.trim() : undefined,
  };
}

function isDirectoryEntry(parentDir, entry) {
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

export function hasExtensionId(presentIds, targetId) {
  if (!presentIds || typeof targetId !== "string" || !targetId) return false;
  const targetLower = targetId.toLowerCase();
  for (const id of presentIds) {
    if (typeof id === "string" && id.toLowerCase() === targetLower) {
      return true;
    }
  }
  return false;
}

export function collectBundledExtensionIds(appRoot) {
  const result = new Set();
  if (!appRoot || typeof appRoot !== "string") {
    return result;
  }
  const extensionsDir = path.join(appRoot, "resources", "app", "extensions");
  if (!fs.existsSync(extensionsDir)) {
    return result;
  }

  for (const entry of fs.readdirSync(extensionsDir, { withFileTypes: true })) {
    if (!isDirectoryEntry(extensionsDir, entry)) continue;
    const pkgPath = path.join(extensionsDir, entry.name, "package.json");
    if (!fs.existsSync(pkgPath)) continue;
    try {
      const pkg = JSON.parse(fs.readFileSync(pkgPath, "utf-8"));
      const publisher =
        typeof pkg?.publisher === "string" ? pkg.publisher.trim() : "";
      const name = typeof pkg?.name === "string" ? pkg.name.trim() : "";
      if (publisher && name) {
        result.add(`${publisher}.${name}`);
      }
    } catch {
      // Ignore directories with unreadable or invalid package.json
    }
  }
  return result;
}

export function evaluateExtensionInventory({ presentIds, profile }) {
  if (!VALID_PROFILES.includes(profile)) {
    throw new Error(
      `Invalid verification profile "${String(profile)}". Expected one of: ${VALID_PROFILES.join(", ")}`,
    );
  }

  const passedIds = [];
  const skippedIds = [];
  const missingRequiredIds = [];

  for (const id of CORE_REQUIRED_EXTENSIONS) {
    if (hasExtensionId(presentIds, id)) {
      passedIds.push(id);
    } else {
      missingRequiredIds.push(id);
    }
  }

  for (const id of PRIVATE_EXTENSIONS) {
    if (hasExtensionId(presentIds, id)) {
      passedIds.push(id);
    } else if (profile === "release") {
      missingRequiredIds.push(id);
    } else {
      skippedIds.push(id);
    }
  }

  if (missingRequiredIds.length > 0) {
    throw new Error(
      `Missing required bundled extension(s) for profile="${profile}": ${missingRequiredIds.join(", ")}`,
    );
  }

  return {
    passedIds,
    skippedIds,
    missingRequiredIds,
  };
}

function listFilesRecursive(dirPath) {
  if (!dirPath || !fs.existsSync(dirPath)) return [];
  const files = [];
  const walk = (current) => {
    for (const entry of fs.readdirSync(current, { withFileTypes: true })) {
      const full = path.join(current, entry.name);
      if (entry.isDirectory()) {
        walk(full);
      } else if (entry.isFile()) {
        files.push(full);
      }
    }
  };
  walk(dirPath);
  files.sort();
  return files;
}

function scanTextForApiProposalViolations(
  text,
  sourceLabel,
  targetLowerSet,
  violations,
) {
  if (!text) return;
  const lines = String(text).split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    const match = API_PROPOSAL_MISSING_RE.exec(line);
    if (!match) continue;
    const extensionId = match[1];
    const proposalName = match[2];
    if (targetLowerSet.has(extensionId.toLowerCase())) {
      violations.push({
        source: sourceLabel,
        lineNumber: i + 1,
        extensionId,
        proposalName,
        line: line.trim(),
      });
    }
  }
}

export function assertGate4Parity({ inventory, gate4 }) {
  if (!inventory || !Array.isArray(inventory.passedIds)) {
    throw new Error("assertGate4Parity requires inventory with passedIds");
  }
  if (!gate4 || typeof gate4 !== "object") {
    throw new Error("assertGate4Parity requires gate4 report object");
  }

  for (const id of inventory.passedIds) {
    const entry = gate4.extensions?.[id];
    const actualStatus = entry?.status ?? "MISSING";
    if (actualStatus !== "PASS") {
      throw new Error(
        `Gate 4 parity violation: bundled extension ${id} passed Gate 1 inventory but reported status="${actualStatus}" in Gate 4`,
      );
    }
  }

  const lspStatus = gate4.lspSmoke?.status ?? "MISSING";
  if (lspStatus !== "PASS") {
    throw new Error(
      `Gate 4 parity violation: unrestricted LSP smoke (gate4.lspSmoke) must report status="PASS", got status="${lspStatus}"`,
    );
  }

  const pylanceId = "ms-python.vscode-pylance";
  const isPylance = (id) =>
    typeof id === "string" && id.toLowerCase() === pylanceId;
  const pylancePassed = inventory.passedIds.some(isPylance);
  const pylanceSkipped =
    Array.isArray(inventory.skippedIds) && inventory.skippedIds.some(isPylance);
  if (pylancePassed || pylanceSkipped) {
    const expectedPylanceStatus = pylancePassed ? "PASS" : "SKIPPED";
    const pylanceStatus = gate4.pylanceLspSmoke?.status ?? "MISSING";
    if (pylanceStatus !== expectedPylanceStatus) {
      throw new Error(
        `Gate 4 parity violation: Pylance LSP smoke (gate4.pylanceLspSmoke) must report status="${expectedPylanceStatus}", got status="${pylanceStatus}"`,
      );
    }
  }

  const pyreflyStatus = gate4.pyreflyLspSmoke?.status ?? "MISSING";
  if (pyreflyStatus !== "PASS") {
    throw new Error(
      `Gate 4 parity violation: Pyrefly LSP smoke (gate4.pyreflyLspSmoke) must report status="PASS", got status="${pyreflyStatus}"`,
    );
  }

  const mlGoldenPathStatus = gate4.mlGoldenPath?.status ?? "MISSING";
  if (mlGoldenPathStatus !== "PASS") {
    throw new Error(
      `Gate 4 parity violation: ML golden path (gate4.mlGoldenPath) must report status="PASS", got status="${mlGoldenPathStatus}"`,
    );
  }
}

export function assertLogFilesCaptured(logsDir) {
  const files = listFilesRecursive(logsDir);
  if (files.length === 0) {
    throw new Error(
      `Gate 4 fail-closed: no log files were captured under --logsPath directory ${logsDir}`,
    );
  }
  return files.length;
}

function scanTextForWorkerRegressions(text, sourceLabel, violations) {
  if (!text) return;
  const lines = String(text).split(/\r?\n/);
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    for (const pattern of WORKER_REGRESSION_PATTERNS) {
      if (pattern.regex.test(line)) {
        violations.push({
          source: sourceLabel,
          lineNumber: i + 1,
          signature: pattern.name,
          line: line.trim(),
        });
      }
    }
  }
}

export function assertNoBlockedVsCodeFileRequests(logsDir, extraText = "") {
  const violations = [];

  for (const filePath of listFilesRecursive(logsDir)) {
    const ext = path.extname(filePath).toLowerCase();
    if (ext !== ".log" && ext !== ".txt") {
      continue;
    }
    let content;
    try {
      content = fs.readFileSync(filePath, "utf-8");
    } catch {
      continue;
    }
    const rel = path.relative(logsDir, filePath).replace(/\\/g, "/");
    scanTextForWorkerRegressions(content, rel, violations);
  }

  if (extraText) {
    scanTextForWorkerRegressions(extraText, "process-stdio", violations);
  }

  if (violations.length > 0) {
    const detail = violations
      .slice(0, 10)
      .map(
        (v) =>
          `${v.signature} (${v.source}:${v.lineNumber}): ${v.line.slice(0, 200)}`,
      )
      .join("; ");
    throw new Error(
      `Gate 2/4 fail-closed: Chromium 160 worker regression(s) detected in logs (${violations.length}): ${detail}`,
    );
  }
}

export function scanLogsForMissingApiProposals(
  logsDir,
  targetExtensionIds = ALL_VERIFIED_EXTENSIONS,
  extraLogText = "",
) {
  const targetLowerSet = new Set(
    Array.from(targetExtensionIds, (id) => String(id).toLowerCase()),
  );
  const violations = [];

  for (const filePath of listFilesRecursive(logsDir)) {
    let content;
    try {
      content = fs.readFileSync(filePath, "utf-8");
    } catch {
      continue;
    }
    const rel = path.relative(logsDir, filePath).replace(/\\/g, "/");
    scanTextForApiProposalViolations(content, rel, targetLowerSet, violations);
  }

  if (extraLogText) {
    scanTextForApiProposalViolations(
      extraLogText,
      "process-stdio",
      targetLowerSet,
      violations,
    );
  }

  return violations;
}

function countPersistedSecrets(stateDbPath) {
  if (!fs.existsSync(stateDbPath)) {
    return { exists: false, count: 0 };
  }
  const db = new DatabaseSync(stateDbPath, { open: true, readOnly: true });
  try {
    const rows = db
      .prepare("SELECT key FROM ItemTable WHERE key LIKE 'secret://%'")
      .all();
    return { exists: true, count: rows.length };
  } finally {
    db.close();
  }
}

function removeDirWithRetries(dirPath, attempts = 10, waitMs = 400) {
  for (let i = 0; i < attempts; i += 1) {
    try {
      fs.rmSync(dirPath, { recursive: true, force: true });
      return true;
    } catch {
      if (i + 1 < attempts) {
        Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, waitMs);
      }
    }
  }
  return !fs.existsSync(dirPath);
}

function readPartialResultDiagnostic(resultFile) {
  if (!resultFile || !fs.existsSync(resultFile)) return "";
  try {
    return `\nPartial resultFile (${resultFile}):\n${fs.readFileSync(resultFile, "utf-8").slice(0, 2000)}`;
  } catch {
    return "";
  }
}

function runElectronLaunch({
  label,
  exePath,
  phase,
  workspaceDir,
  userDataDir,
  extensionsDir,
  logsDir,
  resultFile,
  disableExtensions,
  disabledExtensions = [],
  extraEnv,
  timeoutMs = 120_000,
}) {
  fs.mkdirSync(logsDir, { recursive: true });
  const env = buildIsolatedElectronEnv(process.env, {
    ...extraEnv,
    ELECTRON_ENABLE_LOGGING: "1",
    CERBERUS_VERIFY_AUTO_RUN: "1",
    CERBERUS_VERIFY_PHASE: phase,
    CERBERUS_VERIFY_RESULT_FILE: resultFile,
  });

  const args = [workspaceDir];
  if (disableExtensions) {
    args.push("--disable-extensions");
  }
  for (const extId of disabledExtensions) {
    args.push("--disable-extension", extId);
  }
  args.push(
    "--skip-welcome",
    "--skip-release-notes",
    "--disable-workspace-trust",
    "--disable-updates",
    "--log",
    "info",
    `--user-data-dir=${userDataDir}`,
    `--extensions-dir=${extensionsDir}`,
    `--logsPath=${logsDir}`,
    `--extensionDevelopmentPath=${PROBE_EXT_DIR}`,
  );

  const res = spawnSync(exePath, args, {
    cwd: workspaceDir,
    env,
    encoding: "utf-8",
    timeout: timeoutMs,
  });

  const combinedStdio = `${res.stdout || ""}\n${res.stderr || ""}`;
  if (res.error) {
    const partial = readPartialResultDiagnostic(resultFile);
    throw new Error(
      `${label} failed to launch: ${res.error.message}\n${combinedStdio.slice(-2000)}${partial}`,
    );
  }
  if (res.signal) {
    throw new Error(
      `${label} terminated by signal ${res.signal}\n${combinedStdio.slice(-2000)}`,
    );
  }
  if (res.status !== 0) {
    throw new Error(
      `${label} exited with non-zero status ${String(res.status)}\n${combinedStdio.slice(-2000)}`,
    );
  }
  if (!fs.existsSync(resultFile)) {
    throw new Error(
      `${label} did not write probe result file ${resultFile}\n${combinedStdio.slice(-2000)}`,
    );
  }

  const parsed = JSON.parse(fs.readFileSync(resultFile, "utf-8"));
  if (!parsed.ok) {
    throw new Error(
      `${label} verification failed: ${parsed.error || "unknown error"}`,
    );
  }

  return {
    result: parsed,
    combinedStdio,
  };
}

export function formatVerificationSummary(summary) {
  const lines = [
    "=== Cerberus Packaged Verification Summary ===",
    `Profile: ${summary.profile}`,
    `Executable: ${summary.exePath}`,
    `E43 Source: ${summary.e43ExePath ?? "same-binary"}`,
    `[${summary.gate1.status}] Gate 1: Fail-Closed ABI & Packaged Artifacts (${summary.gate1.nativeModulesCount} native addons, ABI ${summary.gate1.versions.modules})`,
  ];

  for (const id of ALL_VERIFIED_EXTENSIONS) {
    const isPassed = summary.gate1.inventory.passedIds.includes(id);
    const isSkipped = summary.gate1.inventory.skippedIds.includes(id);
    const tag = isPassed ? "PASS" : isSkipped ? "SKIPPED" : "FAIL";
    const detail = isPassed
      ? "bundled"
      : isSkipped
        ? `absent in ${summary.profile}`
        : "missing";
    lines.push(`  [${tag}] Bundled extension ${id} (${detail})`);
  }

  lines.push(
    `[${summary.gate2.status}] Gate 2: Runtime Matrix (webview Chrome UA, ConPTY pid=${summary.gate2.terminalPid}, watcher, clipboard)`,
  );
  lines.push(
    `[${summary.gate3.status}] Gate 3: SecretStorage Continuity (${summary.gate3.mode})`,
  );
  lines.push(
    `[${summary.gate4.status}] Gate 4: 5-Extension Parity, Proposed API Log Audit & LSP Smokes`,
  );

  for (const id of ALL_VERIFIED_EXTENSIONS) {
    const extEntry = summary.gate4.extensions[id] || {
      status: "FAIL",
      reason: "not reported",
    };
    const detail =
      extEntry.status === "PASS"
        ? `activated${extEntry.version ? ` v${extEntry.version}` : ""}`
        : extEntry.reason || "failed";
    lines.push(`  [${extEntry.status}] Extension ${id} (${detail})`);
  }

  const lsp = summary.gate4.lspSmoke || {
    status: "FAIL",
    reason: "not reported",
  };
  const lspDetail =
    lsp.status === "PASS"
      ? `${lsp.languageId || "typescript"} symbol "${lsp.symbol}" in ${lsp.elapsedMs}ms`
      : lsp.reason || "failed";
  lines.push(`  [${lsp.status}] LSP smoke (${lspDetail})`);

  const pylanceLsp = summary.gate4.pylanceLspSmoke || {
    status: "FAIL",
    reason: "not reported",
  };
  const pylanceLspDetail =
    pylanceLsp.status === "PASS"
      ? `${pylanceLsp.languageId || "python"} symbol "${pylanceLsp.symbol}" in ${pylanceLsp.elapsedMs}ms (hover=${pylanceLsp.hoverCount ?? 0}, serverProcesses=${pylanceLsp.serverProcessCount ?? 0})`
      : pylanceLsp.reason || "failed";
  lines.push(`  [${pylanceLsp.status}] Pylance LSP smoke (${pylanceLspDetail})`);

  const pyreflyLsp = summary.gate4.pyreflyLspSmoke || {
    status: "FAIL",
    reason: "not reported",
  };
  const pyreflyLspDetail =
    pyreflyLsp.status === "PASS"
      ? `${pyreflyLsp.languageId || "python"} symbol "${pyreflyLsp.symbol}" in ${pyreflyLsp.elapsedMs}ms (version=${pyreflyLsp.version || "unknown"}, hover=${pyreflyLsp.hoverCount ?? 0}, diagnostics=${pyreflyLsp.diagnosticCount ?? 0}, serverProcesses=${pyreflyLsp.serverProcessCount ?? 0})`
      : pyreflyLsp.reason || "failed";
  lines.push(`  [${pyreflyLsp.status}] Pyrefly LSP smoke (${pyreflyLspDetail})`);

  const mlGoldenPath = summary.gate4.mlGoldenPath || {
    status: "FAIL",
    reason: "not reported",
  };
  const mlGoldenPathDetail =
    mlGoldenPath.status === "PASS"
      ? `uv project + debugpy ${mlGoldenPath.debugpyVersion || "unknown"} marker=${mlGoldenPath.debugMarkerValue} + notebook ${mlGoldenPath.notebookCells} cells (${mlGoldenPath.notebookType}) + OpenCode Panel ${mlGoldenPath.openCodePanelVersion || "unknown"} in ${mlGoldenPath.elapsedMs}ms`
      : mlGoldenPath.reason || "failed";
  lines.push(`  [${mlGoldenPath.status}] ML golden path (${mlGoldenPathDetail})`);

  const violationCount = summary.gate4.apiProposalViolations.length;
  lines.push(
    `  [${violationCount === 0 ? "PASS" : "FAIL"}] Proposed API log audit (${violationCount} violations across ${ALL_VERIFIED_EXTENSIONS.length} verified extensions)`,
  );

  return lines.join("\n");
}

export async function runPackagedVerification({
  exePath,
  profile,
  e43ExePath,
}) {
  if (!VALID_PROFILES.includes(profile)) {
    throw new Error(
      `Invalid verification profile "${String(profile)}". Expected one of: ${VALID_PROFILES.join(", ")}`,
    );
  }
  if (!exePath || typeof exePath !== "string") {
    throw new Error("runPackagedVerification requires exePath");
  }

  const resolvedExePath = path.resolve(exePath);
  if (!fs.existsSync(resolvedExePath)) {
    throw new Error(`Packaged executable not found: ${resolvedExePath}`);
  }

  const resolvedE43ExePath = e43ExePath ? path.resolve(e43ExePath) : undefined;
  if (resolvedE43ExePath && !fs.existsSync(resolvedE43ExePath)) {
    throw new Error(`E43 baseline executable not found: ${resolvedE43ExePath}`);
  }

  // Gate 1: Fail-Closed ABI, Native Addons, ConPTY & Bundled Extension Inventory
  const appRoot = path.dirname(resolvedExePath);
  const manifest = readElectronManifest(PROJECT_ROOT);
  const artifacts = verifyPackagedArtifacts({
    appRoot,
    expectedVersions: manifest,
  });
  const presentIds = collectBundledExtensionIds(appRoot);
  const inventory = evaluateExtensionInventory({ presentIds, profile });

  // Disposable isolated sandbox (never touches %APPDATA%\Cerberus or user extensions)
  const tempRoot = fs.mkdtempSync(
    path.join(os.tmpdir(), "cerberus-verify-packaged-"),
  );
  const userDataDir = path.join(tempRoot, "user-data");
  const extensionsDir = path.join(tempRoot, "extensions");
  const workspaceDir = path.join(tempRoot, "workspace");
  const workspacePyreflyDir = path.join(tempRoot, "workspace-pyrefly");
  const logsDir1 = path.join(tempRoot, "logs-launch1");
  const logsDir2 = path.join(tempRoot, "logs-launch2");
  const logsDir3 = path.join(tempRoot, "logs-launch3");
  const logsDirPyrefly = path.join(tempRoot, "logs-pyrefly");

  const secretKey1 = "cerberus.verify.secret.launch1";
  const secretNonce1 = `launch1-${crypto.randomUUID()}`;
  const secretKey2 = "cerberus.verify.secret.launch2";
  const secretNonce2 = `launch2-${crypto.randomUUID()}`;

  const stateDbPath = path.join(
    userDataDir,
    "User",
    "globalStorage",
    "state.vscdb",
  );

  try {
    fs.mkdirSync(path.join(userDataDir, "User"), { recursive: true });
    fs.mkdirSync(extensionsDir, { recursive: true });
    fs.mkdirSync(workspaceDir, { recursive: true });
    fs.mkdirSync(path.join(workspacePyreflyDir, ".vscode"), { recursive: true });
    fs.writeFileSync(
      path.join(workspacePyreflyDir, ".vscode", "settings.json"),
      JSON.stringify(
        {
          "python-envs.discovery.enabled": true,
          "python.languageServer": "None",
          "pyrefly.pyreflyExecutable": "bundled",
          "python.pyrefly.typeCheckingMode": "basic",
        },
        null,
        2,
      ),
      "utf-8",
    );
    fs.writeFileSync(
      path.join(workspacePyreflyDir, "probe.py"),
      "def cerberus_probe(x: int) -> int:\n    return undefined_name + x\n",
      "utf-8",
    );
    fs.writeFileSync(
      path.join(workspacePyreflyDir, "pyproject.toml"),
      '[project]\nname = "cerberus-ml-golden-path"\nversion = "0.1.0"\nrequires-python = ">=3.10"\n\n[tool.uv.workspace]\nmembers = ["packages/*"]\n',
      "utf-8",
    );
    for (const pkgName of ["ml-core", "ml-app"]) {
      const pkgDir = path.join(workspacePyreflyDir, "packages", pkgName);
      fs.mkdirSync(pkgDir, { recursive: true });
      fs.writeFileSync(
        path.join(pkgDir, "pyproject.toml"),
        `[project]\nname = "${pkgName}"\nversion = "0.1.0"\nrequires-python = ">=3.10"\n`,
        "utf-8",
      );
    }
    const debugMarkerPath = path.join(workspacePyreflyDir, "debug-marker.txt");
    fs.writeFileSync(
      path.join(workspacePyreflyDir, "debug_probe.py"),
      `import pathlib\nvalue = 1 + 1\npathlib.Path(${JSON.stringify(debugMarkerPath)}).write_text(str(value))\nprint("debug done")\n`,
      "utf-8",
    );
    fs.writeFileSync(
      path.join(workspacePyreflyDir, "probe.ipynb"),
      JSON.stringify(
        {
          cells: [
            {
              cell_type: "code",
              execution_count: null,
              metadata: {},
              outputs: [],
              source: ["value = 1 + 1\n", "value"],
            },
            {
              cell_type: "markdown",
              metadata: {},
              source: ["# Cerberus ML golden path"],
            },
          ],
          metadata: {
            kernelspec: {
              display_name: "Python 3",
              language: "python",
              name: "python3",
            },
            language_info: { name: "python" },
          },
          nbformat: 4,
          nbformat_minor: 5,
        },
        null,
        2,
      ),
      "utf-8",
    );

    // Disposable sandbox settings to prevent modal close/update prompts
    fs.writeFileSync(
      path.join(userDataDir, "User", "settings.json"),
      JSON.stringify(
        {
          "terminal.integrated.confirmOnExit": "never",
          "window.confirmBeforeClose": "never",
          "telemetry.telemetryLevel": "off",
          "update.mode": "none",
        },
        null,
        2,
      ),
      "utf-8",
    );

    fs.writeFileSync(
      path.join(workspaceDir, "probe.py"),
      "def cerberus_probe(x: int) -> int:\n    return x + 1\n",
      "utf-8",
    );

    fs.writeFileSync(
      path.join(workspaceDir, "probe.ts"),
      "export function cerberusProbe(x: number): number { return x + 1; }\n",
      "utf-8",
    );

    const commonSecretEnv = {
      CERBERUS_VERIFY_SECRET_KEY1: secretKey1,
      CERBERUS_VERIFY_SECRET_NONCE1: secretNonce1,
      CERBERUS_VERIFY_SECRET_KEY2: secretKey2,
      CERBERUS_VERIFY_SECRET_NONCE2: secretNonce2,
    };

    // Launch 1: Write secret (E43 baseline if --e43-exe provided, else target binary)
    const launch1Exe = resolvedE43ExePath ?? resolvedExePath;
    const launch1 = runElectronLaunch({
      label: `Launch 1 (${resolvedE43ExePath ? "E43 write-secret" : "write-secret"})`,
      exePath: launch1Exe,
      phase: "write-secret",
      workspaceDir,
      userDataDir,
      extensionsDir,
      logsDir: logsDir1,
      resultFile: path.join(tempRoot, "launch1-result.json"),
      disableExtensions: true,
      extraEnv: commonSecretEnv,
      timeoutMs: 90_000,
    });

    const dbAfter1 = countPersistedSecrets(stateDbPath);
    if (!dbAfter1.exists || dbAfter1.count < 1) {
      throw new Error(
        `Gate 3 fail-closed: Launch 1 did not persist SecretStorage to ${stateDbPath} (exists=${dbAfter1.exists}, count=${dbAfter1.count})`,
      );
    }

    // Launch 2: Gate 3 decrypt+write, Gate 2 Runtime Matrix, Gate 4 5-Extension Parity & TypeScript + Pylance LSP smokes (probe.ts / probe.py)
    const launch2 = runElectronLaunch({
      label: "Launch 2 (verify-all)",
      exePath: resolvedExePath,
      phase: "verify-all",
      workspaceDir,
      userDataDir,
      extensionsDir,
      logsDir: logsDir2,
      resultFile: path.join(tempRoot, "launch2-result.json"),
      disableExtensions: false,
      disabledExtensions: ["meta.pyrefly"],
      extraEnv: {
        ...commonSecretEnv,
        CERBERUS_VERIFY_PROFILE: profile,
        CERBERUS_VERIFY_WORKSPACE: workspaceDir,
        CERBERUS_VERIFY_EXPECTED_VERSIONS: JSON.stringify({
          electron: manifest.version,
          chrome: manifest.chromeVersion,
          node: manifest.nodeVersion,
          modules: manifest.nodeAbi,
        }),
      },
      timeoutMs: 240_000,
    });

    const dbAfter2 = countPersistedSecrets(stateDbPath);
    if (!dbAfter2.exists || dbAfter2.count < 2) {
      throw new Error(
        `Gate 3 fail-closed: Launch 2 did not persist second secret to ${stateDbPath} (exists=${dbAfter2.exists}, count=${dbAfter2.count})`,
      );
    }

    // Gate 4 (Pyrefly isolation): disable Pylance/Python LS and verify bundled Pyrefly serves LSP
    const launchPyrefly = runElectronLaunch({
      label: "Pyrefly & ML Golden Path Gate 4 (verify-pyrefly)",
      exePath: resolvedExePath,
      phase: "verify-pyrefly",
      workspaceDir: workspacePyreflyDir,
      userDataDir,
      extensionsDir,
      logsDir: logsDirPyrefly,
      resultFile: path.join(tempRoot, "launch-pyrefly-result.json"),
      disableExtensions: false,
      disabledExtensions: ["ms-python.vscode-pylance"],
      extraEnv: {
        ...commonSecretEnv,
        CERBERUS_VERIFY_PROFILE: profile,
        CERBERUS_VERIFY_WORKSPACE: workspacePyreflyDir,
      },
      timeoutMs: 180_000,
    });
    const pyreflyLspSmoke = launchPyrefly.result.data.pyreflyGate;
    const mlGoldenPath = launchPyrefly.result.data.mlGoldenPath;

    // Gate 1 / Gate 4 parity: bundled extensions passing Gate 1 cannot silently degrade to SKIPPED
    assertGate4Parity({
      inventory,
      gate4: {
        ...launch2.result.data.gate4,
        pyreflyLspSmoke,
        mlGoldenPath,
      },
    });

    // Gate 2 / Gate 4 log audit: fail closed if --logsPath captured zero log files,
    // audit for Chromium 160 blocked vscode-file / worker dynamic import regressions,
    // and audit for missing API proposals
    assertLogFilesCaptured(logsDir2);
    assertNoBlockedVsCodeFileRequests(logsDir2, launch2.combinedStdio);
    const apiProposalViolations = scanLogsForMissingApiProposals(
      logsDir2,
      ALL_VERIFIED_EXTENSIONS,
      launch2.combinedStdio,
    );
    if (apiProposalViolations.length > 0) {
      const detail = apiProposalViolations
        .map(
          (v) =>
            `${v.extensionId} -> '${v.proposalName}' (${v.source}:${v.lineNumber})`,
        )
        .join("; ");
      throw new Error(
        `Gate 4 fail-closed: Missing API proposal error(s) detected in logs: ${detail}`,
      );
    }

    // Launch 3: Cold restart verifies both Launch 1 and Launch 2 secrets decrypt cleanly
    const launch3 = runElectronLaunch({
      label: "Launch 3 (verify-restart)",
      exePath: resolvedExePath,
      phase: "verify-restart",
      workspaceDir,
      userDataDir,
      extensionsDir,
      logsDir: logsDir3,
      resultFile: path.join(tempRoot, "launch3-result.json"),
      disableExtensions: true,
      extraEnv: commonSecretEnv,
      timeoutMs: 90_000,
    });

    const summary = {
      status: "PASS",
      profile,
      exePath: resolvedExePath,
      e43ExePath: resolvedE43ExePath,
      gate1: {
        status: "PASS",
        nativeModulesCount: artifacts.nativeModulesCount,
        versions: artifacts.versions,
        inventory,
      },
      gate2: launch2.result.data.gate2,
      gate3: {
        status: "PASS",
        mode: resolvedE43ExePath ? "e43-to-e46-and-cold-restart" : "same-version-and-cold-restart",
        launch1Versions: launch1.result.versions,
        launch2Versions: launch2.result.versions,
        launch3Versions: launch3.result.versions,
        persistedSecretCountAfterLaunch1: dbAfter1.count,
        persistedSecretCountAfterLaunch2: dbAfter2.count,
      },
      gate4: {
        ...launch2.result.data.gate4,
        pyreflyLspSmoke,
        mlGoldenPath,
        apiProposalViolations,
      },
    };

    console.log(formatVerificationSummary(summary));
    console.log("\n=== JSON SUMMARY ===");
    console.log(JSON.stringify(summary, null, 2));
    return summary;
  } finally {
    removeDirWithRetries(tempRoot);
  }
}

function printUsage() {
  console.log(
    [
      "Usage: node codium-shell/scripts/verify_packaged.mjs --exe <path> --profile <public-ci|release> [--e43-exe <path>]",
      "",
      "Options:",
      "  --exe <path>                  Path to packaged Electron 46 Cerberus.exe (required)",
      "  --profile <public-ci|release> Verification profile (required):",
      "                                  public-ci: core 3 extensions, TypeScript LSP smoke & Pyrefly LSP smoke required; absent private extensions marked [SKIPPED]",
      "                                  release:   all 5 extensions, TypeScript LSP smoke, Pylance LSP smoke & Pyrefly LSP smoke required (hard FAIL if absent)",
      "  --e43-exe <path>              Optional E43 baseline Cerberus.exe for cross-version E43 -> E46 SecretStorage continuity",
      "  --help, -h                    Show this help message",
    ].join("\n"),
  );
}

async function main() {
  const argv = process.argv.slice(2);
  if (argv.includes("--help") || argv.includes("-h")) {
    printUsage();
    return;
  }
  const parsed = parseVerifyArgs(argv);
  await runPackagedVerification(parsed);
}

const isMain = (() => {
  if (!process.argv[1]) return false;
  const a = path.resolve(process.argv[1]);
  const b = fileURLToPath(import.meta.url);
  return process.platform === "win32"
    ? a.toLowerCase() === b.toLowerCase()
    : a === b;
})();

if (isMain) {
  main().catch((err) => {
    console.error(err?.stack ?? String(err));
    process.exitCode = 1;
  });
}
