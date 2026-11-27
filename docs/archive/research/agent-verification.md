# Agent verification: source-first answers

## Why this matters

Language models often answer implementation-specific questions from learned abstractions instead of inspecting the referenced resource. This happens even when the model can recognize the correct answer after being challenged, and across providers. The knowledge cutoff is only part of the problem; the larger issue is that tool use is treated as optional while fluent completion is treated as sufficient.

A recent Graphiti comparison exposed the pattern. The first answer drew a categorical distinction between LLM-generated chunk context and Graphiti from memory. It had not inspected Graphiti's implementation and narrowed "chunk context" to text prepended directly to a vectorized chunk. After the user challenged it, source inspection showed that Graphiti also performs LLM-generated summarization over episode content; when chunks are ingested as episodes, those summaries can function as chunk-level context even though they are stored on graph entities rather than as vectorized chunk prefixes.

The failure was not just a missing nuance. The answer asserted implementation details without verifying the named system.

## Operating rule

Treat answers about named external systems, papers, repositories, libraries, APIs, and current model capabilities as **unverified until the primary source has been inspected**.

If the source has not been inspected, the agent must either:

- retrieve and inspect it before making a categorical claim; or
- state clearly that the answer is based on memory and may be wrong.

The agent must not silently invent a narrow definition to resolve an ambiguous term. It should ask what the user means or compare the possible interpretations explicitly.

## Source-first workflow

1. Identify the named resource and the exact claim being checked.
2. Prefer the primary paper, repository, source file, or official documentation.
3. Inspect the relevant implementation or passage before asserting the distinction.
4. Separate observed facts from interpretation.
5. Give the source location or describe exactly what was inspected.
6. If retrieval fails, report the verification gap rather than filling it from memory.

## Verification boundary

This rule is not a requirement to browse for every response. It applies when the answer depends on facts that are implementation-specific, current, niche, or disputed. General reasoning and clearly labelled hypotheses do not need forced retrieval.

The goal is not to make agents slow or bureaucratic. The goal is to prevent a fluent, remembered abstraction from being presented as verified fact.
