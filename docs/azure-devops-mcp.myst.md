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

This repository can mount the community `@ahouben/azure-devops-mcp` server into the current OMP session. It targets the LAN Azure DevOps Server collection over HTTPS; it does not make CI depend on that server.

## Start the connection

Run `npm ci` once, then open this repository in an OMP session. The project configuration in `.omp/mcp.json` registers the `azure-devops` server; check `/mcp list` for its connection status. OMP starts the stdio process when needed.

The project config launches `pwsh` and runs `scripts/ado_devops_mcp.ps1` directly. It does not use `npm exec` or `npx`. This requires OMP project-MCP loading to be enabled. If it is disabled, mount manually from the OMP shell:

```powershell
o2ctl mcp mount azure-devops --replace --cwd . -- pwsh -NoLogo -NoProfile -NonInteractive -File scripts/ado_devops_mcp.ps1
```

`o2ctl` is OMP-managed shell tooling, not a system executable or Moon task.

The package version is pinned in `package.json`. Its installation scripts are intentionally not required; the fork's preinstall behavior must not rewrite the user's npm registry configuration.

## Credential setup

The launcher reads the PAT from the current Windows user's Credential Manager under `DeepwikiOpen/AzureDevOps/DefaultCollection`. It does not read `.env` or put the PAT in the MCP command line.

Create a PAT for the `ub` Azure DevOps account with only these scopes:

- **Project and Team: Read**
- **Test Management: Read & write**

The Test Management write scope enables the fork's explicit Test Plans create/update tools. Do not select Full access, Work Items write, Build write, or unrelated scopes. The organization currently enforces a 30-day expiration; renew before expiry.

To store or replace a PAT without echoing it, run the prompt locally and paste into the hidden secure prompt:

```powershell
pwsh -NoProfile -File .\scripts\ado_devops_mcp.ps1 -StoreCredential -PromptForCredential
```

To remove only the local Credential Manager entry:

```powershell
pwsh -NoProfile -File .\scripts\ado_devops_mcp.ps1 -DeleteCredential
```

That removes the local secret, not the Azure DevOps PAT itself. Revoke the PAT separately in Azure DevOps when retiring it. Never paste a PAT into chat, commit it, or put it in `.env`.

## Network and startup behavior

The collection URL is `https://192.168.1.5:8445/DefaultCollection`. The MCP process trusts the public self-signed certificate through `NODE_EXTRA_CA_CERTS`; it does not disable TLS validation. The certificate PEM stays under `%LOCALAPPDATA%\DeepwikiOpen` and is not checked into the repository. Port 8085 remains the existing HTTP endpoint; port 8445 is limited by the server firewall rule to the MCP host.

The fork currently performs an unnecessary cloud tenant lookup during startup. The launcher gives only this child process an isolated profile and a short-lived `DefaultCollection` cache entry, avoiding that external request. PAT-authenticated API calls still go directly to the LAN collection. Revalidate this workaround when updating the pinned fork.

## Available tools and write boundary

The launcher exposes only the `core` and `test-plans` domains. The core tools are read-only. Test Plans includes read tools and these write-capable operations:

- `testplan_create_test_plan`
- `testplan_create_test_suite`
- `testplan_add_test_cases_to_suite`
- `testplan_create_test_case`
- `testplan_update_test_case_steps`

The PAT is write-enabled only for Project/Team reads and Test Management writes. A tool being available does not authorize an agent to mutate ADO state: create/update operations still require a specific user request and a bounded target. The MCP connection does not enable PR, work-item, pipeline, merge, or generic REST write tools.

## Verification and CI boundary

The on-prem TLS route, authenticated project listing, Test Plans read, and MCP handshake were smoke-tested. The connection exposed five write-capable Test Plans tools; no ADO write operation was invoked. The package is optional developer tooling; ordinary tests and CI require neither this MCP server nor an ADO credential.

(azure-devops-pr-workflow)=
## Local PR workflow

For this repository's on-premises PR operations, use the local helper through
the root Moon project:

```powershell
moon run root:ado-pr -- create
moon run root:ado-pr -- status
moon run root:ado-pr -- complete --sync-main
```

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
moon run root:ado-pr -- ship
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

`ship` pushes through `origin` independently of the REST helper. When `origin`
uses HTTP (the current LAN Git endpoint is on port 8085), REST HTTPS does not
protect Git transport. Git Credential Manager's unencrypted-HTTP warning is
intentional and is not suppressed. Prefer a server-supported HTTPS Git endpoint
with a trusted certificate; do not bypass the warning solely to quiet output.

These commands are local developer tooling, not CI dependencies. `complete` is
an explicit merge action; it does not bypass policy or merge stale validation.
