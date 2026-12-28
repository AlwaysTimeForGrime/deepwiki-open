/** Pure Node loopback HTTP bridge for instant browser-to-VSCodium navigation. */

import * as http from "node:http";

import {
  type ResolvedSourceLocation,
  resolveSourceLocation,
} from "./location.js";
import { type NotebookCellContext } from "./notebookContext.js";

export const GET_BRIDGE_URL_COMMAND_ID = "cerberus.getBridgeUrl";

const MAX_BODY_BYTES = 64 * 1024;
const LOOPBACK_ORIGIN_RE = /^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/;

export interface BridgeServerOptions {
  readonly extensionId: string;
  readonly hostVersion: string;
  readonly getWorkspaceRoots: () => readonly string[];
  readonly onOpenLocation: (
    location: ResolvedSourceLocation,
  ) => Promise<ResolvedSourceLocation>;
  readonly onGetNotebookContext?: () =>
    Promise<NotebookCellContext | undefined> | NotebookCellContext | undefined;
}

export interface BridgeServerHandle {
  readonly port: number;
  readonly url: string;
  close(): Promise<void>;
}

function isLoopbackHost(hostHeader: string | undefined, port: number): boolean {
  return (
    hostHeader === `127.0.0.1:${port}` || hostHeader === `localhost:${port}`
  );
}

function applyLoopbackCorsHeaders(
  req: http.IncomingMessage,
  res: http.ServerResponse,
): boolean {
  const origin = req.headers.origin;
  if (origin === undefined) {
    return true;
  }
  if (!LOOPBACK_ORIGIN_RE.test(origin)) {
    return false;
  }
  res.setHeader("Access-Control-Allow-Origin", origin);
  res.setHeader("Vary", "Origin");
  res.setHeader("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
  res.setHeader("Access-Control-Allow-Headers", "Content-Type");
  return true;
}

function writeJson(
  res: http.ServerResponse,
  status: number,
  body: unknown,
): void {
  const payload = JSON.stringify(body);
  res.statusCode = status;
  res.setHeader("Content-Type", "application/json");
  res.setHeader("Cache-Control", "no-store");
  res.setHeader("Content-Length", Buffer.byteLength(payload, "utf-8"));
  res.end(payload);
}

function readJsonBody(req: http.IncomingMessage): Promise<unknown> {
  return new Promise((resolve, reject) => {
    const chunks: Buffer[] = [];
    let totalBytes = 0;
    let settled = false;

    const fail = (message: string) => {
      if (!settled) {
        settled = true;
        reject(new Error(message));
      }
    };

    req.on("data", (chunk: Buffer) => {
      totalBytes += chunk.length;
      if (totalBytes > MAX_BODY_BYTES) {
        fail("request body exceeds 65536 byte limit");
        req.destroy();
        return;
      }
      chunks.push(chunk);
    });
    req.on("error", (err) => fail(err.message));
    req.on("end", () => {
      if (settled) {
        return;
      }
      try {
        const raw = Buffer.concat(chunks).toString("utf-8");
        resolve(JSON.parse(raw));
      } catch {
        fail("request body must be valid JSON");
      }
    });
  });
}

export async function startBridgeServer(
  options: BridgeServerOptions,
): Promise<BridgeServerHandle> {
  let boundPort = 0;

  const server = http.createServer((req, res) => {
    void (async () => {
      if (!isLoopbackHost(req.headers.host, boundPort)) {
        writeJson(res, 403, {
          ok: false,
          error: "loopback host header required",
        });
        return;
      }
      if (!applyLoopbackCorsHeaders(req, res)) {
        writeJson(res, 403, { ok: false, error: "loopback origin required" });
        return;
      }
      if (req.method === "OPTIONS") {
        res.statusCode = 204;
        res.end();
        return;
      }

      const route = (req.url ?? "/").split("?")[0];
      if (req.method === "GET" && route === "/health") {
        writeJson(res, 200, {
          ok: true,
          extensionId: options.extensionId,
          hostVersion: options.hostVersion,
          port: boundPort,
        });
        return;
      }

      if (req.method === "GET" && route === "/notebook") {
        const context = (await options.onGetNotebookContext?.()) ?? null;
        writeJson(res, 200, {
          ok: true,
          active: context !== null,
          context,
        });
        return;
      }

      if (req.method === "POST" && route === "/open") {
        try {
          const payload = await readJsonBody(req);
          const resolved = resolveSourceLocation(
            payload,
            options.getWorkspaceRoots(),
          );
          const opened = await options.onOpenLocation(resolved);
          writeJson(res, 200, { ok: true, location: opened });
        } catch (error: unknown) {
          const message =
            error instanceof Error ? error.message : String(error);
          writeJson(res, 400, { ok: false, error: message });
        }
        return;
      }

      writeJson(res, 404, { ok: false, error: "unknown endpoint" });
    })();
  });

  await new Promise<void>((resolve, reject) => {
    server.once("error", reject);
    server.listen(0, "127.0.0.1", () => {
      const address = server.address();
      if (typeof address !== "object" || address === null) {
        reject(new Error("expected TCP address from bridge server"));
        return;
      }
      boundPort = address.port;
      resolve();
    });
  });

  return {
    port: boundPort,
    url: `http://127.0.0.1:${boundPort}`,
    close(): Promise<void> {
      return new Promise((resolve) => {
        server.closeAllConnections();
        server.close(() => resolve());
      });
    },
  };
}
