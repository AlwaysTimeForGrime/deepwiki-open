# Pyrefly memory-leak patch notes

Devin:
Server's been idle-stable at 594 MB WS / 825 MB PM — no drift at all. Combined with 7.6 GB free system-wide, that's about as clean a result as this gets.

Final state: patches in C:\\Projects\\pyrefly (uncommitted, git diff ready), release binary running in the extension, research doc updated. Whenever you want to upstream it — issue draft is already in the doc, and the three patches split cleanly into separate PRs.

Clinks:
now, do you mind telling me, if this was just an unfortunate code path being exercised in pyrefly? due to my configuration? or was this a nuisance everyone felt?

Devin:
Mostly a real upstream bug — but your configuration determined how hard it hit you. Honest breakdown:

Universal (would affect anyone):

modified = true unconditionally for pythonPath is just wrong upstream code — it should have been set_if_changed like its siblings. Any client that sends pythonPath in a configuration response gets a forced invalidation.
The ArcId pointer-identity comparison in invalidate_config is also a genuine upstream flaw — config reloads always look "changed" even when value-identical.
Your-specific amplifier:

The frequency of DidChangeConfiguration events came from python-envs' onDidChangeInterpreter firing on editor focus changes — that's an artifact of your extension stack (Python Environments + Pyrefly's overridePythonPath middleware). Users without python-envs, or with a stable interpreter, would see these events rarely or never.
The cost per event scaled with your setup: 4 roots × search-path/site-package-path configs × ~400-package site-packages trees meant each spurious invalidation rebuilt a huge loader cache. A single small project would churn too, just cheaply enough not to notice.
Evidence it's not just you: upstream #2452 described a near-identical setup and was only partially fixed (loader GC, not module eviction); #2970 is an open 100 GB report. Others hit variants of this — but probably fewer people run python-envs + multi-root + heavy deps simultaneously, which is why it presented as your problem rather than a flood of reports.

So: the code path was always broken; your environment was the one exercising it relentlessly. That's also why the fix is upstreamable — the trigger and amplifier are real bugs regardless of who trips them.

Existing issues covering adjacent/umbrella symptoms:

- #2970 — "VS Code Extension uses 100GB of memory" (open) — likely the same umbrella
- #5385 — "Memory consumption in Pylance integration" (open) — explicitly notes "memory is never clawed back," matches the retention side
- #2637 — "Garbage collection for orphaned/downgraded module data in LSP" (open) — this is exactly our residual state.modules insert-only issue, filed as a feature request
- #4209 — "Severe CPU usage caused by repeated file-watcher re-registration" (open) — adjacent churn, different mechanism
- #2452 — closed; the loaders GC fix (f811110) that addressed only part of the mechanism
- #4300 — closed refactor that unified invalidate/invalidate_config_and_validate_in_memory

NOT covered — the specific bugs we found appear unreported:

Unconditional modified = true for pythonPath/search_path/lsp_analysis_config in apply_client_configuration
ArcId pointer-identity comparison making every config reload look changed in invalidate_config
indexed_configs strong-ref retention of every config ArcId
The record_body_scope debug_assert crash under -j 4
So the honest answer: the symptom (memory growth) has open issues, and the module-retention half has #2637 — but nobody has filed the trigger/amplifier bugs, which are the ones your patches actually fix. That makes your issue/PR genuinely valuable: it converts a vague "memory grows" report into a specific, reproducible mechanism with a verified fix. The writeup in pyrefly-memleak-report.myst.md is basically issue-ready as-is.
