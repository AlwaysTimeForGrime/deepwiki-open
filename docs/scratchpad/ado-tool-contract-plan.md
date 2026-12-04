---
status: "Proposed plan; implementation not authorized by this note"
date: "2026-12-03"
decision-makers: "Repository owner"
consulted: "Repository owner"
informed: "Agentic loop engineering contributors"
---

# Azure DevOps local agent-tool contract

> Follow-on to the [Azure DevOps agent-loop pilot](ado-read-only-loop-pilot.md). This is a plan, not authorization to change code or mutate Azure DevOps state.

## Direction

Build a small, typed local contract over Azure DevOps Server REST APIs. Keep its operations independent of the agent transport; add an MCP frontend only if real clients need one.

Do not adopt a community MCP implementation as build-server infrastructure before auditing it. Use those projects as references for endpoint compatibility and authentication. Do not migrate to GitLab solely to obtain an MCP server.

## Current evidence and gaps

- Microsoft's [MCP FAQ](https://github.com/microsoft/azure-devops-mcp/blob/main/docs/FAQ.md) says its MCP server supports Azure DevOps Services, not on-premises Azure DevOps Server. “Local” refers to running the MCP process locally; it does not establish on-prem support.
- The public [Azure DevOps Server 26H2 RC notes](https://learn.microsoft.com/en-us/azure/devops/server/release-notes/azuredevopsserver26h2?view=azure-devops) do not document a built-in MCP or agent interface.
- REST access to the LAN Server has been exercised with NTLM and credentials from `.env`. The PR/build calls in this experiment were ad hoc; a reusable typed client, auth provider, and stable tool contract remain future work.
- Windows Credential Manager/native integrated authentication has not yet been verified through a reusable client. Do not log or commit credentials.

## Scope

**In scope:** a Windows-local, read-only interface that helps an agent inspect this repository’s Azure DevOps PR validation and build state accurately.

**Out of scope for the first implementation:** generic REST passthrough, automatic PR merge, unrestricted work-item mutation, unattended pipeline queueing, adding a third-party MCP package, or making normal PR CI depend on the LAN Server.

## Staged plan

### 1. Define the semantic contract and authentication boundary

- Specify typed inputs, outputs, and normalized errors; do not expose arbitrary URLs, HTTP methods, or REST paths to the model.
- Start with one useful read operation: `ado.pr.validation_status(repository, pull_request_id)`.
- Return PR status and merge status, relevant source/target/merge commit SHAs, required Build Validation state, run ID, run result, and the source SHA validated. A build for an older merge SHA must not count as current validation.
- Resolve the required policy/build relationship from Azure DevOps state where practical; avoid hardcoding a particular run number.
- Test Windows integrated/Credential Manager authentication first. Keep any explicit credential fallback local and out of source control, logs, and tool output.

### 2. Implement a narrow local read-only client

- Place the client on the Windows workstation or agent host that needs the tools; call the existing LAN Server REST API.
- Keep transport and authentication behind a small interface so a future MCP frontend can reuse the same behavior.
- Bound requests and response size. Return explicit `not found`, `no validation`, `pending`, `failed`, `unauthorized`, and `unsupported` states instead of guessing or hiding errors.
- Do not add retries until observed Server behavior justifies them.

### 3. Add deterministic verification

- Add isolated tests for response normalization and decision logic: matching versus stale validation SHA, pending/failed/succeeded runs, missing validation, and API error mapping.
- Keep these tests offline and deterministic in normal CI. They must protect the decision an agent consumes, not merely test request wiring.
- Provide a separate opt-in, read-only smoke check against the LAN Server for auth and API compatibility. Do not make a public or ordinary PR build depend on LAN availability or secrets.

### 4. Pilot the operation in a real agent loop

- Have an agent inspect one PR’s validation state using the tool and compare its structured result with the Azure DevOps UI/API.
- Success requires the result to match the current PR merge commit and required policy, to distinguish stale/pending/failed validation, and to expose no credentials or unnecessary private content.
- This pilot is inspection only; it does not authorize merge or other ADO writes.

### 5. Extend only for demonstrated workflows

- If useful, add explicit operations such as `ado.build.queue` and `ado.build.result`, each with bounded inputs and observable outcomes. Keep writes separate from reads; never add a generic “call REST” tool.
- Add an MCP stdio frontend only when multiple agent clients need it. MCP handlers should call the same typed contract rather than duplicate auth, policy, or business logic.
- Reassess community implementations only after auditing supported Server versions, URL handling, auth/token handling, TLS behavior, write scope, dependencies, and maintenance status.

## Completion criteria

1. A read-only tool reports the correct current PR validation state and exact validated SHA, agreeing with the Azure DevOps UI/API.
2. Authentication works without an interactive prompt on the intended Windows host, with no credential leakage.
3. Deterministic offline tests cover current, stale, pending, failed, missing, and error responses; default CI requires no ADO access.
4. An agent uses the operation to answer a real repository workflow question without a human manually correlating PR and build pages.
5. MCP remains an optional transport, not a prerequisite for the underlying capability.
