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
`@ninelives/azure-devops-mcp@2.11.1-onprem.1` against the LAN collection at
`https://192.168.1.5:8445/DefaultCollection`. The 2.11.1 server consolidates
the older flat tool list into **44 tools** that expose multiple named actions.
The exhaustive tool and action reference lives in the fork's
[TOOLSET.md](https://github.com/AlwaysTimeForGrime/azure-devops-mcp/blob/v2.11.1-onprem.1/docs/TOOLSET.md).

Status is evidence, not a promise:

- ✅ verified against the on-premises server in the 2026-12-08 pass
- ➖ present, but not exercised in this pass
- ☁️ cloud-only; not supported by Azure DevOps Server
- **Write** actions still require a specific user request and a bounded target.

## Domain summary

| Domain | Tools | Write-capable tools | Verified tools | Notes |
| --- | ---: | ---: | ---: | --- |
| Core | 3 | 0 | 2 | Projects and teams verified; identity lookup not exercised. |
| Work | 3 | 2 | 0 | Iterations, team settings, and capacity not exercised. |
| Work items | 9 | 6 | 4 | Get, comments, links, batch update, and commit artifacts verified. |
| Repositories | 11 | 4 | 1 | PR listing verified; file/PR write paths not exercised. |
| Pipelines | 6 | 2 | 2 | Definition and build lists verified; runs, logs, artifacts, and stage mutation not exercised. |
| Test Plans | 5 | 3 | 1 | Plan listing verified; suite/case writes not exercised. |
| Wiki | 2 | 1 | 1 | Wiki listing verified; page reads and writes not exercised. |
| Search | 3 | 0 | 3 | Code, wiki, and work-item search verified. |
| Advanced Security | 2 | 0 | 0 | Cloud-only; expected to return not-supported on-premises. |
| **Total** | **44** | **18** | **14** | The 2.11.1 surface is consolidated, not reduced. |

## Verified actions

### Core

- `core_list_projects` — project listing.
- `core_list_project_teams` — team listing (`deepwiki-open Team`).

### Work items

- `wit_work_item` — `get`, `list_comments`.
- `wit_work_item_write` — `update_batch`.
- `wit_work_item_comment_write` — `add` (Markdown transport).
- `wit_work_item_link_write` — `link`, `add_artifact_link`
  (`Fixed in Commit`).

### Search

- `search_code` — 37 hits for `README`, 67 for `deepwiki`.
- `search_wiki` — 8 hits for `openwiki`, 13 for `repository`.
- `search_workitem` — 6 hits for `pilot`, 8 for `deepwiki`.

### Pipelines

- `pipelines_definition` — `list` returned definitions 2 and 3.
- `pipelines_build` — `list` returned recent builds.

### Repositories

- `repo_pull_request` — `list` for active pull requests.

### Test Plans

- `testplan` — `list_plans` returned `Agentic Engineering Pilot` (id 3).

### Wiki

- `wiki` — `list_wikis` returned the `openwiki` wiki.

## Not exercised

- **Work**: `work`, `work_iteration_write`, `work_capacity_write`.
- **Work items**: `wit_query`, `wit_backlog`, attachments, child creation,
  unlink, and PR linking.
- **Repositories**: repository/file/branch reads and writes, PR get/create/
  update/reviewers/votes, PR threads, commit search.
- **Pipelines**: runs, build status/changes/logs, artifacts, pipeline run/
  create/rename, build-stage mutation.
- **Test Plans**: suite/case listing and all write actions.
- **Wiki**: page listing, page reads, and page upsert.
- **Advanced Security**: both tools are cloud-only.

## Verification notes

- The 2.11.1 live pass reported **44 tools and 0 failed steps**, using a
  temporary launcher pointed at the port build. A second pass through the
  published npm alias also reported 0 failed steps.
- Work item #9 is the smoke artifact: Done, rev 14, with comments, related
  links, and `Fixed in Commit` artifacts.
- Pipeline definition creation was verified in the 2.4.400 baseline and
  remains covered by the Build read/write/execute PAT recommendation.
- The historical 2.4.400 package remains published but is no longer wired;
  `2.11.1-onprem.1` is the active dependency.
- npm `latest` and `onprem` both point to `.1`. The later
  `2.11.1-onprem.2` build is the same code with only a version bump and is
  deprecated as a duplicate.

## Maintenance

Refresh this matrix after a server or fork upgrade by re-running the read-only
paths, the work-item write smoke test, the pipeline-definition probe, and the
alias smoke. Keep the status tied to the exact
`@ninelives/azure-devops-mcp` version and the server build under test.
