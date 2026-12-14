# Round 4 — construction edges

**Date:** 2026-12-11
**Iteration:** 4
**Tool:** `reflex/enrich.py`

## Question

The graph can say "A calls B" for functions, but `Foo(...)` produces nothing:
the resolved definition is a `Class`, so the CALLS writer drops it. Can the same
compiler-derived join connect functions to the classes they construct?

## Method

Reuse the SCIP occurrences and AST call-site positions from the CALLS writer,
but keep the edges whose target definition is a `Class` node instead of
discarding them. Write `INSTANTIATES` with the call-site line and
`source='pyrefly-scip+ast'`.

No model involved: the class target is a definition in the index, and the call
site is an AST `Call`.

## Result

```
bench  378 edges
api     45 edges
total  423 edges
```

Most-constructed classes:

```
InvalidGold 41 · StageReport 28 · RankedResult 22 · ConsumerError 22 · CodeSpan 19
```

111 of 180 classes now have construction edges; 69 have none — protocols, ABCs,
and fixtures that are never instantiated in-repo.

## Verification

Deterministic by construction: the edge exists only when (a) the call site is an
AST `Call`, and (b) the SCIP target resolves to a definition that is a `Class`
node in the same repository. There is no name guessing, so the LLM audit is not
required for this kind.

## Why it matters

- Classes are no longer terminal nodes; the graph can answer "what constructs
  `StageReport`" and "what does this function build".
- `CALLS_EXTERNAL` previously carried constructor evidence as
  `builtins.__new__`; `INSTANTIATES` says the same thing in the right shape,
  for in-repo classes.
- It gives a structural base for a future `# Constructs:` context field, which
  would be gated like `# Purpose:`.

## Known gap

`INHERITS` does not exist in this graph at all. Class hierarchy is therefore
missing even though SCIP carries it; that is the next structural round.

## Cost

Zero API spend; SCIP index already generated.
