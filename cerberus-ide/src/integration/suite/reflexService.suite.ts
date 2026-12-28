import * as assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import * as fs from "node:fs";
import * as path from "node:path";

import * as vscode from "vscode";

import { GET_BRIDGE_URL_COMMAND_ID } from "../../bridgeServer.js";
import {
  type ReflexStatusSnapshot,
  type StartedReflexServiceResult,
} from "../../extension.js";
import {
  START_REFLEX_SERVICE_COMMAND_ID,
  STOP_REFLEX_SERVICE_COMMAND_ID,
  resolveBenchPython,
} from "../../reflexService.js";
import { BUILD_AND_SERVE_GRAPH_COMMAND_ID } from "../../reflexBuild.js";
import {
  GET_REFLEX_STATUS_COMMAND_ID,
  REFLEX_STATUS_MENU_COMMAND_ID,
} from "../../reflexUi.js";

const EXTENSION_QUALIFIED_ID = "cerberus.cerberus-ide";

suite("Cerberus IDE Reflex Service Lifecycle", () => {
  test("launches real cli.service for a stamped .rl snapshot and tears it down cleanly", async () => {
    const extension = vscode.extensions.getExtension(EXTENSION_QUALIFIED_ID);
    assert.ok(extension);
    await extension.activate();

    const workspaceFolder = vscode.workspace.workspaceFolders?.[0];
    assert.ok(workspaceFolder, "expected isolated test workspace folder");

    const runtime = resolveBenchPython({
      workspaceRoots: [workspaceFolder.uri.fsPath],
      extensionPath: extension.extensionPath,
    });
    assert.ok(runtime, "expected bench/.venv Python executable");

    const snapshotPath = path.join(workspaceFolder.uri.fsPath, "laid-out.rl");
    const setupScript = [
      "import sys",
      "from pathlib import Path",
      "from cerberus_bench.reflex.adapters.relate.store import RelateStore",
      "from cerberus_bench.reflex.cli.layout import main as layout_main",
      "from cerberus_bench.reflex.model.graph.records import Node, node_key_of",
      "from cerberus_bench.reflex.model.graph.snapshot import GraphRevision, GraphSnapshot, SnapshotTarget",
      "from cerberus_bench.reflex.ports.pipeline.layout import LayoutResult",
      "out = Path(sys.argv[1])",
      "base = out.with_name('base.rl')",
      "rev = 'a' * 64",
      "labels = frozenset({'Function'})",
      "props = {'name': 'demo_fn', 'path': 'demo.py', 'line_number': 1, 'occurrence_index': 0}",
      "fn_key = node_key_of(labels, props)",
      "rev_key = ('ReflexRevision', rev)",
      "nodes = {",
      "    rev_key: Node(frozenset({'ReflexRevision'}), {'revision': rev, 'root': '.', 'source_fingerprint': 'fp', 'runtime_status': 'pending'}),",
      "    fn_key: Node(labels, props),",
      "}",
      "RelateStore().publish(GraphSnapshot(nodes=nodes, edges={}, base_revision=GraphRevision(rev, '.', 'fp')), SnapshotTarget(base))",
      "rc = layout_main(['--base', str(base), '--target', str(out)], engine=lambda n, _edges, keys=None: LayoutResult(coordinates=[(0.0, 0.0)] * n, metadata={'engine': 'stub'}))",
      "assert rc == 0",
    ].join("\n");

    const seeded = spawnSync(
      runtime.pythonPath,
      ["-c", setupScript, snapshotPath],
      {
        cwd: runtime.benchRoot,
        env: { ...process.env, MIMALLOC_VERBOSE: "0" },
        encoding: "utf-8",
      },
    );
    assert.equal(seeded.status, 0, seeded.stderr || seeded.stdout);

    const ignoredDir = path.join(workspaceFolder.uri.fsPath, ".venv");
    fs.mkdirSync(ignoredDir, { recursive: true });
    fs.writeFileSync(path.join(ignoredDir, "ignored.rl"), "ignored");

    const idleStatus =
      await vscode.commands.executeCommand<ReflexStatusSnapshot>(
        GET_REFLEX_STATUS_COMMAND_ID,
      );
    assert.equal(idleStatus.running, false);
    assert.equal(idleStatus.statusBarText, "$(graph) Reflex: Off");
    assert.equal(idleStatus.statusBarCommand, REFLEX_STATUS_MENU_COMMAND_ID);
    const relativePaths = idleStatus.discoveredSnapshots.map((s) =>
      s.displayPath.replaceAll("\\", "/"),
    );
    assert.ok(relativePaths.includes("laid-out.rl"));
    assert.ok(!relativePaths.some((p) => p.includes("ignored.rl")));

    const config = vscode.workspace.getConfiguration("cerberus");
    assert.equal(config.get<string>("viewerUrl"), "http://127.0.0.1:5199");
    await config.update(
      "viewerUrl",
      "http://127.0.0.1:4173",
      vscode.ConfigurationTarget.Workspace,
    );

    const bridgeUrl = await vscode.commands.executeCommand<string>(
      GET_BRIDGE_URL_COMMAND_ID,
    );
    const started = await vscode.commands.executeCommand<
      StartedReflexServiceResult | undefined
    >(START_REFLEX_SERVICE_COMMAND_ID, { snapshotPath });
    assert.ok(started, "expected started service result");

    try {
      assert.match(started.serviceUrl, /^http:\/\/127\.0\.0\.1:\d+$/);
      const viewer = new URL(started.viewerUrl);
      assert.equal(viewer.origin, "http://127.0.0.1:4173");
      assert.equal(viewer.searchParams.get("ideBridge"), bridgeUrl);
      assert.equal(viewer.searchParams.get("svc"), started.serviceUrl);

      const preflight = await fetch(`${started.serviceUrl}/cypher`, {
        method: "OPTIONS",
        headers: { Origin: "http://127.0.0.1:5199" },
      });
      assert.equal(preflight.status, 204);
      assert.equal(
        preflight.headers.get("access-control-allow-origin"),
        "http://127.0.0.1:5199",
      );

      const activeStatus =
        await vscode.commands.executeCommand<ReflexStatusSnapshot>(
          GET_REFLEX_STATUS_COMMAND_ID,
        );
      assert.equal(activeStatus.running, true);
      assert.equal(activeStatus.port, started.port);
      assert.equal(
        activeStatus.statusBarText,
        `$(pulse) Reflex :${started.port}`,
      );

      const health = await fetch(`${started.serviceUrl}/health`, {
        headers: { Origin: "http://127.0.0.1:5199" },
      });
      assert.equal(health.status, 200);
      assert.equal(
        health.headers.get("access-control-allow-origin"),
        "http://127.0.0.1:5199",
      );
      assert.equal(health.status, 200);
      const healthBody = (await health.json()) as {
        ok: boolean;
        nodes: number;
      };
      assert.equal(healthBody.ok, true);
      assert.equal(healthBody.nodes, 2);
    } finally {
      await vscode.commands.executeCommand(STOP_REFLEX_SERVICE_COMMAND_ID);
      await config.update(
        "viewerUrl",
        undefined,
        vscode.ConfigurationTarget.Workspace,
      );
    }

    const stoppedStatus =
      await vscode.commands.executeCommand<ReflexStatusSnapshot>(
        GET_REFLEX_STATUS_COMMAND_ID,
      );
    assert.equal(stoppedStatus.running, false);
    assert.equal(stoppedStatus.statusBarText, "$(graph) Reflex: Off");
  });

  test("builds and serves a Python workspace graph end-to-end via cerberus.buildAndServeGraph", async function () {
    this.timeout(30_000);

    const extension = vscode.extensions.getExtension(EXTENSION_QUALIFIED_ID);
    assert.ok(extension);
    await extension.activate();

    const workspaceFolder = vscode.workspace.workspaceFolders?.[0];
    assert.ok(workspaceFolder, "expected isolated test workspace folder");

    const repoDir = path.join(workspaceFolder.uri.fsPath, "sample_pkg");
    fs.mkdirSync(repoDir, { recursive: true });
    fs.writeFileSync(
      path.join(repoDir, "mod.py"),
      "def helper(x: int) -> int:\n    return x + 1\n",
      "utf-8",
    );
    fs.writeFileSync(
      path.join(repoDir, "caller.py"),
      "from mod import helper\n\ndef run() -> int:\n    return helper(2)\n",
      "utf-8",
    );
    const lspScriptPath = path.join(workspaceFolder.uri.fsPath, "lsp.json");
    fs.writeFileSync(lspScriptPath, '{"functions": {}}', "utf-8");

    const started = await vscode.commands.executeCommand<
      StartedReflexServiceResult | undefined
    >(BUILD_AND_SERVE_GRAPH_COMMAND_ID, {
      workspaceRoot: repoDir,
      lspScriptPath,
      budget: 20,
    });
    assert.ok(started, "expected started service result after graph build");

    try {
      assert.ok(
        fs.existsSync(path.join(repoDir, ".cerberus", "reflex-base.rl")),
      );
      assert.ok(
        fs.existsSync(path.join(repoDir, ".cerberus", "reflex-layout.rl")),
      );
      assert.equal(
        started.snapshotPath,
        path.join(repoDir, ".cerberus", "reflex-layout.rl"),
      );

      const health = await fetch(`${started.serviceUrl}/health`);
      assert.equal(health.status, 200);
      const body = (await health.json()) as { ok: boolean; nodes: number };
      assert.equal(body.ok, true);
      assert.ok(body.nodes >= 2);
    } finally {
      await vscode.commands.executeCommand(STOP_REFLEX_SERVICE_COMMAND_ID);
    }
  });
});
