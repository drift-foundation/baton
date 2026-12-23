# Operator quickstart — the native v12 coordination instance

One deployment, one two-stage Job, one human owner. This page is the operating
surface only; every procedure it points at is owned by its own record and is
cited rather than repeated.

This page describes **the installed instance 4**, built from
`614668e0831e8c87cdae11ca43620e0d544a84d5`. Earlier pilot records describe
**instance 1** at source `14e52d80679de5e844f72324df632da5e01cf393`; their
reasoning still holds, but their destination, Job and command inventory do
not apply here and are marked historical below.

* How this instance was prepared and installed, operand by operand:
  `baton:work/records/2026/10/finding-v12-native-pilot-instance-packet/fresh5-361402/COMMANDS.md`
* The bundle it runs, with its digests and its disclosed `dirty` build stamp:
  `baton:work/records/2026/10/finding-v12-native-pilot-instance-packet/bundle-361217/BUNDLE.md`
* The ordered supported operations, the receipt boundary, retention and
  rollback: `baton:work/records/2026/10/finding-v12-pilot-workflow-rehearsal/PACKET.md`
  (§5, §7, §9) — *historical identifiers; the reasoning applies, the instance
  names do not*
* The owner's disposition procedure, operand by operand:
  `baton:work/records/2026/10/finding-v12-pilot-owner-disposition/PROCEDURE.md`
  — *take the operands from the table below, not from its examples*
* The deployment's own lifecycle, selector and runtime verification:
  `v12/docs/STACK.md`; the normative specification: `v12/docs/DESIGN.md`

Paths below are derived from the one destination, never configured twice
(`v12/python/tools/instance.py`). With `DEST=/home/sl/baton-instances/native-coordination-pilot-w321608-4`
(this pilot's recorded destination, which predates project-named instances; a
new installation goes to `~/baton-instances/<project>/instance` and is upgraded
in place: `v12/docs/STACK.md`, "Name the installation by its project"):

| What | Where |
| --- | --- |
| the command | `$DEST/distro/baton-v12-stack` |
| the selector every lifecycle verb takes | `$DEST/instance.json` |
| authority store / its identity | `$DEST/db/authority.sqlite3`, `$DEST/authority-identity.json` |
| Job store / control store | `$DEST/db/jobs.sqlite3`, `$DEST/db/control.sqlite3` |
| the published status document | `$DEST/state/status.json` |
| an attempt's retained raw output | `$DEST/state/launch/$WORKER_ID/logs` |
| the supervisors' own output | `$DEST/logs` |

For a newly composed provider-selected worker, set `WORKER_ID` to the installed ID of the worker
that ran the attempt, including on a single-worker instance. For an older
or legacy deployment, use the `logs` directory under that worker’s configured `launch_home`.

The Job is `quickstart-d` with two stages, `implementation` then `review`, and
no integration stage; its terminal policy is `report-and-hold`. Its Work is
`19b4f145-W1` under authority `19b4f1459c2442e4aec8c7cd23e92312`, and each
invocation is bounded at **3600s of provider turn and 900s of verification
command**. The deployment also carries a `git` integration profile whose
integrator is `baton.integrator-pilot`; **this Job has no integration stage
and does not use it**.

## Supported commands

Every line is `$DEST/distro/baton-v12-stack <subcommand>`, and every operand
after the subcommand is that subcommand's own.

**Where `--instance` goes.** On the installed command the subcommand comes
first and `--instance` immediately after it:
`monitor --instance $DEST/instance.json --interval 3` is read,
`monitor --interval 3 --instance $DEST/instance.json` is rejected as an
unrecognized argument, and `--instance … monitor` is rejected as a subcommand
name. The bare source parser declares `--instance` at the top level, so a
line copied from `v12/python/tools/stack.py` has the operands the other way
round; the deployed order is the one above
(`v12/python/tools/stack_command.py` lifts a leading `--instance`/`--root`
pair and appends the verb).

| Subcommand | What an operator runs it for |
| --- | --- |
| `identity` | what this build IS, recorded before it is trusted; `--version` answers with nothing else available |
| `instance start --instance $DEST/instance.json` | the scheduler and its snapshot publisher |
| `status --instance $DEST/instance.json` | process health, snapshot freshness, Job count, and the runtime boundary |
| `monitor --instance $DEST/instance.json [--interval 3] [--ticks N]` | the read-only list view: each stage's kind, state, elapsed, activity and reason. Ctrl-C leaves it; leaving it does not stop scheduling |
| `instance stop --instance $DEST/instance.json` | only the processes this deployment owns |
| `instance repository --instance $DEST/instance.json` | what this instance's own configured repository is; it needs the selector and refuses without it |
| `job submit --store $DEST/db/jobs.sqlite3 --incarnation <yours> --authority-uuid 19b4f1459c2442e4aec8c7cd23e92312 --document <submission.json> --instance "$DEST" --control "$DEST/db/control.sqlite3" --authority "$DEST/db/authority.sqlite3" --request-id <retained-UUIDv4> --project <project-UUID> --source-commit <full-commit> --route <implementation-route>` | admit the prepared two-stage submission, once |
| `manager <the same three operands> status --control $DEST/db/control.sqlite3 --observe tools.stage_execution:observing_factory` | the status projection as JSON, which is the document the publisher writes |
| `run fresh-attempt <job> --store $DEST/db/jobs.sqlite3 --incarnation <yours> --authority-uuid 19b4f1459c2442e4aec8c7cd23e92312 --control $DEST/db/control.sqlite3 --authority $DEST/db/authority.sqlite3 --instance $DEST` | admit a fresh attempt at a Job **whose execution failed** — see the boundary below |
| `view --status $DEST/state/status.json --run quickstart-d` | one Job in detail: stage state, work, episode, offer, **attempt**, runtime, assignment, and the frozen result locators |
| `attempt diagnostics $DEST/state/status.json` | a read-only diagnostic projection over one status document |
| `attempt logs --logs $DEST/state/launch/$WORKER_ID/logs --attempt <attempt-id> …` | one attempt's retained raw output; opens no store and reaches no engine |
| `job record … J` | the canonical dossier (`read`, `bind`, `cite`, `verify`); the retained-instance recovery set is `admin recovery-manifest` / `admin recovery-check` |
| `job … J` | the owner's own surface: `decisions`, `approve`/`reject`, `integrated`, `close`, `satisfied-elsewhere` |
| `job create --title T --objective TEXT --request-id <new-UUIDv4>` (or `--from FILE`) | quick capture: a parked Job with no Run and no worker needed; `job revise J` records a new revision of its text, `job schedule J` starts it later ([STACK.md](STACK.md#quick-capture-parked-job-create-and-job-revise-job-015)) |

The authority uuid above is this instance's own, as
`$DEST/authority-identity.json` records it — never a preflight or fixture
UUID. Nothing else in the bundle belongs to this loop: `instance bootstrap` installed
this destination once and a prepared destination refuses reuse, and `instance publish`
and the scheduler's serving loop are children `instance start` supervises rather than
things to invoke by hand.

`attempt diagnostics` takes **one positional status document and nothing
else** — no store, instance or engine operand — so it has no `--help`:
passing one is read as a filename and refused as unreadable. It opens no
store, calls no engine and settles nothing; a cause it reports is not an
acceptance and not a freshness verdict.

`run fresh-attempt R` exists in this build, and its boundary is narrow: it
admits a fresh attempt at a Job **whose execution failed**, carrying that
Job's submitted specification, limits and scope forward unchanged, and it
refuses unless this host's own control store shows every prior runtime ceased
and its resource returned — `unknown` refuses rather than proceeds. A Job
whose stages **completed** has nothing for it to repeat: a candidate an
operator disagrees with is a disposition question, not an execution one.

This instance's bundle is built from the selected source
`614668e0831e8c87cdae11ca43620e0d544a84d5`, which is also the Job's declared
base, and `identity` reports that commit with `dirty: true` — disclosed in
`bundle-361217/BUNDLE.md`, where the modified entries are records outside
`v12/`. A source-level entry is still not a deployed one: anything added to
the source after this commit is absent here until a new bundle is built,
bound by independent review and installed.

## Running an owner-paced research Job

Use an instance with a configured research worker and its research route handler. A research worker is composed with `pool compose-worker --role research`, a selected Claude provider, its exact CLI/model configuration and the report-only research template (`--template baton.v12.manual-research/1`, required like every worker's template); install it through the usual pool/bootstrap procedure. Two workers with distinct execution capacity allow two assignments to run concurrently. Create the Job on the instance that will serve it. Its JSON document names a stable Job ID, a nonempty list of repository-relative scope paths and a positive wall budget in seconds. For example, `research-job.json` can contain:

```json
{"job_id":"project-survey","scope":["src","docs"],"wall_seconds":1800}
```

Prepare one JSON document per assignment. Omit `work_id` to give each assignment a distinct Work in its own scope. The serving manager creates it when acting on the explicit start, using the configured research route. To reuse an existing authorized Work instead, supply its full canonical ID. The manager derives the task input digest, policy and profile from compatible configured research workers using the statement, scope and pinned source. With multiple distinct matches, supply the desired `profile_name`, `profile_digest`, `policy_digest` or `input_digest` to narrow the selection. Each digest uses `sha256:` and 64 lowercase hexadecimal digits. The configured base pins the source revision. A deployment without a declared base requires an explicit full `source_commit` in the assignment.

```json
{
  "kind": "research",
  "statement": "Trace how the router resolves a destination and retain the findings.",
  "scope": ["src/routing"],
  "depends_on": []
}
```

Every command below that changes something takes `--request-id`: a fresh UUID you generate (`python3 -c 'import uuid; print(uuid.uuid4())'`). The same id with the same arguments replays the original result; the same id with different arguments refuses. The receipt names it `request_id`.

Use a second document with its own statement and scope for the storage assignment. An empty `depends_on` allows independent selection. To require a previous phase’s completed result, list its phase name, such as `["routing"]`. All scope paths must fall within the Job’s declared scope.

```sh
stack="$DEST/distro/baton-v12-stack"
instance="$DEST/instance.json"
# Set request_id to a retained UUIDv4, project to the registered project UUID,
# source_commit to its exact commit, and route to the implementation route.
created=$("$stack" job create --schedule --instance "$instance" --mode manual --document research-job.json \
  --request-id "$request_id" --request-file research-request.json \
  --project "$project" --source-commit "$source_commit" --route "$route" \
  --template baton.v12.manual-research/1)
# The creation receipt names the MANUAL research Run it made: the document's
# job_id (here project-survey). An exact retry returns the same receipt.
job=$(printf '%s' "$created" | jq -r .job_id)
"$stack" run add-phase "$job" --instance "$instance" --phase routing --document routing.json
"$stack" run add-phase "$job" --instance "$instance" --phase storage --document storage.json
"$stack" run start-phase "$job" --instance "$instance" --phase routing
"$stack" run start-phase "$job" --instance "$instance" --phase storage
"$stack" monitor --instance "$instance" --todo
```

Each start returns a durable selection receipt. The serving manager may run both selections concurrently when eligible capacity exists. The clock charges from selection through the verifiable worker-result freeze, including waits for capacity. When there is no verifiable freeze, it charges through settlement. Concurrent assignments share that clock. Idle gaps consume no budget, including across restarts.

If a selected phase freezes a result under an attribution hold, inspect its evidence in the detail view. As the local account that owns the installation, use the configured owner identity to record a final decision. Choose `success` or `failure` explicitly.

```sh
"$stack" run finish-phase "$job" --instance "$instance" --phase routing --outcome failure
```

The receipt records the configured participant, Authority principal, local UID, chosen outcome and frozen evidence. An exact retry returns the receipt. A conflicting decision is refused. The phase detail keeps the worker’s original uncertainty visible. Time spent waiting for this decision after a verified freeze consumes no Job budget.

After both assignments complete, the to-do list shows **MANUAL OPEN   AWAITING ASSIGNMENT** and **All 2 planned phases finished.** Open the detail view for phase outcomes and retained result locators. Add another named phase or explicitly close the research container with `run close`: it is a MANUAL Run that belongs to no Job, so `job close` does not apply. Closure waits for every selected phase to settle. You can leave never-selected phases unrun, for example after a prerequisite fails. Their history preserves that disposition. Closed Jobs leave the to-do list. Status and monitor history show **MANUAL · CLOSED**, the counts of finished, failed and never-selected phases, and each phase’s retained results.

```sh
"$stack" view --status "$DEST/state/status.json" --run "$job"
"$stack" run close "$job" --instance "$instance"
```

## Execution is not acceptance

A stage state is a projection computed from receipts and the Worker Manager's
public reads, written nowhere (`v12/python/src/baton_v12/job_manager/projection.py`).
`completed` therefore says that this stage's execution ended and its output was
frozen. It does not say the candidate is good, and nothing downstream of it
treats it as approved: dependencies gate on `completed` and nothing else, and
the review stage producing a verdict is the independent pickup of the
candidate — not a judgment of it.

This is not a hypothetical here. `quickstart-d` ran both stages to
`completed` with a review verdict of `ACCEPTED`, and the candidate it
produced described the wrong deployment. Two `completed` stages and a
producer's verdict are exactly as much as this control plane claims.

The three judgments are separate people, and this deployment's are:

| Judgment | Actor |
| --- | --- |
| verification receipt | `baton.verifier-pilot` |
| review receipt | `baton.reviewer-receipt-pilot` |
| approval, integration, closure | `baton.slaw`, the human owner |

The owner holds neither `verify` nor `review`. The two receipts are authority
acts by those configured actors on the published candidate, with the
verification judge evaluating the requirement clauses itself; the installed
command has no verb for either, by design. The sequence and the exact calls are
PACKET §9 B — read them there.

The approval cannot be reached any other way. The Job carries no integration
stage, so nothing in it can write the three receipts that include the approval
and make it immutable; composing an integration stage into a human-approved
Work re-creates that call site and takes the decision away from the owner by
configuration. Measured in
`baton:work/records/2026/10/finding-v12-pilot-workflow-rehearsal/rehearsal-324985/RECEIPT-BOUNDARY.md`.

Two reading traps worth keeping apart: `job record verify J` resolves the dossier's
citations against a root and is *not* a verification receipt, and a passing
verification command closes nothing. A structural verification command is the
narrowest of these: `quickstart-d`'s checked four headings, a byte floor and
three markers, and passed on a document about another instance. What the
owner owes next is answered, read-only, by `job decisions
<J>`; the acts themselves are PROCEDURE.md
§§1–4.

## Reading a failed attempt

An `exceptional` stage is where this control plane stops owing an act. Its
successors stay blocked, the gate that will never open is reported as closed
rather than treated as satisfied, nothing silently retries, and nothing routes
the failure to anybody automatically — that last part is selected policy, not a
missing operation (PACKET §9 D). An empty provider turn cannot falsely
complete it.

1. See it. `monitor` shows each stage's state and its `reason` line. For the
   identities, take the detail view: `view --status $DEST/state/status.json
   --job quickstart-d`, which prints the stage's `attempt`, `runtime`, engine,
   assignment and either its frozen results or an honest
   `unavailable (no frozen output in this snapshot)`.
2. Summarise it. `attempt diagnostics $DEST/state/status.json` projects the
   same document into the failure axes — which component ordered a runtime
   stopped, which records are absent, what is simply unknown. It resolves no
   locator and judges no freshness; it tells you which attempt to read.
3. Read its output. `logs --logs $DEST/state/launch/$WORKER_ID/logs --attempt <attempt-id>
   locators` names every stream, where it is and what it honestly is; then
   `attempt logs … read --stream provider.stderr --text` (or `worker.stdout`,
   `worker.stderr`, `provider.stdout`, `verification.stdout`,
   `verification.stderr`), with `--from-byte`/`--limit` bounding the window and
   `follow` for one that is still moving.
4. Read it as evidence. The delivery root is the launch home's own `logs`
   directory above, not `$DEST/logs`, which is the supervisors' output. Missing
   is not empty: a stream never opened, one that could not be written, one
   truncated at a ceiling and one cut short on a drain's clock are four
   different facts and the capture state says which. Nothing in this manager
   reads a log to decide anything.

The retained attempt, its capacity and its evidence are held, which is what
`report-and-hold` exists for. If the failure needs an owner other than the
operator, giving it one is a deployment act on a dedicated diagnosis route,
performed without stealing the execution claim or clearing a runtime hold; one
principal holds one active claim, which is why a separate participant is
needed at all. Both supported shapes — adding a diagnostic handler to the
Work's route, or a dedicated diagnostic Work on its own route — are PACKET
§9 D, with the evidence in
`baton:work/records/2026/10/finding-v12-pilot-diagnostic-recovery-matrix/matrix-325259/MATRIX3.md`,
which names that handler `baton.diagnostician` — and **this deployment's
configuration configures no diagnostic handler at all**: the participants
`$DEST/deployment.json` names are the two stage workers
(`baton.claude-pilot`, `baton.reviewer-pilot`), the three receipt actors and
the integrator. That is a statement about this instance's configuration, not
a claim about who exists in its authority. Selecting a handler is therefore a
coordination decision and not a command on this page.

## Cancelling or holding safely

`stop` stops the supervisor processes this deployment owns. It is not cessation:
the attempts the manager opened live in runtimes it does not own, so `status`
and `stop` both print the runtime boundary, and an `unknown` there means
precisely that what is still executing was not resolved. An open episode prints
the sentence with it. Stopping admissions, positively accounting for every
runtime and launch, and admitting one writable instance are the three
obligations no command here discharges (PACKET §5).

Cancelling the live assignment is an authority act by the configured owner of
that assignment, not an installed verb, and what it leaves behind is exact: the
handler is gone, the cancellation is in the assignment events, and **the Work is
still `open` with no outcome** — a cancelled assignment is not a cancelled Work.
The **runtime-quiescence gate survives the cancellation**, and the number in it
is the **cancelled assignment's own generation** — never the pool generation
and never the allocation's. `Authority.cancel` fences
`runtime-quiescence:<that assignment's generation>`
(`v12/python/src/baton_v12/authority/core.py`), and an assignment carrying no
generation is refused outright rather than fenced with a blank.

Those axes really do diverge on this instance. Its own published snapshot
records the implementation assignment at generation 1 and the review
assignment at generation 2, while both allocation generations, the resource
token's generation and the deployment's pool generation are 1. So *as an
example, for the review assignment as that snapshot records it*, a re-claim
after a cancellation would be refused with
`Work is blocked by 'runtime-quiescence:2'` — an example for that one
assignment, not a constant of this deployment. Read the generation off the
assignment you are actually ending: `job decisions J` reports it under
`work.assignment`, and `view --status $DEST/state/status.json --run
quickstart-d` prints it with the runtime. Discharging the gate needs the
engine's own absence sentence naming that exact runtime identity. Uncertainty
stays held; it is never advanced to make a re-claim possible
(`matrix-325259` scenario 8, PACKET §7).

Both of `quickstart-d`'s stages have **completed**, so nothing here is an
instruction to cancel either one; the generations above are read from the
retained snapshot to show which number the rule uses.

An honest ending is a closure that claims nothing:

    $DEST/distro/baton-v12-stack job close 19b4f145-W1 \
        --instance $DEST/instance.json \
        --participant baton.slaw \
        --outcome non-satisfying --rationale "<the operator's own reason>" \
        --request-id <yours> [--expect-assignment <file>]

The ordinary `close` outcomes are `satisfying`, `non-satisfying`, `rejected` and
`cancelled`, and only `satisfying` records a reviewed-candidate acceptance. A non-satisfying
closure records none, and the parser's `--proposal`,
`--expect-candidate-digest` and `--root` are **refused at the verb** when the
outcome is not `satisfying`, because an ending that is not satisfying checks
no candidate; the call changes nothing when it refuses. If a Handler still
holds the Work, the authority requires `--expect-assignment` naming that exact
identity, which `job decisions J` reports under `work.assignment`. The
rationale is the operator's own prose and is what the record keeps; the same
request replays, a different one refuses and changes nothing. The Work stays
the historical authority even when abandoned.

Nothing in these commands deletes or rewrites evidence. This instance's
retention disposition is `retain` (`v12/docs/instance-retention.md`), proposals,
receipts and citations are reported at closure either way, and the recovery set
is `admin recovery-manifest` with `admin recovery-check` over a restored
one — a clean check is a precondition for an operator's admission and never an
admission itself. Slawomir owns backup, restore and every Git operation.

### Closing a Work already delivered elsewhere

Use `job satisfied-elsewhere J` when another change delivered the
objective, including a captured Work with no Job or candidate:

```sh
baton-v12-stack job satisfied-elsewhere <full-work-id> \
    --authority-store /absolute/instance/stores/authority.sqlite3 \
    --authority-uuid <authority-uuid> --participant <owner-participant> \
    --request-id <unique-operation-id> \
    --evidence-kind main-commit --evidence-reference <full-commit-hash> \
    --rationale "The consolidated change delivered this objective"
```

Supply the actual installed authority path and UUID. `--evidence-kind` accepts
`main-commit` (a full lowercase 40- or 64-digit Git hash), `work` (another
canonical full Work ID), or `job` (the delivering Job identity).
The reference is an **owner attestation**, not an automatic check of a foreign
repository or another Job's review. The rationale must be nonblank. The owner
needs the Work-scoped `close` capability; if a live assignment exists, supply
`--expect-assignment <file>` with its exact identity. Closing the Work does not
prove runtime cessation.

The terminal outcome is `satisfied-elsewhere`. It does not accept a candidate
of this Work, create review/integration receipts, or mark a Job DONE. Existing
prerequisite rules still apply. `job decisions J` shows the rationale and
`delivery_evidence`; `job status <id> --instance <selector>` includes them
in the Work projection. The read-only status/Work detail shows **CLOSED —
SATISFIED ELSEWHERE**, including unnominated captured Work in the backlog view.
The canonical rationale retains a versioned evidence clause. Authority's
`operation_record(<operation-id>)` retains the request and
`operation_record(<operation-id>:close)` retains the attributed close history;
a live assignment also retains its `close:satisfied-elsewhere` ending event.

Keep the operation ID and all operands for recovery. An identical retry after
restart returns the same close receipt without another event. Changing the
rationale, citation kind/reference, actor or assignment precondition refuses;
a new operation ID cannot close an already closed Work. The existing
`job close J --outcome satisfying --instance <instance.json>` still requires its reviewed candidate,
approval and integration evidence. `cancelled` still means cancelled.

### Cancelling a Job

The installed command takes the instance selector, the Job and the operator's
own reason. It journals the cancellation and the admission fence in the Job
store and reports what the stores say about each target; the serving manager
carries the request out on its own ticks through the existing cancellation
owners, and `cancel-status` is the same report read-only:

```sh
"$DEST/distro/baton-v12-stack" job cancel J --run JOB --instance "$DEST/instance.json" --reason "why"
"$DEST/distro/baton-v12-stack" job cancel-status J --run JOB --instance "$DEST/instance.json"
```

The same Job and reason replay one committed request; another reason collides.
A pending or queued stage is retired before admission, a claimed stage is
fenced at the Authority without a start, and an attached runtime is ordered to
cease through the exact-generation fence. An order is never cessation: the
report says `ordered` until the owners prove the runtime ceased, `unresolved`
once 120 seconds have passed since the request without that proof, and a manager
that is not serving leaves targets `pending`. Completed outcomes, verdicts and
outputs are untouched, and a cancelled Job admits no replacement episode,
correction round or fresh attempt.

### Retain an ordinary creation before submitting it

An ordinary `job create --schedule` requires a nonblank `--task` display name. The
client generates an OS-random UUIDv4 and writes the UUID and original operands
to a durable JSON file before dispatch. Choose a recoverable path with
`--request-file /path/to/creation.json`. This is a client-generated record of
your operands; you do not author a manifest or launch packet.

If `--request-file` is omitted, the client reports a file under
`$XDG_STATE_HOME/baton-v12/creation-requests/instance-<digest>/` (default
`~/.local/state/baton-v12/creation-requests/instance-<digest>/`, one directory
per instance) on stderr before dispatch.
Preserve that file. After a lost reply or manager restart, repeat the original
command with `--request-file` naming that file. It supplies the same UUID and
compares all original request and instance operands. You can inspect the file
as JSON: `request.task.job_id` is the UUID and `request.task.task_id` is the
name. `--job-id` can supply an already retained canonical lowercase UUIDv4;
malformed and non-v4 values refuse.

An exact retry resumes the same reservation or returns the full original
receipt, including Job and Work IDs. Changing the name, statement, scopes or
other creation operands under the UUID refuses. To deliberately create a second
Job, use a new request file and omit `--job-id` to generate a fresh UUID. The two
Jobs may have identical names and will have distinct Works. Names do not select
Jobs. Repeating a command without the retained file or UUID creates a new Job.

The creation receipt includes `display_name`. Document-level submissions keep
their own multi-Job replay and conflict rules. This ordinary-creation change
does not migrate existing Jobs or change their historical identifiers.

### Choose a preconfigured implementation worker

When creating independent implementation Jobs on an instance with several producers, add `--implementation-worker WORKER_ID` to each ordinary `job create --schedule` command. Use the installed worker ID, such as `impl-a` for one Job and `impl-b` for the other. Both workers must be configured before starting the manager and eligible for the implementation Work route. Each Job uses its bound worker's input manifest, profile and credential reference. The creation receipt identifies the worker under `binding.source_worker_id`. An identical retry reuses that binding.

### Finite Job control: deadlines and the correction allowance

A Job may be admitted under a versioned control profile (DESIGN LIM-5). The
first one, `documentation/1`, permits one implementation and one independent
review with zero correction rounds, 4800 seconds per stage from its execution
admission (before preparation), 9960 seconds per Job from its accepted creation
(queue time included), and the existing 3600/900-second provider and
verification ceilings. Select it on the installed creation, or in a `/3`
submission's `control` member:

```sh
"$DEST/distro/baton-v12-stack" job create ... --control-profile documentation/1 --schedule
```

The profile is journalled in the Job store inside the admission that created
the Job and never moves. The serving manager derives the deadlines from the
stores' own instants -- the Job's accepted-creation instant and the Worker
Manager's journalled admission instant of each stage -- against a clock whose
latest observation is persisted, so a restart or a clock rollback never resets
known elapsed time: an untrusted clock holds new admission and is reported as
`uncertain`. The first deadline reached is journalled as the Job's fence and
carried out exactly as a cancellation: no further reservation, claim, launch,
replacement, correction or fresh attempt, and the exact active runtime is
ordered to cease through the same owners, with the 120-second bound measured
from the deadline itself. A stage that finished within its allowance is never
fenced by its deadline passing later, and a finished Job stays finished. A
`changes-requested` verdict under a zero-round profile remains a verdict: the
deployment reports `correction_declined` with policy `job-control` and the
Job store refuses the round under its own lock. `status` and `cancel-status`
report the profile, origins, deadlines, elapsed time, timing and fence under
`control`.

### Retained failed-execution settlement

The installed command accepts an explicit instance selector and the exact Job,
stage and episode. Preview is read-only and does not reserve eligibility:

```sh
"$DEST/distro/baton-v12-stack" run settlement-preview JOB --instance "$DEST/instance.json" --stage JOB/implementation --episode 1 --request-id OPERATION > preview.json
```

Save the `request` object from that response as `request.json`, then select the
operation explicitly:

```sh
"$DEST/distro/baton-v12-stack" run settle-stopped --instance "$DEST/instance.json" --document request.json
"$DEST/distro/baton-v12-stack" run settlement-status --instance "$DEST/instance.json" --document request.json
```

The request binds the installed package and deployment, Job episode, original
assignment, exact runtime and resource generation, and validated faulted exchange.
Settlement refuses while another manager holds the instance. It rechecks
eligibility, fences execution permission, observes cessation again, records
`failed-stopped`, and returns only that generation. Unknown runtime or writer
state stays held. Files, failed exchange, result-consumption obligations and
Authority disposition remain independent; settlement supplies no successful
review verdict and performs no cleanup.

Retry the unchanged request after interruption. Status distinguishes
`not-selected`, `held`, `release-pending`, `returned-receipt-pending`, and
`settled`. A committed request can resume after independent Authority disposition;
a new selection requires the expected current assignment. Preview and status
open existing stores read-only, with no migration or writable fallback. Preview
may inspect the exact runtime; status reads only durable settlement records.

### Approve a stage marked for owner approval

A template stage may carry `"approval": "owner"` (DESIGN SCH-2n): the built-in
`design-code/1` and `design-code/2` mark their design review, a team template
any one stage but the last. After that stage succeeds the Run shows
**Awaiting owner approval: NAME** on its own decision line. Existing
`implementation-review/1` through `/4` keep their existing behavior. MANUAL
phases remain owner-selected separately.

Write the approval document, read it, and approve exactly it:

```sh
baton-v12-stack run approval RUN_UUID --instance /absolute/instance/instance.json > approval.json
baton-v12-stack run approve RUN_UUID --instance /absolute/instance/instance.json \
  --document approval.json
```

Use the installation's authenticated owner account. The document, and the
receipt, bind the Run and its Job, the approved stage, its exact checkpoint
(id, head and tree; after a review also its accepted verdict), the next
assignment (stage key, role, tier, the worker its slot is bound to, that
worker's provider and `model@level`, work and test scope, verification), the
active ruling IDs and content hashes and the epoch. A change to anything the
document binds after `run approval` (a ruling, the checkpoint, or the next
assignment: its worker, tier, provider or `model@level`) makes it stale: `run
approve` refuses it, and `run approval` writes the current one. A pool change
that leaves the bound assignment as it was does not. A producer that stopped at
a question is answered by its review first; the approval follows its completed
checkpoint.
Approval commits the receipt and the pending continuation, and binds the next
stage's slot to that worker when none was bound; it starts no worker. If the
attempt reserved for the next stage would run anything other than the approved
assignment, its launch is refused, the approval epoch advances, and the
refusal names `run approval` and `run approve` to approve what now runs.
The serving manager (including after restart) starts the next stage once. Its
worker receives the receipt after the Job's task. The code has its own
independent review and correction cycle. The former design-only verbs are
refused, naming these commands.

Retain `approval.json` for retries. Exact retries return the original receipt,
even after its epoch becomes historical; they never restore eligibility. Changed
operands at the same epoch refuse. A replacement or withdrawal along a bound
ruling's replacement chain holds dispatch and advances the epoch once per recorded
event. Inspect a fresh proposal and approve that new snapshot to continue. A new
unrelated ruling is delivered through the inbox without invalidating approval.
No approval performs integration or merges a repository.
