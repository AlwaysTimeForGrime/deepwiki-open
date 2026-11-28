# Frozen ADR-002 holdout cases

These four cases were selected before running the existing tests against them. Each models a distinct documented contract not directly tested by the original nine-mutation set. Mutations happen only in temporary copies; generated docs are regenerated after generator changes so the test suite cannot pass merely because outputs are stale.

1. **`archive_pages_reincluded`** — Remove the generator's exclusion for `docs/archive/**`, then regenerate both catalogs. The documented contract says archived documents are excluded. Existing tests derive expected pages from the same enumerator, so this checks whether they independently protect that policy.
2. **`full_reference_body_omitted`** — Keep source markers in `llms-full.txt` but omit each page's body, then regenerate. The full-reference contract requires content, not merely markers.
3. **`pull_request_trigger_removed`** — Remove the documentation workflow's pull-request trigger while preserving its guard commands. The existing wiring test checks commands, not whether the workflow runs on PRs.
4. **`deep_agents_chain_skips_intermediate`** — Make the checker skip an intermediate ancestor only for chains three levels deep; construct a root/docs/docs-bench-results chain whose members each satisfy individual limits but whose full sum exceeds the chain cap. Regenerate catalogs after changing docs/AGENTS.md so stale output cannot cause a false catch. The existing synthetic test checks only a two-level chain.

This set is frozen for the initial measurement. Any later test changes make these cases development data; a different untouched set would be needed for a generalization claim.
