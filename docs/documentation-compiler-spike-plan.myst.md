---
title: "Documentation Compiler/AST Spike Plan"
description: "Proposed experiment to evaluate deterministic documentation tooling alongside the decided MyST migration for active docs."
keywords:
  - "documentation"
  - "compiler"
  - "ast"
  - "spike"
  - "plan"
---
(documentation-compiler-spike-plan)=
# Documentation Compiler/AST Spike Plan

```{note} Status
The MyST migration is decided for authored documentation under `docs/` except `docs/archive/` and `docs/scratchpad/`; it is not yet complete. This plan evaluates compiler-backed tooling and does not reopen that migration decision.
```

(documentation-compiler-spike-plan-objective)=
## Objective

Determine whether a compiler-backed AST materially improves deterministic documentation checks and human/agent publishing. Choose an authoring format only after testing the semantic requirements against the real corpus.

(documentation-compiler-spike-plan-constraints-and-current-evidence)=
## Constraints and current evidence

- ADR-0002 governs the experiment: one authoritative document enumeration, deterministic generation and checks, bidirectional link/index validation, and identical local/CI enforcement.
- Use that existing enumeration for the included docs corpus; exclude `docs/archive/**` and `docs/scratchpad/**`. Do not create a second hand-maintained page list.
- Keep agent-router `AGENTS.md` files in plain Markdown unless their consumer is proven to support another format.
- The API environment has Markdown-It, MyST, Docutils, Sphinx, and related tools. Markdown-It produced AST tokens for a sample, and `myst-docutils-xml` compiled ADR-0002 successfully. These are availability/smoke results, not evidence of corpus-wide suitability.
- The installed environment contains many unrelated API dependencies; test the documentation toolchain, not every installed package.

(documentation-compiler-spike-plan-language-neutral-semantic-requirements)=
## Language-neutral semantic requirements

Before comparing syntax, define the minimum information the compiler must preserve:

- Stable document identity, canonical source path, and parent/child hierarchy.
- Headings and the block structures actually present in the corpus (paragraphs, lists, tables, code blocks).
- Local links, references, and anchors, including resolution targets.
- Source locations and actionable, deterministic diagnostics.
- Directives, roles, metadata/front matter, citations, and includes only where corpus inventory shows they are used.
- Explicitly tagged generated/reference nodes so they cannot be confused with hand-authored intent.
- A deterministic normalized representation suitable for generating human and agent projections.

Do not require parser-specific node names or stable identities for every AST node unless an experiment demonstrates that need.

(documentation-compiler-spike-plan-spike-stages)=
## Spike stages

1. **Inventory actual syntax.** Enumerate the active docs corpus through the ADR-0002 source of truth. Record document types and constructs used, with representative source locations. This inventory defines the compatibility suite.
2. **Build the contract fixtures.** Select real pages that cover the inventoried constructs. Add negative controls for a broken link, missing anchor, duplicate page identity, and malformed or unsupported syntax. Keep fixtures small and reviewable.
3. **Compare parser/compiler adapters.** Use Markdown-It as a Markdown AST baseline and MyST/Docutils as the leading compiler candidate; add Sphinx when site-level references/extensions are required. Test RST/Docutils only if the inventory makes RST a real candidate. Treat formatters and conversion wrappers as separate tools, not proof of compiler support.
4. **Prototype one end-to-end slice.** For a narrow area such as `docs/ADR`, implement `source → AST → resolved semantic graph → human index + agent view`. Generate both projections from the same page identities; start with navigation/links before adding summaries.
5. **Test synthesis separately.** If useful, provide an LLM verified leaf summaries and dependency edges to draft connective explanation. Code validates source references and structural invariants; a human reviews entailment, completeness, and design intent. An LLM is never the CI judge.

(documentation-compiler-spike-plan-deterministic-acceptance-criteria)=
## Deterministic acceptance criteria

- Every included page parses/builds; unsupported syntax is reported rather than silently discarded.
- Clean fixtures pass. Each seeded defect fails for the expected reason and points to its source location.
- Page identities are unique; every required local link/anchor resolves; no source page is missing, duplicated, or orphaned from generated indexes.
- Repeated compilation and projection produce byte-identical normalized output; generated artifacts match the checked-in result.
- `scripts/check_agents_md_size.py` and `scripts/check_generated_docs.py --strict` pass through the same local and CI path. The strict generated-doc check must have an importable `deepwiki_bench` environment; a skipped bench-results check is not a full pass.
- Record tool versions from `uv.lock`; exercise the CI Python version and a second platform if executable/path behavior differs.

(documentation-compiler-spike-plan-decision-gate-and-deliverables)=
## Decision gate and deliverables

Deliver a corpus feature inventory, fixture set, parser comparison, one end-to-end prototype, and a go/no-go recommendation. Adopt a parser only if it preserves the required semantics, provides useful source diagnostics, and improves checks or projections enough to justify its operational cost. The MyST migration of authored docs outside `docs/archive/` and `docs/scratchpad/` is a separate decided effort and must be completed; this spike neither claims it is complete nor blocks it.
```
