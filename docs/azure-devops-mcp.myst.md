---
title: "Azure DevOps MCP Integration"
description: "The local on-premises Azure DevOps Server MCP connection, credential boundary, and supported tool scope."
keywords:
  - azure-devops
  - mcp
  - agent-tools
  - security
---
(azure-devops-mcp)=
# Azure DevOps MCP integration

This repository can mount the community `@ahouben/azure-devops-mcp` server into the current OMP or OpenCode session. It targets the LAN Azure DevOps Server collection over HTTPS; it does not make CI depend on that server.

## Start the connection

Run `npm ci` once, then open this repository in an OMP or OpenCode session. OMP reads `.omp/mcp.json`; OpenCode reads `.opencode/opencode.json`. Both register the full `azure-devops-full` server. The narrow `azure-devops` launcher remains available for manual use but is not wired into either runtime. Check the client's MCP list for connection status; the client starts the stdio process when needed.

The project config launches `pwsh` and runs `scripts/ado_devops_mcp.ps1` directly. It does not use `npm exec` or `npx`. This requires OMP project-MCP loading to be enabled. If it is disabled, mount manually from the OMP shell:

```powershell
o2ctl mcp mount azure-devops-full --replace --cwd . -- pwsh -NoLogo -NoProfile -NonInteractive -File scripts/ado_devops_mcp.ps1 -CredentialTarget DeepwikiOpen/AzureDevOps/Full -Domains all -ProfileName ado-mcp-full-profile
```

`o2ctl` is OMP-managed shell tooling, not a system executable or Moon task.

The dependency is the on-premises fork `@ninelives/azure-devops-mcp@2.11.1-onprem.7`, installed through an npm alias so the launcher keeps the `node_modules/@ahouben/azure-devops-mcp` path. The fork ports on-premises URL, TLS, search, and deployment context onto the consolidated 2.11.1 toolset, centralizes PAT rewriting with an exact-origin allowlist, routes raw search calls and artifact downloads through the on-premises collection, and removes the upstream `preinstall` registry mutation.

## Credential setup

The active `azure-devops-full` server reads the PAT from the current Windows user's Credential Manager under `DeepwikiOpen/AzureDevOps/Full`. It does not read `.env` or put the PAT in the MCP command line.

Create a PAT for the `ub` Azure DevOps account with the scopes needed by all domains:

- **Project and Team: Read**
- **Work Items: Read & write**
- **Code: Read & write**
- **Build: Read, write, & execute**
- **Wiki: Read & write**
- **Test Management: Read & write**

Do not select Full access. Advanced Security is cloud-only and returns a not-supported response on-premises. The organization currently enforces a 30-day expiration; renew before expiry.

To store or replace a PAT without echoing it, run the prompt locally and paste into the hidden secure prompt:

```powershell
pwsh -NoProfile -File .\scripts\ado_devops_mcp.ps1 -StoreCredential -PromptForCredential -CredentialTarget DeepwikiOpen/AzureDevOps/Full
```

To remove only the local Credential Manager entry:

```powershell
pwsh -NoProfile -File .\scripts\ado_devops_mcp.ps1 -DeleteCredential -CredentialTarget DeepwikiOpen/AzureDevOps/Full
```

That removes the local secret, not the Azure DevOps PAT itself. Revoke the PAT separately in Azure DevOps when retiring it. Never paste a PAT into chat, commit it, or put it in `.env`.

### Narrow fallback

The launcher still defaults to the older narrow profile (`core` and `test-plans`, Credential Manager target `DeepwikiOpen/AzureDevOps/DefaultCollection`) when invoked without `-CredentialTarget`. It is not wired into OMP or OpenCode. Use it manually only when a read-limited surface is needed. The narrow PAT keeps Project/Team read and Test Management read/write scopes; store it with the same command without `-CredentialTarget`.

## Network and startup behavior

The collection URL is `https://192.168.1.5:8445/DefaultCollection`. The MCP process
trusts the server certificate through `NODE_EXTRA_CA_CERTS`; TLS validation
remains enabled. The PEM stays under `%LOCALAPPDATA%\DeepwikiOpen` and is not
checked into the repository.

The same HTTPS listener serves authenticated Git smart-HTTP at
`https://192.168.1.5:8445/DefaultCollection/deepwiki-open/_git/deepwiki-open`.

The bound certificate has SAN `IP:192.168.1.5`, SHA-256 fingerprint
`FC:62:21:75:1D:7E:E1:50:EF:FC:B2:12:A9:EB:D1:35:0D:F0:5D:D9:37:8E:B0:64:35:5D:0B:1E:C0:45:FE:80`,
and expires 2029-12-03. Its pin is installed in `LocalMachine\Root` on the only
permitted client (`192.168.1.10`), which also runs the `deepwiki-open-win-01`
build agent as `LocalSystem`. The public pin file is
`%LOCALAPPDATA%\DeepwikiOpen\ado-server-192.168.1.5-pinned.cer`. Renewal owner:
Adrian Garcia; after renewal, update the client/agent machine-store pin and
file, then verify Git and API access.

Port 8085 remains the legacy HTTP endpoint; port 8445 is restricted by the
server firewall to `192.168.1.10`. Other clients require explicit firewall
authorization and certificate setup.

The fork currently performs an unnecessary cloud tenant lookup during startup. The launcher gives only this child process an isolated profile and a short-lived `DefaultCollection` cache entry, avoiding that external request. PAT-authenticated API calls still go directly to the LAN collection. Revalidate this workaround when updating the pinned fork.

## Available tools and write boundary

The active `azure-devops-full` server loads all domains: core, work, work-items, search, test-plans, repositories, wiki, pipelines, and advanced-security. The 2.11.1 surface consolidates the old flat list into 44 tools that expose multiple named actions, of which 18 tools are write-capable across work items, repositories and pull requests, pipelines, wiki pages, and test plans. Advanced Security is cloud-only and returns a not-supported response on-premises.

A tool being available does not authorize an agent to mutate ADO state: create/update operations still require a specific user request and a bounded target. The full profile uses the broad PAT described above. The narrow `azure-devops` launcher remains available for manual read-limited use but is not wired into OMP or OpenCode.

The [capability matrix](azure-devops-mcp-matrix.myst.md) records the per-tool read/write classification and the current on-premises verification status. Upstream upgrades follow the [on-premises upgrade runbook](azure-devops-mcp-upgrade.myst.md): branch from the new Microsoft tag, replay only the port and fix commits, and keep released tags immutable.

## Using code search

`search_code` queries the server-side code index rather than the local worktree. Use it when the repository is not checked out, when the code lives in another project or branch, or when only the ADO MCP surface is available. For the current local checkout, `rg` remains faster and supports regex, multiline, ignored files, and uncommitted changes.

The on-premises server must have the Code Search extension installed and indexed. The full `azure-devops-full` profile exposes the tool; the narrow fallback does not include the `search` domain.

### Parameters

| Parameter | Required | Description |
| --- | --- | --- |
| `searchText` | yes | Keywords or a quoted phrase. This is full-text search, not a regex engine. |
| `project` | no | Project names to search. |
| `repository` | no | Repository names to search. |
| `path` | no | Path filters. |
| `branch` | no | Branch names to search. |
| `top` | no | Maximum results; defaults to 5. |
| `skip` | no | Pagination offset. |
| `includeFacets` | no | Include facet counts in the response. |

### Examples

Search the project for the launcher name:

```json
{"searchText": "ado_devops_mcp", "project": ["deepwiki-open"], "top": 10}
```

Search only the scripts directory:

```json
{"searchText": "StoreCredential", "repository": ["deepwiki-open"], "path": ["scripts"], "top": 5}
```

Search a branch that is not checked out locally:

```json
{"searchText": "prek install", "project": ["deepwiki-open"], "branch": ["main"], "top": 5}
```

The response includes the matching file, path, project, repository, branch/version metadata, and match offsets. The MCP also fetches the matching repository item so the caller receives content, which makes large `top` values expensive; request only the hits needed.

### Indexing and failure modes

- Indexing is asynchronous. A commit pushed moments ago may not appear yet; use `repo_search_commits` or local Git when freshness matters.
- The index covers the indexed branch set, not untracked or ignored local files.
- HTTP 400 usually means an invalid filter. HTTP 500 means the Search service is unhealthy, not that the query is wrong; on this server, check `elasticsearch-service-x64` and the `code_*` index document count before retrying.
- Zero results can simply mean the term is absent from the indexed branch; verify the spelling and branch filter first.

`search_workitem` and `search_wiki` use the same Search service for work-item fields and wiki content; `search_code` is the code-specific tool.


## Agentic run evidence

The validation pipeline maps its existing `System.AccessToken` only to the manifest task, which makes read-only HTTPS requests to the current PR, linked work-item IDs, and run-ID tags through `ADO_HTTPS_COLLECTION_URI`. It rejects HTTP collection URLs and leaves inaccessible metadata unavailable rather than guessing. The token is not available to test code or MCP tools.

The OpenWiki YAML is configured to publish the source commit, updater commit, PR ID, and updater result for its Test Plan case. That case remains unexecuted until the YAML is registered and its provider credentials and cost controls are verified. Neither pipeline merges a PR.

## MyST site deployment

The main-branch validation pipeline builds the static MyST site, publishes the
`myst-site` artifact, then deploys it over WSMan to
`http://192.168.1.5:8086/docs/`. Deployment runs only after documentation
checks and artifact publication succeed.

The deployment uses `DESKTOP-K0QQSE9\ub`. The self-hosted agent runs as
`LocalSystem`; make sure `AZURE_PASSWORD` is present in the environment
inherited by the agent service. If it is a machine-level environment variable,
restart the agent service after changing it. The deploy task reads it without
logging or committing its value. Any task on that self-hosted agent may also
access the environment variable, so do not run untrusted PR code there. The
selected `ub` account is an administrator on the host, giving deployments
broad host privileges.

## Verification and CI boundary

The HTTPS route, authenticated project listing, and MCP handshake were smoke-tested. The full profile's `tools/list` exposes all 44 consolidated tools. A 41-step read-only pass against `2.11.1-onprem.5` covered work, WIQL, backlogs, identity, repositories/tree/files, PRs/threads, pipelines, test plans, and wiki reads with 0 unexpected failures. A follow-up write pass exercised all 18 write-capable tools with disposable artifacts: iterations and capacity, backlog reordering, work-item create/update/child/comments/links/attachments, branch/file/PR/thread/vote/abandon, pipeline create/rename/run/preview/stage-cancel, artifact download, test plan/suite/case creation and steps, and wiki page create/update. Two port defects were found and fixed: `repo_search_commits` targeted the cloud `almsearch` host, and pipeline artifact downloads rejected the on-premises origin; both now use the collection while retaining the cloud allowlist and exact-origin checks. `repo_search_commits` returns zero matches for every tested query because the on-premises commit index is empty or unavailable. Pipeline definition creation was verified in the 2.4.400 baseline and re-verified in this pass; the disposable definition and other write artifacts were removed afterward. The historical narrow pilot recorded plan and suite creation succeeding and Test Case work-item creation returning HTTP 401; that limitation applied to the narrow PAT and has not been re-tested against the broad full PAT. The package is optional developer tooling; ordinary tests require neither this MCP server nor its PAT. CI uses its pipeline-provided `System.AccessToken` only where YAML maps it; test execution does not depend on the MCP credential.

(azure-devops-pr-workflow)=
## Local PR workflow

For this repository's on-premises PR operations, use the local helper through
the root Moon project:

```powershell
moon run root:ado-pr '--' create
moon run root:ado-pr '--' status
moon run root:ado-pr '--' complete --sync-main
```

> **PowerShell `--`:** Quote the separator as `'--'` when `moon` resolves to
> npm's `moon.ps1` shim; PowerShell otherwise consumes it as its
> end-of-parameters token. The quoted form also works with a native `moon.exe`,
> while `moon.cmd` and `cmd.exe` accept the unquoted form.

`create` requires a clean worktree on a topic branch, pushes that branch to
`origin`, and creates a PR to `main` (or reports the existing active PR for the
same branch). Its default title is the latest commit subject. `status` and
`complete` accept an optional PR ID; without one, they resolve the unique active
PR from the current topic branch and fail closed on `main`, no match, or
ambiguity. `complete` waits for current blocking policies, requests a
no-fast-forward merge without deleting the topic branch, and verifies that
`main` points at the merge commit. With `--sync-main`, it first checks that the
worktree is clean and local `main` can fast-forward to freshly fetched
`origin/main`, before making any ADO merge request. After the pull it verifies
that local `HEAD` matches the fetched commit, rechecks cleanliness, and prints
the synchronized SHA. A zero exit plus that success line is the complete local
sync proof; no separate `git status` or `git log` is needed unless you make
further local changes. If the command fails or omits the confirmation, do not
assume sync succeeded. Use standalone `sync-main` when the merge is already
complete or synchronization is not part of the authorized completion.

During policy waits, absent source/target commit IDs are reported as pending
validation metadata, not SHA mismatches. Missing or stale values remain
blocking; this is clearer progress output, not a relaxation of the merge gate.

The helper labels the push/PR-creation stages and reports policy-state changes
immediately, then repeats an unchanged wait status every 30 seconds.
Git push uses its progress meter and merges diagnostics into the helper output
stream to preserve order.

When merge is already authorized and a review pause is unnecessary, use the
one-shot command:

```powershell
moon run root:ado-pr '--' ship
```

`ship` pushes the current clean topic branch, creates or reuses its PR, prints
the PR details, then applies the same blocking-policy/SHA checks, merges, and
syncs `main`. Invoking `ship` explicitly authorizes that merge; it does not
pause for separate review and it retains the source branch. Use the review-first
sequence above when inspection is needed.


The helper reads `AZURE_USERNAME` and `AZURE_PASSWORD` from the repository
`.env`, uses NTLM over HTTPS, and validates the server with the local PEM
certificate. Credentials are sent to `curl.exe` through stdin, not command-line
arguments or output. This is separate from the MCP's least-privilege PAT in
Windows Credential Manager; do not put a PAT in `.env`.

`ship` pushes through `origin` independently of the REST helper. `origin` uses the
trusted HTTPS Git URL above; authenticated clone, fetch, and push were verified
using Git Credential Manager, and the disposable test branch was deleted. GCM
authenticates through Windows Credential Manager; no secret is stored in the
remote URL or repository. Port 8085 remains available for legacy ADO traffic, but
this repository's Git remote must not fall back to HTTP. Never disable TLS
verification to bypass a trust or certificate error.

These commands are local developer tooling, not CI dependencies. `complete` is
an explicit merge action; it does not bypass policy or merge stale validation.
