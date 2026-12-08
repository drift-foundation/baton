# Fault detail before completion publication

The worker catches `WorkerFault`, typed adapter refusals and unexpected exceptions
at the normal exchange operation boundary, including failures after the provider
returns but before `output.json` publication. Before recording the unchanged
faulted terminal, it atomically writes optional `fault-detail.json` under
`baton.worker-exchange.fault-detail/1`. The diagnostic binds session, attempt,
sequence, command digest, operation and operation ID. It supplies the original
fault code, an allowlisted exception type and bounded redacted detail.

Terminal `/2`, its adapter failure vocabulary and completion semantics are
unchanged. The sidecar is not a completion manifest, result, acceptance or proof
of cessation. A diagnostic write failure preserves the original fault; an absent
record remains unknown. Historical attempts are never assigned a guessed cause.

The manager validates the entire binding against its command and faulted operation.
Malformed, linked, oversized, secret-bearing or mismatched diagnostics are ignored
without suppressing a valid terminal fault. The existing pre-cleanup terminal
retention operation keeps validated detail in its first-write-wins durable record.
Attempt diagnostics exposes it as `worker_fault`, separate from the existing
cessation `cause`. Job detail and the TUI show the same recorded words, including
after the exchange is removed; the TUI wraps them on the selected phase.

## Redaction and limits

The capture reads only the base exception's first argument, without invoking
custom `str`, `repr`, properties or chained exceptions. It examines at most 4096
characters/80 whitespace tokens and emits at most 512 ASCII characters. Quoted
and structured values, credential clauses and URLs are redacted before a positive
allowlist of diagnostic words is applied. Other operands, paths and arbitrary
text become `[redacted]`. Unknown exception class names become the base category
`Exception`; arbitrary class names are not public data. No traceback, environment,
credential file or provider transcript is copied. The host validates the safe
vocabulary again and applies its registered-secret guard.

This deliberately sacrifices message fidelity. It is not a general detector
that promises to retain arbitrary exception prose safely. Types, original fault
codes, operation binding and allowed diagnostic words are the retained evidence.
The small standard-library-only contract is mirrored byte-for-byte in worker and
manager packages; a regression compares them. Worker recipes install it explicitly.

## Focused verification

From any directory run `sh /path/to/tree/v12/python/verify-pre-manifest-fault.sh`.
It uses worker Python and installed dependencies, needs no daemon, network or live
provider, and uses `/scratch` when available. Set
`BATON_PRE_MANIFEST_FAULT_SUMMARY=/absolute/path/gate.summary.json` to retain the
accounted ledger and before/after source identities alongside the captured log.
It refuses skips, errors, unaccounted tests and source drift.

The gate selects existing registered classes/methods in `manager-pure` and
`tools-pure`: real exchange operation faults, original terminal compatibility,
redaction and hostile diagnostics, first-write retention and restart, packaged
worker imports, composed settlement and manager diagnostics, and shared Job/TUI
detail. The composed fixture runs the normal Claude adapter with a deterministic
provider process, writes `response.json`, then injects typed/unexpected failures
at completion publication. The actual settlement tears down the simulated exact
runtime and its exchange; the control store retains the cause. This is deterministic
evidence, not live provider/image qualification. Existing installations need the
matching rebuilt manager and worker images; no deployment is performed here.
