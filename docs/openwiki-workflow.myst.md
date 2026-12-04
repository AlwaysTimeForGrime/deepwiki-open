---
title: "OpenWiki Workflow"
description: "How to regenerate and review the repository's optional OpenWiki code wiki from the canonical ADO checkout, and how its current automation differs."
keywords:
  - openwiki
  - code-wiki
  - azure-devops
  - generation
---
(openwiki-workflow)=
# OpenWiki workflow

## Purpose and ownership

`openwiki/` is a generated, claim-backed code-navigation wiki. It is an adjunct to authored MyST documentation, ADRs, and deterministic documentation checks; it does not replace them or the application's separate `/wiki/tasks` wiki-generation feature. `myst.yml` excludes `openwiki/**`, and the LLM indexer enumerates `docs/` rather than `openwiki/`.

OpenWiki owns its generated pages, Claims, indexes, provenance, and run metadata. Update those through the OpenWiki lifecycle; never hand-edit `.claims/`, `index.md`, `.last-update.json`, `.run.json`, or other generated metadata. A finished OpenWiki run validates its own artifacts. The MyST and LLM documentation workflows remain separate.

## Regenerate from the canonical ADO checkout

The supported ADO-side procedure is an OMP session with the OpenWiki MCP tools available, operating on the ADO checkout. For a PR-bound update, start from current `origin/main` and create a topic branch before generating files; follow the [human workflow](human-workflow.myst.md) for the branch and ADO PR steps.

1. Resolve the repository root with `git rev-parse --show-toplevel`.
2. Start or resume the existing wiki in update mode:

   ```text
   mcp__openwiki_begin --root <absolute-repository-root> --mode update
   ```

   Use `update`, not `init`, for this existing wiki. If the result is `noop`, stop. If it reports an active run, continue that run rather than starting another.
3. If the run is in planning, inspect the reported source changes and Claims issues, then submit the final page plan. Keep the wiki focused on repository code, architecture, operations, and navigation; exclude scratchpad plans, archives, generated LLM indexes, and OpenWiki metadata.
4. Repeatedly request the next page job. Read the current page and verify its claims against current repository sources. Write only the assigned page; retain issue-free Claims automatically, and explicitly confirm, revise, or retract every stale or unresolved Claim through `mcp__openwiki_submit_page`.
5. Continue until the queue reports complete, then call `mcp__openwiki_finish`. Do not report success before it returns `complete`.

If a run is interrupted, call `mcp__openwiki_begin` again in update mode to resume its durable state. Do not force a fresh init to work around an interrupted run. If a run reports source drift, rebuild the plan from the new begin result.

For an OpenWiki-only update, do not add its pages to `docs/llms.txt` or the MyST site. When the change also edits authored docs (including this guide), run `moon run docs:generate-llms` followed by `moon run root:docs`. Submit the intended files through the normal ADO PR workflow; do not auto-merge generated wiki updates.

## ADO updater

`azure-openwiki.yml` is the canonical scheduled/manual updater. It runs daily at 08:00 UTC on `main`, installs Node 22 and pinned OpenWiki/Mermaid/jsdom packages, runs `openwiki code --update --print`, then opens or updates an ADO PR on `openwiki/update`. The pipeline does not auto-merge. A failed generation still offers completed page work for review and then marks the run failed.

`scripts/openwiki_ado_pr.ps1` stages only `openwiki/`, `AGENTS.md`, and optional `CLAUDE.md`; it removes transient `openwiki/.run.json`. It deliberately excludes `.github/workflows/openwiki-update.yml`, so OpenWiki output cannot re-enable the GitHub schedule.

The pipeline uses `checkout: none`; it clones full `main` history over the HTTPS URL derived from `System.CollectionUri`, and verifies TLS. It refuses a non-HTTPS collection URL. The current HTTP Git endpoint on port 8085 is never used for the pipeline token. The ADO agent must be able to reach the HTTPS collection endpoint and trust its certificate; do not disable TLS verification.

### One-time ADO setup

1. After this change is on ADO `main`, create an Azure Pipeline from `azure-openwiki.yml` with its default branch set to `main`. Configure the secrets and permissions below before queueing its first run manually from `main`; manual runs from other branches fail closed.
2. Add `OPENAI_API_KEY` and `OPENWIKI_LANGSMITH_API_KEY` as protected pipeline variables. `LANGSMITH_API_KEY` is optional and can be set as a protected variable when run tracing is wanted. Never put these values in YAML or `.env`.
3. Grant the pipeline's Build Service identity **Read** at repository scope, **Create branch** as needed, and **Contribute to pull requests**. Grant **Contribute** and **Force push** only on `refs/heads/openwiki/update`; the updater resets this bot-owned branch to the current generated result. Do not grant write or force-push permission on `main`, and do not grant PR completion.
4. Ensure the `Default` Windows agent can reach the HTTPS collection endpoint and validates its TLS certificate in the agent's trust store. The pipeline uses the job `System.AccessToken` only over verified HTTPS for clone, push, and PR REST calls. If HTTPS Git is not available at `System.CollectionUri`, configure a trusted HTTPS Git endpoint before enabling the pipeline; do not fall back to the HTTP endpoint.
5. Review the first run's ADO PR and merge it through the normal review/policy workflow. There is no automatic merge. If the pipeline has a UI-defined schedule, remove it; the YAML schedule is the only intended schedule.

The separate `azure-pipelines.yml` remains the deterministic MyST/docs validator. The local `moon run root:ado-pr` helper remains a workstation workflow and is not used by CI.

## GitHub legacy trigger

`.github/workflows/openwiki-update.yml` retains `workflow_dispatch` for an explicitly requested legacy run, but its daily schedule is disabled. The legacy run excludes its own workflow from PR staging so it cannot re-enable the schedule. It creates GitHub PRs and is not the canonical ADO updater; do not use it to update the ADO source-of-truth.

## Regeneration and review

The OMP OpenWiki MCP lifecycle above remains the supported interactive procedure for a focused page job or Claims review. The ADO pipeline is the unattended full updater. For either path, generated wiki pages do not enter `docs/llms.txt` or the MyST site. When authored docs change, run `moon run docs:generate-llms` followed by `moon run root:docs`. Review generated pages and Claims in an ADO PR; never auto-merge generated wiki updates.

