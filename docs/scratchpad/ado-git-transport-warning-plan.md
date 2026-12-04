---
status: "Completed"
date: "2026-12-04"
scope: "ADO helper Git transport documentation"
---

# Plan: Explain the Git HTTP transport warning

## Observed friction

PR #16's ship output repeated Git Credential Manager's warning that the remote uses unencrypted HTTP. `origin` is configured as `http://192.168.1.5:8085/...`, while the helper's ADO REST calls use HTTPS on port 8445. The current guide explains REST TLS but not the separate Git transport, so the warning can look inconsistent or like harmless LAN noise.

## Decision

Keep the warning visible; do not suppress it or change credential settings. Clarify that REST TLS does not protect `git push`, explain why the warning appears with the current LAN HTTP remote, and recommend a server-supported HTTPS Git endpoint with a trusted certificate if available. Do not change remote URLs or server configuration in this documentation task.

## Scope

- Update the ADO workflow guide near its credential/transport notes.
- Regenerate LLM indexes and run `moon run root:docs`.
- No remote changes, credentials, server settings, or code changes.

## Execution steps

1. State that `ship` pushes through `origin`, separately from the HTTPS REST helper.
2. Explain the HTTP warning and that the REST certificate does not secure Git transport.
3. Preserve the warning; recommend trusted HTTPS instead of suppression.
4. Regenerate indexes and validate the docs contract.

## Acceptance criteria

- Users can distinguish the REST TLS connection from the Git push transport.
- The warning is neither hidden nor incorrectly dismissed because the endpoint is on a LAN.
- No remote, credential, or server configuration changes occur.
- Generated docs and documentation checks pass.

## Execution record

Completed. The ADO guide now distinguishes HTTPS REST from the HTTP Git push endpoint and explains why the warning remains visible. No remote, credential, or server settings changed.

Verification: LLM indexes regenerated; `moon run root:docs` passed with 19 hygiene tests and 17 existing `langsmith` deprecation warnings.
