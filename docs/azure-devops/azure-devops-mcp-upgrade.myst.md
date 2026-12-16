---
title: "Azure DevOps MCP on-premises upgrade runbook"
description: "Procedure for rebasing the on-premises Azure DevOps MCP fork onto a new Microsoft upstream release without rewriting published history."
keywords:
  - azure-devops
  - mcp
  - on-premises
  - upgrade
  - maintenance
---
(azure-devops-mcp-upgrade)=

# Azure DevOps MCP on-premises upgrade runbook

This runbook keeps the on-premises fork current without moving published tags
or rewriting the branch that consumers track. The fork is a small delta on a
Microsoft release, not a permanent divergent project.

## Principles

- **Released tags are immutable.** Never move `v2.11.1-onprem.*` or any later
  release tag.
- **Do not rewrite a published branch.** `onprem/2.11` is the maintenance
  branch for the 2.11 line. Start the next line on a new branch.
- **Replay only the on-premises delta.** Release commits and generated version
  files are version-specific; do not cherry-pick them.
- **Resolve toward upstream first.** Take upstream's new structure, then
  reapply the on-premises routing, auth, TLS, and test setup.
- **Verify with the live server.** Unit tests are necessary but not sufficient;
  the raw `fetch` paths are where port regressions appear.

## Current baseline

- Fork branch: `onprem/2.11`
- Microsoft base: `600e6a0` (`v2.11.1`)
- Active package: `@ninelives/azure-devops-mcp@2.11.1-onprem.7`
- Surface: 44 tools exposing 116 actions
- Fork test suite: 1458/1458
- Verification: 42/44 tools exercised; the remaining two are Advanced Security,
  which is cloud-only
- Consumer: `deepwiki-open` pins the exact package through the
  `@ahouben/azure-devops-mcp` npm alias

## The on-premises delta

Cherry-pick these commits, in order, onto the new Microsoft tag. Do not include
the `chore(release): prepare ...` commits or `src/version.ts`.

| Commit | Purpose |
| --- | --- |
| `ea75aa6` | Initial on-premises Azure DevOps Server / TFS port |
| `1063b6e` | Initialize the server context for the test suite |
| `b807e0a` | Centralize PAT auth for the 2.11.1 line |
| `810376b` | Route commit search to the on-premises collection |
| `790ba97` | Trust the exact collection origin for artifact downloads |

If more on-premises fixes land after this runbook is written, add them to the
list with the same rule: port or fix commits only, never release commits.

## Upgrade procedure

### 1. Fetch and pick the new upstream tag

```powershell
git fetch microsoft --tags
git tag --list "v2.*" --sort=-v:refname | Select-Object -First 10
```

Choose the target release tag. Create a new branch from that tag; do not branch
from the old on-premises branch.

```powershell
git switch -c onprem/2.12 microsoft/v2.12.0
```

### 2. Replay the delta

```powershell
git cherry-pick ea75aa6 1063b6e b807e0a 810376b 790ba97
```

A patch series is an acceptable alternative when the history is long:

```powershell
git format-patch --no-merges microsoft/v2.11.1..onprem/2.11 --stdout > onprem-2.11.patch
git am -3 onprem-2.11.patch
```

Remove or skip release commits before applying a patch series.

### 3. Resolve conflicts by layer

The conflict set is bounded by the delta's footprint, but upstream may rename
or move files. Expect the most churn in:

- `src/index.ts` — startup, CLI, deployment context
- `src/auth.ts` — PAT modes, exact-origin allowlist
- `src/shared/server-context.ts` — on-prem/cloud routing
- `src/tools/search.ts` — search base URL and raw fetch auth
- `src/tools/repositories.ts` — commit search and raw repository fetches
- `src/tools/pipelines.ts` — artifact host validation and raw build fetches
- `src/tools/work-items.ts` — comment and attachment API versions
- `src/tools/wiki.ts` — wiki page routing
- `test/setup.ts` — global server context for tests

Keep the security boundaries narrow:

- Cloud hosts remain allowlisted by exact host or suffix.
- The on-premises collection is allowed by **exact origin**, not by hostname
  wildcard.
- PATs are rewritten only for allowed destinations.
- Do not weaken the artifact-download origin check to make a smoke test pass.

### 4. Set the new version and build

```powershell
npm version 2.12.0-onprem.1 --no-git-tag-version
npm ci
npm test
npm run build
```

The `prebuild` script regenerates `src/version.ts`; do not hand-edit it.
If upstream added tests, the total will be higher than 1458. All tests must
pass before the live smoke.

### 5. Run the live smoke

Use the normal launcher against the LAN collection:

```powershell
pwsh -NoLogo -NoProfile -NonInteractive -File scripts/ado_devops_mcp.ps1 `
  -CredentialTarget DeepwikiOpen/AzureDevOps/Full `
  -Domains all `
  -ProfileName ado-mcp-full-profile
```

Verify:

- `tools/list` returns 44 tools (or the new upstream count).
- The 41-step read-only path passes: core, work, work items, WIQL, backlogs,
  repositories, PRs, pipelines, test plans, wiki, and search.
- The write path uses disposable artifacts and cleans them up: iteration and
  capacity, attachments, backlog reorder, branch/file/PR/thread, pipeline
  create/rename/run/stage update, test plan/suite/case, and wiki upsert.
- Advanced Security still returns the expected not-supported response.
- `repo_search_commits` reaches the on-premises endpoint; zero results are a
  server indexing limitation, not a routing failure.

Record the result in the capability matrix and the active work item.

### 6. Publish and align tags

```powershell
npm publish --access public --tag latest
npm dist-tag add @ninelives/azure-devops-mcp@2.12.0-onprem.1 onprem
```

Publishing and dist-tag changes may require separate npm 2FA approvals. After
publishing, verify the raw registry metadata rather than trusting a cached
`npm view`:

```powershell
curl.exe -sS "https://registry.npmjs.org/@ninelives%2fazure-devops-mcp" |
  ConvertFrom-Json |
  Select-Object -ExpandProperty 'dist-tags'
```

### 7. Update the consumer

In `deepwiki-open`:

```powershell
npm install --no-audit --no-fund
```

Then verify the installed package and run the alias smoke:

```powershell
(Get-Content node_modules\@ahouben\azure-devops-mcp\package.json -Raw |
  ConvertFrom-Json).version
```

Update the capability matrix, the integration guide, and the generated
`docs/llms*.txt` files. Run `prek run --all-files` and
`moon run root:local-checks`, then open the Azure DevOps PR and merge it.

### 8. Tag and document the release

```powershell
git tag -a v2.12.0-onprem.1 -m "Publish @ninelives/azure-devops-mcp 2.12.0-onprem.1"
git push origin onprem/2.12
git push origin v2.12.0-onprem.1
```

Move the default branch to the new line only after the consumer is verified.
Keep the previous line available as the rollback path.

## Release history

| Version | State |
| --- | --- |
| `2.11.1-onprem.1` | First 2.11.1 port; read-only verification baseline |
| `2.11.1-onprem.2` | Duplicate version bump; deprecated |
| `2.11.1-onprem.3` | Commit-search routing fix |
| `2.11.1-onprem.4` | Artifact-origin fix tagged but superseded before registry publication |
| `2.11.1-onprem.5` | Previous release; artifact-origin fix and full write-surface verification |
| `2.11.1-onprem.6` | Previous release; ADO-hosted release pipeline, guard hardening, and publish helper |
| `2.11.1-onprem.7` | Active release; rewritten README, runtime identical to `.6` |

The historical `2.4.400-onprem.1` package remains published but is no longer
wired.

## Rollback

If the new build fails verification:

- Keep the previous exact pin in `deepwiki-open`; do not switch the alias.
- Keep the previous published package available.
- Fix forward on the new branch, or abandon the attempt without moving tags.
- If a duplicate version was published, deprecate it with a message pointing
  to the tested version; do not unpublish it.

## Maintenance checklist

- [ ] New branch created from the Microsoft release tag
- [ ] Only port/fix commits replayed
- [ ] Conflicts resolved toward upstream, then on-premises behavior reapplied
- [ ] Exact-origin checks preserved
- [ ] `npm ci`, `npm test`, and `npm run build` pass
- [ ] Live read-only and write smoke pass
- [ ] Capability matrix and guide updated
- [ ] New package published and dist-tags verified from raw registry metadata
- [ ] Consumer alias switched and alias smoke passed
- [ ] `prek` and `moon run root:local-checks` pass
- [ ] PR merged and release tag pushed
- [ ] Previous release retained as rollback
