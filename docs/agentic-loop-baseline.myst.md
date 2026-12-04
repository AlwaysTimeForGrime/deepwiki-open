---
title: "Azure DevOps Agentic Loop Pilot Baseline"
description: "Observed CI, Test Plan, and review-gate evidence from the first on-premises Azure DevOps pilot run."
keywords:
  - azure-devops
  - agentic-engineering
  - baseline
  - evidence
---
(ado-agentic-loop-pilot-baseline)=
# Azure DevOps agentic-loop pilot baseline

This is the first end-to-end ADO pilot observation, not a before/after comparison. One successful run establishes a baseline; it does not show that the loop improved engineering outcomes.

## Run trace

| Field | Observed value |
| --- | --- |
| Work item | Task #2, `Pilot: ADO agentic engineering loop` |
| Run ID / attempt | `ado-loop-20261204-44ec45c` / 1 |
| Pull request | PR #19, `docs/ado-agentic-loop-grand-plan` → `main`; active and unmerged |
| Topic commit | `b811953d79cf352bfcad6adf552736be61ea0e38` |
| Target commit | `700687574ab887d4a8389a49186aadf9c2f7f2c2` |
| PR merge-ref build version | `8beffce4075714a9c19d61c610fbec44f5a91154` |
| Validation build | Build #66, `Documentation hygiene (Windows)`, succeeded |
| Blocking policy | Build policy #1 approved the exact topic and target SHAs above |
| Test Plan | Plan #3, suite #5; run #3 completed against build #66 |

The run manifest reports the linked Task and PR, source and target SHAs, branch, attempt, check outcomes, and Test Plan case IDs. It is a whitelisted JSON artifact; the pipeline token and unrelated environment values are not serialized. The manifest used the configured HTTPS collection endpoint and resolved run ID `ado-loop-20261204-44ec45c` from the linked Task tag.

## Observed checks

- CI `moon run root:docs`: passed. The local verification of the same source reported 19 documentation-hygiene tests passed and 17 third-party LangSmith deprecation warnings.
- CI Test Run #2, `ADO PR helper unit tests`: 33 passed, 0 failed.
- Test Plan run #3: case #7, deterministic documentation hygiene, passed; case #8, stale blocking-policy SHA rejection, passed. Both results are attached to their Test Plan points and Build #66.
- PR #19 remains active. Auto-complete is unset; no merge was requested or performed.

## Boundaries and open gates

- OpenWiki case #6 remains `Ready` / `Unspecified`. `azure-openwiki.yml` is not registered as a pipeline, and its provider credentials and cost controls have not been verified; no updater run was triggered.
- The MCP PAT scopes remain Project/Team read and Test Management read/write. No Work Item or Build operation was added to the agent-facing MCP surface; a dedicated least-privilege identity is not ready.
- Reviewer policy #2 is blocking on `main` with one required approval, creator votes counted, and approvals reset on source push. The maintainer confirmed they are the only project-team member. This supports explicit solo self-review, not independent review. PR #19 lists `ub` with no vote; its reviewer evaluation is queued.

This baseline records process and validation outcomes only. It makes no claim about time saved, defect reduction, or quality improvement; those require repeated comparable runs and a defined human-reviewed outcome measure.
