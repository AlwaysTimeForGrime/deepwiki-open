# Implementation plan: Cerberus rename

## Overview

Introduce Cerberus as the name of this repository-intelligence research project in small, verifiable phases. Work on `feat/cerberus-rename`. Azure DevOps (ADO) project, repository, pipeline, policy, and other server-side changes are deferred until the user explicitly resumes them.

## Decisions and boundaries

- First change current project-facing branding; leave working ADO identifiers and configuration intact while the server still uses `deepwiki-open`.
- Classify existing references by purpose rather than replacing text globally. Keep functional external URLs and historical records accurate; upstream attribution is not a separate project requirement.
- Include local package renames: root npm package `cerberus`, API distribution `cerberus-api`, and benchmark distribution/CLI `cerberus-bench` with Python imports `cerberus_bench` and `cerberus_bench_cli`. Keep `bench/` as the benchmark project directory. The generic PyPI distribution `bench` is occupied, and another PyPI project provides a `bench` CLI.
- Keep GitHub as a read-only mirror; discover its actual synchronization mechanism before planning changes to it.
- Regenerate documentation affected by the rename from its sources; do not hand-edit generated indexes or OpenWiki pages. `azure-openwiki.yml` is deprecated and outside this rename.
- Limit factual checks and investigations to those needed to rename the project safely and verify affected behavior.

## Phases and dependencies

Tasks and checkpoints are maintained in [todo.md](todo.md). Each phase starts only after its preceding checkpoint; the deferred ADO phase additionally requires the user to resume that work.

1. **Inventory:** Map identities, current consumers, and intentional old-name references.
2. **Current branding:** Update project-facing root and documentation names in small slices, then regenerate and check documentation.
3. **Local package identifiers:** Assess and rename the npm tooling, Python API, and benchmark identifiers independently, with their consumers and locks.
4. **Review:** Verify the combined local change, record remaining old-name references and explain their purpose.
5. **Deferred ADO cutover:** No server modifications until the user resumes this phase. Revalidate the live inventory and develop a concrete cutover and recovery procedure first.

## Risks and mitigations

| Risk | Mitigation |
| --- | --- |
| Changing active ADO identifiers prematurely breaks local workflows | Preserve live names and URLs until a separately authorized cutover. |
| Replacing upstream or historical references misstates provenance | Classify references before editing; retain original names where they identify upstream or past state. |
| Package renames break installs or consumers | Make each identifier a separate decision and verify consumers, locks, and focused checks. |
| Generated documentation becomes stale | Change source, regenerate indexes, and run the documented documentation contract. |
| The docs contract refreshes the benchmark lockfile | Inspect the `root:bench-lock` dependency before running it, preserve pre-existing changes, and do not accept unrelated dependency updates; report blocked checks when a safe equivalent cannot be run. |
| External integrations or recovery paths are unknown | Inventory server settings and consumers before any future cutover; do not assume old URLs or rollback behavior. |

## Open decisions

- Whether `cerberus-api` is suitable for its intended distribution context, and which valid technical identifiers should represent `bench/`.
- When, if ever, to resume ADO modifications; the project and repository names are separate choices.

## Evidence and planning limits

On the prior read-only ADO inspection, the project had one repository, 90 returned pull requests, 66 returned work items, one pipeline definition, and two enabled blocking policies. This is a point-in-time baseline, not proof of current state or a complete inventory. The feature branch was subsequently rebased onto `main` at `b972b99`; reassess earlier observations against that revision before implementation. No implementation, server mutation, push, or PR is authorized by this planning document.
