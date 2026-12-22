# Pinned Reflex comparison workload

This workload pins the semantic SCIP payload, explicit source manifest, saved LSP script, and normalized Relate baseline for `../reflex_pilot_local`. The SCIP `project_root` URI is the literal placeholder `file:///PINNED_ROOT`; tests rebind only that checkout-specific URI. The baseline is stored as root-independent normalized JSON rather than a raw `.rl` database because graph rows embed absolute checkout paths.
