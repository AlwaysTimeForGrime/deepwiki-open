"use strict";

const fs = require("node:fs");
const path = require("node:path");
const vscode = require("vscode");

async function runAutoVerification(context, probeExports) {
  const resultFile = process.env.CERBERUS_VERIFY_RESULT_FILE;
  const phase = process.env.CERBERUS_VERIFY_PHASE || "";
  const record = {
    phase,
    ok: false,
    versions: {
      electron: process.versions.electron,
      chrome: process.versions.chrome,
      node: process.versions.node,
      modules: process.versions.modules,
    },
    data: null,
    error: null,
  };

  try {
    const suitePath = path.resolve(
      __dirname,
      "..",
      "verify_packaged_suite",
      "index.cjs",
    );
    const suite = require(suitePath);
    record.data = await suite.run({ context, probeExports });
    record.ok = true;
  } catch (err) {
    record.error = err && err.stack ? err.stack : String(err);
  } finally {
    if (resultFile) {
      fs.writeFileSync(resultFile, JSON.stringify(record, null, 2), "utf-8");
    }
    // Allow SQLite storage writes to flush cleanly before quitting Electron.
    setTimeout(() => {
      void vscode.commands.executeCommand("workbench.action.quit");
    }, 1000);
  }
}

function activate(context) {
  const probeExports = {
    storeSecret(key, value) {
      return context.secrets.store(key, value);
    },
    getSecret(key) {
      return context.secrets.get(key);
    },
    deleteSecret(key) {
      return context.secrets.delete(key);
    },
  };

  if (process.env.CERBERUS_VERIFY_AUTO_RUN === "1") {
    void runAutoVerification(context, probeExports);
  }

  return probeExports;
}

function deactivate() {}

module.exports = {
  activate,
  deactivate,
};
