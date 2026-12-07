# ADO as the Agentic Engineering Control Plane

**Status:** Proposed; planning only, no implementation authorized by this document  
**Date:** 2026-12-04  
**Scope:** Connect the five ADO priorities into one auditable agentic engineering loop. Preserve authored documentation, existing review gates, and least-privilege boundaries.

## North star

Use Azure DevOps to make an agent run traceable from an approved task through context selection, a bounded code change, deterministic validation, human review, merge, and measured outcome. ADO is the record and coordination plane; it is not the agent's source of truth for code, and license availability is not a reason to expose unrestricted tools or grant autonomous merge authority.

The first pilot should extend the existing OpenWiki updater path. It is a bounded, low-risk task that already produces an ADO PR and has an explicit separation from authored MyST documentation. Keep OpenWiki optional context; keep source code, tests, and authored docs authoritative.

## Current baseline

- `scripts/ado_pr.py` and `docs/azure-devops-mcp.myst.md` document the local PR workflow: push a clean topic branch, reuse/create a PR, wait for current blocking policies, complete without deleting the source branch, verify `main`, then synchronize local `main`.
- The REST helper validates HTTPS using the local ADO certificate. Git push currently uses the LAN HTTP endpoint on port 8085 and emits Git Credential Manager's unencrypted-HTTP warning. This transport gap should be addressed before broadening unattended Git operations.
- The ADO MCP launcher currently exposes `core` and `test-plans`; PR lifecycle operations use the separate local helper. Its PAT is in Windows Credential Manager, while the helper reads its NTLM credentials from `.env`.
- The OpenWiki updater runs in ADO and proposes updates through PRs. `docs/openwiki-workflow.myst.md` documents its lifecycle. `myst.yml` excludes `openwiki/**`; the updater must not replace authored documentation or its deterministic checks.

## Target loop

```mermaid
flowchart LR
  WI[ADO work item: task contract] --> R[Agent run: isolated branch and run ID]
  R --> C[Bounded context: source, tests, optional OpenWiki]
  C --> PR[PR linked to work item and run ID]
  PR --> B[ADO pipeline: deterministic checks]
  B --> T[Test Plan cases and result evidence]
  T --> G[Current policy gate]
  G --> H[Human review and approval]
  H --> M[Policy-gated merge and main sync]
  M --> O[Outcome metrics and run record]
  O --> WI
  A[Narrow ADO adapter] -. scoped reads and writes .-> WI
  A -. build and test status .-> B
  S[Trusted HTTPS Git] -. branch transport .-> R
```

### Shared run record

Define one `run_id` and a versioned, non-secret run manifest. Link it from the work item, branch/PR, pipeline run, and Test Plan result. Record only what is needed to reproduce and evaluate the run:

- work-item ID; repository and starting commit SHA; run ID and attempt number;
- agent/tool version, model/provider identifier, and hashes or version IDs for the instruction/configuration set (not secret prompts);
- selected context references, changed paths, and task risk class;
- validation command IDs, outcomes, build IDs, test-case IDs/results, PR ID, policy state, and timestamps;
- measured duration and approved cost/token aggregates, if available.

Never store credentials, access tokens, raw secrets, or unrestricted conversation logs in ADO work items or artifacts. Keep source and test evidence immutable by referencing commit/build IDs.

## Plan 1 — Secure Git transport over trusted HTTPS

**Goal:** Remove the HTTP credential-transport warning without weakening TLS validation or interrupting the existing workflow.

**Steps**

1. Inventory the current Git remote URL, ADO Server collection/site bindings, reverse-proxy/IIS configuration, firewall rules, certificate SANs/chain/expiry, Git service routes, and credential-manager behavior. Confirm whether the HTTPS web/API listener also supports Git clone, fetch, and push; do not assume port 8445 is sufficient just because REST works there.
2. Provision or configure an HTTPS Git endpoint with a certificate trusted by developer machines and build agents. Preserve hostname validation and certificate renewal. Do not use `http.sslVerify=false`, `GIT_SSL_NO_VERIFY`, or a self-signed bypass.
3. Validate clone, fetch, and push to a disposable branch using the intended credential provider. Confirm the HTTPS remote points to the same collection, project, and repository and that the push is visible to ADO.
4. Switch the repository's remote and the documented helper instructions only after those checks pass. Remove HTTP fallback only after all clients and agents are migrated. Review whether prior HTTP credential use warrants credential rotation under the server's logging/proxy exposure model.

**Acceptance:** authenticated Git clone/fetch/push succeed over TLS; no unencrypted-HTTP warning; certificate validation remains enabled; the remote refs and repository identity are verified. Record the endpoint and renewal owner in the ADO workflow docs.

**Dependencies:** This is the transport foundation for branch automation and any agent runner that pushes code. It does not change REST credentials or MCP scopes by itself.

## Plan 2 — Link every agent run to an ADO work item

**Goal:** Make the task contract and outcome discoverable independently of the agent transcript.

**Steps**

1. Start with existing ADO work-item types and fields; do not introduce a custom process template until the pilot proves a gap. Define a task template containing goal, allowed files/scope, acceptance criteria, required checks, risk class, and any human-only decisions.
2. Give each execution a unique `run_id` and attempt number. Bind it to the work-item ID and starting commit before work begins. Retries create distinct attempts under the same task rather than overwriting evidence.
3. Use a consistent branch/PR convention and link the work item using ADO's supported work-item references. Require the PR to state the task contract and list acceptance evidence; preserve the existing clean-topic-branch requirement.
4. Publish the shared run manifest from the target runner/pipeline. Begin with a manually created work item and a manually linked pilot if automation is not ready; do not block normal development on an unproven agent orchestration service.
5. On completion, record whether the task was accepted, rejected, abandoned, or needed rework, with links to the relevant build and review evidence.

**Acceptance:** every pilot run can be traced `work item → run ID → source commit/branch → PR → build/test evidence → merge/outcome`; retry history is retained; no secrets or unnecessary prompt content are stored.

**Dependencies:** Plan 4 supplies narrowly scoped work-item lookup/linking where needed. Plans 3 and 5 attach validation and review outcomes to the same identity.

## Plan 3 — Use Pipelines and Test Plans for repeatable evaluation

**Goal:** Turn the agent loop into an experiment with comparable evidence, not just a sequence of successful merges.

**Steps**

1. Establish a small, versioned Test Plan suite. Seed it with the OpenWiki update and documentation-hygiene tasks, then add a small number of bounded code tasks with deterministic acceptance criteria. Include repository starting SHA, task text/version, expected checks, and known hazards for each case.
2. Use ADO Pipelines as the reproducible execution/validation boundary. Run applicable unit/integration, docs, generated-artifact, and policy checks against the exact PR source SHA. Reuse existing task commands instead of inventing parallel checks.
3. Publish machine-readable test results and the run manifest as build artifacts; link the build and test case results to the work item and PR. The present MCP surface does not expose test-result publication, so prefer supported Pipeline test-publishing tasks/APIs rather than granting an agent generic test-management write access.
4. Capture comparable metrics: task acceptance on first review, required rework, check failures, out-of-scope paths, policy wait/failure, elapsed time, and approved compute/cost aggregates. Keep workload, model/config version, and baseline commit attached so comparisons are meaningful.
5. Run the same cases across controlled agent/config variants and a human or prior-run baseline where feasible. Separate deterministic correctness gates from exploratory quality ratings; do not make a noisy research score a merge policy.

**Acceptance:** an evaluator can reproduce which task/config/source SHA was tested; pipeline evidence is linked to the PR; each run has a result for the planned cases; failed tests remain visible and block required policies where appropriate. Publish a baseline report before claiming the loop improved.

**Dependencies:** Plan 2 provides the task/run identity. Plan 4 provides read-only build/test status as needed. Plan 5 consumes the deterministic checks as merge gates.

## Plan 4 — Expand ADO access narrowly

**Goal:** Expose the minimum ADO operations needed for traceability and evaluation, without turning an agent into an unrestricted project administrator.

**Steps**

1. Keep the current boundary intact initially: read-only Core, explicitly authorized Test Plans writes, and the local PR helper for policy-gated PR operations. Inventory what the pilot cannot do before adding tools.
2. Add operations in small, typed slices: first read a specified work item and its links; then read a specified build/policy state; only later consider create/update of a bounded work item or attachment of run evidence. Each write must name its target and allowed fields.
3. Prefer a dedicated least-privilege identity per capability. Do not expand the existing Test Plans PAT to broad Work Items, Build, or Code scopes by default. Separate interactive setup credentials from unattended pipeline identities.
4. Keep `complete/merge` outside the agent-facing write surface. Continue using the local helper, which checks clean state, current policy/SHA status, merge completion, and main synchronization. Do not expose generic REST, arbitrary WIQL, arbitrary pipeline execution, or unrestricted ref updates.
5. Add auditable request IDs, bounded pagination/timeouts, explicit permission-denied behavior, response redaction, and tests proving that disallowed writes fail closed. Update `docs/azure-devops-mcp.myst.md` before enabling each new capability.

**Acceptance:** every exposed operation has a defined project/repository scope, input schema, permission boundary, audit trail, and negative test; secrets never appear in tool output; an agent cannot merge or mutate arbitrary refs through the integration.

**Dependencies:** Plan 2 defines the work-item contract; Plan 3 defines which pipeline/test data is needed. Plan 1 secures Git transport independently of API authorization.

## Plan 5 — Preserve policy-gated, human-reviewed merges

**Goal:** Keep ADO's review and policy machinery as the final safety boundary while improving evidence quality.

**Steps**

1. Retain the current explicit `complete --sync-main` path: clean worktree preflight, current blocking policy/SHA checks, no-fast-forward completion, verification that `main` points at the merge commit, and fast-forward synchronization.
2. Make the required build validate the exact current PR source/target state and run the checks selected by the task risk class. Keep human reviewer approval required; link the work item, run manifest, Test Plan results, and build summary in the PR.
3. Define failure behavior: failed/stale policy leaves the PR active; conflicts or stale results are not bypassed; an agent may report or repair a failure only on the topic branch and must rerun validation.
4. Use risk classes to select checks and reviewers, not to silently waive review. Start with all agent-produced changes requiring human approval. Consider narrowly bounded auto-completion only as a later, separately approved experiment after measured evidence and threat review.
5. After merge, let the helper verify and synchronize `main`, then record the merge commit and outcome in the run manifest. Do not claim a run completed until this evidence exists.

**Acceptance:** no merge occurs without current required policies and human approval; the source SHA that passed is the source SHA merged; local `main` matches `origin/main` after the supported sync workflow; failures preserve reviewability and diagnostics.

**Dependencies:** Plans 2–4 provide traceable work, test evidence, and bounded status access. Plan 1 protects the Git push path used to publish the reviewed branch.

## Phased execution and gates

| Phase | Scope | Exit gate |
|---|---|---|
| 0. Transport and inventory | Plan 1; confirm server endpoint, certificate, identity, and existing ADO configuration | HTTPS Git clone/fetch/push proven; no TLS bypass; endpoint owner documented |
| 1. Traceable pilot contract | Plan 2; use one existing OpenWiki updater task and a versioned run manifest; link the existing PR flow | End-to-end links work manually; manifest is secret-safe and reproducible |
| 2. Evaluation evidence | Plan 3; seed Test Plan cases and publish pipeline results for the pilot | A baseline report exists; checks and results are tied to immutable SHAs |
| 3. Narrow integration | Plan 4; add only the missing work-item/build reads, then explicitly authorized bounded writes | Permission and negative tests pass; existing merge helper remains the only completion path |
| 4. Policy and scale decision | Plan 5; run repeated cases, review failure modes, decide whether to expand task classes | Human-reviewed gate remains; expansion is justified by measured results and a separate approval |

Do not start phases 2–4 on an assumed HTTPS configuration or with a broadened PAT. If a phase's gate fails, preserve the current workflow and fix the evidence or boundary before continuing.

## Risks and explicit non-goals

- **Transport migration risk:** a new binding or certificate can break Git clients. Validate with a disposable branch and retain rollback until the HTTPS route is proven.
- **Secret leakage:** run records can accidentally become prompt/token dumps. Store identifiers, hashes, and measured aggregates, not credentials or raw secrets.
- **Permission creep:** a feature license makes functionality available, not safe. Add only explicit operations and identities required by the pilot.
- **Metric gaming:** optimize for accepted, correct changes and controlled rework, not raw PR throughput. Preserve failed and abandoned runs in the dataset.
- **Automation scope:** this plan does not enable autonomous merge, replace human review, replace MyST/ADR/README documentation, make OpenWiki authoritative, or use ADO as a store for model conversation history.

## Decisions requested before implementation

1. Who owns the ADO Server HTTPS Git binding/certificate and its renewal?
2. Which existing work-item type should represent an agent task, and which fields are mandatory for the pilot?
3. Which two or three task cases should anchor the initial Test Plan suite besides the OpenWiki updater?
4. Which service identity may read work items/build status, and which identity may publish test evidence?
5. Which ADO Build/Test policies are currently blocking for `main`, and do they cover the intended pilot checks?

This document is a proposed architecture and execution plan only. No server configuration, ADO permissions, pipeline, work-item process, MCP capability, or merge policy was changed by creating it.
