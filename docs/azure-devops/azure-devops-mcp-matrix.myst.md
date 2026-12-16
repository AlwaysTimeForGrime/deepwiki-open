---
title: "Azure DevOps MCP capability matrix"
description: "Domain coverage, write surface, and on-premises verification status for the consolidated Azure DevOps MCP 2.11.1 toolset."
keywords:
  - azure-devops
  - mcp
  - matrix
  - tools
  - verification
---
(azure-devops-mcp-matrix)=

# Azure DevOps MCP capability matrix

This matrix covers `azure-devops-full` from
`@ninelives/azure-devops-mcp@2.11.1-onprem.7` against the LAN collection at
`https://192.168.1.5:8445/DefaultCollection`. The 2.11.1 server consolidates
the older flat tool list into **44 tools** that expose multiple named actions.
The exhaustive tool and action reference lives in the fork's
[TOOLSET.md](https://github.com/AlwaysTimeForGrime/azure-devops-mcp/blob/v2.11.1-onprem.5/docs/TOOLSET.md).

Status is evidence, not a promise:

- ✅ verified against the on-premises server in the 2026-12-08 pass
- ➖ present, but not exercised in this pass
- ☁️ cloud-only; not supported by Azure DevOps Server
- **Write** actions still require a specific user request and a bounded target.

## Domain summary

| Domain | Tools | Write-capable tools | Verified tools | Notes |
| --- | ---: | ---: | ---: | --- |
| Core | 3 | 0 | 3 | Projects, teams, and identity lookup verified. |
| Work | 3 | 2 | 3 | Iteration create/assign, capacity update, and reads verified. |
| Work items | 9 | 6 | 9 | WIQL, backlogs/reorder, CRUD, comments, links, PR/artifact links, and attachments verified. |
| Repositories | 11 | 4 | 11 | Branch, file create/update, PR/thread writes, and commit search verified. |
| Pipelines | 6 | 2 | 6 | Definition/build/run/log/artifact reads, pipeline writes, and artifact download verified. |
| Test Plans | 5 | 3 | 5 | Plan/suite/case creation, case assignment, step updates, and reads verified. |
| Wiki | 2 | 1 | 2 | Wiki/page reads and page create/update verified on a disposable project wiki. |
| Search | 3 | 0 | 3 | Code, wiki, and work-item search verified. |
| Advanced Security | 2 | 0 | 0 | Cloud-only; expected to return not-supported on-premises. |
| **Total** | **44** | **18** | **42** | Every non-cloud tool and every write action was exercised. |

## Verified write actions

### Work

- `work_iteration_write` — `create`, `assign` (disposable iteration created and
  assigned to `deepwiki-open Team`).
- `work_capacity_write` — `update` (1 capacity/day plus a day off, read back
  through `work get_team_capacity`).

### Work items

- `wit_work_item_write` — `create`, `update` with a `/rev` test,
  `update_batch`, `add_child`.
- `wit_work_item_comment_write` — `add`, `update` (comment version advanced and
  the new text was read back).
- `wit_work_item_link_write` — `link`, `unlink`, `link_to_pull_request`,
  `add_artifact_link`.
- `wit_backlog` — `reorder` with two disposable tasks; direct backlog read
  confirmed the new order.
- `wit_work_item_attachment_upload` — uploaded a base64 text attachment.
- `wit_work_item_attachment_link` — linked it to a disposable work item and
  read the `AttachedFile` relation back.
- `wit_work_item_attachment` — downloaded the attachment content.

### Repositories

- `repo_create_branch` — created a disposable branch from `main`.
- `repo_file_write` — `create` and `update` on the disposable branch, with a
  content read-back.
- `repo_pull_request_write` — `create`, `update`, `update_reviewers`, `vote`
  (Approved vote recorded as 10), and abandonment through `update`.
- `repo_pull_request_thread_write` — `create`, `reply`, `update`,
  `update_status` (thread ended `fixed`).

### Pipelines

- `pipelines_write` — `create_pipeline`, `rename_pipeline`, `run_pipeline`
  (preview and a real disposable run), and `update_build_stage` (`Cancel` on
  the implicit `__default` stage; build 191 ended `canceled`).
- `pipelines_artifact` — `list` and `download` (2,078-byte
  `agent-run-evidence` artifact from build 183).

### Test Plans

- `testplan_test_plan_write` — `create`.
- `testplan_test_suite_write` — `create`, `add_test_cases`.
- `testplan_test_case_write` — `create`, `update_steps`.

### Wiki

- `wiki_upsert_page` — created and updated `/mcp-verify-*` on a disposable
  project wiki, with content read-back.

## Verified read paths

- `core_list_projects`, `core_list_project_teams`, `core_get_identity_ids`.
- `work` iterations, team iterations, team settings, team capacity, and
  iteration capacities.
- `wit_query` WIQL, `wit_backlog` list/list_work_items, `wit_work_item` get and
  list_comments.
- `repo_repository`, `repo_branch`, `repo_file`, `repo_pull_request`,
  `repo_pull_request_thread`, `repo_pull_request_org`, `repo_search_commits`.
- `pipelines_definition`, `pipelines_build`, `pipelines_build_log`,
  `pipelines_run`, `pipelines_artifact`.
- `testplan` plans/suites/cases and
  `testplan_show_test_results_from_build_id`.
- `wiki` list/get/pages/page content.
- `search_code`, `search_wiki`, `search_workitem`.

## Coverage boundary

- **Advanced Security** is cloud-only and returns the expected not-supported
  response on-premises.
- Every write action listed above was exercised. Secondary read actions within
  otherwise-verified tools (for example `wit_work_item get_batch`,
  `list_revisions`, `my`, `list_for_iteration`, `list_for_artifact`, and
  `get_type`) were not individually exercised.
- `repo_search_commits` returns HTTP 200 but zero matches for every tested
  query, including known commit subjects. The on-premises commit index is empty
  or unavailable; this is not an authentication failure.

## Verification notes

- The 2026-12-08 read-only pass ran **41 steps with 0 unexpected failures**
  against the published package through the normal
  `scripts/ado_devops_mcp.ps1` launcher.
- The write pass exercised **all 18 write-capable tools** against disposable
  artifacts: an iteration, two backlog tasks, an attachment, a branch and
  file, a pull request and thread, a test plan/suite/case, a project wiki, and
  a pipeline definition/run.
- Two port defects were found and fixed. `repo_search_commits` still targeted
  the cloud `almsearch` host in `.3`; it now uses the collection URL.
  `pipelines_artifact` rejected the on-premises origin as untrusted in `.3`;
  `.5` allows the exact configured collection origin while continuing to
  reject other origins.
- The fork suite is **1458/1458** and the build passes.
- Work item #9 is the write smoke artifact; #16 records the read-only pass;
  #17 records the full write pass.
- `.5` is the published, pinned build; both npm `latest` and `onprem` point
  to it. `.4` was tagged but superseded before registry publication.
- Cleanup: disposable work items, iterations, test artifacts, branch, pipeline
  definition, and wiki were deleted. PR #56 remains abandoned (Azure DevOps
  does not delete pull requests). The uploaded attachment blob remains
  orphaned because the WIT attachment API rejects `DELETE` with HTTP 405.
- Pipeline definition creation was verified in the 2.4.400 baseline and
  remains covered by the Build read/write/execute PAT recommendation.

## Maintenance

Refresh this matrix after a server or fork upgrade by re-running the read-only
paths, the write actions with disposable artifacts, the pipeline-definition
probe, and the alias smoke. Keep the status tied to the exact
`@ninelives/azure-devops-mcp` version and the server build under test.

Follow the [on-premises upgrade runbook](azure-devops-mcp-upgrade.myst.md) for
the branch, cherry-pick, verification, publish, and consumer-switch sequence.
