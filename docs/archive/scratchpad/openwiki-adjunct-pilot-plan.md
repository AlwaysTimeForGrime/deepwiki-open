# OpenWiki Adjunct Pilot Plan

**Status:** Complete
**Date:** 2026-12-04  
**Scope:** Test OpenWiki as a separate, optional code-aware repository wiki. Preserve the existing MyST documentation system and its deterministic checks.

## Goal and boundary

Use the repository's existing OpenWiki setup to produce one completed update against the active ADO `main` checkout. OpenWiki is an adjunct for code architecture and repository navigation; it is not a replacement for authored MyST documentation, ADRs, README guidance, generated `llms.txt` files, or deterministic documentation checks.

Do not merge OpenWiki pages into the MyST site or LLM documentation corpus. Do not change how authored docs are generated or verified. Do not add a second updater, auto-merge policy, or new ADO/GitHub automation in this pilot.

## Baseline

- The worktree is clean on `main` at `6481dab5298a74fc97a764f4b075999e45cde953`, with `origin/main` at the same commit.
- The repository already has generated OpenWiki pages and metadata under `openwiki/`, plus `.github/workflows/openwiki-update.yml`, which schedules daily GitHub updates and opens a PR.
- `openwiki/.last-update.json` records an interrupted `init` run at `fe457b7dff724162745e714c93c2963d9e41962a` on 2026-11-30. The local ADO `main` and GitHub `personal/main` are at different commits, so this pilot targets the current ADO checkout and does not assume the GitHub schedule is current.
- `myst.yml` excludes `openwiki/**`; the existing MyST/LLM pipeline remains the canonical authored-doc path.

## Execution plan

1. **Expose the boundary without adding context bulk.** Add one concise entry to the root README's documentation layout identifying `openwiki/` as a generated, claim-backed adjunct and stating that it is excluded from the MyST/LLM corpus. Do not add OpenWiki instructions to the top-level `AGENTS.md` router.
2. **Start or resume the existing OpenWiki lifecycle.** Resolve the repository root and call `openwiki_begin` in `update` mode against this checkout. If it reports `noop`, record that result and do not force a run. If it returns a planning or resumed run, follow the durable run state; do not edit Claims sidecars, indexes, or run metadata directly.
3. **Keep the wiki focused.** If submitting a page plan, include only canonical code-architecture/navigation pages relevant to the current source changes. Explicitly treat `docs/scratchpad/**`, `docs/archive/**`, and OpenWiki's own generated metadata as out of scope; the scratchpad plan is not wiki source-of-truth. For every assigned job, inspect its relevant source, write only that page, resolve every stale/unresolved Claim as required, and submit the job.
4. **Finalize through OpenWiki.** Continue until there are no pending page jobs, then call `openwiki_finish`. Keep generated content and its Claims lifecycle within OpenWiki's tools.
5. **Verify the existing docs contract.** Run `moon run docs:generate-llms` and `moon run root:docs` after the final edits. Confirm the MyST/LLM boundary remains unchanged and that the documentation checks pass.
6. **Record the outcome here.** Note the OpenWiki run result, pages touched, commands run, and any remaining issue with the existing GitHub/ADO source-control split. Do not commit, push, create a PR, or merge as part of this pilot.

## Acceptance criteria

- A completed OpenWiki update is recorded, or a genuine no-op/error is documented with its exact reason.
- Any wiki changes are made only through the OpenWiki page-job lifecycle and remain under `openwiki/`.
- The root README makes the adjunct relationship discoverable without loading more detail into agent system context.
- MyST pages, `docs/llms.txt`, and `docs/llms-full.txt` remain governed by their existing deterministic workflow and do not ingest OpenWiki pages.
- The documentation generation and validation commands pass after the last edit.
- No automation-control-plane changes, commits, pushes, PRs, or merges occur in this test-run.

## Deferred decision

After this local ADO test-run, decide whether the scheduled GitHub updater should be synchronized to ADO `main` or moved to an ADO pipeline. Do not change that control plane during the pilot: the two remotes currently differ, and changing it before validating the local OpenWiki lifecycle would conflate two questions.

## Execution results

OpenWiki update completed with run ID `b8df3824-08ec-4611-a33e-3b9cd0e49bb9` using `update` mode against the ADO checkout. OpenWiki accepted and finished all 8 page jobs; there were no deletions. The interrupted initial baseline at `fe457b7d` had 71 changed paths and 3 Claim issues. The operations page's two stale Claims were revised against current source, the quickstart's unresolved README evidence was refreshed, and three new Claims record the adjunct boundary and distinguish the repository OpenWiki wiki from the application's `/wiki/tasks` feature. Prose changes were made in `openwiki/operations/development-and-guards.md`, `openwiki/workflows/chat-and-wiki-generation.md`, and `openwiki/quickstart.md`; the other five assigned pages were reviewed and submitted without prose changes.

Added one `openwiki/` entry to the root README documentation layout. The MyST configuration, LLM generator, existing documentation workflows, and OpenWiki scheduled workflow were not changed. No commit, push, PR, or merge was performed. The GitHub `personal/main` ref still differs from the active ADO `origin/main`; whether to move or synchronize the scheduled updater remains deferred.

Verification completed: `moon run docs:generate-llms` completed successfully. `moon run root:docs` passed the AGENTS size check, generated-doc checks (`llms` and `bench-results`), strict MyST build/link checks, and `bench/tests/test_docs_hygiene.py` (19 passed). The test emitted 17 LangSmith `DeprecationWarning`s; no check failed.
