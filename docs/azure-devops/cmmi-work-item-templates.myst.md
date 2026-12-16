---
title: CMMI work item templates
description: Canonical field payloads and conventions for creating work items in the deepwiki-open ADO project.
date: 2026-12-10
keywords:
  - azure-devops
  - cmmi
  - work-items
label: cmmi-work-item-templates
---

# CMMI work item templates

Project `deepwiki-open` runs on CMMI. States are `Proposed → Active → Resolved →
Closed`; Test Case adds `Design` and `Ready`. `Done`, `Doing` and `To Do` are
Basic leftovers and fail validation on save.

Fields below were read from the live type definitions, not from a generic CMMI
guide. Two surprises worth remembering: there is **no `AcceptanceCriteria`
field**, and **no `Effort` field**.

## Conventions

- **Title:** `Area: outcome` — subsystem first, result second, no trailing period.
- **Description:** Markdown with three headings — *Context*, *Change*,
  *Verification*. Acceptance criteria live inside *Verification*, because the
  type has no dedicated field.
- **Tags:** `area/*` and `kind/*`.
- **Assignee:** required by rule in `Proposed` and `Active`; set at creation.

## Required fields and defaults

| Type | Required (default applied on create) |
| --- | --- |
| Epic | `Priority` 2, `Triage` Pending, `ValueArea` Business |
| Requirement | `RequirementType` Functional, `ValueArea` Business, `Priority` 2, `Triage` Pending, `Committed` No, `UserAcceptanceTest` Not Ready |
| Task | `Priority` 2, `Triage` Pending, `Blocked` No |
| Bug | `Priority` 2, `Triage` Pending, `Severity` 3 - Medium, `ValueArea` Business |

`AreaId`, `IterationId` and `State` are required but defaulted by the server.

## Field payloads

Epic:

```json
[
  {"name":"System.Title","value":"<Area>: <outcome>"},
  {"name":"System.Description","value":"### Context\n\n### Change\n\n### Verification","format":"Markdown"},
  {"name":"Microsoft.VSTS.Common.Priority","value":"2"},
  {"name":"Microsoft.VSTS.Common.Triage","value":"Pending"},
  {"name":"Microsoft.VSTS.Common.ValueArea","value":"Business"},
  {"name":"System.AssignedTo","value":"<identity>"},
  {"name":"System.Tags","value":"area/<area>; kind/<kind>"}
]
```

Requirement (the CMMI counterpart of the retired `Issue` type):

```json
[
  {"name":"System.Title","value":"<Area>: <outcome>"},
  {"name":"System.Description","value":"### Context\n\n### Change\n\n### Verification\n\n- [ ] <criterion>\n- [ ] <criterion>","format":"Markdown"},
  {"name":"Microsoft.VSTS.CMMI.RequirementType","value":"Functional"},
  {"name":"Microsoft.VSTS.Common.ValueArea","value":"Business"},
  {"name":"Microsoft.VSTS.Common.Priority","value":"2"},
  {"name":"Microsoft.VSTS.Common.Triage","value":"Pending"},
  {"name":"Microsoft.VSTS.CMMI.Committed","value":"No"},
  {"name":"Microsoft.VSTS.CMMI.UserAcceptanceTest","value":"Not Ready"},
  {"name":"System.AssignedTo","value":"<identity>"},
  {"name":"System.Tags","value":"area/<area>; kind/<kind>"}
]
```

Task:

```json
[
  {"name":"System.Title","value":"<Area>: <outcome>"},
  {"name":"System.Description","value":"### Context\n\n### Change\n\n### Verification","format":"Markdown"},
  {"name":"Microsoft.VSTS.Common.Priority","value":"2"},
  {"name":"Microsoft.VSTS.Common.Triage","value":"Pending"},
  {"name":"Microsoft.VSTS.CMMI.Blocked","value":"No"},
  {"name":"System.AssignedTo","value":"<identity>"},
  {"name":"System.Tags","value":"area/<area>"}
]
```

Bug:

```json
[
  {"name":"System.Title","value":"<Area>: <symptom>"},
  {"name":"Microsoft.VSTS.TCM.ReproSteps","value":"1. \n2. \n3. ","format":"Markdown"},
  {"name":"Microsoft.VSTS.Common.Severity","value":"3 - Medium"},
  {"name":"Microsoft.VSTS.Common.Priority","value":"2"},
  {"name":"Microsoft.VSTS.Common.Triage","value":"Pending"},
  {"name":"Microsoft.VSTS.Common.ValueArea","value":"Business"},
  {"name":"System.AssignedTo","value":"<identity>"},
  {"name":"System.Tags","value":"area/<area>; kind/defect"}
]
```

## Creation

```text
wit_work_item_write { action: "create", project: "deepwiki-open",
  workItemType: "Requirement", fields: <payload above> }
```

Parenting: create the children, then link with
`wit_work_item_link_write { action: "link", updates: [{ id, linkToId, type: "parent" }] }`.

## Creating templates via REST

Work item templates are **team-scoped**; the project-scoped path 404s.

```text
GET/POST /{collection}/{project}/{team}/_apis/wit/templates?api-version=7.1
```

On this server: `https://192.168.1.5:8445/DefaultCollection/deepwiki-open/deepwiki-open%20Team`.
Authentication is **NTLM** — Basic is rejected with 401.

Body: `{ "name", "description", "workItemTypeName", "fields": { "<ref>": "<value>" } }`.
Created 2026-12-10 — nine templates, one per type we actually create by hand:
`Bug`, `Task`, `Requirement`, `Epic`, `Feature`, `Change Request`, `Risk`, `Review`, `Test Case`.
Not templated, by design: `Code Review Request/Response`, `Feedback Request/Response`,
`Shared Steps`, `Shared Parameter`, `Test Plan`, `Test Suite` — system-generated or rarely handwritten.

## State rules learned the hard way

- Changing `System.WorkItemType` fails while the item holds a state the *new*
  type does not define. Set a valid state first, then the type.
- A type change validates the whole document, so unrelated required fields must
  already be satisfied.
- `Assigned To` is enforced in `Proposed` and `Active`. A missing assignee
  surfaces as `TF401320… Rule Error for field Assigned To`, which reads like a
  state error but is not.

## Definition of done

Move to `Closed` only when the verification step was actually run and any
artefact it produced is linked. Otherwise `Resolved`.
