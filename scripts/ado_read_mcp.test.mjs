import assert from "node:assert/strict";
import test from "node:test";
import {
  AdoReadError,
  API_VERSION,
  PROJECT_ID,
  READ_TOOL_DEFINITIONS,
  createReadToolHandlers,
} from "./ado_read_mcp.mjs";

const EXPECTED_READ_TOOLS = [
  "ado_read_work_item",
  "ado_read_build",
  "ado_read_pr_policy_evaluations",
];

function parseResult(result) {
  return JSON.parse(result.content[0].text);
}

test("registers only the fixed read-only tool surface", () => {
  assert.deepEqual(
    READ_TOOL_DEFINITIONS.map(({ name }) => name),
    EXPECTED_READ_TOOLS,
  );
  assert.ok(READ_TOOL_DEFINITIONS.every(({ inputSchema }) => Object.keys(inputSchema).join() === "id"));
});

test("work-item reads are project-scoped and omit free text and secret-like values", async () => {
  const requests = [];
  const audit = [];
  const handlers = createReadToolHandlers({
    requestJson: async (...args) => {
      requests.push(args);
      return {
        id: 2,
        rev: 12,
        fields: {
          "System.Title": "Review token=top-secret before merge",
          "System.State": "Doing",
          "System.AssignedTo": {
            displayName: "ub",
            uniqueName: "private@example.invalid",
          },
          "System.Description": "must-not-be-returned",
          "System.History": "must-not-be-returned-either",
        },
        relations: [
          {
            rel: "System.LinkTypes.Related",
            url: "https://192.168.1.5:8445/DefaultCollection/_apis/wit/workItems/4?api-version=7.1",
            attributes: { name: "Related" },
          },
          {
            rel: "External",
            url: "https://outside.example.invalid/with-secret",
            attributes: { name: "External link" },
          },
        ],
      };
    },
    audit: (event) => audit.push(event),
  });

  const result = parseResult(await handlers.ado_read_work_item({ id: 2 }));
  assert.equal(requests.length, 1);
  assert.equal(requests[0][0], `/${PROJECT_ID}/_apis/wit/workitems/2`);
  assert.equal(requests[0][1]["$expand"], "relations");
  assert.equal(requests[0][1].fields, undefined);
  assert.equal(requests[0][2], API_VERSION);
  assert.equal(result.workItem.fields["System.Title"], "Review token=[REDACTED] before merge");
  assert.equal(result.workItem.fields["System.AssignedTo"], "ub");
  assert.equal(result.workItem.fields["System.Description"], undefined);
  assert.equal(result.workItem.fields["System.History"], undefined);
  assert.equal(result.workItem.links.length, 2);
  assert.equal(
    result.workItem.links[0].target,
    "https://192.168.1.5:8445/DefaultCollection/_apis/wit/workItems/4",
  );
  assert.equal(result.workItem.links[1].target, null);
  assert.equal(JSON.stringify(result).includes("top-secret"), false);
  assert.equal(JSON.stringify(result).includes("private@example.invalid"), false);
  assert.equal(JSON.stringify(result).includes("must-not-be-returned"), false);
  assert.equal(audit[0].requestId, result.requestId);
  assert.equal(audit[0].outcome, "succeeded");
});

test("rejects invalid IDs before making an ADO request", async () => {
  let requestCount = 0;
  const handlers = createReadToolHandlers({
    requestJson: async () => {
      requestCount += 1;
      return {};
    },
    audit: () => {},
  });

  const result = await handlers.ado_read_build({ id: 0 });
  assert.equal(result.isError, true);
  assert.match(parseResult(result).error, /positive 32-bit integers/);
  assert.equal(requestCount, 0);
});

test("build reads return only bounded status and source metadata", async () => {
  let request;
  const handlers = createReadToolHandlers({
    requestJson: async (...args) => {
      request = args;
      return {
        id: 69,
        buildNumber: "20261204.34",
        status: "completed",
        result: "succeeded",
        sourceBranch: "refs/heads/main",
        sourceVersion: "d9804856a963412313d9d9785856c2ad103f8ea6",
        definition: { id: 3, name: "validation" },
        repository: { id: "repo-id", name: "deepwiki-open" },
        logs: { url: "must-not-be-returned" },
      };
    },
    audit: () => {},
  });

  const result = parseResult(await handlers.ado_read_build({ id: 69 }));
  assert.equal(request[0], `/${PROJECT_ID}/_apis/build/builds/69`);
  assert.deepEqual(request[1], {});
  assert.equal(result.build.result, "succeeded");
  assert.equal(result.build.sourceVersion, "d9804856a963412313d9d9785856c2ad103f8ea6");
  assert.equal(result.build.logs, undefined);
});

test("policy reads return compact evaluation metadata", async () => {
  let request;
  const handlers = createReadToolHandlers({
    requestJson: async (...args) => {
      request = args;
      return {
        value: [
          {
            id: "evaluation-id",
            status: "approved",
            configuration: {
              id: 2,
              isBlocking: true,
              type: { displayName: "Minimum number of reviewers" },
            },
            context: {
              buildId: null,
              lastMergeSourceCommitId: "b4b1fa3256314102d00b8e64d1eeada135349102",
              lastMergeTargetCommitId: "700687574ab887d4a8389a49186aadf9c2f7f2c2",
              buildIsNotCurrent: false,
            },
            ignoredBodyField: "must-not-be-returned",
          },
        ],
      };
    },
    audit: () => {},
  });

  const result = parseResult(await handlers.ado_read_pr_policy_evaluations({ id: 19 }));
  assert.equal(request[0], `/${PROJECT_ID}/_apis/policy/evaluations`);
  assert.equal(result.evaluations.length, 1);
  assert.equal(result.evaluations[0].configurationId, 2);
  assert.equal(result.evaluations[0].policy, "Minimum number of reviewers");
  assert.equal(result.evaluations[0].status, "approved");
  assert.equal(result.evaluations[0].context.buildIsNotCurrent, false);
  assert.equal(result.evaluations[0].ignoredBodyField, undefined);
});

test("policy reads are bound to one PR and sanitize permission failures", async () => {
  let request;
  const handlers = createReadToolHandlers({
    requestJson: async (...args) => {
      request = args;
      throw new AdoReadError(403, "Azure DevOps denied read access (HTTP 403).");
    },
    audit: () => {},
  });

  const result = await handlers.ado_read_pr_policy_evaluations({ id: 19 });
  const payload = parseResult(result);
  assert.equal(request[0], `/${PROJECT_ID}/_apis/policy/evaluations`);
  assert.equal(
    request[1].artifactId,
    `vstfs:///CodeReview/CodeReviewId/${PROJECT_ID}/19`,
  );
  assert.equal(request[2], "7.1-preview.1");
  assert.equal(result.isError, true);
  assert.equal(payload.error, "Azure DevOps denied read access (HTTP 403).");
  assert.equal(JSON.stringify(payload).includes("secret"), false);
});
