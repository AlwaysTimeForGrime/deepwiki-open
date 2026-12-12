---
title: "ADR projection into Azure DevOps"
description: "One-way, idempotent projection of docs/ADR records into CMMI Change Requests with repository, PR, and commit links."
date: 2026-12-10
keywords:
  - adr
  - azure-devops
  - automation
  - cmmi
label: adr-0009
---

# ADR projection into Azure DevOps

- **Status:** Proposed
- **Decision owner:** deepwiki-open
- **Supersedes:** none
- **Related:** [ADR 0002](0002-documentation-hygiene.myst.md), [template reference](../cmmi-work-item-templates.myst.md)

## Context and Problem Statement

Architecture decisions live as MyST Markdown in `docs/ADR/`. Work is tracked in
Azure DevOps, now on CMMI, where a `Change Request` is the type that matches a
decision: it carries `Justification` and `Impact on Architecture`, and states
model approval.

Maintaining both by hand produces two records that disagree. The repository copy
becomes the truth while ADO shows a title and a stale link, or the reverse. The
question is not whether to duplicate — dashboards, boards, and links need ADO —
but which side is authoritative and how the projection stays honest.

The project already has the pieces: a working `github` service connection
(`AlwaysTimeForGrime/deepwiki-open`), CMMI work item types with required-field
rules, a team area/iteration structure, and `moon` task infrastructure.

## Decision Drivers

- The Markdown file is canonical; ADO must never be edited as the source.
- Projection must be idempotent: running it twice changes nothing.
- ADO should show decisions **currently in force**, not an accumulating archive.
- Links must resolve: to the ADR file, the implementing PR, the commit.
- Rules already learned must be encoded, not rediscovered — required fields,
  state validation, and the test-artifact delete exception.
- Failure must be loud; a silent partial projection is worse than none.

## Considered Options

- **Scheduled/branch-triggered projection script** (`moon` task → PowerShell).
- **Manual creation** from the template set, one CR per accepted ADR.
- **ADO-side polling agent** that reads the repo on a timer.
- **Push notification to a chat channel** — announce the decision, no work item.
- Pattern candidates reviewed: *Projection* (write model derived from a source
  of truth), *Idempotent upsert* keyed on a natural identifier, *Outbox* —
  rejected, because the trigger is a commit rather than a local transaction.

## Decision Outcome

Chosen option: "Scheduled/branch-triggered projection script", because it keeps
the file authoritative and makes ADO a derived view whose correctness can be
recomputed at any time.

### Design Invariants

- The project has exactly one team (`deepwiki-open Team`, id
  `1c677fd1-db14-46ed-937e-ddf4cfc6e656`); the projection treats the team id as a
  constant rather than resolving it by name.
- The ADR file dominates. A field missing from ADO is a projection bug, never an
  edit to make in ADO.
- Identity is the tag `adr/NNNN`, derived from the filename. Titles are cosmetic.
- Deletion is derived from ADR status, not from human action: an ADR marked
  superseded removes its CR.
- Every created item links to the file on `main` at the projecting commit.
- The script refuses to run when required fields or credentials are missing,
  rather than creating half-valid items.

### Consequences

- Good, because a decision cannot exist in one system and not the other.
- Good, because the projection can be re-run after any outage; the result is the
  same.
- Good, because ADO boards and queries show only decisions that still bind work.
- Bad, because the script encodes CMMI rules that may change under the project.
- Bad, because deletion removes history from ADO; the repository copy must
  therefore be sufficient on its own.
- Neutral, because CR creation is cheap enough to rebuild from scratch if a bug
  is found.

### Confirmation

Project the three existing records (`0006`, `0007`, `0008`), then re-run: the
second run must create nothing and update nothing. Mark one superseded in a
scratch branch, re-run, and confirm exactly one CR disappears and one link to
the file remains valid.

### Proposed Solution Outline

```
scripts/ado_adr_sync.ps1        # project one or all ADRs
scripts/ado_adr_delete.ps1      # delete by tag (supersede path) — exists
azure-pipelines.yml             # job: on docs/ADR/** changes
moon.yml                        # root:ado-adr-sync, root:ado-adr-delete
```

Mapping:

| ADR element | ADO |
| --- | --- |
| File name `0006-...myst.md` | Tag `adr/0006`, title `ADR-0006: <title>` |
| Front-matter `title` | `System.Title` |
| Body | `System.Description` (Markdown) |
| `Status: Proposed` | `Proposed` |
| `Status: Accepted` | `Resolved` |
| `Status: Superseded` | delete the CR |
| `Supersedes: 0004` | `related` link + `Supersedes: ADR-0004` line in Description |
| Area | `Docs` |
| Decision owner | `System.AssignedTo` — resolved to a real ADO identity, not the string in the file |
| Implementing PR | hyperlink to the GitHub PR URL |

Rules carried from practice:

- Create with `Priority`, `Triage`, `ValueArea` set, because CMMI rejects state
  transitions without them.
- Assign to the identity `Adrian Garcia` (GUID `82daca66-c2bc-4c5d-9ce1-bed4418bcd50`)
  until an owner per ADR is decided. Every ADR currently names `deepwiki-open`,
  which is a project, not an identity, and fails `TF401320`.
- Never patch `System.WorkItemType` while an incompatible state is set.
- Test-artifact types need the Test Management API; CRs do not.
- `gho_` tokens expire; the connection must use a long-lived PAT.

## Pros and Cons of the Options

### Projection script

- Good, because it is deterministic and re-runnable.
- Good, because it can encode the rules the project actually enforces.
- Bad, because it is code that must be maintained alongside the process.
- Bad, because it needs credentials in CI.

### Manual creation

- Good, because no code and no secrets.
- Bad, because it drifts the moment someone is busy.
- Bad, because fields get filled inconsistently, which is what the template set
  was introduced to prevent.

### Polling agent

- Good, because it needs no pipeline.
- Bad, because it introduces a long-lived process with its own failure mode.
- Bad, because polling cannot distinguish "unchanged" from "not yet processed".

### Push notification

- Good, because it needs no ADO record.
- Bad, because it captures none of the decision state, ownership, or links that
  make ADO useful.

## More Information

The first implementation should project only `Accepted` and `Proposed` records;
superseded ones are deleted, and rejected ones are closed with a tag rather than
deleted, because a rejected option is evidence for the chosen one.

Open questions: whether the pipeline should run on pull requests (preview) or only
after merge.

Out of scope: any wiki projection. A read-only mirror adds a second artifact to
keep in sync without adding decision state, ownership or links.
