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

Run `npm ci` once, then open this repository in an OMP or OpenCode session. OMP reads `.omp/mcp.json`; OpenCode reads `.opencode/opencode.json`. Both register the narrow `azure-devops` server; OpenCode also registers an opt-in `azure-devops-full` server that is disabled by default. Check the client's MCP list for connection status; the client starts the stdio process when needed.

The project config launches `pwsh` and runs `scripts/ado_devops_mcp.ps1` directly. It does not use `npm exec` or `npx`. This requires OMP project-MCP loading to be enabled. If it is disabled, mount manually from the OMP shell:

```powershell
o2ctl mcp mount azure-devops --replace --cwd . -- pwsh -NoLogo -NoProfile -NonInteractive -File scripts/ado_devops_mcp.ps1
```

`o2ctl` is OMP-managed shell tooling, not a system executable or Moon task.

The package version is pinned in `package.json`, and its `preinstall` script is explicitly approved there. That script runs `npm config set registry https://registry.npmjs.org/` during installation, changing the npm registry for the invoking user. Keep this approval only if that registry change is intended.

## Credential setup

The launcher reads the PAT from the current Windows user's Credential Manager under `DeepwikiOpen/AzureDevOps/DefaultCollection`. It does not read `.env` or put the PAT in the MCP command line.

Create a PAT for the `ub` Azure DevOps account with only these scopes:

- **Project and Team: Read**
- **Test Management: Read & write**

The Test Management write scope enables the fork's explicit Test Plans create/update tools. It does not grant Azure Boards Work Item creation; the MCP test-case creation call returned HTTP 401 during the pilot. Do not select Full access, Work Items write, Build write, or unrelated scopes. For this pilot, create test-case work items through the separately authorized interactive account, then add them to a suite through Test Management. The organization currently enforces a 30-day expiration; renew before expiry.

To store or replace a PAT without echoing it, run the prompt locally and paste into the hidden secure prompt:

```powershell
pwsh -NoProfile -File .\scripts\ado_devops_mcp.ps1 -StoreCredential -PromptForCredential
```

To remove only the local Credential Manager entry:

```powershell
pwsh -NoProfile -File .\scripts\ado_devops_mcp.ps1 -DeleteCredential
```

That removes the local secret, not the Azure DevOps PAT itself. Revoke the PAT separately in Azure DevOps when retiring it. Never paste a PAT into chat, commit it, or put it in `.env`.

### Full opt-in profile

`azure-devops-full` is a separate OpenCode server, disabled by default. It uses:

- Credential Manager target `DeepwikiOpen/AzureDevOps/Full`
- isolated profile `ado-mcp-full-profile`
- `-Domains all`, covering core, work, work-items, search, test-plans, repositories, wiki, pipelines, and advanced-security

Create a separate PAT with the scopes needed for those domains: Project and Team read, Work Items read/write, Code read/write, Build read/execute, Wiki read/write, and Test Management read/write. Do not use Full access and do not reuse the narrow PAT. Advanced Security is cloud-only and returns a not-supported response on-premises.

Store the full PAT under its separate target:

```powershell
pwsh -NoProfile -File .\scripts\ado_devops_mcp.ps1 -StoreCredential -PromptForCredential -CredentialTarget DeepwikiOpen/AzureDevOps/Full
```

The full server is disabled by default in `.opencode/opencode.json`. Set `"disabled": false` only for a bounded task, then disable it again. Its separate launcher profile keeps its cache and environment isolated from the narrow server.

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

The default `azure-devops` launcher exposes only the `core` and `test-plans` domains. The core tools are read-only. Test Plans includes read tools and these write-capable operations:

- `testplan_create_test_plan`
- `testplan_create_test_suite`
- `testplan_add_test_cases_to_suite`
- `testplan_create_test_case`
- `testplan_update_test_case_steps`

The default PAT is write-enabled only for Project/Team reads and Test Management writes. A tool being available does not authorize an agent to mutate ADO state: create/update operations still require a specific user request and a bounded target. The default MCP connection does not enable PR, work-item, pipeline, merge, or generic REST write tools; those become available only through the opt-in `azure-devops-full` profile described above.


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

The HTTPS route, authenticated project listing, Test Plans reads, and MCP handshake were smoke-tested. During the pilot, plan and suite creation through MCP succeeded, but Test Case work-item creation returned HTTP 401. The narrow PAT was not broadened: cases were created through the interactive Windows account and attached through the Test Plan API. No Work Item or Build capability was added to the default MCP surface; the opt-in full profile uses a separate broad PAT and is disabled by default. The package is optional developer tooling; ordinary tests require neither this MCP server nor its PAT. CI uses its pipeline-provided `System.AccessToken` only where YAML maps it; test execution does not depend on the MCP credential.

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
