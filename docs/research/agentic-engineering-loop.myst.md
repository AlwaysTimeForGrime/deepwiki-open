---
title: "Agentic Engineering Loop"
description: "A contract-first cycle for turning agent proposals into evidence-backed engineering changes."
keywords:
  - agents
  - contracts
  - evidence
  - deterministic-checks
  - engineering-workflow
---
(agentic-engineering-loop)=

# Agentic engineering loop

**Status:** Stale — content may be outdated; verify details before relying on them.

This repository treats agentic engineering as an iterative evidence process, not as a sequence of successful-looking tool calls. Agents can propose hypotheses and changes; explicit contracts define acceptance; executable evidence tests the proposed change against those contracts; counterexamples refine the implementation or the contract.

```mermaid
flowchart TD
    P[Agent proposes a change] --> C[Contract states observable acceptance]
    C --> E[Evidence exercises the contract]
    E --> G{Pass?}
    G -->|Yes| V[Change meets the contract]
    G -->|No, counterexample| R[Counterexample exposes a gap]
    R --> I[Refine implementation or contract]
    I --> P
```

## Responsibilities in the loop

### Proposal

An agent may explore the repository, form a hypothesis, draft code or documentation, and run tools. A tool call or a self-reported success is not evidence that the intended behavior holds. The proposal should identify the consumer-visible claim and the failure mode it is meant to address.

### Contract

A contract turns that claim into a reviewable acceptance condition: the input or state under test, the required result, and a reproducible pass/fail rule. Contracts can be tests, type checks, generated-file comparisons, link checks, repository policy, or a human decision for qualities that are not mechanically observable.

Prefer contracts that test behavior and named edge cases over checks that merely recognize implementation details. Keep diagnostics actionable and the predicate stable. Do not make an LLM the authoritative CI judge for a rule that can be stated as a deterministic condition.

### Evidence

Evidence is the observed result of exercising the contract against the proposed change. Examples include focused test output, a successful build, a generated-artifact freshness check, or a required PR validation. Record the command and result; distinguish a local check from a CI result and a read-only inspection from an external mutation.

A failure is useful evidence. It may show that the implementation violates the intended contract, that the contract omits a relevant case, or that the check does not run against the source set the contributor intended. Do not hide the failure by suppressing errors or weakening scope without a reasoned contract change.

### Refinement

A counterexample can require an implementation correction, a better-specified contract, or both. Refine the smallest boundary that explains the evidence, preserve the original user intent, and rerun the affected checks. A contract change is itself an engineering decision; state why it better captures the intended invariant rather than merely making the current patch pass.

## How repository systems support the loop

### Moonrepo: runnable contracts, not a correctness oracle

Moonrepo provides a task graph, dependencies, inputs, and shared task names for local and CI workflows. It makes checks easier to invoke consistently; it does not make a task meaningful by itself. A task is useful evidence only when its command has a clear, reproducible acceptance result and the relevant CI path runs it.

For example, `moon run root:docs` groups the documentation contracts, while `moon run docs:generate-llms` is an explicit generation step. Generation and verification remain separate so a check cannot silently repair the artifact it is supposed to judge. The task graph is the execution structure; the underlying check defines the contract.

### MyST: structured documents that can carry semantic contracts

MyST provides structured constructs such as front matter, directives, roles, anchors, and resolvable references that a compiler can expose through an AST. This enables deterministic checks over document identity, link targets, metadata, and generated views without relying solely on fragile text matching.

Markdown is not inherently unparseable: Markdown parsers can also produce ASTs. The useful distinction is whether the chosen syntax and compiler preserve the semantic structures a contract needs. A `.myst.md` extension alone does not guarantee correctness; parser behavior, explicit semantics, and deterministic validation do.

### Azure DevOps MCP: bounded access to an external system

An MCP connection gives an agent a tool interface to external system state and operations. Tool availability is capability, not blanket authorization. Keep credentials scoped to the needed domain, separate read operations from writes, and require a specific bounded request before an external mutation. The repository's [Azure DevOps MCP guide](../azure-devops/azure-devops-mcp.myst.md) records the current tool and credential boundary.

External writes, source changes, commits, and PR merges are distinct actions. Evidence from one does not imply authorization for the others.

### CI: an independent execution of the contract

Local checks provide fast feedback; PR validation checks the submitted source tree under the repository's CI environment. A green result is evidence for the contracts that ran, not a claim that every possible property is correct. Branch policy makes those checks part of the merge boundary rather than relying on an agent's final summary.

## Source-set integrity for generated documentation

The generator excludes `docs/archive/**` and `docs/scratchpad/**` from the published corpus. Other untracked or unrelated Markdown files under included `docs/` paths can still be absent from the commit and CI checkout; if generated output includes them, CI sees different inputs and reports the artifact as stale.

Generate from the intended source set, include the authored sources and their generated outputs together, and use a clean committed-tree check when unrelated documentation is present. See the [agent workflow](../workflow/agent-workflow.myst.md) and [documentation-hygiene ADR](../ADR/0002-documentation-hygiene.myst.md) for the operational commands and freshness contract.

## Related guidance

- [Research philosophy](../../README.md#the-core-idea)
- [Agent workflow](../workflow/agent-workflow.myst.md)
- [Documentation compiler/AST plan](documentation-compiler-spike-plan.myst.md)
- [Documentation-hygiene ADR](../ADR/0002-documentation-hygiene.myst.md)
- [Azure DevOps MCP integration](../azure-devops/azure-devops-mcp.myst.md)
- [Azure DevOps pilot baseline](agentic-loop-baseline.myst.md)
