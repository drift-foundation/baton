# Admission drain operations

Admission, execution stop and worker closure are independent durable controls.
All mutating commands authenticate the installed host owner. Retain each
operation ID and its operands before dispatch; retry the same ID after a lost
reply. These examples describe operator actions, not actions performed by tests.

```sh
baton-v12-stack scheduler drain --instance /instance/instance.json --request-id maintenance-drain --reason maintenance
baton-v12-stack scheduler drain-status --instance /instance/instance.json
baton-v12-stack instance prepare-stop --instance /instance/instance.json --request-id maintenance-stop --reason maintenance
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
baton-v12-stack instance lossless-stop --instance /instance/instance.json --request-id maintenance-lossless --epoch 1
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
baton-v12-stack instance resume-execution --instance /instance/instance.json --request-id maintenance-execute --epoch 1
baton-v12-stack scheduler resume --instance /instance/instance.json --request-id maintenance-admit --epoch 1
baton-v12-stack pool close-worker worker-id --instance /instance/instance.json --request-id worker-close --reason maintenance
baton-v12-stack pool reopen-worker worker-id --instance /instance/instance.json --request-id worker-open
baton-v12-stack pool retire-worker worker-id --instance /instance/instance.json --request-id worker-retire
baton-v12-stack pool lock worker-id --instance /instance/instance.json --reason "provider outage" --request-id worker-lock
baton-v12-stack pool lock --account claude-team --instance /instance/instance.json --reason "weekly limit" --request-id account-lock
baton-v12-stack pool unlock --account claude-team --instance /instance/instance.json --request-id account-unlock
baton-v12-stack pool unlock worker-id --instance /instance/instance.json --request-id worker-unlock
```

A lock (DESIGN SCH-6a, Job 02Y) is for an exhausted subscription or a provider
outage. It stops new admissions to the worker, bound roles included, and leaves
running attempts to finish; the lock receipt names each live stage with the
`run settle-attempt` and `run reassign-worker` commands that move it off.
`--account` locks every worker of this instance that delivers the account,
across all its teams and projects and including workers added later; unlocking
the account keeps a worker's own lock. A Run that only locked workers could
take shows DECISION with the unlock command. Status, `pool check` and the TUI
workers page show LOCKED with the reason, time and owner. Nothing is locked
automatically, and a lock never touches the broker or any credential.

To make an instance wait instead (a shared subscription to conserve, DESIGN
SCH-6b, Job 05U), pause the account for it with
`baton-v12-stack account pause claude-team --instance /instance/instance.json --request-id account-pause`
and end it with
`baton-v12-stack account resume claude-team --instance /instance/instance.json --request-id account-resume`.
Runs that only paused workers could take show WAITING with the resume command,
not DECISION; `drain-status` lists `paused_accounts` and each worker's pauses.
During a drain an underway Run whose worker is paused still shows the pause;
a Run that never dispatched is held by the drain itself.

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

## Moving to a later release (no in-place conversion)

This release's formats are Authority 12 and Job store 20 (Job 084L, DESIGN
SCH-1c). It converts no store in place: ordinary store opening never migrates
data, and there is no converter from Job store 19 (DEP-3a). An instance moves by
export, fresh install and load, as INSTALL.md "Move to a later release" shows:
stop the old instance with its own command, export its Jobs with this
release's command (`job export` reads the previous release's Job store
read-only), install this release fresh under a new project name with the same
`--team`, and load the export into the new instance:

```sh
/instance/distro/baton-v12-stack instance stop --instance /instance/instance.json
/new-release/distro/baton-v12-stack job export --instance /instance/instance.json --output /evidence/jobs-export.json
/new-instance/distro/baton-v12-stack job load --instance /new-instance/instance.json --input /evidence/jobs-export.json --request-id NEW_UUID
```

`upgrade`, `admin authority-store convert` and `admin run-store convert` on an
instance this release cannot convert refuse before any effect and name these
three steps as their exits. The earlier forward converters (Authority 7-to-9
and 9-to-10, Job store 16-to-17 in
`python/release-records/job-store-conversion-16-17.py`, 17-to-18 and 18-to-19)
are historical: each is run, with its own documentation, by the release that
carried it.

The packet composer accepts these same fields as `compose.admission` in its
owner selections (including installed `next_run` slot selections). It copies
the original identity into the packet and requires `source_commit` to equal
the packet base. It does not derive a project or mint a replacement UUID.
