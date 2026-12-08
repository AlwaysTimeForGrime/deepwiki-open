---
title: "Azure DevOps MCP capability matrix"
description: "Tool inventory, read/write access, and on-premises verification status for the full Azure DevOps MCP server."
keywords:
  - azure-devops
  - mcp
  - matrix
  - tools
  - verification
---
(azure-devops-mcp-matrix)=
# Azure DevOps MCP capability matrix

This matrix covers the `azure-devops-full` server from
`@ninelives/azure-devops-mcp@2.4.400-onprem.1` against the LAN collection at
`https://192.168.1.5:8445/DefaultCollection`. It records the tool inventory,
read/write classification, and what was exercised during the 2026-12-07
verification pass.

Status is evidence, not a promise:

- ✅ verified against the on-premises server
- ➖ present in the catalog, but not exercised in this pass
- ☁️ cloud-only; not supported by Azure DevOps Server
- **Write** tools still require a specific user request and a bounded target.

## Domain summary

| Domain | Tools | Read | Write | Verified | Notes |
| --- | ---: | ---: | ---: | ---: | --- |
| Core | 3 | 3 | 0 | 2 | Projects and teams verified; identity lookup not exercised. |
| Work | 7 | 4 | 3 | 1 | Iterations verified; capacity and assignment writes not exercised. |
| Work items | 20 | 11 | 9 | 12 | Read/write paths verified, including comments and links. |
| Search | 3 | 3 | 0 | 3 | Code, wiki, and work-item search verified. |
| Test Plans | 9 | 4 | 5 | 1 | Plan listing verified; suite/case writes not retested with the broad PAT. |
| Repositories / PRs | 20 | 12 | 8 | 1 | PR listing verified; create/review paths not exercised. |
| Wiki | 6 | 5 | 1 | 1 | Wiki listing verified; page reads and writes not exercised. |
| Pipelines | 14 | 11 | 3 | 3 | Build/definition reads and definition creation verified. |
| Advanced Security | 2 | 2 | 0 | 0 | Cloud-only; expected to return not-supported on-premises. |
| **Total** | **84** | **55** | **29** | **24** | 29 write-capable tools. |

## Core

| Tool | Access | Status | Notes |
| --- | --- | --- | --- |
| `core_get_identity_ids` | Read | ➖ | Not exercised. |
| `core_list_project_teams` | Read | ✅ | Returned `deepwiki-open Team`. |
| `core_list_projects` | Read | ✅ | Returned the `deepwiki-open` project. |

## Work

| Tool | Access | Status | Notes |
| --- | --- | --- | --- |
| `work_assign_iterations` | Write | ➖ | Not exercised. |
| `work_create_iterations` | Write | ➖ | Not exercised. |
| `work_get_iteration_capacities` | Read | ➖ | Not exercised. |
| `work_get_team_capacity` | Read | ➖ | Not exercised. |
| `work_list_iterations` | Read | ✅ | Returned the `deepwiki-open` iteration. |
| `work_list_team_iterations` | Read | ➖ | Not exercised. |
| `work_update_team_capacity` | Write | ➖ | Not exercised. |

## Work items

| Tool | Access | Status | Notes |
| --- | --- | --- | --- |
| `wit_add_artifact_link` | Write | ✅ | Added a `Fixed in Commit` link. |
| `wit_add_child_work_items` | Write | ➖ | Uses the patched PAT-aware auth path; not exercised live. |
| `wit_add_work_item_comment` | Write | ✅ | Fork fix uses Basic auth and `7.1-preview.4` on-premises. |
| `wit_create_work_item` | Write | ✅ | Created Task #9 for the write-surface probe. |
| `wit_get_query` | Read | ➖ | Not exercised; requires a query path or ID. |
| `wit_get_query_results_by_id` | Read | ➖ | Not exercised. |
| `wit_get_work_item` | Read | ✅ | Read Tasks #1, #8, and #9 with relations. |
| `wit_get_work_item_type` | Read | ✅ | Returned Task and Test Case states and fields. |
| `wit_get_work_items_batch_by_ids` | Read | ✅ | Batch-read Tasks #1 and #8. |
| `wit_get_work_items_for_iteration` | Read | ➖ | Not exercised. |
| `wit_link_work_item_to_pull_request` | Write | ➖ | Not exercised. |
| `wit_list_backlog_work_items` | Read | ➖ | Not exercised. |
| `wit_list_backlogs` | Read | ➖ | Not exercised. |
| `wit_list_work_item_comments` | Read | ✅ | Read the fork and direct-REST comments on Task #9. |
| `wit_list_work_item_revisions` | Read | ✅ | Read Task #9 revisions. |
| `wit_my_work_items` | Read | ✅ | Returned the current user's work items. |
| `wit_update_work_item` | Write | ✅ | Moved Task #9 through `To Do`, `Doing`, and `Done`. |
| `wit_update_work_items_batch` | Write | ✅ | Batch-updated Task #9 tags through the fork. |
| `wit_work_item_unlink` | Write | ➖ | Not exercised. |
| `wit_work_items_link` | Write | ✅ | Created a related link from Task #9 to Task #1 through the fork. |

## Search

| Tool | Access | Status | Notes |
| --- | --- | --- | --- |
| `search_code` | Read | ✅ | 37 hits for `README`, 67 for `deepwiki`. |
| `search_wiki` | Read | ✅ | 8 hits for `openwiki`, 13 for `repository`. |
| `search_workitem` | Read | ✅ | 6 hits for `pilot`, 8 for `deepwiki`. |

## Test Plans

| Tool | Access | Status | Notes |
| --- | --- | --- | --- |
| `testplan_add_test_cases_to_suite` | Write | ➖ | Not exercised. |
| `testplan_create_test_case` | Write | ➖ | Historical narrow-PAT creation returned HTTP 401; not retested with the broad PAT. |
| `testplan_create_test_plan` | Write | ➖ | Not exercised. |
| `testplan_create_test_suite` | Write | ➖ | Not exercised. |
| `testplan_list_test_cases` | Read | ➖ | Not exercised. |
| `testplan_list_test_plans` | Read | ✅ | Returned plan `Agentic Engineering Pilot` (id 3). |
| `testplan_list_test_suites` | Read | ➖ | Not exercised. |
| `testplan_show_test_results_from_build_id` | Read | ➖ | Not exercised. |
| `testplan_update_test_case_steps` | Write | ➖ | Not exercised. |

## Repositories and pull requests

| Tool | Access | Status | Notes |
| --- | --- | --- | --- |
| `repo_create_branch` | Write | ➖ | Not exercised. |
| `repo_create_pull_request` | Write | ➖ | Not exercised. |
| `repo_create_pull_request_thread` | Write | ➖ | Not exercised. |
| `repo_get_branch_by_name` | Read | ➖ | Not exercised. |
| `repo_get_pull_request_by_id` | Read | ➖ | Not exercised. |
| `repo_get_repo_by_name_or_id` | Read | ➖ | Not exercised. |
| `repo_list_branches_by_repo` | Read | ➖ | Not exercised. |
| `repo_list_directory` | Read | ➖ | Not exercised. |
| `repo_list_my_branches_by_repo` | Read | ➖ | Not exercised. |
| `repo_list_pull_request_thread_comments` | Read | ➖ | Not exercised. |
| `repo_list_pull_request_threads` | Read | ➖ | Not exercised. |
| `repo_list_pull_requests_by_commits` | Read | ➖ | Not exercised. |
| `repo_list_pull_requests_by_repo_or_project` | Read | ✅ | Listed active PRs for the project. |
| `repo_list_repos_by_project` | Read | ➖ | Not exercised. |
| `repo_reply_to_comment` | Write | ➖ | Not exercised. |
| `repo_search_commits` | Read | ➖ | Not exercised. |
| `repo_update_pull_request` | Write | ➖ | Not exercised. |
| `repo_update_pull_request_reviewers` | Write | ➖ | Not exercised. |
| `repo_update_pull_request_thread` | Write | ➖ | Not exercised. |
| `repo_vote_pull_request` | Write | ➖ | Not exercised. |

## Wiki

| Tool | Access | Status | Notes |
| --- | --- | --- | --- |
| `wiki_create_or_update_page` | Write | ➖ | Not exercised. |
| `wiki_get_page` | Read | ➖ | Not exercised. |
| `wiki_get_page_content` | Read | ➖ | Not exercised. |
| `wiki_get_wiki` | Read | ➖ | Not exercised. |
| `wiki_list_pages` | Read | ➖ | Not exercised. |
| `wiki_list_wikis` | Read | ✅ | Returned the `openwiki` wiki. |

## Pipelines

| Tool | Access | Status | Notes |
| --- | --- | --- | --- |
| `pipelines_create_pipeline` | Write | ✅ | Created a disposable probe definition; deleted afterward. |
| `pipelines_download_artifact` | Read | ➖ | Not exercised. |
| `pipelines_get_build_changes` | Read | ➖ | Not exercised. |
| `pipelines_get_build_definition_revisions` | Read | ➖ | Not exercised. |
| `pipelines_get_build_definitions` | Read | ✅ | Returned definitions 2 and 3. |
| `pipelines_get_build_log` | Read | ➖ | Not exercised. |
| `pipelines_get_build_log_by_id` | Read | ➖ | Not exercised. |
| `pipelines_get_build_status` | Read | ➖ | Not exercised. |
| `pipelines_get_builds` | Read | ✅ | Returned recent builds. |
| `pipelines_get_run` | Read | ➖ | Not exercised. |
| `pipelines_list_artifacts` | Read | ➖ | Not exercised. |
| `pipelines_list_runs` | Read | ➖ | Not exercised. |
| `pipelines_run_pipeline` | Write | ➖ | Not exercised. |
| `pipelines_update_build_stage` | Write | ➖ | Uses the patched auth path; build-stage mutation not exercised. |

## Advanced Security

| Tool | Access | Status | Notes |
| --- | --- | --- | --- |
| `advsec_get_alert_details` | Read | ☁️ | Cloud-only; returns not-supported on-premises. |
| `advsec_get_alerts` | Read | ☁️ | Cloud-only; returns not-supported on-premises. |

## Verification notes

- The live pass used Task #9, a disposable pipeline definition, and the
  existing build, wiki, test-plan, and PR records. The pipeline probe was
  deleted; the work item remains as a smoke-test artifact.
- The forked dependency fixed the on-premises `Bearer` auth failure in the
  fetch-based work-item and pipeline tools and selected `7.1-preview.4` for
  work-item comments.
- `➖` means the tool was not exercised, not that it failed. The catalog is
  broader than the paths needed for the verification pass.
- Test Plan writes still carry the historical narrow-PAT uncertainty; the
  broad PAT and Enterprise access have not been used for a test-case write.
- Advanced Security is a cloud-only service; its tools should not be used as
  an on-premises capability check.

## Maintenance

Refresh this matrix after a server or fork upgrade by re-running the read-only
paths, the work-item write smoke test, and the pipeline-definition probe. Keep
the status tied to the exact `@ninelives/azure-devops-mcp` version and the
server build under test.
