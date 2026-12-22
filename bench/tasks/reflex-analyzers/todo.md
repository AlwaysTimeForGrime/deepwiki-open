# Reflex analyzer and workspace acceptance checklist

The [interface plan](plan.md) defines the boundaries and evidence contracts. Treeloom adds optional graph evidence, and OCG is evaluated as a Cypher workspace.

## 1. Establish the comparison inputs

**Depends on:** the existing Reflex build, revision stamp, and publisher.

- [ ] Define one Python fixture and one pinned repository workload with an explicit file manifest, SCIP index, saved LSP inputs, and base graph.
- [ ] Establish canonical equality for graph and query results. Preserve source positions, engine-independent identities, parallel relationships, and evidence provenance. Record the sequential Relate baseline and separate workspace and publication timings.

**Verification:** Rebuild the reference twice from matching inputs and compare both normalized content and reported coverage.

## 2. Deliver Treeloom evidence

**Depends on:** task 1 and the shared evidence contracts. Can run alongside task 3.

- [ ] Capture and replay Treeloom's CPG for the exact fixture file set. Expose call candidates, branch relations, and def-use claims with source anchors and coverage diagnostics.
- [ ] Bind evidence to a matching revision, preserve ambiguous and unresolved endpoints, and prove that applying the artifact twice preserves the same output.
- [ ] Verify that base call facts are unchanged and that a query can explain a branch or local definition/use using Treeloom evidence. Report the added facts and projection cost.

**Verification:** Include multiline and multibyte spans, duplicate names, and a partially analyzable input. Compare a live capture with saved-artifact replay.

## 3. Evaluate OCG read queries

**Depends on:** task 1. Can run alongside task 2.

- [ ] Create a fresh OCG workspace and load the same graph used by Relate. Preserve the properties and edge multiplicity needed by the comparison queries.
- [ ] Compare caller/reference lookups, containment, inheritance traversals, and verifier reads. Record which query families pass and which need more investigation.
- [ ] Report seed, query, and snapshot times and peak memory. Exclude engine-generated IDs from comparison.

**Verification:** Compare canonical row sets and duplicate counts against Relate for the exact queries and parameters. Confirm that testing OCG leaves the reference snapshot intact.

## 4. Evaluate one OCG write segment

**Depends on:** task 3.

- [ ] Select a bounded segment with a measurable Cypher cost whose actual query family passes OCG conformance.
- [ ] Publish the same verified graph through the Relate writer on both engine paths. Exercise publish prevention on a workspace error.
- [ ] Measure end-to-end time, including import and export costs, before choosing whether to extend OCG to further segments.

**Release checkpoint:** Treeloom has demonstrated a queryable evidence gain. OCG has either demonstrated semantic parity for its selected segment or produced a precise capability report that explains why the segment stays on Relate. Verify that the base build still runs with Treeloom disabled and the Relate workspace selected.
