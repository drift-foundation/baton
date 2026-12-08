# Admission drain operations

Admission, execution stop and worker closure are independent durable controls.
All mutating commands authenticate the installed host owner. Retain each
operation ID and its operands before dispatch; retry the same ID after a lost
reply. These examples describe operator actions, not actions performed by tests.

```sh
baton-v12-stack manager drain-admissions --instance /instance/instance.json --operation-id maintenance-drain --reason maintenance
baton-v12-stack manager drain-status --instance /instance/instance.json
baton-v12-stack manager prepare-stop --instance /instance/instance.json --operation-id maintenance-stop --reason maintenance
```

A committed drain receipt acknowledges the first-dispatch fence immediately.
New valid submissions still complete and return their durable Job IDs; the
created Jobs stay QUEUED with zero attempts until resume, while already
underway Jobs continue. A prepare-stop
reply with `state: accepted` is only a retained request: the serving manager must
install its stop epoch under instance ownership before stop is acknowledged.
`drain-status` exposes pending stop requests, the committed fence and the separate
safe-to-stop answer. Unknown runtime, dispatch or context evidence blocks safety.
A read-only safety answer is an observation, never reusable shutdown authority.

After observing an open stop epoch, select lossless stop separately:

```sh
baton-v12-stack manager lossless-stop --instance /instance/instance.json --operation-id maintenance-lossless --epoch 1
```

This operation revalidates runtime, preparation, context and journal evidence
under instance ownership. Unsafe or changing evidence refuses before any effect.
While the manager serves, an accepted request is answered between sweeps; success
ends its serving loop and releases ownership. Read `lossless_stop_history` and
`lossless_stop_answers` in drain-status for the result. A refused asynchronous
request requires a new operation ID after its blockers are resolved. A successful
receipt binds the epoch, actor, observation time and both store revisions. Exact
replay returns that historical event; later resume or work makes its observation
stale. This command never kills or cancels runtimes.

`stack stop` remains supervisor control. Its exit status resolves only the
supervisor records it owns, and its runtime-boundary report describes what is
unresolved. It neither creates a stop fence nor produces a lossless receipt.

```sh
baton-v12-stack manager resume-execution --instance /instance/instance.json --operation-id maintenance-execute --epoch 1
baton-v12-stack manager resume-admissions --instance /instance/instance.json --operation-id maintenance-admit --epoch 1
baton-v12-stack manager close-worker worker-id --instance /instance/instance.json --operation-id worker-close --reason maintenance
baton-v12-stack manager reopen-worker worker-id --instance /instance/instance.json --operation-id worker-open
baton-v12-stack manager retire-worker worker-id --instance /instance/instance.json --operation-id worker-retire
```

Execution resume also hands off to the serving owner when its instance guard is
held; an accepted response is not a completed resume. Pending requests and
refusal answers remain visible in drain-status. Unknown dispatch effects are
reconciled only from positive runtime cessation and released resource evidence.

Use observed epochs, not the example number. Neither resume opens the other
fence. Closure prevents first assignments but retains sticky bindings. Retirement
requires reconciled cessation and no outstanding binding; it removes no storage.
Pool activation refuses omitted or incompatible bound workers. Explicit image
mappings must cover each affected stage while preserving worker identity and
immutable allocation profiles; mappings are not context compatibility evidence.

Ordinary creation, document submission and MANUAL creation retain client UUIDs,
explicit registered project selections and exact source pins. Documents retain
their original schemas and member IDs. MANUAL phases require durable selection
and admitted container lineage, not another Job admission permit. Independent
recovery successors retain their existing decision/reservation IDs and require an
explicit project and source pin when the original Job is unbound. On a bound
root, optional operands assert equality. A previously reserved unpermitted
request can receive a write-once association companion; its frozen reservation
is never rewritten. Explicit alternate Work selection is preserved: a new
selected Work commits project-bound with its permit, while a historical unbound
Work remains unbound. Validated review/publication continuations use root lineage.

For a same-instance switch, `drain-status --target-file target.json` evaluates an
explicit target against original Authority, Job and control stores, pool bindings
and retained context profiles. Missing or incompatible evidence blocks readiness.
Cross-instance transfer is not implemented. Context reuse after restart still
requires the context owner's exact generation and profile qualification; a missing
save holds execution instead of silently starting a fresh session.

## Bounded authoring supervisor

New submissions through `tools.authoring_baseline` require an `admission` object
inside the packet's `submission` object. Supply `request_id` (a client-generated
UUIDv4 retained with the packet), `project_uuid`, `source_commit` (exact commit),
`root` (installed instance selector), `route` and `request_file` (an absolute
durable path outside the source tree). The supervisor retains these operands
and the normalized submission in that file before calling the installed owner
intake. It authenticates and checks store/instance correspondence through the
same adapter as the submit command; packet fields do not grant authority.

An admission held by an eligibility hold (for example a serving manager owning
the instance guard) remains queued under that request ID and starts no
supervision. Drain holds no admission: the submission completes with its Job ID
and only first dispatch waits for resume.
Resume the original request through the serving manager; never replace its UUID
or source pin. Packets without `admission` can replay an already admitted
submission but cannot create a new unassociated Job.

## Forward-only format conversion

The current formats are Authority 9 and Job store 18. Existing-format conversion
is explicit and stopped; ordinary store opening never migrates data. Preserve the
old engine's settled status, stores, sidecars and conversion evidence.

Run this sequence as the instance service owner. Stop the old stack and all
external API writers, then obtain the old build's complete settled status.
Use the new build for conversion, in Authority-then-Job-store order:

```sh
/instance/distro/baton-v12-stack stop --instance /instance/instance.json
/instance/distro/baton-v12-stack status --instance /instance/instance.json --json --archive all > /evidence/settled-status.json
/new-build/baton-v12-stack authority-store --instance /instance/instance.json convert --settled-status /evidence/settled-status.json
/new-build/baton-v12-stack authority-store --instance /instance/instance.json verify
/new-build/baton-v12-stack authority-store --instance /instance/instance.json cutover
/new-build/baton-v12-stack job-store --instance /instance/instance.json convert --settled-status /evidence/settled-status.json
/new-build/baton-v12-stack job-store --instance /instance/instance.json verify
/new-build/baton-v12-stack job-store --instance /instance/instance.json cutover
/new-build/baton-v12-stack upgrade-runtime --instance /instance/instance.json --distro /new-build
/instance/distro/baton-v12-stack start --instance /instance/instance.json
```

Proceed only when each command succeeds. The 17-to-18 converter copies and
verifies historical rows and rowids, derives historical MANUAL lineage only
from committed create receipts, preserves access metadata and uses verified
atomic cutover. It retains the source as schema 17. The prior 16-to-17 converter
is retained in `python/release-records/job-store-conversion-16-17.py`; it is not
a runtime fallback.

Authority conversion carries production schema 7 to 9. Stop the old stack and
all external API writers first; retain its complete settled status for the Job
conversion. The commands hold the stack admission lock and a SQLite writer
reservation, refuse live/unknown supervisor ownership and nonempty journals,
and bind the explicit selector and Authority UUID. The old build’s complete
settled status must postdate the last Authority write and show no unresolved
runtime or preparation; its exact bytes remain bound through cutover. Conversion records and the
original `authority.sqlite3.schema-7` remain beside the store. Each step can be
repeated after interruption; changed source, access or converted bytes refuse.
Verify checks every historical row and rowid, current schema, integrity and the
new Authority reader. Cutover atomically replaces the store only after verification.
The retained original is evidence, not a downgrade path. No execution-account
privilege is added. After Authority cutover, run Job-store 17-to-18 convert,
verify and cutover with the retained old-build status, then upgrade-runtime and
start. Never start between the two conversions.

The packet composer accepts these same fields as `compose.admission` in its
owner selections (including installed `next_run` slot selections). It copies
the original identity into the packet and requires `source_commit` to equal
the packet base. It does not derive a project or mint a replacement UUID.
