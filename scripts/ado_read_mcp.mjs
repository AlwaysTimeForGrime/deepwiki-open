import { execFile } from "node:child_process";
import { randomUUID } from "node:crypto";
import { existsSync } from "node:fs";
import { join, resolve } from "node:path";
import { promisify } from "node:util";
import { pathToFileURL } from "node:url";
import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { z } from "zod";

export const COLLECTION_URL = "https://192.168.1.5:8445/DefaultCollection";
export const PROJECT_ID = "8f1a5155-e08d-4606-b889-6856c788eea3";
export const API_VERSION = "7.1";
export const POLICY_API_VERSION = "7.1-preview.1";
export const MAX_ADO_ID = 2_147_483_647;
export const MAX_RESPONSE_BYTES = 2 * 1024 * 1024;

const execFileAsync = promisify(execFile);
const WORK_ITEM_FIELDS = Object.freeze([
  "System.Title",
  "System.WorkItemType",
  "System.State",
  "System.AssignedTo",
  "System.Tags",
  "System.AreaPath",
  "System.IterationPath",
  "System.CreatedDate",
  "System.ChangedDate",
  "System.Reason",
]);

const ID_INPUT = {
  id: z
    .number()
    .int()
    .min(1)
    .max(MAX_ADO_ID)
    .describe("Positive Azure DevOps resource ID."),
};

export const READ_TOOL_DEFINITIONS = Object.freeze([
  Object.freeze({
    name: "ado_read_work_item",
    title: "Read an Azure DevOps work item",
    description:
      "Read selected metadata and same-collection links for one work item in the fixed deepwiki-open project. Descriptions, comments, and history are omitted.",
    inputSchema: ID_INPUT,
  }),
  Object.freeze({
    name: "ado_read_build",
    title: "Read an Azure DevOps build",
    description:
      "Read status and source metadata for one build in the fixed deepwiki-open project.",
    inputSchema: ID_INPUT,
  }),
  Object.freeze({
    name: "ado_read_pr_policy_evaluations",
    title: "Read pull request policy evaluations",
    description:
      "Read current policy evaluation metadata for one pull request in the fixed deepwiki-open project.",
    inputSchema: ID_INPUT,
  }),
]);

export class AdoReadError extends Error {
  constructor(status, message) {
    super(message);
    this.name = "AdoReadError";
    this.status = status;
  }
}

function assertAdoId(id) {
  if (!Number.isInteger(id) || id < 1 || id > MAX_ADO_ID) {
    throw new RangeError("Azure DevOps IDs must be positive 32-bit integers.");
  }
}

function getCertificatePath() {
  const localAppData = process.env.LOCALAPPDATA;
  if (!localAppData) {
    throw new AdoReadError(null, "LOCALAPPDATA is unavailable on this Windows client.");
  }

  const certificatePath = join(
    localAppData,
    "DeepwikiOpen",
    "ado-server-192.168.1.5.pem",
  );
  if (!existsSync(certificatePath)) {
    throw new AdoReadError(null, "The pinned Azure DevOps TLS certificate is missing.");
  }
  return certificatePath;
}

function buildAdoUrl(endpoint, query, apiVersion) {
  if (!endpoint.startsWith(`/${PROJECT_ID}/_apis/`)) {
    throw new AdoReadError(null, "The requested Azure DevOps route is not allowed.");
  }

  const url = new URL(`${COLLECTION_URL}${endpoint}`);
  for (const [name, value] of Object.entries(query)) {
    url.searchParams.set(name, String(value));
  }
  url.searchParams.set("api-version", apiVersion);
  return url.toString();
}

async function readAdoJson(endpoint, query = {}, apiVersion = API_VERSION) {
  const url = buildAdoUrl(endpoint, query, apiVersion);
  const certificatePath = getCertificatePath();
  let stdout;

  try {
    ({ stdout } = await execFileAsync(
      "curl.exe",
      [
        "--silent",
        "--show-error",
        "--ntlm",
        "--user",
        ":",
        "--max-time",
        "20",
        "--max-filesize",
        String(MAX_RESPONSE_BYTES),
        "--cacert",
        certificatePath,
        "--write-out",
        "\n__ADO_HTTP_STATUS__:%{http_code}",
        url,
      ],
      {
        encoding: "utf8",
        maxBuffer: MAX_RESPONSE_BYTES,
        timeout: 25_000,
        windowsHide: true,
      },
    ));
  } catch (error) {
    if (error?.code === "ENOENT") {
      throw new AdoReadError(null, "curl.exe is unavailable on this Windows client.");
    }
    if (error?.code === "ERR_CHILD_PROCESS_STDIO_MAXBUFFER") {
      throw new AdoReadError(null, "The Azure DevOps response exceeded the 2 MiB limit.");
    }
    if (error?.code === "ETIMEDOUT" || error?.killed) {
      throw new AdoReadError(null, "The Azure DevOps read timed out after 20 seconds.");
    }
    throw new AdoReadError(
      null,
      "The Azure DevOps HTTPS read failed; check connectivity and the pinned certificate.",
    );
  }

  const marker = "\n__ADO_HTTP_STATUS__:";
  const markerIndex = stdout.lastIndexOf(marker);
  if (markerIndex < 0) {
    throw new AdoReadError(null, "Azure DevOps returned no HTTP status.");
  }

  const status = Number(stdout.slice(markerIndex + marker.length).trim());
  if (!Number.isInteger(status) || status < 100 || status > 599) {
    throw new AdoReadError(null, "Azure DevOps returned an invalid HTTP status.");
  }
  if (status === 401 || status === 403) {
    throw new AdoReadError(status, `Azure DevOps denied read access (HTTP ${status}).`);
  }
  if (status < 200 || status >= 300) {
    throw new AdoReadError(status, `Azure DevOps read failed (HTTP ${status}).`);
  }

  const body = stdout.slice(0, markerIndex);
  try {
    return JSON.parse(body);
  } catch {
    throw new AdoReadError(status, "Azure DevOps returned malformed JSON.");
  }
}

function redactText(value) {
  return value
    .replace(
      /(\b(?:AZURE_DEVOPS_PAT|PASSWORD|SECRET|TOKEN|API[_-]?KEY|ACCESS[_-]?KEY|AUTHORIZATION|PAT)\b\s*[:=]\s*)(?:"[^"]*"|'[^']*'|[^\s,;]+)/gi,
      "$1[REDACTED]",
    )
    .replace(/\bBearer\s+[A-Za-z0-9._~+/=-]+/gi, "Bearer [REDACTED]")
    .replace(/\beyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\b/g, "[REDACTED]")
    .replace(/\b(?:azdpat|vsspat)[A-Za-z0-9_-]{20,}\b/gi, "[REDACTED]")
    .replace(/\b[A-Za-z0-9_-]{64,}\b/g, "[REDACTED]");
}

function safeSameCollectionUrl(value) {
  if (typeof value !== "string" || value.length === 0) {
    return null;
  }
  try {
    const base = new URL(COLLECTION_URL);
    const candidate = new URL(value, `${COLLECTION_URL}/`);
    const collectionPath = base.pathname.replace(/\/$/, "");
    if (
      candidate.origin !== base.origin ||
      !candidate.pathname.startsWith(`${collectionPath}/`)
    ) {
      return null;
    }
    return `${candidate.origin}${candidate.pathname}`;
  } catch {
    return null;
  }
}

function selectWorkItem(item) {
  const fields = {};
  for (const name of WORK_ITEM_FIELDS) {
    const value = item?.fields?.[name];
    if (value === undefined || value === null) {
      continue;
    }
    if (name === "System.AssignedTo") {
      const displayName = value && typeof value === "object" ? value.displayName : value;
      if (typeof displayName === "string") {
        fields[name] = redactText(displayName);
      }
    } else if (typeof value === "string") {
      fields[name] = redactText(value);
    } else if (typeof value === "number" || typeof value === "boolean") {
      fields[name] = value;
    }
  }

  const links = Array.isArray(item?.relations)
    ? item.relations.slice(0, 100).map((relation) => ({
        relation: typeof relation.rel === "string" ? redactText(relation.rel) : null,
        name:
          typeof relation.attributes?.name === "string"
            ? redactText(relation.attributes.name)
            : null,
        target: safeSameCollectionUrl(relation.url),
      }))
    : [];

  return {
    id: item?.id ?? null,
    revision: item?.rev ?? null,
    fields,
    links,
  };
}

function selectBuild(build) {
  return {
    id: build?.id ?? null,
    buildNumber: typeof build?.buildNumber === "string" ? redactText(build.buildNumber) : null,
    status: build?.status ?? null,
    result: build?.result ?? null,
    sourceBranch: typeof build?.sourceBranch === "string" ? redactText(build.sourceBranch) : null,
    sourceVersion: typeof build?.sourceVersion === "string" ? redactText(build.sourceVersion) : null,
    definition: build?.definition
      ? {
          id: build.definition.id ?? null,
          name:
            typeof build.definition.name === "string"
              ? redactText(build.definition.name)
              : null,
        }
      : null,
    repository: build?.repository
      ? {
          id: build.repository.id ?? null,
          name:
            typeof build.repository.name === "string"
              ? redactText(build.repository.name)
              : null,
        }
      : null,
    queueTime: build?.queueTime ?? null,
    startTime: build?.startTime ?? null,
    finishTime: build?.finishTime ?? null,
  };
}

function selectPolicyEvaluations(response) {
  const evaluations = Array.isArray(response?.value) ? response.value : [];
  return evaluations.slice(0, 100).map((evaluation) => {
    const context = evaluation.context ?? {};
    return {
      evaluationId: evaluation.id ?? null,
      configurationId: evaluation.configuration?.id ?? null,
      status: evaluation.status ?? null,
      blocking: evaluation.configuration?.isBlocking ?? null,
      policy: evaluation.configuration?.type?.displayName
        ? redactText(evaluation.configuration.type.displayName)
        : null,
      context: {
        buildId: context.buildId ?? null,
        lastMergeSourceCommitId:
          typeof context.lastMergeSourceCommitId === "string"
            ? redactText(context.lastMergeSourceCommitId)
            : null,
        lastMergeTargetCommitId:
          typeof context.lastMergeTargetCommitId === "string"
            ? redactText(context.lastMergeTargetCommitId)
            : null,
        buildIsNotCurrent: context.buildIsNotCurrent ?? null,
      },
      startedDate: evaluation.startedDate ?? null,
      completedDate: evaluation.completedDate ?? null,
    };
  });
}

function safeErrorMessage(error) {
  if (error instanceof AdoReadError) {
    return error.message;
  }
  if (error instanceof RangeError) {
    return "Azure DevOps IDs must be positive 32-bit integers.";
  }
  return "Azure DevOps read failed; check connectivity and the pinned TLS certificate.";
}

function auditRequest(audit, event) {
  try {
    audit(event);
  } catch {
    // Audit output must not turn a read into a different result.
  }
}

export function createReadToolHandlers({ requestJson = readAdoJson, audit = (event) => {
  process.stderr.write(`${JSON.stringify(event)}\n`);
} } = {}) {
  async function runRead(tool, id, read) {
    const requestId = randomUUID();
    const resourceId = Number.isInteger(id) && id > 0 && id <= MAX_ADO_ID ? id : null;
    try {
      assertAdoId(id);
      const data = await read(id);
      auditRequest(audit, {
        requestId,
        tool,
        resourceId,
        outcome: "succeeded",
        httpStatus: 200,
      });
      return {
        content: [{ type: "text", text: JSON.stringify({ requestId, ...data }) }],
      };
    } catch (error) {
      const httpStatus = error instanceof AdoReadError ? error.status : null;
      auditRequest(audit, {
        requestId,
        tool,
        resourceId,
        outcome: httpStatus === 401 || httpStatus === 403 ? "denied" : "failed",
        httpStatus,
      });
      return {
        content: [
          { type: "text", text: JSON.stringify({ requestId, error: safeErrorMessage(error) }) },
        ],
        isError: true,
      };
    }
  }

  return Object.freeze({
    ado_read_work_item: ({ id }) =>
      runRead("ado_read_work_item", id, async (workItemId) => {
        const item = await requestJson(
          `/${PROJECT_ID}/_apis/wit/workitems/${workItemId}`,
          {
            "$expand": "relations",
          },
          API_VERSION,
        );
        return { workItem: selectWorkItem(item) };
      }),
    ado_read_build: ({ id }) =>
      runRead("ado_read_build", id, async (buildId) => {
        const build = await requestJson(
          `/${PROJECT_ID}/_apis/build/builds/${buildId}`,
          {},
          API_VERSION,
        );
        return { build: selectBuild(build) };
      }),
    ado_read_pr_policy_evaluations: ({ id }) =>
      runRead("ado_read_pr_policy_evaluations", id, async (pullRequestId) => {
        const artifactId = `vstfs:///CodeReview/CodeReviewId/${PROJECT_ID}/${pullRequestId}`;
        const response = await requestJson(
          `/${PROJECT_ID}/_apis/policy/evaluations`,
          { artifactId },
          POLICY_API_VERSION,
        );
        return { evaluations: selectPolicyEvaluations(response) };
      }),
  });
}

export function createReadOnlyServer(dependencies) {
  const server = new McpServer({
    name: "deepwiki-open-ado-readonly",
    version: "1.0.0",
  });
  const handlers = createReadToolHandlers(dependencies);
  for (const definition of READ_TOOL_DEFINITIONS) {
    server.registerTool(
      definition.name,
      {
        title: definition.title,
        description: definition.description,
        inputSchema: definition.inputSchema,
        annotations: {
          readOnlyHint: true,
          destructiveHint: false,
          openWorldHint: true,
        },
      },
      handlers[definition.name],
    );
  }
  return server;
}

async function startServer() {
  const server = createReadOnlyServer();
  await server.connect(new StdioServerTransport());
}

const invokedPath = process.argv[1]
  ? pathToFileURL(resolve(process.argv[1])).href
  : null;
if (invokedPath === import.meta.url) {
  startServer().catch((error) => {
    const message = error instanceof Error ? error.message : "Unknown startup error.";
    process.stderr.write(`ado-readonly MCP server failed to start: ${message}\n`);
    process.exitCode = 1;
  });
}
