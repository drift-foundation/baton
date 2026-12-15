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

Job detail quotes the recorded exception message. A Baton adapter refusal carries
its class, message and, when the adapter identified one, a fixed reason code.
Other exceptions carry their class name and library or provider message. Text is
one line, with controls removed, capped at 2048 UTF-8 bytes. Class names are
bounded to 128 bytes. The manager rechecks the wire shape, allowed reason codes,
text bounds and masking before retaining the diagnostic. Old records without a
reason code still render.

Both diagnostic files mask Authorization and Bearer values, sk-style keys,
JWTs, PEM keys, password, passwd, secret, token and api_key assignments, and
credentials in URLs. Ordinary paths and filenames can be useful and are visible.
The manager lists the logical names of this attempt’s credential mounts in
`.fault-slots.json` in the read-only command directory before launch.
On a fault the worker reads only those named slots, in memory, and masks exact
values of eight or more characters. For JSON it uses each string leaf. Missing
or unreadable slots are skipped silently and the fault is still recorded.
The manager independently checks all durable evidence against its credential
registry. Reported messages are quoted data, not instructions to the operator.

## Operator traceback

Before publishing the terminal, the worker also writes the exception and its
chained traceback to the attempt's existing `worker.stderr` log. Use
`baton-v12-stack attempt logs … read --stream worker.stderr` with host file permissions
for that log. It may contain sensitive operands. Each entry names the attempt,
operation and fault code at both ends. The 64 KiB limit includes framing and an
explicit truncation marker when needed. A logging failure leaves the fault intact.

The public surfaces carry the exception class, bounded message and an optional
adapter-assigned reason code. For example, `entry-not-ancestor` identifies a private line rewritten past
the admitted entry (`line-head-moved` remains readable on older attempts), and `invalid-provider-response` identifies
a refused response. Job detail labels each message as a Baton refusal or a
provider/library message and shows the code when available. The traceback
stays in the operator log.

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
