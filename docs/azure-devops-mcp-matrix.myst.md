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
`@ninelives/azure-devops-mcp@2.11.1-onprem.3` against the LAN collection at
`https://192.168.1.5:8445/DefaultCollection`. The 2.11.1 server consolidates
the older flat tool list into **44 tools** that expose multiple named actions.
The exhaustive tool and action reference lives in the fork's
[TOOLSET.md](https://github.com/AlwaysTimeForGrime/azure-devops-mcp/blob/v2.11.1-onprem.3/docs/TOOLSET.md).

Status is evidence, not a promise:

- ✅ verified against the on-premises server in the 2026-12-08 pass
- ➖ present, but not exercised in this pass
- ☁️ cloud-only; not supported by Azure DevOps Server
- **Write** actions still require a specific user request and a bounded target.

## Domain summary

| Domain | Tools | Write-capable tools | Verified tools | Notes |
| --- | ---: | ---: | ---: | --- |
| Core | 3 | 0 | 3 | Projects, teams, and identity lookup verified. |
| Work | 3 | 2 | 1 | Iterations, team settings, and capacity paths verified; capacity is empty on this team. |
| Work items | 9 | 6 | 6 | WIQL, backlogs, get, comments, links, batch update, and commit artifacts verified. |
| Repositories | 11 | 4 | 7 | Repository, branch, file, PR, thread, org-PR, and commit-search reads verified. |
| Pipelines | 6 | 2 | 5 | Definition, build, status, changes, logs, runs, and artifact lists verified. |
| Test Plans | 5 | 3 | 2 | Plans, suites, cases, and build test results verified. |
| Wiki | 2 | 1 | 1 | Wiki/page listing and page reads verified. |
| Search | 3 | 0 | 3 | Code, wiki, and work-item search verified. |
| Advanced Security | 2 | 0 | 0 | Cloud-only; expected to return not-supported on-premises. |
| **Total** | **44** | **18** | **28** | The 2.11.1 surface is consolidated, not reduced. |

## Verified actions

### Core

- `core_list_projects` — project listing.
- `core_list_project_teams` — team listing (`deepwiki-open Team`).
- `core_get_identity_ids` — display-name lookup (`Adrian Garcia`).

### Work

- `work` — `list_iterations`, `list_team_iterations`,
  `get_team_settings`, `get_team_capacity`, and
  `get_iteration_capacities`. Capacity calls returned an empty assignment for
  the current sprint rather than an API failure.

### Work items

- `wit_query` — `wiql`.
- `wit_backlog` — `list`, `list_work_items`.
- `wit_work_item` — `get`, `list_comments`.
- `wit_work_item_write` — `update_batch`.
- `wit_work_item_comment_write` — `add` (Markdown transport).
- `wit_work_item_link_write` — `link`, `add_artifact_link`
  (`Fixed in Commit`).

### Repositories

- `repo_repository` — `get`, `list`.
- `repo_branch` — `list`, `get`.
- `repo_file` — `list_directory`, `get_content`.
- `repo_pull_request` — `list`, `get`.
- `repo_pull_request_thread` — `list`.
- `repo_pull_request_org` — organization-wide pull-request listing.
- `repo_search_commits` — endpoint reachable and authenticated. The server
  returned zero matches for every tested query, including known commit
  subjects, so the on-premises commit index is empty or unavailable.

### Pipelines

- `pipelines_definition` — `list`, `list_revisions`.
- `pipelines_build` — `list`, `get_status`, `get_changes`.
- `pipelines_build_log` — `list`, `get_content`.
- `pipelines_run` — `list`, `get`.
- `pipelines_artifact` — `list`.

### Test Plans

- `testplan` — `list_plans`, `list_suites`, `list_cases`.
- `testplan_show_test_results_from_build_id` — build test results.

### Wiki

- `wiki` — `list_wikis`, `get_wiki`, `list_pages`, `get_page`,
  `get_page_content`.

### Search

- `search_code` — 37 hits for `README`, 67 for `deepwiki`.
- `search_wiki` — 8 hits for `openwiki`, 13 for `repository`.
- `search_workitem` — 6 hits for `pilot`, 8 for `deepwiki`.

## Not exercised

- **Work**: `work_iteration_write`, `work_capacity_write`.
- **Work items**: `wit_work_item_attachment`,
  `wit_work_item_attachment_upload`, `wit_work_item_attachment_link`, child
  creation, unlink, and PR linking.
- **Repositories**: `repo_file_write`, `repo_pull_request_write`,
  `repo_pull_request_thread_write`, and `repo_create_branch`.
- **Pipelines**: `pipelines_write` (run/create/rename and stage mutation).
- **Test Plans**: `testplan_test_plan_write`, `testplan_test_suite_write`, and
  `testplan_test_case_write`.
- **Wiki**: `wiki_upsert_page`.
- **Advanced Security**: both tools are cloud-only.

## Verification notes

- The 2026-12-08 read-only pass ran **41 steps with 0 unexpected failures**
  against the published `2.11.1-onprem.3` package through the normal
  `scripts/ado_devops_mcp.ps1` launcher. It covered work, WIQL, backlogs,
  identity, repositories/tree/files, PRs/threads, pipelines, test plans, and
  wiki reads. `tools/list` reported 44 tools.
- `repo_search_commits` originally targeted the cloud `almsearch` host and
  returned HTTP 401 on-premises. It now uses the collection URL and returns
  HTTP 200. The remaining zero-result behavior is a server indexing limitation,
  not an authentication failure.
- Team and iteration capacity returned an empty assignment, which the tool
  reports as `isError` text. The API call itself succeeded.
- `core_get_identity_ids` needs a specific display name; a substring such as
  `Adrian` returns no identities, while `Adrian Garcia` resolves.
- Wiki paths are page paths such as `/INSTRUCTIONS`, not git paths such as
  `/openwiki/INSTRUCTIONS.md`.
- Work item #9 is the write smoke artifact: Done, rev 14, with comments,
  related links, and `Fixed in Commit` artifacts. Work item #16 records this
  verification pass.
- Pipeline definition creation was verified in the 2.4.400 baseline and
  remains covered by the Build read/write/execute PAT recommendation.
- The historical 2.4.400 package remains published but is no longer wired.
  `2.11.1-onprem.3` is the active dependency and the npm `latest` tag.
- `2.11.1-onprem.2` is a duplicate version bump and is deprecated. The
  `onprem` dist-tag still points to `.1` because tag changes require a separate
  npm 2FA approval.

## Maintenance

Refresh this matrix after a server or fork upgrade by re-running the read-only
paths, the work-item write smoke test, the pipeline-definition probe, and the
alias smoke. Keep the status tied to the exact
`@ninelives/azure-devops-mcp` version and the server build under test.
