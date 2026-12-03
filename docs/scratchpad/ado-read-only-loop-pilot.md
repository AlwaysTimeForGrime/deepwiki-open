---
status: "Experiment design; not execution authorization"
date: "2026-12-02"
decision-makers: "Repository owner"
consulted: "Repository owner"
informed: "Agentic loop engineering contributors"
---

# Azure DevOps agent-loop integration pilot

> Scratchpad experiment record and plan. The read-only pass and one scoped Task write are recorded below; no broader ADO policy changes are authorized.

## Objective

Determine whether the LAN-hosted Azure DevOps Server can provide accurate, timely, useful task and verification context to an agent operating in this repository.

The initial read-only pass validated API access and project/repository/main-ref metadata, but found no work items, PRs, pipelines, or tests. Object linkage and populated pipeline/test results remain unvalidated. A bounded Task create/read experiment is recorded below. The exact installed Server build remains unknown because connection metadata did not expose it; do not assume the public 26H2 RC notes identify the local RC2 build.

The official Azure DevOps MCP Server currently documents Azure DevOps Services support, not on-premises Server support. Do not assume the hosted MCP endpoint works with this deployment; use a narrow local REST/API probe unless on-prem support is verified. See the [MCP support FAQ](https://github.com/microsoft/azure-devops-mcp/blob/main/docs/FAQ.md#does-the-mcp-server-support-both-azure-devops-services-and-on-premises-deployments).

## Scope and safety boundary

- Run from the same Windows host and agent environment intended for the eventual loop.
- Restrict reads to this collection, project, and repository.
- Prefer a read-only identity for observations. This write probe uses the owner's full-permission account only for the single scoped Task creation below. Never place a PAT, password, authorization header, or credential-helper output in the repository, logs, or report.
- Keep the read-only phase to documented read operations, including non-mutating query POSTs. The write-enabled phase is limited to the single Task creation specified below; other create/update/delete/queue/approve/merge operations remain prohibited.
- Do not create branches, pull requests, comments, test runs, pipeline runs, or any additional work items during this pilot.
- Do not commit credential values, personal identities, or raw work-item body text. The explicit test-fixture title and coarse status may be recorded; omit server-specific IDs.
- No automatic retries in the first pass. Bound each request to 10 seconds and classify failures rather than hiding them.

## Checks

| Check | Read-only observation | Evidence to retain |
| --- | --- | --- |
| Server and identity | Retrieve the Server/collection connection metadata and identify the authenticated principal's effective read scope. | Product/build version, collection/project IDs, auth mode, HTTP status; redact identity and credentials. |
| Project and repository | Resolve the intended project/repository and read `main`'s current ref. Compare its commit with local `HEAD`. | Sanitized project/repo identity and both commit SHAs. A mismatch is a real synchronization finding, not an API success. |
| Work items | Read one existing work item, including state, revision, and relevant links; discover a candidate with a non-mutating query if necessary. | Item ID, state/revision, and link types only; no title/body or person names in committed output. No available item is `no sample`, not an API failure. |
| Pull requests | List PRs for the repository and read one existing PR if available; inspect source/target refs, status, and linked work-item relations. | PR ID/status and relevant ref/commit relationships. An empty list is valid. |
| Pipelines and tests | List pipeline definitions/runs; read the latest relevant run, source commit, result, and test summary when present. | Definition/run IDs, source SHA, result, test counts, and request latency. No configured pipeline/test plan is `not configured`, not an API failure. |
| Repeatability and latency | Repeat small metadata/work-item reads five times sequentially; report median and maximum duration. Do not load-test the server. | Per-call status/duration and aggregate median/max. Treat 10 seconds as a hard per-call timeout; establish a tighter performance target from this baseline. |
| Side-effect audit | Confirm the probe invoked only approved read operations and emitted no credential material. | Operation names, endpoint families, statuses, and sanitized logs; no request bodies containing secrets. |

## Success criteria

The read-only integration passes only when all applicable criteria hold:

1. The agent can reach and authenticate to the expected Server/collection without an interactive prompt.
2. Project and repository identity match the intended target, and the reported `main` SHA matches the intended local/remote commit when they are expected to be synchronized.
3. At least one available work item and one available PR or pipeline run are correctly identified and their key state/linkage agrees with the Azure DevOps UI. If a resource does not exist, the probe reports that explicitly rather than inventing data.
4. Five repeated reads complete without mutation; stable object IDs/revisions remain stable, or a concurrent change is identified and explained.
5. No request exceeds the 10-second timeout; latency is recorded as a baseline. Do not promote the integration on correctness alone if repeated small reads are too slow for an interactive loop; define a tighter target after measuring the baseline.
6. Logs contain no credentials or unnecessary private content, and the probe cannot invoke write-capable operations.

## Failure classification

- `401`: authentication is missing or invalid.
- `403`: identity authenticated but lacks the required read permission.
- `404`: wrong collection/project/repository/resource or unsupported route/version.
- `5xx` or timeout: Server/API availability or performance issue; do not infer that the whole Server is offline from one endpoint response.
- `2xx` with mismatched project, repo, SHA, state, or linkage: data-integrity/integration failure.
- Empty result: valid only when the resource is genuinely absent; report `no sample` or `not configured` separately from a failed request.

Any failed criterion stops promotion to a larger agent role. Diagnose and rerun the affected read check; it does not invalidate unrelated capabilities or require abandoning the experiment.

## Promotion gate

Promote only after the read-only checks pass and their latency/security boundaries are understood. This write experiment authorizes only the single Task creation specified below; PR writes, pipeline queueing, work-item updates/deletes, autonomous branch creation, and merge remain out of scope.

## Write-enabled experiment 1: create and read back one Task

The repository owner authorized write-enabled experiments on 2026-12-02. Although the configured account has broad permissions, this probe is limited to one non-production work item:

- First run a read-only WIQL exact-title check for `Agent-loop experiment: ADO work-item write/read smoke test (2026-12-02)`. If it already exists, do not create another; inspect only the matching item and stop if it is ambiguous.
- If absent, create exactly one `Task` with that title, a short description identifying it as an integration fixture (not implementation work), and the `agent-loop-experiment` and `api-smoke-test` tags. Do not assign it or set a state.
- Read the item back and verify its type, title, tags, description, and returned ID.
- If creation or verification is uncertain, stop and report the returned status/ID. Do not retry blindly, update, or delete the item; retain a successful item as a fixture.

**Success:** one uniquely identified Task is created and its expected fields are confirmed by a subsequent read. No other ADO write endpoint is called, and no credential is logged. This does not authorize PR creation, pipeline runs, status changes, or autonomous merge.

## Execution results (2026-12-02)

- Authenticated using `.env` values `AZURE_USERNAME` and `AZURE_PASSWORD` with NTLM challenge-response. Credential values were withheld. The authenticated identity matched the configured username.
- Connection metadata identifies an on-premises deployment; it did not expose the exact product/build version.
- Project `deepwiki-open` is `wellFormed`; one repository, `deepwiki-open`, was listed. ADO `main` and local `main` both resolve to `11fecab1b5550752dd2d41aba269513687a3c156`.
- The work-item type catalog returned 12 types. A read-only WIQL query returned zero work items.
- Pull-request, pipeline-definition, build-run, test-run, and test-plan list endpoints returned successfully with zero results.
- Five sequential project reads succeeded: median 32.1 ms, maximum 60.7 ms. The WIQL query took 54.6 ms; no item-detail reads were possible before the write probe because there were no work items.
- During this read-only pass, only GETs and the non-mutating WIQL query were issued; no ADO state changed during that pass.

**Read-only outcome:** Authentication and project/repository/ref reads pass. No work item, PR, pipeline definition, build, test run, or test plan was present to validate object linkage or agent context. The bounded Task write experiment above is authorized; no broader write or orchestration scope is implied.

## Write experiment result (2026-12-02)

- The exact-title preflight found no duplicate. One `Task` was created (HTTP 200) with the approved title, description, and tags; it was unassigned and started in `To Do`. Its server-specific ID is omitted from this note.
- Read-back returned HTTP 200 in 120.5 ms. ID, type, title, description, tags, unassigned status, state, and revision matched the created fixture.
- The item remains in ADO as a test fixture. No update, delete, PR, pipeline, or merge operation was issued.

**Outcome:** the bounded create/read round-trip succeeded. This validates only work-item creation and reading; it does not validate updates, PR writes, pipeline queueing, or broader agent autonomy.

## Agent-pool readiness (2026-12-02)

- One non-hosted automation pool (`Default`) exists, with one project queue (`Default`) linked to it.
- The pool has zero registered agents and zero current job requests. No Windows build worker is available to execute a pipeline.
- Pool, queue, agent-list, and job-request reads returned HTTP 200. No ADO state was changed.
- The project also has no pipeline definitions. A runnable CI experiment therefore needs both a pipeline definition and a registered, online self-hosted Windows agent.
