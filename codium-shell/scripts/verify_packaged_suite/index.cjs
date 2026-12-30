"use strict";

const assert = require("node:assert/strict");
const childProcess = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const path = require("node:path");
const vscode = require("vscode");

const PROBE_EXTENSION_ID = "cerberus-test.verify-packaged-probe";
const CORE_REQUIRED_EXTENSIONS = [
  "cerberus.cerberus-ide",
  "ms-python.python",
  "ms-python.vscode-python-envs",
];
const PRIVATE_EXTENSIONS = [
  "ms-python.vscode-pylance",
  "TypeScriptTeam.native-preview",
];

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

function withTimeout(promise, ms, label) {
  let timer;
  return Promise.race([
    promise,
    new Promise((_, reject) => {
      timer = setTimeout(() => {
        reject(new Error(`Timed out after ${ms}ms waiting for ${label}`));
      }, ms);
    }),
  ]).finally(() => {
    clearTimeout(timer);
  });
}

function assertNoInMemorySecretStorage() {
  const combinedArgs = [...process.argv, ...process.execArgv];
  for (const arg of combinedArgs) {
    if (String(arg).toLowerCase().includes("--use-inmemory-secretstorage")) {
      throw new Error(
        "Forbidden flag --use-inmemory-secretstorage detected in Electron runtime arguments",
      );
    }
  }
}

function findExtensionCaseInsensitive(targetId) {
  const direct = vscode.extensions.getExtension(targetId);
  if (direct) return direct;
  const lower = targetId.toLowerCase();
  return vscode.extensions.all.find((ext) => ext.id.toLowerCase() === lower);
}

function findSymbolByName(symbols, targetName) {
  if (!Array.isArray(symbols)) return null;
  for (const sym of symbols) {
    if (sym && sym.name === targetName) {
      return sym;
    }
    if (sym && Array.isArray(sym.children)) {
      const nested = findSymbolByName(sym.children, targetName);
      if (nested) return nested;
    }
  }
  return null;
}

async function resolveProbeExports(options) {
  if (
    options &&
    options.probeExports &&
    typeof options.probeExports.storeSecret === "function" &&
    typeof options.probeExports.getSecret === "function"
  ) {
    return options.probeExports;
  }
  const probeExt = findExtensionCaseInsensitive(PROBE_EXTENSION_ID);
  assert.ok(
    probeExt,
    `Probe extension ${PROBE_EXTENSION_ID} is not loaded in Extension Host`,
  );
  const exportsObj = await probeExt.activate();
  assert.ok(
    exportsObj &&
      typeof exportsObj.storeSecret === "function" &&
      typeof exportsObj.getSecret === "function",
    `Probe extension ${PROBE_EXTENSION_ID} did not export storeSecret/getSecret`,
  );
  return exportsObj;
}

async function verifyWebviewRoundTrip(expectedChromeVersion) {
  const nonce = crypto.randomBytes(16).toString("hex");
  const pingToken = `webview-ping-${crypto.randomUUID()}`;
  const panel = vscode.window.createWebviewPanel(
    "cerberusVerifyWebview",
    "Cerberus Verify Webview",
    vscode.ViewColumn.One,
    { enableScripts: true },
  );

  let messageDisposable;
  try {
    const result = await withTimeout(
      new Promise((resolve, reject) => {
        messageDisposable = panel.webview.onDidReceiveMessage((msg) => {
          try {
            if (!msg || typeof msg !== "object") return;
            if (msg.type === "ready") {
              void panel.webview.postMessage({
                type: "ping",
                token: pingToken,
              });
            } else if (msg.type === "pong") {
              resolve(msg);
            }
          } catch (err) {
            reject(err);
          }
        });

        panel.webview.html = `<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'nonce-${nonce}';">
</head>
<body>
  <h1>Cerberus Verify Webview</h1>
  <script nonce="${nonce}">
    const vscode = acquireVsCodeApi();
    window.addEventListener("message", (event) => {
      const data = event.data;
      if (data && data.type === "ping") {
        vscode.postMessage({
          type: "pong",
          token: data.token,
          userAgent: navigator.userAgent,
        });
      }
    });
    vscode.postMessage({ type: "ready", userAgent: navigator.userAgent });
  </script>
</body>
</html>`;
      }),
      20_000,
      "webview acquireVsCodeApi().postMessage round-trip",
    );

    assert.equal(
      result.token,
      pingToken,
      `Webview round-trip token mismatch: expected ${pingToken}, got ${String(result.token)}`,
    );
    const expectedUaFragment = `Chrome/${expectedChromeVersion}`;
    assert.ok(
      typeof result.userAgent === "string" &&
        result.userAgent.includes(expectedUaFragment),
      `Webview navigator.userAgent "${String(result.userAgent)}" does not include "${expectedUaFragment}"`,
    );
    return {
      ok: true,
      userAgent: result.userAgent,
    };
  } finally {
    if (messageDisposable) {
      messageDisposable.dispose();
    }
    panel.dispose();
  }
}

async function verifyIntegratedTerminal() {
  const terminal = vscode.window.createTerminal({
    name: "cerberus-verify-conpty",
  });
  try {
    const pid = await withTimeout(
      terminal.processId,
      20_000,
      "integrated terminal ConPTY processId",
    );
    assert.ok(
      typeof pid === "number" && Number.isInteger(pid) && pid > 0,
      `Integrated terminal returned invalid OS processId: ${String(pid)}`,
    );
    return {
      ok: true,
      processId: pid,
    };
  } finally {
    terminal.dispose();
  }
}

async function verifyFileSystemWatcher(workspaceDir) {
  const fileName = `cerberus-watcher-${crypto.randomUUID()}.txt`;
  const filePath = path.join(workspaceDir, fileName);
  const workspaceFolder =
    Array.isArray(vscode.workspace.workspaceFolders) &&
    vscode.workspace.workspaceFolders.length > 0
      ? vscode.workspace.workspaceFolders[0]
      : workspaceDir;
  const pattern = new vscode.RelativePattern(workspaceFolder, "*.txt");
  const watcher = vscode.workspace.createFileSystemWatcher(pattern);
  let sub;
  try {
    const detectedPromise = withTimeout(
      new Promise((resolve) => {
        sub = watcher.onDidCreate((uri) => {
          if (path.basename(uri.fsPath).toLowerCase() === fileName.toLowerCase()) {
            resolve(uri.fsPath);
          }
        });
      }),
      15_000,
      `FileSystemWatcher onDidCreate for ${fileName}`,
    );

    await sleep(750);
    fs.writeFileSync(filePath, "cerberus watcher probe\n", "utf-8");

    const detectedPath = await detectedPromise;
    assert.equal(
      path.basename(detectedPath).toLowerCase(),
      fileName.toLowerCase(),
      "FileSystemWatcher detected wrong file",
    );
    return {
      ok: true,
      detectedFile: fileName,
    };
  } finally {
    if (sub) {
      sub.dispose();
    }
    watcher.dispose();
    try {
      fs.rmSync(filePath, { force: true });
    } catch {
      // Best-effort cleanup inside disposable temp workspace
    }
  }
}

async function verifyClipboardRoundTrip() {
  let previousText = null;
  try {
    previousText = await vscode.env.clipboard.readText();
  } catch {
    previousText = null;
  }

  const probeText = `cerberus-clipboard-${crypto.randomUUID()}`;
  try {
    await vscode.env.clipboard.writeText(probeText);
    const readBack = await vscode.env.clipboard.readText();
    assert.equal(
      readBack,
      probeText,
      `Clipboard round-trip mismatch: expected "${probeText}", got "${readBack}"`,
    );
    return { ok: true };
  } finally {
    if (typeof previousText === "string") {
      try {
        await vscode.env.clipboard.writeText(previousText);
      } catch {
        // Best-effort clipboard restore
      }
    }
  }
}

function listWindowsProcesses() {
  if (process.platform !== "win32") {
    return [];
  }
  const script =
    "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine } | ForEach-Object { [string]$_.ProcessId + ' ' + $_.CommandLine }";
  try {
    const output = childProcess.execFileSync(
      "powershell.exe",
      ["-NoProfile", "-NonInteractive", "-Command", script],
      { encoding: "utf-8", timeout: 15_000, windowsHide: true },
    );
    return output
      .split(/\r?\n/)
      .map((line) => line.trim())
      .filter(Boolean);
  } catch {
    return [];
  }
}

function findPylanceServerProcesses() {
  const pattern =
    /vscode-pylance/i;
  const serverPattern =
    /server\.bundle\.js|pylance-lsp-server|pylance-service/i;
  return listWindowsProcesses().filter(
    (line) => pattern.test(line) && serverPattern.test(line),
  );
}

function findPyreflyServerProcesses(extensionPath) {
  const normalizedExt = String(extensionPath || "").toLowerCase();
  const pyreflyProcessPattern = /pyrefly\.exe\s+lsp\b/i;
  return listWindowsProcesses().filter((line) => {
    const lower = line.toLowerCase();
    if (!normalizedExt || !lower.includes(normalizedExt)) {
      return false;
    }
    return pyreflyProcessPattern.test(line);
  });
}

async function verifyPylanceLspSmoke(pyDoc) {
  const startedAt = Date.now();
  const timeoutMs = 30_000;
  let foundSymbol = null;
  let lastError = null;
  while (Date.now() - startedAt < timeoutMs) {
    try {
      const symbols = await vscode.commands.executeCommand(
        "vscode.executeDocumentSymbolProvider",
        pyDoc.uri,
      );
      foundSymbol = findSymbolByName(symbols, "cerberus_probe");
      if (foundSymbol) {
        break;
      }
    } catch (err) {
      lastError = err && err.message ? err.message : String(err);
    }
    await sleep(500);
  }

  assert.ok(
    foundSymbol,
    `Pylance LSP failed to return document symbol "cerberus_probe" for probe.py within ${timeoutMs}ms${lastError ? ` (last error: ${lastError})` : ""}`,
  );

  const hoverStartedAt = Date.now();
  const hoverTimeoutMs = 15_000;
  let hoverCount = 0;
  while (Date.now() - hoverStartedAt < hoverTimeoutMs) {
    try {
      const hovers = await vscode.commands.executeCommand(
        "vscode.executeHoverProvider",
        pyDoc.uri,
        new vscode.Position(0, 8),
      );
      hoverCount = Array.isArray(hovers) ? hovers.length : 0;
      if (hoverCount > 0) {
        break;
      }
    } catch (err) {
      lastError = err && err.message ? err.message : String(err);
    }
    await sleep(500);
  }

  assert.ok(
    hoverCount > 0,
    `Pylance hover returned no content for cerberus_probe in probe.py within ${hoverTimeoutMs}ms${lastError ? ` (last error: ${lastError})` : ""}`,
  );

  const serverProcesses = findPylanceServerProcesses();
  assert.ok(
    serverProcesses.length > 0,
    "Pylance LSP smoke passed but no Pylance server process (server.bundle.js / pylance-lsp-server / pylance-service) was found running",
  );

  return {
    status: "PASS",
    symbol: foundSymbol.name,
    languageId: pyDoc.languageId,
    elapsedMs: Date.now() - startedAt,
    hoverCount,
    serverProcessCount: serverProcesses.length,
  };
}

async function waitForDiagnostics(doc, timeoutMs = 20_000) {
  const startedAt = Date.now();
  let diagnostics = [];
  while (Date.now() - startedAt < timeoutMs) {
    diagnostics = vscode.languages.getDiagnostics(doc.uri);
    if (Array.isArray(diagnostics) && diagnostics.length > 0) {
      return diagnostics;
    }
    await sleep(500);
  }
  return diagnostics;
}

async function verifyPyreflyGate() {
  const pyreflyExt = findExtensionCaseInsensitive("meta.pyrefly");
  assert.ok(pyreflyExt, "Required Pyrefly extension is missing in Extension Host: meta.pyrefly");
  await withTimeout(
    Promise.resolve(pyreflyExt.activate()),
    30_000,
    "activation of Pyrefly extension meta.pyrefly",
  );
  assert.equal(
    pyreflyExt.isActive,
    true,
    "Pyrefly extension meta.pyrefly failed to remain active after activate()",
  );

  const workspaceDir = vscode.workspace.workspaceFolders[0].uri.fsPath;
  const probePyPath = path.join(workspaceDir, "probe.py");
  const pyDoc = await vscode.workspace.openTextDocument(
    vscode.Uri.file(probePyPath),
  );
  assert.equal(pyDoc.languageId, "python", `Expected probe.py languageId python, got "${pyDoc.languageId}"`);
  await vscode.window.showTextDocument(pyDoc);

  const startedAt = Date.now();
  const timeoutMs = 30_000;
  let foundSymbol = null;
  let lastError = null;
  while (Date.now() - startedAt < timeoutMs) {
    try {
      const symbols = await vscode.commands.executeCommand(
        "vscode.executeDocumentSymbolProvider",
        pyDoc.uri,
      );
      foundSymbol = findSymbolByName(symbols, "cerberus_probe");
      if (foundSymbol) break;
    } catch (err) {
      lastError = err && err.message ? err.message : String(err);
    }
    await sleep(500);
  }
  assert.ok(
    foundSymbol,
    `Pyrefly LSP failed to return document symbol "cerberus_probe" for probe.py within ${timeoutMs}ms${lastError ? ` (last error: ${lastError})` : ""}`,
  );

  const hoverStartedAt = Date.now();
  let hoverCount = 0;
  while (Date.now() - hoverStartedAt < 15_000) {
    try {
      const hovers = await vscode.commands.executeCommand(
        "vscode.executeHoverProvider",
        pyDoc.uri,
        new vscode.Position(0, 8),
      );
      hoverCount = Array.isArray(hovers) ? hovers.length : 0;
      if (hoverCount > 0) break;
    } catch (err) {
      lastError = err && err.message ? err.message : String(err);
    }
    await sleep(500);
  }
  assert.ok(
    hoverCount > 0,
    `Pyrefly hover returned no content for cerberus_probe in probe.py${lastError ? ` (last error: ${lastError})` : ""}`,
  );

  const diagnostics = await waitForDiagnostics(pyDoc, 20_000);
  assert.ok(
    diagnostics.length > 0,
    "Pyrefly LSP returned no diagnostics for intentionally ill-typed probe.py",
  );

  const serverProcesses = findPyreflyServerProcesses(pyreflyExt.extensionPath);
  assert.ok(
    serverProcesses.length > 0,
    `Pyrefly LSP smoke passed but no bundled Pyrefly server process was found under ${pyreflyExt.extensionPath}`,
  );

  return {
    status: "PASS",
    version: pyreflyExt.packageJSON ? pyreflyExt.packageJSON.version : null,
    extensionPath: pyreflyExt.extensionPath,
    symbol: foundSymbol.name,
    languageId: pyDoc.languageId,
    elapsedMs: Date.now() - startedAt,
    hoverCount,
    diagnosticCount: diagnostics.length,
    diagnostics: diagnostics.slice(0, 3).map((d) => d.message),
    serverProcessCount: serverProcesses.length,
  };
}

async function verifyMlGoldenPath() {
  const startedAt = Date.now();
  const workspaceFolder = vscode.workspace.workspaceFolders[0];
  const workspaceDir = workspaceFolder.uri.fsPath;
  const pyprojectPath = path.join(workspaceDir, "pyproject.toml");
  assert.ok(fs.existsSync(pyprojectPath), `Missing uv/pyproject fixture: ${pyprojectPath}`);

  const debugpyExt = findExtensionCaseInsensitive("ms-python.debugpy");
  assert.ok(debugpyExt, "Required debugpy extension is missing in Extension Host: ms-python.debugpy");
  await withTimeout(
    Promise.resolve(debugpyExt.activate()),
    30_000,
    "activation of ms-python.debugpy",
  );
  assert.equal(debugpyExt.isActive, true, "ms-python.debugpy failed to remain active after activate()");

  const markerPath = path.join(workspaceDir, "debug-marker.txt");
  try {
    fs.rmSync(markerPath, { force: true });
  } catch {
    // best-effort cleanup
  }
  let debugSession = null;
  const startSub = vscode.debug.onDidStartDebugSession((session) => {
    if (session.name === "cerberus-ml-probe") {
      debugSession = session;
    }
  });
  let debugStarted = false;
  try {
    debugStarted = await vscode.debug.startDebugging(workspaceFolder, {
      type: "debugpy",
      name: "cerberus-ml-probe",
      request: "launch",
      program: path.join(workspaceDir, "debug_probe.py"),
      console: "internalConsole",
      justMyCode: true,
    });
    assert.equal(debugStarted, true, "debugpy failed to start debug session for debug_probe.py");
    const debugWaitStart = Date.now();
    while (Date.now() - debugWaitStart < 25_000 && !fs.existsSync(markerPath)) {
      await sleep(300);
    }
    assert.ok(fs.existsSync(markerPath), "debugpy session did not execute debug_probe.py within 25000ms");
    const markerValue = fs.readFileSync(markerPath, "utf-8").trim();
    assert.equal(markerValue, "2", `debugpy debug probe wrote unexpected marker value: "${markerValue}"`);
  } finally {
    startSub.dispose();
    if (debugSession) {
      try {
        await vscode.debug.stopDebugging(debugSession);
      } catch {
        // best-effort debug session teardown
      }
    }
  }

  const uvMonorepoExt = findExtensionCaseInsensitive("cerberus.uv-manager-monorepo");
  assert.ok(
    uvMonorepoExt,
    "Required UV Monorepo extension is missing in Extension Host: cerberus.uv-manager-monorepo",
  );
  await withTimeout(
    Promise.resolve(uvMonorepoExt.activate()),
    30_000,
    "activation of cerberus.uv-manager-monorepo",
  );
  assert.equal(
    uvMonorepoExt.isActive,
    true,
    "cerberus.uv-manager-monorepo failed to remain active after activate()",
  );
  const allCommands = await vscode.commands.getCommands(true);
  for (const requiredCommand of ["uvMonorepo.refresh", "uvMonorepo.selectProject"]) {
    assert.ok(
      allCommands.includes(requiredCommand),
      `UV Monorepo extension did not register command ${requiredCommand}`,
    );
  }
  await withTimeout(
    vscode.commands.executeCommand("uvMonorepo.refresh"),
    20_000,
    "uvMonorepo.refresh command",
  );
  const nestedUvProjects = ["packages/ml-core", "packages/ml-app"].map((sub) =>
    path.join(workspaceDir, sub, "pyproject.toml"),
  );
  for (const projectFile of nestedUvProjects) {
    assert.ok(fs.existsSync(projectFile), `Missing nested uv project fixture: ${projectFile}`);
  }

  const openCodePanelExt = findExtensionCaseInsensitive("haoyangzeng.opencui");
  assert.ok(
    openCodePanelExt,
    "Required OpenCode Panel extension is missing in Extension Host: haoyangzeng.opencui",
  );
  assert.ok(
    openCodePanelExt.packageJSON &&
      typeof openCodePanelExt.packageJSON.version === "string" &&
      openCodePanelExt.packageJSON.version.length > 0,
    "OpenCode Panel extension manifest is missing a version: haoyangzeng.opencui",
  );

  const notebookPath = path.join(workspaceDir, "probe.ipynb");
  assert.ok(fs.existsSync(notebookPath), `Missing notebook fixture: ${notebookPath}`);
  const notebookDoc = await withTimeout(
    vscode.workspace.openNotebookDocument(vscode.Uri.file(notebookPath)),
    15_000,
    "opening probe.ipynb as notebook document",
  );
  assert.equal(notebookDoc.notebookType, "jupyter-notebook", `Unexpected notebook type: ${notebookDoc.notebookType}`);
  assert.equal(notebookDoc.cellCount, 2, `Expected 2 notebook cells in probe.ipynb, got ${notebookDoc.cellCount}`);

  return {
    status: "PASS",
    debugpyVersion: debugpyExt.packageJSON ? debugpyExt.packageJSON.version : null,
    debugStarted,
    debugMarkerValue: "2",
    notebookType: notebookDoc.notebookType,
    notebookCells: notebookDoc.cellCount,
    pyprojectPresent: true,
    uvMonorepoVersion: uvMonorepoExt.packageJSON ? uvMonorepoExt.packageJSON.version : null,
    uvMonorepoRefreshOk: true,
    nestedUvProjects: nestedUvProjects.length,
    openCodePanelVersion: openCodePanelExt.packageJSON ? openCodePanelExt.packageJSON.version : null,
    elapsedMs: Date.now() - startedAt,
  };
}

async function verifyGate4ExtensionsAndLsp({ profile, workspaceDir }) {
  const extensions = {};

  for (const id of CORE_REQUIRED_EXTENSIONS) {
    const ext = findExtensionCaseInsensitive(id);
    assert.ok(ext, `Required core extension is missing in Extension Host: ${id}`);
    await withTimeout(
      Promise.resolve(ext.activate()),
      30_000,
      `activation of core extension ${id}`,
    );
    assert.equal(
      ext.isActive,
      true,
      `Core extension ${id} failed to remain active after activate()`,
    );
    extensions[id] = {
      status: "PASS",
      version: ext.packageJSON ? ext.packageJSON.version : null,
    };
  }

  const probePyPath = path.join(workspaceDir, "probe.py");
  assert.ok(
    fs.existsSync(probePyPath),
    `Missing Python probe file: ${probePyPath}`,
  );
  const pyDoc = await vscode.workspace.openTextDocument(
    vscode.Uri.file(probePyPath),
  );
  assert.equal(
    pyDoc.languageId,
    "python",
    `Expected probe.py languageId to be "python", got "${pyDoc.languageId}"`,
  );
  await vscode.window.showTextDocument(pyDoc);

  for (const id of PRIVATE_EXTENSIONS) {
    const ext = findExtensionCaseInsensitive(id);
    if (!ext) {
      if (profile === "release") {
        throw new Error(
          `Required private extension missing in release profile: ${id}`,
        );
      }
      console.log(`[SKIPPED] Extension ${id} absent in public-ci`);
      extensions[id] = {
        status: "SKIPPED",
        reason: "absent in public-ci",
      };
      continue;
    }

    await withTimeout(
      Promise.resolve(ext.activate()),
      30_000,
      `activation of private extension ${id}`,
    );
    assert.equal(
      ext.isActive,
      true,
      `Private extension ${id} failed to remain active after activate()`,
    );
    extensions[id] = {
      status: "PASS",
      version: ext.packageJSON ? ext.packageJSON.version : null,
    };
  }

  const pylanceEntry = extensions["ms-python.vscode-pylance"];
  const pylanceLspSmoke =
    pylanceEntry && pylanceEntry.status === "SKIPPED"
      ? {
          status: "SKIPPED",
          reason: pylanceEntry.reason || "absent in public-ci",
        }
      : await verifyPylanceLspSmoke(pyDoc);

  const probeTsPath = path.join(workspaceDir, "probe.ts");
  assert.ok(
    fs.existsSync(probeTsPath),
    `Missing TypeScript LSP probe file: ${probeTsPath}`,
  );
  const tsDoc = await vscode.workspace.openTextDocument(
    vscode.Uri.file(probeTsPath),
  );
  assert.equal(
    tsDoc.languageId,
    "typescript",
    `Expected probe.ts languageId to be "typescript", got "${tsDoc.languageId}"`,
  );
  await vscode.window.showTextDocument(tsDoc);

  const startedAt = Date.now();
  const timeoutMs = 25_000;
  let foundSymbol = null;
  let lastError = null;
  while (Date.now() - startedAt < timeoutMs) {
    try {
      const symbols = await vscode.commands.executeCommand(
        "vscode.executeDocumentSymbolProvider",
        tsDoc.uri,
      );
      foundSymbol = findSymbolByName(symbols, "cerberusProbe");
      if (foundSymbol) {
        break;
      }
    } catch (err) {
      lastError = err && err.message ? err.message : String(err);
    }
    await sleep(500);
  }

  assert.ok(
    foundSymbol,
    `TypeScript LSP failed to return document symbol "cerberusProbe" for probe.ts within ${timeoutMs}ms${lastError ? ` (last error: ${lastError})` : ""}`,
  );

  let hoverCount = 0;
  try {
    const hovers = await vscode.commands.executeCommand(
      "vscode.executeHoverProvider",
      tsDoc.uri,
      new vscode.Position(0, 16),
    );
    hoverCount = Array.isArray(hovers) ? hovers.length : 0;
  } catch {
    hoverCount = 0;
  }

  const lspSmoke = {
    status: "PASS",
    symbol: foundSymbol.name,
    languageId: tsDoc.languageId,
    elapsedMs: Date.now() - startedAt,
    hoverCount,
  };

  return {
    status: "PASS",
    extensions,
    lspSmoke,
    pylanceLspSmoke,
  };
}

async function run(options = {}) {
  assertNoInMemorySecretStorage();

  const phase = process.env.CERBERUS_VERIFY_PHASE;
  assert.ok(phase, "CERBERUS_VERIFY_PHASE environment variable is required");

  const probeExports = await resolveProbeExports(options);
  const key1 = process.env.CERBERUS_VERIFY_SECRET_KEY1;
  const nonce1 = process.env.CERBERUS_VERIFY_SECRET_NONCE1;
  const key2 = process.env.CERBERUS_VERIFY_SECRET_KEY2;
  const nonce2 = process.env.CERBERUS_VERIFY_SECRET_NONCE2;

  if (phase === "write-secret") {
    assert.ok(key1 && nonce1, "Launch 1 requires secret key1 and nonce1");
    await probeExports.storeSecret(key1, nonce1);
    const readBack = await probeExports.getSecret(key1);
    assert.equal(
      readBack,
      nonce1,
      "Launch 1 immediate SecretStorage read-back mismatch",
    );
    return {
      phase,
      storedKey1: true,
      readBackKey1Matches: true,
    };
  }

  if (phase === "verify-all") {
    assert.ok(
      key1 && nonce1 && key2 && nonce2,
      "Launch 2 requires secret key1/nonce1 and key2/nonce2",
    );
    const profile = process.env.CERBERUS_VERIFY_PROFILE;
    assert.ok(
      profile === "public-ci" || profile === "release",
      `Invalid CERBERUS_VERIFY_PROFILE: ${String(profile)}`,
    );
    const workspaceDir = process.env.CERBERUS_VERIFY_WORKSPACE;
    assert.ok(workspaceDir, "CERBERUS_VERIFY_WORKSPACE is required");
    const expectedVersions = JSON.parse(
      process.env.CERBERUS_VERIFY_EXPECTED_VERSIONS || "{}",
    );
    for (const field of ["electron", "chrome", "node", "modules"]) {
      assert.ok(
        expectedVersions[field],
        `CERBERUS_VERIFY_EXPECTED_VERSIONS missing ${field}`,
      );
    }

    // Gate 3 (Launch 2): read secret stored in Launch 1 + write second secret
    const readKey1 = await probeExports.getSecret(key1);
    assert.equal(
      readKey1,
      nonce1,
      `Gate 3 Launch 2 failed to decrypt Launch 1 secret (got ${JSON.stringify(readKey1)})`,
    );
    await probeExports.storeSecret(key2, nonce2);
    const readKey2 = await probeExports.getSecret(key2);
    assert.equal(
      readKey2,
      nonce2,
      "Gate 3 Launch 2 immediate read-back of second secret mismatch",
    );

    // Gate 2 (Runtime Matrix): versions, webview, ConPTY terminal, watcher, clipboard
    assert.equal(
      process.versions.electron,
      expectedVersions.electron,
      `process.versions.electron mismatch: expected ${expectedVersions.electron}, got ${process.versions.electron}`,
    );
    assert.equal(
      process.versions.chrome,
      expectedVersions.chrome,
      `process.versions.chrome mismatch: expected ${expectedVersions.chrome}, got ${process.versions.chrome}`,
    );
    assert.equal(
      process.versions.node,
      expectedVersions.node,
      `process.versions.node mismatch: expected ${expectedVersions.node}, got ${process.versions.node}`,
    );
    assert.equal(
      process.versions.modules,
      expectedVersions.modules,
      `process.versions.modules mismatch: expected ${expectedVersions.modules}, got ${process.versions.modules}`,
    );

    const webview = await verifyWebviewRoundTrip(expectedVersions.chrome);
    const terminal = await verifyIntegratedTerminal();
    const watcher = await verifyFileSystemWatcher(workspaceDir);
    const clipboard = await verifyClipboardRoundTrip();

    // Gate 4: 5-Extension activation & TypeScript LSP smoke
    const gate4 = await verifyGate4ExtensionsAndLsp({ profile, workspaceDir });

    return {
      phase,
      gate2: {
        status: "PASS",
        versions: {
          electron: process.versions.electron,
          chrome: process.versions.chrome,
          node: process.versions.node,
          modules: process.versions.modules,
        },
        webviewUserAgent: webview.userAgent,
        terminalPid: terminal.processId,
        watcherDetectedFile: watcher.detectedFile,
        clipboardOk: clipboard.ok,
      },
      gate3Launch2: {
        readLaunch1SecretMatches: true,
        storedKey2: true,
        readBackKey2Matches: true,
      },
      gate4,
    };
  }

  if (phase === "verify-pyrefly") {
    const pyreflyGate = await verifyPyreflyGate();
    const mlGoldenPath = await verifyMlGoldenPath();
    return {
      phase,
      pyreflyGate,
      mlGoldenPath,
    };
  }

  if (phase === "verify-restart") {
    assert.ok(
      key1 && nonce1 && key2 && nonce2,
      "Launch 3 requires secret key1/nonce1 and key2/nonce2",
    );
    const readKey1 = await probeExports.getSecret(key1);
    assert.equal(
      readKey1,
      nonce1,
      `Gate 3 Launch 3 cold restart failed to decrypt key1 (got ${JSON.stringify(readKey1)})`,
    );
    const readKey2 = await probeExports.getSecret(key2);
    assert.equal(
      readKey2,
      nonce2,
      `Gate 3 Launch 3 cold restart failed to decrypt key2 (got ${JSON.stringify(readKey2)})`,
    );
    return {
      phase,
      coldReadKey1Matches: true,
      coldReadKey2Matches: true,
    };
  }

  throw new Error(`Unknown CERBERUS_VERIFY_PHASE: "${phase}"`);
}

module.exports = {
  run,
};
