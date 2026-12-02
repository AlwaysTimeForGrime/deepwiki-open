---
status: "Draft for discussion; canonical ADR 0002 remains accepted"
date: "TBD — set when reviewed"
decision-makers: "DeepWiki open research bench (to confirm)"
consulted: "Documentation and CI maintainers (to confirm)"
informed: "Repository contributors"
---

# Draft redesign of ADR 0002: Make documentation policy executable and consistent

> Scratchpad draft only. The accepted [`docs/ADR/0002-documentation-hygiene.md`](../ADR/0002-documentation-hygiene.md) and its MyST companion remain in force. This draft does not supersede them; confirm policy and implementation with documentation owners before considering a canonical update.

## Context and Problem Statement

Documentation hygiene depends on predictable generated outputs, complete navigation, and `AGENTS.md` files that fit within the context loader's per-file and chain limits. The accepted ADR established these principles and they are now implemented in scripts, tests, pre-commit hooks, and CI. The current implementation has evolved from its original outline, though: the generator also excludes `bench-results/`, unmatched pages use a fallback section rather than the proposed prefix table, the results check is conditionally registered, and the size checker hard-codes the hint cap instead of reading the loader's limit. The docs generator also treats Markdown as text; it does not perform MyST, front-matter, link, or Mermaid transformations.

The decision is how to keep the policy, scripts, tests, local hooks, and CI aligned while making corpus membership and limit ownership explicit. The solution should strengthen deterministic guarantees without introducing a generic plugin framework or claiming transformations that the repository does not perform.

## Decision Drivers

- Every eligible source page is represented in generated navigation, with no accidental omission or duplicate entry.
- Generated outputs are deterministic, reproducible, and checked without writing during validation.
- `AGENTS.md` stays prose-only and within explicit per-file and root-to-leaf chain limits.
- Local and CI enforcement use the same deterministic predicates; CI remains authoritative when hooks are skipped.
- Policy details have one source of truth, with automated checks for any unavoidable boundary between the loader and guard.
- Documentation tooling remains simple, diagnosable, and independent of probabilistic or LLM-based enforcement.
- The behavior of both Markdown and MyST files, and any generated or historical content, is explicit.

## Considered Options

1. **Explicit corpus and guard policy with simple deterministic generators/checks.** Define inclusion/exclusion, grouping, limits, and registered checks as an executable policy; generate outputs and test the policy behavior.
2. **Hand-curated membership and per-output generators.** Maintain page membership or separate page scans for each output.
3. **Generalized pattern-driven pipeline.** Introduce interchangeable renderer strategies, handler chains, or command objects for all generation and validation tasks.

## Decision Outcome

Chosen option: **Explicit corpus and guard policy with simple deterministic generators/checks.** Keep one authoritative enumeration for each generated corpus; curation may control ordering and grouping but must not silently decide membership. Keep generators and checks as straightforward functions unless a real need for interchangeable implementations appears.

- Define the documentation corpus explicitly as eligible Markdown under `docs/` minus named exclusions and generated outputs. The current code excludes `archive/` and `bench-results/`; retain or change those exclusions only through an explicit policy decision and corresponding tests. Curated sections order/group eligible pages; every unmatched eligible page must still land in a documented fallback section.
- Make the policy for `.md` and `.myst.md` files explicit. The current enumeration includes Markdown-like files, including both ADR 0002 forms. Either treat both as separate pages intentionally or establish an explicit canonical-page rule; do not deduplicate implicitly by title or filename similarity.
- Generate `llms.txt` and `llms-full.txt` from the same page enumeration. `--check` renders expected content, compares deterministically, reports stale paths, and never writes. Generation writes atomically. Keep generated outputs marked and do not hand-edit them.
- Keep `AGENTS.md` prose-only. Preserve the accepted limits until an explicit review changes them: root 12,100 characters, non-root hint 32,000 characters, and root-to-leaf chain 30,600 characters, measured after line-ending normalization. Check tracked files and every applicable ancestor chain, reporting the exact file/chain and sizes.
- Establish one authoritative source for each limit and verify it against the context loader. Prefer a shared importable policy; if the loader's value cannot be imported, add a deterministic drift check rather than silently hard-coding a second value. The current checker does not read the loader's hint value, so this is a concrete gap to resolve.
- Run the same generated-doc and size checks locally and in CI. Hooks are fast feedback and may be skipped; CI is the enforcement backstop. CI must fail if a required check cannot run. Keep interpreter discovery and conditional bench-results integration explicit and tested.
- Tests independently verify the corpus boundary and generated behavior: every eligible page appears as intended, each index link resolves, no page is duplicated, uncurated pages reach the fallback, exclusions are deliberate, stale files fail `--check`, writes are idempotent, caps include intermediate ancestors, and local/CI wiring invokes the checks.
- Do not promise MyST rendering, front-matter stripping, link rewriting, or Mermaid conversion as part of this decision. The current `llms` generator extracts titles/descriptions and copies Markdown text. Add a transformation only for a named consumer need, with separately specified and tested semantics.

### Pattern candidates

The [design-pattern cheat sheet](https://iretha.github.io/design-patterns/cheat-sheet) supplies candidates, not prescriptions:

- **Facade — retain narrowly.** `scripts/check_generated_docs.py` is a single orchestration entry point over registered checks. Keep it simple; this does not justify a general facade framework.
- **Template Method — candidate only if workflows genuinely vary.** Generation has an enumerate/render/check-or-write shape, but the current functions do not require an inheritance-based template framework.
- **Strategy — defer.** Sectioning and corpus rules are currently simple policy/data choices. Add interchangeable strategies only if multiple callers actually need different corpus or renderer policies.
- **Command — retain only at the CLI/process boundary.** Existing scripts and subprocess invocations already expose explicit operations. A generic command-object registry is not needed by the current checks.
- **Chain of Responsibility — reject for AGENTS ancestry.** `chain_for()` computes a parent-file chain; it does not pass a request through successive handlers. Similar terminology is not evidence of a pattern fit.

## Consequences

### Good

- Corpus membership and generated behavior become reviewable and testable rather than implicit in scattered globs or curated lists.
- The accepted deterministic guarantees remain enforceable without LLM judgment.
- A single limit policy and drift check reduce the risk that the guard and context loader disagree.
- Simple function-based tooling remains easy to run locally and in CI.

### Bad

- Explicit exclusions, corpus rules, and loader limits require deliberate updates when repository policy changes.
- Independent tests must avoid merely reusing the same implementation enumeration, or they can reproduce the same omission.
- Including both `.md` and `.myst.md` versions can create duplicate-looking entries until authors choose a canonical corpus policy.
- Adding checks for every edge case increases test and maintenance work; tests should assert user-visible guarantees rather than implementation details.

## Confirmation

- Run the generator in write mode and then `--check`; verify the second run is clean and that `--check` does not modify files.
- Test corpus membership from an independent filesystem walk against explicit exclusions; cover a synthetic uncurated page, duplicate detection, link resolution, and generated outputs.
- Test the root cap, non-root hint cap, and every root-to-leaf chain, including an over-limit intermediate ancestor; verify LF/CRLF normalization and exact diagnostics.
- Assert that local hooks and the CI job invoke the same checks, and that CI fails when a required interpreter or check is unavailable.
- Verify limits against the actual context loader and test the configured source-of-truth/drift mechanism.
- Run the documentation-hygiene tests and generated-doc checks after changing corpus policy; refresh generated outputs only through their owning generator.

## Pros and Cons of the Options

### Explicit corpus and guard policy with simple deterministic generators/checks

* Good, because one enumeration prevents independently generated outputs from disagreeing about membership.
* Good, because independent tests can prove completeness, links, fallback behavior, and staleness.
* Good, because it preserves the accepted local/CI guardrail while addressing known policy-to-code drift.
* Bad, because corpus exclusions and loader-limit synchronization must be maintained explicitly.

### Hand-curated membership and per-output generators

* Good, because a hand-edited list can control order and visibility precisely.
* Bad, because new pages can disappear from generated outputs unless every list is updated.
* Bad, because separate scans and lists can drift and undermine the one-enumeration guarantee.

### Generalized pattern-driven pipeline

* Good, because patterns can offer vocabulary if multiple genuinely interchangeable policies or workflows emerge.
* Bad, because the current implementation has no demonstrated need for a renderer strategy, handler chain, or generic command-object system.
* Bad, because added indirection would make deterministic policy harder to trace without improving the current generation/check behavior.

## More Information

- [Design-pattern reference cheat sheet](https://iretha.github.io/design-patterns/cheat-sheet)
- [Accepted ADR 0002](../ADR/0002-documentation-hygiene.md)
- [MyST companion](../ADR/0002-documentation-hygiene.myst.md)
- [ADR 0001: Bench-results hierarchy](../ADR/0001-bench-results-hierarchy.md)
- [Docs generator](../../scripts/generate_llms_txt.py)
- [AGENTS size/chain guard](../../scripts/check_agents_md_size.py)
- [Generated-doc dispatcher](../../scripts/check_generated_docs.py)
- [Hygiene tests](../../bench/tests/test_docs_hygiene.py)
- [Repository MADR template](../ADR/adr-template-full.md)

The current-state claims above were checked against the scripts, hooks, CI job, and tests. Recheck the corpus and loader policies with maintainers before adopting the draft; it is not itself an authorization to change the accepted ADR or generated outputs.
