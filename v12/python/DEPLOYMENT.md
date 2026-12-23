# Deploying the v12 Worker Manager

Terminology (01L, owner 2026-12-15): a **Job** is the durable backlog item
(code and wire: Work, `work_id`); a **Run** is one execution of a Job (code and
wire: Job, `job_id`, the Job store and the Job Manager); an **attempt** is one
admitted phase execution inside a Run. "Instance" means the deployment.
The CLI slice S6 renames commands in steps; S6a moved the scheduler, instance,
store-conversion, attempt and admin verbs (map: `COMMAND-REFUSALS.md`). Other
commands, flags, schema names and file paths below keep their current spelling
until the later S6 steps rename them.

## Running the persistent manager with one implementation worker

W76207 supplies the first production operations factory for the persistent Job
Manager: `tools.single_worker:factory`. It is intentionally one worker, one
implementation Job, one profile and one image. Worker selection, capacity,
review and integration belong to later Jobs and are not hidden defaults here.

## Attaching a concurrent worker pool

W71877 adds the scheduler library boundary used by the next deployment
factory. Trusted deployment first resolves every configured participant with
the Authority API/bootstrap face, then calls `activate_pool(job_store,
pool_document, resolved_principals)`. The scheduler never derives a principal
from an endpoint spelling and never adds a principal read to a restricted
Authority session. It persists and revalidates the resolved association on
reattachment.

The pool document is closed and versioned:

```json
{
  "schema": "baton.v12.worker-pool/1",
  "variant": "primary",
  "separation_class": "provider-diverse",
  "workers": [
    {
      "worker_id": "impl-a",
      "lane": "implementation",
      "participant": "baton.impl-a",
      "profile_name": "reference",
      "profile_digest": "sha256:...",
      "eligible_kinds": ["implementation"]
    },
    {
      "worker_id": "review-a",
      "lane": "review",
      "participant": "baton.review-a",
      "profile_name": "reviewer",
      "profile_digest": "sha256:...",
      "eligible_kinds": ["review"]
    }
  ]
}
```

`PooledManagerOperations(job_store, operations_by_generation_worker)` composes
participant-bound Worker Manager operations keyed by `(generation, worker_id)`.
Supply every worker in the active generation plus workers from earlier
generations that still have reserved or recovery-required allocations; this is
what lets an explicit pool change affect new offers without reinterpreting live
work. A real first acceptance deployment declares two implementation workers
and two review workers resolving to four distinct canonical principals. The
general library permits a smaller pool and preserves aliases as explicit
configuration, but its partial unique indexes ensure aliases of one principal
contribute one live capacity rather than several.

Pool variants are immutable generations. Activating a different document
affects only new stage offers; existing allocations keep their original
generation. `provider-diverse`, `same-provider/different-model`, and
`same-provider/same-model-fresh-context` are operator-declared audit classes,
not values inferred from free-text profile metadata. Status schema
`baton.v12.job-status/4` reports allocation generation, variant, class, lane,
worker, participant, principal, exact profile, assignment, and runtime
identity without exposing or inventing an AgentSession.

Ordinary sweeps call `reconcile_allocations` from canonical offer, runtime, and
cleanup evidence. A quarantined `recovery-required` allocation continues to
consume capacity until an operator has positive recovery evidence and calls
`release(job_store, assignment_id, reason)`; elapsed time and silence never
release it.

## Single-worker configuration

Create a new Job store for this first runnable bootstrap. Stores populated by a
pre-W76207 build retain their already-recorded episode identities for audit and
restart integrity; those old identities predate the worker contract's bounded
`opaqueId` grammar and are not rewritten. Every episode created by this build
uses a deterministic contract-valid identity and is restartable from its row.

The factory reads the absolute path in `BATON_V12_SINGLE_WORKER_CONFIG`. That
environment variable contains a path only. In particular, neither the offer
bearer nor provider credential bytes are configuration or environment values.
The bearer exists for the immediate offer-accept call and is then discarded;
credentials are read lazily from the invoking user's private source registry.

The configuration is one JSON object with schema
`baton.v12.single-worker-deployment/4` and exactly these members:

| Member | Required value |
|---|---|
| `schema` | `baton.v12.single-worker-deployment/4` |
| `authority_store`, `authority_uuid` | Absolute Authority store path and its exact 32-character UUID |
| `participant`, `principal` | The one endpoint and the principal Authority resolves it to |
| `profile_name`, `profile_digest` | The one certified implementation runtime profile |
| `policy_digest` | The Run and input manifest's exact policy digest |
| `adapter_name`, `adapter_digest` | The deployment's fixed OCI adapter identity |
| `engine`, `image_digest`, `network` | `docker`, an immutable image digest, and the approved network name |
| `workspace_storage`, `workspace_group` | Absolute persistent storage and the provisioned non-authority gid described below |
| `launch_home`, `credential_home` | Absolute persistent launch state and manager-private credential homes |
| `credential_sources` | Absolute private user registry described below; the public production factory refuses `null` |
| `credential_slots`, `credential_profile` | Closed logical slot names and the trusted provider/reference mapping for them |
| `nominated_source` | Absolute source directory, mounted read-only and never copied, walked or hashed — see "The source/workspace boundary" below |
| `workspace_capacity` | `{"max_bytes": …}`, the capacity this assignment declares its writable workspace needs, proved against the filesystem's free bytes before launch and enforced on nothing afterwards; must exceed the runtime's whole bounded scratch |
| `input_manifest` | The complete frozen `inputManifest` document, whose one source destination is exactly `source`, whose `content_manifest` for it is the empty tree, and whose `consumption` declares `baton.source-boundary/1` |
| `task_document` | Absolute path to the frozen JSON workload document this profile's input manifest declares as its `human_contract` artifact |
| `launch_contract`, `launch_role` | The immutable worker launch contract and `implementation` role |
| `review_route` | The Route an answered, frozen, collected candidate's assignment is passed to |
| `retention_policy_digest`, `retention_disposition` | The policy every intaken artifact is decided under, and one of `retain`, `quarantine`, `discard-after-intake` |

Each version supersedes the last and there is no fallback: adding a required
member to a closed, version-named document is a new contract rather than a
compatible reading of the old one. `/2` added the frozen task, without which
the certified worker refuses its input root before doing any provider work.
`/3` adds the three members the ending needs — a deployment that could freeze,
collect and retain a result without saying where the Job goes would be
choosing a destination nobody named. `/4` (W71917) replaces `input_source`
with `nominated_source` and adds `workspace_capacity`.

**`/4` renames the source member rather than redefining it, and the rename is
the point.** `input_source` named an already-staged directory this deployment
MEASURED and COPIED into the input root. `nominated_source` names a directory
it validates and MOUNTS read-only and never reads. Those are different
statements about the same host path — one is material the manager took custody
of, the other is material it agreed not to touch — and a member that quietly
changed meaning under one name is how a deployment ends up believing a copy
happened. A `/3` document naming `input_source` is refused by the closed member
set, not read as a nomination.

Unknown or missing members refuse. Before an offer exists, the factory checks
the complete input manifest, relates its Authority, assignment contract,
policy, profile and image to the configured values, validates the nominated
source and the declared workspace capacity, validates the credential mapping and
OCI posture, opens Authority against the expected UUID, and proves the
configured participant resolves to the configured principal and Job.

It no longer measures the source. `/3` walked the whole nominated tree here
with `workspaces.directory_manifest` and compared the result against the
manifest's declared content — a full open-read-and-digest of every file,
performed by a manager that is ruled not to walk, copy, snapshot, enumerate or
hash the source at all. It could not have kept its promise either: the tree it
measured was the tree before the container started, and nothing bound those
bytes to the ones the engine later mounted.

### The workload document, and why it is configuration rather than payload

The certified worker reads two things this manager fixes: the frozen task at
`/input/task.json` and the source tree at `/input/source`. They are separate
immutable inputs — the source is what the agent edits, the task is what it was
asked to do — and neither is ever an environment value.

For this production profile the task document **is** the input manifest's
`human_contract` artifact, and that relationship is what makes the delivery
digest-bound rather than path-trusting. The artifact must declare
`application/json`, a width no greater than the worker's 1 MiB read ceiling,
and the byte count and SHA-256 digest of the configured file. The artifact's
locator stays provenance and is never read as a host path; `task_document`
names the local materialization.

During static validation — before Authority is opened and before any offer or
attempt root exists — the factory opens `task_document` once with `O_NOFOLLOW`,
proves it is an ordinary file, reads at most the ceiling, and holds those exact
bytes. Missing, linked, non-regular, oversized, byte-count-mismatched and
digest-mismatched material all refuse there, where there is nothing yet to
leave behind. The held bytes are what every later composition publishes, so
changing the configured path afterwards cannot change what is delivered.

When an attempt's input root is composed, those bytes are installed as the
read-only ordinary file `task.json` before the source is copied and before the
protocol pair freezes the root. A root that already carries a `task.json` this
composition did not write is refused rather than replaced. On restart, adopting
an already-composed root re-proves the installed document — no-follow, ordinary,
read-only, exact bytes — because the generic manifest reader deliberately reads
only the two protocol documents and says nothing about the workload material
beside them.

### The durable file exchange, and why production has no pipe

The Job Manager's process lifetime is not the container's. Production
manager-to-worker commands and worker-to-manager receipts, state changes and
terminal outcomes are durable files in one attempt-private exchange, so a
manager restart destroys no protocol state, makes no healthy container
unknowable, and never replays an uncertain write.

The exchange is a third delivery, created before the runtime starts, inside the
same attempt-private launch root under `launch_home`. It cannot live under
either assignment root: `inputs` is frozen before the start, so a later command
could not be published there, and anything under `workspace` is also reachable
through the worker's writable `/output` mount, so the worker could rename or
replace the very command addressed to it. The root itself stays mode `0555`,
which is what stops the container moving either namespace — that is a
permission of the parent.

| Host, under `<launch_home>/<attempt-id>/` | Container | Mode | Written by |
|---|---|---|---|
| `launch.json` | `/run/baton/launch.json` | `0444`, read-only bind | the manager |
| `command/` | `/run/baton/exchange/command` | `0755`, read-only bind | the manager |
| `events/` | `/run/baton/exchange/events` | `02770` in the workspace group, writable bind | the worker |

The launch document selects the transport, and nothing else does. A production
launch is `baton.worker-launch/2` and carries a fifth member,
`transport: "baton.worker-exchange/1"`. `baton.worker-launch/1` remains the
explicitly allowed diagnostic and test transport that `worker_entry.converse`
speaks to; a worker that chose the file exchange because it found the
directories mounted would be a worker with two live contracts and no version.

**The manager publishes one command sequence per attempt, after the container
is up.** The document is closed, canonical, and atomically published under a
filename derived from its own sequence identity; it names the exact attempt,
the launched session, and the ordered operations `describe` then `work` with
their stable attempt-derived operation identities. Two managers racing the same
attempt compose identical bytes under an identical name, so the second adopts
the first's document; a different document under that name refuses rather than
replacing a command the worker may already have receipted.

**The worker publishes its receipt before it dispatches the provider**, and
that receipt is the durable replay fence. Rescanning the command namespace, a
manager restart during the turn, and a re-entry of the worker process after a
crash all find it, and none of them starts a second provider turn. A worker
that finds its receipt with no terminal result publishes nothing further and
exits non-zero: it cannot know whether the provider a previous incarnation
started is still running, so claiming loss would be claiming an observation it
does not have.

Every worker-written document is untrusted input. The manager bounds and
no-follow opens it, closes its member set, and holds its session, attempt,
sequence and command digest against the command it authored itself. A terminal
document claiming `answered` is a claim: `/output/output.json`, a positive
observation of the exact runtime, and the existing freeze and intake gates are
what settle it.

**Nothing credential-capable crosses.** The exchange carries the receipt, the
per-operation state events and one terminal document, and the terminal carries
only the completed operation names, a bounded fault code from the worker's own
closed set, the worker disposition when there is one, and the digest of the
completion envelope already published under the existing `/output` contract.
No recap, prompt, source excerpt, tool input or output, and no provider stdout
or stderr. Manager-minted safe progress logs and their read/follow surface
remain W61599's; this deployment creates no `result/logs` sink.

### Status says what is actually happening

Status is now `baton.v12.job-status/4`. A stage carries its canonical exchange
projection beside its runtime, plus the current scheduler allocation and its
append-only allocation history. A runtime identity alone is no longer rendered
as active work — that was the defect. The vocabulary gained three words:

| State | What it means |
|---|---|
| `starting` | The container is up and this control plane has not commanded it, or holds no exchange read at all |
| `waiting` | The command sequence is published and the worker has not accepted it |
| `running` / `reviewing` / `integrating` | The worker published its pre-dispatch receipt, so a provider turn is owned |
| `answering` | A correlated `answered` terminal exists and the output is not frozen yet |
| `completed` / `changes-requested` | From the frozen result's disposition, unchanged |
| `exceptional` | A faulted or lost exchange, unreadable worker material, or a recorded start or preparation failure |

A stage's `exchange` member is `null` when this control plane holds no exchange
read — "nobody looked", which is deliberately not the same answer as an
exchange that has been read and carries no command.

Publishing the command and driving the ending are level-triggered, exactly as
the launch is: both are derived from canonical state on every tick, including
the first tick after a restart, and neither writes a Job-store receipt. The
durable command file and each ending substep's own journalled operation are the
records.

On one correlated `answered` terminal the deployment drives the already-ruled
successful ending in this fixed order: positively quiesce and reconcile the
exact runtime, record the worker's disposition, freeze the declared output,
collect it and record the intake receipt, decide every artifact's retention
under `retention_policy_digest`, pass the exact assignment generation to
`review_route`, and only then authorize runtime cleanup. `authorize_cleanup`
refuses while the assignment is live, so cleanup before the pass is not an
option; ending the assignment before intake could quarantine the result if the
collection raced that ending.

A faulted, lost or incomplete exchange is **reported and contained**. This
slice adds no automatic abandonment, retry or pool policy: the stage projects
`exceptional`, every other stage stays observable, and ending a started attempt
on purpose remains W44716's `abandon_attempt` under a decision nobody has made
here.

The manager never parses the task's provider-specific schema. The worker owns
that vocabulary; this deployment treats the document as digest-bound content. The runtime composer receives only the
restricted participant-bound Authority port—not the Authority store path,
bootstrap object, principal lookup or credential-source registry. A direct
test or embedding may inject a credential-provider capability through the
Python construction seam; that seam is why the schema accepts `null`, but the
public `module:factory` deployment does not.

Submit a Run document once, then start the service. The Job and control stores,
all three homes, source, config and Authority store are outside the checkout.
Use a fresh incarnation value for every manager process start:

    cd /opt/baton/v12/python
    PYTHONPATH=src:. python3 -m tools.job_manager \
      --store /var/lib/baton/v12/jobs.sqlite3 \
      --authority-uuid 0123456789abcdef0123456789abcdef \
      --incarnation submit-20260903-01 \
      submit --document /etc/baton/bootstrap-job.json

    BATON_V12_SINGLE_WORKER_CONFIG=/etc/baton/single-worker.json \
    PYTHONPATH=src:. python3 -m tools.job_manager \
      --store /var/lib/baton/v12/jobs.sqlite3 \
      --authority-uuid 0123456789abcdef0123456789abcdef \
      --incarnation manager-20260903-01 \
      serve --control /var/lib/baton/v12/worker-control.sqlite3 \
      --operations tools.single_worker:factory --interval 5

Ordinary status is a separate read-only command and needs no Authority or
factory capability:

    PYTHONPATH=src:. python3 -m tools.job_manager \
      --store /var/lib/baton/v12/jobs.sqlite3 \
      --authority-uuid 0123456789abcdef0123456789abcdef \
      --incarnation status-20260903-01 \
      status --control /var/lib/baton/v12/worker-control.sqlite3

### Three different freshnesses, and which command gives you which

W85500 added a second way to run `status`, so there are now three surfaces and
it is worth being explicit about what each one can and cannot know.

**The serving loop reconciles.** Every `serve` tick asks the engine about each
live attempt's attached runtime BEFORE it projects anything, and records the
answer. That is the only place the runtime axis becomes fresh, because asking
means recording, and recording is a write. Until W85500 nothing asked after the
start: a worker that faulted and exited stayed projected `running` for as long
as anybody looked, while the engine reported the exact runtime gone.

**What a refresh that fails does, and what it deliberately does not do.** Each
tick's `refreshed` entry carries the state that was recorded, or `not-asked`
when the deployment supplies no refresh at all. Two failures are contained per
stage so that one damaged attempt cannot stop every other stage being observed
or progressed: malformed evidence from a deployment is reported with its
refusal category and code, and an engine invocation this deployment could not
make — a missing engine binary, or a runner that hit its deadline — is
reported `uncertain / engine-unreachable` with the failure's type name.
Nothing is recorded from an unreachable engine: the runtime axis keeps
whatever it last knew, which is the honest difference between "gone" and
"nobody could ask". Neither containment touches the exchange axis, so a
readable terminal is still projected. Anything else — a defect in the
deployment's own code — is NOT contained: it ends the tick and reaches
whoever is running the loop. A serving loop answers only its last tick's
report, so a defect quietly turned into report data would vanish on the next
successful tick.

**A dead daemon reads as `policy / denied`, not as `engine-unreachable`.**
Worth knowing before you go diagnosing one. This composition asks the engine
by running the Docker CLI, and a daemon that is not there does not stop the
CLI from running — it runs and exits non-zero, so the adapter refuses the
listing `policy / denied`, and that is the category and code the stage
carries. It is contained per stage and records nothing on the runtime axis
exactly like the malformed-evidence case above, so what you can rely on is
unchanged; what you cannot do is read `engine-unreachable` as the only shape
an absent daemon takes. Telling an unreachable daemon apart from a genuine
policy or integrity refusal would need a typed adapter failure this build
deliberately does not have.

**Status with `--observe` looks at the durable exchange.** The bare read-only
status reports `exchange: null` — not because the worker's terminal is
unreadable, but because that surface was never given a way to look. Supplying
an observation factory changes exactly that one thing:

    BATON_V12_SINGLE_WORKER_CONFIG=/etc/baton/single-worker.json \
    PYTHONPATH=src:. python3 -m tools.job_manager \
      --store /var/lib/baton/v12/jobs.sqlite3 \
      --authority-uuid 0123456789abcdef0123456789abcdef \
      --incarnation status-20260903-01 \
      status --control /var/lib/baton/v12/worker-control.sqlite3 \
      --observe tools.single_worker:observing_factory

That factory reads the immutable configuration and the already-open control
store and reconstructs this attempt's launch and exchange files. It opens no
Authority, mints no session, configures no workspace group or storage,
certifies no profile, constructs no credential home, and holds no engine. It
is deliberately NOT `tools.single_worker:factory`, which carries mint,
delivery, start, dispatch, ending and pass; `--observe` and `--operations` are
resolved separately so a read can never be handed a serving object.

**It still does not refresh the runtime, and that is on purpose.** Refreshing
means reconciling, and reconciling records what it saw — a status command that
did it would be a read that mutates. So the runtime axis in any status
document is exactly as fresh as the serving loop that last advanced the store.
If no loop is advancing it, the status is as stale as that store and says so
rather than writing. The exchange axis has no such limit: the terminal is a
file, so `--observe` reads the same bytes a restarted manager would.

**Without `--observe` nothing changes.** The default is still `exchange:
null`, which means "nobody looked" and not "nothing happened".

A worker that faults is reported `exceptional` with its typed `fault_code`,
and a fault authorises nothing: no freeze, no intake, no retention, no
Authority pass, no cleanup, no replacement attempt, no second command and no
second provider turn. The two axes stay separate — observing that a container
exited never manufactures the quiescence a successful ending requires, and an
unreadable exchange never stops the engine being asked.

### The Authority a Job store belongs to

`--authority-uuid` is required on all three commands and is the 32-lowercase-hex
Authority the Job store belongs to. It is persisted on the store's first open
and is immutable: a later open naming a different Authority refuses without
changing a byte, and an existing schema-1 or schema-2 store is pinned to the
supplied Authority in the same transaction that stamps the new schema version.

**It namespaces every episode identity the store derives.** Offer and attempt
identities are the names an OCI runtime is labelled and selected by. They used
to be derived from the stage id and the episode number alone — both local to
one Job store — so two independent Job Managers running a stage with the same
local name derived the *same* attempt identity, and a fresh Authority's very
first episode was measured colliding with a retained container belonging to
another Authority entirely. The adapter refused to adopt that container, which
is correct and unchanged; what was wrong was handing it an identity two
strangers could both produce.

It is a binding, not a capability. `submit` and read-only `status` learn only
this stable public identity: neither opens an Authority, holds a session, or
gains any mutation surface. The production `serve` factory additionally
compares the store's recorded Authority with its configuration's
`authority_uuid` **before** it configures the workspace group or storage,
certifies a profile, allocates anything, or opens the Authority — a mismatch is
a fail-closed deployment error with no partial control-store configuration.

Existing episodes are never renamed. Migration preserves every recorded offer,
attempt, receipt and operation byte, because Worker Manager journal keys and
Run receipts already reference those strings; the namespace decides what a
*new* episode is called. An already-recorded unnamespaced episode can still
meet a retained container from another Authority and will still fail closed, so
production acceptance of this correction uses fresh Job and control stores
rather than claiming that reopening an old store repairs its identities.

After a crash, run the same `serve` command with a new incarnation and the same
durable paths and configuration. The manager adopts the accepted claim,
attempt, workspace/input, credential and launch records, reconciles a requested
or running OCI identity, and does not issue a second offer, claim or runtime.
An uncertain runtime is reported `exceptional`; it is never implicit permission
to start another container.

A post-claim preparation that cannot be completed — a workspace that is not
this attempt's own, an input root carrying material but no protocol pair, a
staged source whose bytes changed, a manifest collision, a credential source
that refuses, a launch document that cannot be adopted — is recorded by the
Worker Manager as this attempt's **failed preparation**. That is its own
durable record and it is deliberately not the failed-start record: it says
this deployment's composition could not carry the attempt further, it says
nothing about whether a start act ever happened, and it authorises no removal.
The stage is then reported `exceptional` and is not asked again; every other
stage stays observable and the loop keeps serving. Nothing contradictory is
repaired: the material is left exactly as it was found, for an operator to
look at.

Before that record is written, anything the composition still holds is ended
or named, depending on which side of the start request it is on. **Before a
start**, no runtime can have received either delivery, so the credential
delivery is torn down and the launch document discarded — including one an
earlier process published and this one adopted. **After a start**, neither is
removed, because a container may hold the mount; instead the manager asks the
engine which runtime carries this attempt's whole label set and attaches the
one it identifies, so what is left running is named in its own records for an
operator to end. Nothing is stopped from here: every operation that stops a
runtime is fenced at the Authority first, and this deployment holds no
authority to fence the Job it is executing.

**The naming and the ending are one act.** The engine is asked before anything
is written, and the attachment its answer implies is committed inside the same
transaction that writes the preparation record. Neither can be left without
the other by a process that dies: an attached runtime alone would project the
stage `running`, and a record alone would project it `exceptional`, and in
both cases the loop calls this deployment no further. What an interrupted act
leaves is the stage still `claimed`, which the next process drives through the
same path from canonical state. An attachment the manager refuses — a runtime
whose observed state cannot follow the axis it holds — is rolled back on its
own and the record still stands, describing the axes as they really are.

The restart window after a published credential delivery is held to the same
rule. If the process died after the engine created the container and after the
delivery was published, restart adopts this attempt's exact launch document —
it never authors a replacement once a start has been requested, and a document
that is missing or that cannot be proved ends the stage under the naming rule
above. Otherwise it proves the live runtime through the manager's own
credential recovery before rereading any bearer: the container's identity,
labels and mounts must all agree. When they do not, that recovery fails
closed, accepts no output, stops only what it identified exactly, performs
bounded cleanup, and its whole account becomes this attempt's recorded
preparation failure. The stage is
`exceptional` and is not asked again, with the host left exactly as the
recovery left it for an operator to look at.

### Authority 10 to 11 is in place (Job 015)

Schema 11 adds one table, the append-only Job title/objective revisions. There
is no separate conversion: the new runtime's
`NEW/baton-v12-stack instance upgrade-runtime --instance I --distro NEW`, which
`just deploy` runs, moves a schema-10 Authority to 11 in one write transaction
after its stopped-and-settled checks and its durable intent, and before the
runtime swap; a rerun finishes an interrupted upgrade. A store converted from
9 to 10 below takes the same step at step 7. There is no way back: a runtime
older than Job 015 refuses a schema-11 store, and `just deploy` refuses such a
target as older than the instance's stores, naming a version that serves them.

### Converting the stores forward (Authority 9 to 10, Job store 18 to 19)

A build serves exactly one Authority and one Job store format and refuses an
older store, unchanged, with a message that names the converter. Stores move
forward once, while the instance is stopped, by the new build's
`admin authority-store` and `admin run-store` converters, Authority first: the Authority
9-to-10 conversion derives Run history from the schema-18 Job store, so it
refuses a Job store already converted. There is no rollback after cutover:
once the new manager writes, the converted stores are authoritative. `I` below
is the instance's `instance.json` and `NEW` the built one-folder runtime.
Older steps (Job store 16-to-17, kept in
`release-records/job-store-conversion-16-17.py`; 17-to-18; Authority 7-to-9)
are historical and not runtime fallbacks.

1. Stop, with the installed build: `baton-v12-stack instance stop --instance I`.
   Also stop external API writers, status loops and TUIs.
2. Record the settled read, with the installed build:
   `baton-v12-stack status --instance I --json --archive all > settled.json`.
   The complete view is required: the default `--archive visible` and a
   `--project` selection leave Jobs out, and convert refuses them.
3. Authority: `NEW/baton-v12-stack admin authority-store --instance I convert --settled-status settled.json`,
   then `... admin authority-store --instance I verify`, then `... admin authority-store --instance I cutover`.
   The original is kept as `authority.sqlite3.schema-9`.
4. Run (Job) store: `NEW/baton-v12-stack admin run-store --instance I convert --settled-status settled.json`.
   This writes `jobs.sqlite3.to-19` and its record beside the store.
5. Verify: `NEW/baton-v12-stack admin run-store --instance I verify`. The new engine
   checks the converted file's shape, rows and rowids, receipts, indexed
   dependency reads, admission lineage, and a status equal to `settled.json`.
6. Cut over: `NEW/baton-v12-stack admin run-store --instance I cutover`. The
   schema-18 file is kept as `jobs.sqlite3.schema-18` and the conversion is
   recorded in `job-store-conversions.jsonl`.
7. Install the runtime: `NEW/baton-v12-stack instance upgrade-runtime --instance I --distro NEW`.
   When the worker images are unchanged, give no `--worker-images`: the old
   build cannot read the converted stores, so nothing may depend on running it
   again after cutover.
8. Start: `baton-v12-stack instance start --instance I`. Never start between steps 3
   and 6.
9. Confirm: `baton-v12-stack status --instance I`,
   `baton-v12-stack admin authority-store --instance I show` and
   `baton-v12-stack admin run-store --instance I show`.

A WAL LEFT BY A CLEAN STOP IS FOLDED, NOT REFUSED. A reader that closes after
the manager, or a manager killed after the stop grace, can leave a nonempty
`-wal` with committed frames. Each convert (Authority convert for both the
Authority and the Job store it reads; Job-store convert for its store) folds
it under the stack admission lock, after proving no supervisor is live, with a
SQLite TRUNCATE checkpoint that must be complete (not busy, every frame
checkpointed, WAL empty afterwards). The WAL size and digests before and the
checkpoint result are kept in the conversion record and in
`<store>.wal-checkpoints.jsonl`. If any process still has the store open,
convert refuses, names it (`pid N (comm)`) and changes nothing; close it and
rerun. A nonempty rollback `-journal` is still refused for investigation.

WHO HOLDS THE STORE (Job 04V). Before folding, convert reads the kernel lock
table, `/proc/locks`, and no other process's descriptors. The store is held if
any process, of any uid and ROOT INCLUDED, holds or waits for a lock on the
database, its `-wal` or its `-shm`, matched by inode and by the file's device
or the superblock device `/proc/self/mountinfo` shows for the longest mount
point holding it (on a btrfs subvolume the two differ and the lock table uses
the latter). A SQLite WAL connection keeps a lock on `-shm` while it is open;
the kernel prints major and minor in hex, and either spelling is matched. Convert then
refuses naming each `pid N (comm)` (`unknown` when the name cannot be read)
and what to stop, and changes nothing. If `/proc/locks` or the mount table
cannot be read (a sandbox, Landlock) or has a line convert cannot parse, it
refuses by name before any checkpoint or write and names the command to rerun
on the host. Inside a container the host's holders are invisible: run
conversion and `upgrade` on the host. A
store without a nonempty WAL needs no fold and no holder check. The same
applies when `upgrade` runs the conversion; its refusal names the `upgrade`
command to rerun.

Run steps 3 to 6 as the store's owner, the instance's service identity (or as
root). The converted file is created with the source's permission bits, owner,
group and POSIX access ACL, and `verify` and `cutover` refuse it otherwise.
Other file attributes, such as an SELinux label, are assigned by the file
system. If `settled.json` is replaced after convert, `verify` refuses it; take
a fresh complete read as in step 2 and rerun convert with it. The copy is kept
when the store is unchanged. Every Job-store `verify` run first withdraws any
earlier pass, so after a refused or interrupted `verify`, `cutover` refuses
until `verify` succeeds again.

If any step stops, run the matching `show`. It prints the state that continues
the upgrade; rerun that step. A partial or unverified file is never at the
store's path, and cutover refuses it. If the store changed after conversion,
verify and cutover refuse, and the conversion starts again from step 2.

## Per-Run execution and verification ceilings (W156162)

A Run may state how many **seconds** one provider turn and one verification
command are given. Both are **per-invocation ceilings**. Neither is a cumulative
allowance, a remaining balance, a budget a Run spends down, or a limit on how
long an agent may work in total — that distinction is why this exists at all.

Submit with `baton.v12.job-submission/2` and add an optional `execution_limits`
object to any Run:

```json
{
  "schema": "baton.v12.job-submission/2",
  "submission_id": "sub-1",
  "jobs": [
    {
      "job_id": "job-a",
      "input_digest": "sha256:...",
      "policy_digest": "sha256:...",
      "test_scope": [],
      "terminal_policy": "report-and-hold",
      "execution_limits": {
        "provider_turn_seconds": 5400,
        "verification_command_seconds": 1200
      },
      "stages": [ ... ]
    }
  ]
}
```

`baton.v12.job-submission/1` is still read and is unchanged; a `/1` document may
not carry the member. Values are whole seconds between 1 and 86400. A value
outside that range is **refused where it is written, never clamped** — a runner
silently given a different ceiling than you wrote is exactly the confusion this
feature removes. Booleans and fractions are refused; an unknown setting is
refused rather than ignored. Omitting the object entirely and supplying an empty
one are both accepted and mean the same thing.

### What an omitted setting keeps

Each boundary keeps **its own existing default**, not one shared number:

| Boundary | Default | Owner |
| --- | ---: | --- |
| `provider_turn` | 3600 s | one provider invocation |
| `ordinary_verification` | 900 s | the task's verification command |
| `integration_verification` | 1800 s | imported-target verification |
| `host_verification` | 300 s | legacy host or managed preparation/apply verification |

One explicit `verification_command_seconds` reaches **all three** verification
boundaries. A Run that wants them to differ is asking for the per-role pools
that are deliberately deferred. WHICH setting moves a boundary is fixed by the
build and is not something a delivery can restate.

`host_verification` bounds the required test run directly on the host by the
legacy composition, or in the managed preparation/apply execution when that path
is selected. Relocation preserves the original Run's boundary: 300 s by default,
or its explicit `verification_command_seconds`. This deployment's **Git** deadline
stays at its own 300 s and is never moved by a Run: archiving a revision is this
deployment's tooling over its own repository, and only what runs afterwards is
the Run's to bound.

### Effective values, and why a later default cannot move an old Run

A Run records the settings it asked for and the **compatibility generation** it
was admitted under. Every read resolves through that generation's frozen table,
so changing a default is a **new generation** for new Runs and reinterprets
nothing already admitted. Runs admitted before this feature resolve through
generation 0 — the four numbers above, which is what they actually ran under.

`baton.v12.job-status/5` reports both halves for each Run:

```json
"execution_limits": {
  "units": "seconds",
  "scope": "per-invocation",
  "compatibility_generation": 1,
  "requested": {"provider_turn_seconds": 5400},
  "boundaries": {
    "provider_turn": {"seconds": 5400, "origin": "job",
                      "setting": "provider_turn_seconds",
                      "default_seconds": 3600},
    "ordinary_verification": {"seconds": 900, "origin": "compatibility", ...}
  }
}
```

`origin` is `job` where the Run set it and `compatibility` where the default was
preserved, so you can see what was moved rather than only where it landed.

**Status reports what is CONFIGURED, not what a command observed.** A value
appearing here is not evidence that any provider turn ran.

### How it reaches the container

The delivery at `/run/baton/launch.json` gains
`baton.worker-launch/3`, which carries the Run and attempt, the identities the
Run was submitted with, the identities the runtime was actually given, and the
effective configuration with its own seal. `/1` and `/2` are unchanged and are
still authored for launches with no Run behind them.

A Run-bound delivery is adopted by its **exact bytes**, so a restart reconstructs
the same document or refuses; a Run that configured a ceiling cannot fall back
silently to a launch that does not carry it. The container proves the seal and
the range for itself before handing a number to any command.

### Where a configured ceiling is actually applied today

- **`provider_turn` and `ordinary_verification`** — the ordinary worker reads
  both out of its `/3` delivery and applies them to the provider invocation and
  to the task's verification command.
- **`integration_verification`** — the direct integration path composes the `/3`,
  materializes it, and the integrator container reads its Run's bound from that
  exact document. A launch carrying no Run context keeps 1800 s.
- **`provider_turn` in an integrator** — the integration entry passes the launch
  it has already proved to the provider turn, so an integrator's provider runs
  under its Run's ceiling and not only the ordinary worker's does.
- **`host_verification`** — the legacy host-side causal observer and imported
  verifier run the required test under the Run's number. Managed preparation
  and private apply carry that same Run-owned boundary to their worker commands:
  300 s by default, with an explicit `verification_command_seconds` override
  resolved through the Run owner. A legacy stage with no Run keeps 300 s.
- **A derived judgment** — the judges that run over a reconciled result are not
  ordinary stages: they have no stage row and no pool allocation. Each one
  carries the Run that owns the **result it is judging**, read from the owner's
  own published subject, with its own configured manifest and policy as the
  runtime half.

### Which Run a launch may carry

A launch states a Run; the evidence bundle **proves** one, resolved from the
account admission accepted. Those are two different questions, and both sides now
compare them: the host refuses to start a runtime whose carrier names a Run other
than the bundle's accepted owner, and the container refuses to act on the pair
before it invokes a provider, imports anything or runs a verification. A launch
digest sealed into a bundle proves the bytes travelled together — it says nothing
about which Run owns the work.

A Run named on a host path must **exist**. `boundary_seconds` asks the Run owner
for the Run before resolving its ceilings, so a misspelled or foreign id is
refused rather than answered with the preserved defaults. A Run this store really
holds with no row in the table this feature added still resolves through
generation 0 exactly as it did.

### A command that outlasts its ceiling

**In a container**, the overrun ends the turn `held` under the workload's own
closed word for it, and nothing is imported.

**On the host**, the required test that did not finish supplies no exit status
and **none is invented for it**. The run refuses with the boundary that stopped
it and the reason; the integration stage's start is deferred carrying that
refusal; the tick completes; and no derived candidate is published. The failure
is remembered, so further ticks re-refuse from the record instead of running the
same command again.

**It is recorded by its owner, and it is durable.** The integration owner keeps a
tagged, closed failure answer — the phase, the closed reason (`timeout` or
`start-failed`), the seconds actually applied, the command, the pinned harness
and its digest, and the content it ran against — and **no exit status anywhere**.
A causal failure carries the phases that completed before it with their real
statuses, and names the phases that did not run without inventing evidence for
them; the result settles **blocked** and is never published, judged or
authorized. A post-import failure holds the target through the same capability a
failed test uses, before any reference advance or integrated receipt.

**A later poll runs nothing**: the serving composition consults what it retained
before it materializes or executes anything. The temporary materialization is
disposed of once its diagnostic is in the answer, so repeated polls accumulate no
paths, and a disposal that does not succeed is named in the retained diagnostic
rather than reported as clean.

**And a tree that survives its disposal has an owner.** Naming it in a diagnostic
tells an operator it is there and leaves nobody responsible for it, so the
deployment registers the path with the diagnosis that named it and releases it
with its other handles — before them, in fact, so a store or Authority failure is
not what decides whether the bytes are cleaned up. A path is forgotten only once
it is actually gone; one that survives the release too is reported with its exact
location rather than abandoned a second time, and repeating the ordinary close
after the cause is fixed disposes of it. The diagnosis is never rewritten by the
cleanup: it says what was reported when the failure happened.

**A closed and reopened owner replays both holds without re-running the
command.** The causal custody is read back through the result's own public
reader; the post-import hold is read through the queue owner's own readers — the
blocked target, its account, its entries — and through the target's Git reference
and the Authority's receipts on the derived proposal. Both are driven: serving is
closed and recomposed over the same stores, ordinary sweeps follow, and the host
command count, the materialization count and the hold count all stay at one.

Successful integer observations are untouched and read back exactly as before.

### What an execution with no Run is, and is not

A deployment with no Run owner composes exactly the `/1` launch it always did and
takes every image default. That is the only thing an absent context means. Where
a Run owner **is** configured, an execution that names no Run is **refused**
rather than given the defaults — a fallback there would run somebody's work under
ceilings nobody chose.

**What an operator cannot do to a host hold.** In the legacy direct host
reconciliation account, explicit recovery
(`recovery.abandon_held_lease`) is a runtime-interruption leaf: it is reached
through the assignment a runtime was launched with and it checks that assignment
against the account the target is blocked under. A legacy post-import hold has no such
assignment, because that direct branch starts no integration runtime — so both
that verb and `held_status` refuse it as another account, and the blocked account
cannot be turned back into a grant either, since a blocked target is not open at
its fence. The hold, its entries, the result and the host counters are unchanged
by all of it. The queue owner's own readers do expose the hold, and the lower
trusted `abandon_lease` exists at the account boundary; what is absent is a
host-aware operator entrypoint, and its quiescence authority and exact scope are
for its owner to define rather than something this interface relabels. Managed preparation and apply do have
ordinary attempts and fixed assignments; see [Managed integration](#managed-integration)
for their retained cleanup, replay and unresolved-hold boundaries.

### What is not delivered yet

**Cumulative accounting and per-role or per-stage pools** are deliberately out of
scope. Nothing here is a balance, and no component sums these numbers.

**What suppresses a repeat, and what does not.** The failure's OUTCOME is in
owner custody: a causal failure settles the result **blocked**, a post-import
failure **holds the target** through the queue, and a reopened deployment reads
both — which is why resumed serving runs no command. The in-process retention is
an **additional cache** that stops the repeat inside one serving composition; it
is not the thing that makes a reopen quiet.

**The limits that remain are narrower than "durability", and there are two of
them.** The first is crash-before-record: no owner records the ATTEMPT itself, so
a process that dies between the command's failure and the owner's record leaves
nothing for the next composition to read, and the command will be tried once
more. That is not an exactly-once guarantee.

The second is that a host failure leaves **no terminal account for the stage**.
The reconciled branch answers `held` with no runtime, and the scheduler settles
capacity from episode endings and completions rather than from anything on this
path — so the stage stays `exceptional` and goes on holding the integration
capacity it was allocated. In a deployment with one configured integrator that is
visible to an operator as the next Run's integration being deferred, tick after
tick, with the capacity owner's own words: *every effective worker/principal
capacity is reserved or recovery-required*. The public `recover` operation is
offer-restart recovery and reports nothing abandoned and nothing recoverable,
because there is no interrupted runtime to recover — there was never a runtime at
all.

Both are written down in `stage_execution.HOST_OBSERVATION_CONTRACT` rather than
worked around, and neither is closed by this Job.

## The source/workspace boundary (W71917)

A production runtime receives exactly two trees of its own, and they are
different kinds of thing.

**One nominated source, mounted read-only at `/input/source`.** The manager
validates the directory the deployment nominates — absolute, canonical, its
own unaliased directory, not a symbolic link, with no linked ancestor, and
outside the manager's own workspace storage in both directions — and pins the
device and inode that validation saw. It then establishes an empty mountpoint
for it inside the assignment's input root and binds the nominated directory
over that mountpoint, read-only. Read-only is not a parameter: a worker that
could rewrite the work it was given could answer about the rewrite.

**One manager-created, manager-custodied, disk-backed workspace, mounted
writable at `/output`.** This is the same assignment-private workspace the
manager already allocated, adopted into the configured workspace group, with
the attempt's result root inside it — with two things now proved before a
runtime starts: that it is on real storage, and that its filesystem currently
holds the declared capacity.

### What the ordinary local path does not do

It does not walk, copy, snapshot, enumerate, hash or Git-process the nominated
source. Validating it costs one `lstat` and one `fstat` whatever is inside it,
so a repository with a million objects and an empty directory are the same
act. Nothing under the nominated path is opened; the one directory descriptor
the proof takes is closed without a single directory read.

This retires the ordinary copied-source bootstrap. Snapshot providers that a
caller explicitly asks for are unaffected — the dogfood operator still stages
and snapshots exactly as it did, because that is a copy somebody requested.

### The manager is Git-agnostic

The input manifest's source descriptor declares the boundary in its
`consumption` extension, under `baton.source-boundary/1`:

    "consumption": {
      "baton.source-boundary/1": {
        "delivery": "nominated-mount",
        "workspace": "disk",
        "profile": "git"
      }
    }

`delivery` and `workspace` are the manager's own words and it validates both.
`profile` is **bounded opaque text the manager never interprets** — it does not
compare it against a list, and it never probes the nominated tree to infer one.
A descriptor carrying no declaration is a *staged* source whose content the
manager measured, and mounting over one is refused rather than silently
allowed.

What the profile word means lives in `baton_v12.source_profiles`, which the
manager does not import:

- **`git`** — the worker clones from the read-only mount into a `checkout`
  directory inside its own writable workspace, and then verifies the base
  revision the assignment declared. The clone is composed with
  `--no-hardlinks --no-local`, which is not optional: `git clone` from a path
  on the same filesystem hardlinks its object files, so without it the
  workspace's objects would be the very inodes of the read-only mount. The
  verification is `git -C <checkout> rev-parse --verify <base>^{commit}` —
  a question about the worker's own copy, asked after the clone. Abbreviated
  base revisions are refused rather than expanded, because expanding one asks
  the repository which object to verify.
- **`generic`** — the mount *is* the source root, read in place. No clone, no
  inference, and nothing copied into the workspace; the workspace is for what
  the worker produces. A generic profile that names a base revision is
  refused, because its author believed a verification would happen that this
  profile never performs.

### Scratch is bounded; the workspace capacity is declared and proved

The runtime gets bounded private scratch — `/tmp` at 64 MiB and `/dev/shm` at
16 MiB, both `noexec,nosuid,nodev` — and nothing the assignment owes may rely
on it. **Checkout, build/cache, test artifacts, output and logs go to the
disk-backed workspace.**

That rule is enforced twice rather than documented once:

- `check_disk_backed` refuses a workspace on `tmpfs`, `ramfs` or `devtmpfs`,
  read from the kernel's own `/proc/self/mountinfo` rather than inferred. A
  memory filesystem answers "how much room is left" perfectly reassuringly,
  which is exactly why free space is the wrong question to ask it.
- `workspace_capacity` refuses a declared `max_bytes` that is **not strictly
  greater than the whole scratch bound** (64 MiB + 16 MiB = 83,886,080 bytes).
  A workspace that would have fitted in the scratch beside it establishes
  nothing about the five uses that must not rely on scratch; at the floor plus
  one byte, `/tmp` cannot hold the workspace even in principle.

The declared capacity is also checked against the filesystem: a declaration
the storage cannot currently meet is refused before a runtime starts, rather
than discovered by a worker halfway through writing an output.

#### The workspace bound is admission evidence, not a running limit

**Scratch is bounded by the kernel. The workspace is not bounded at all.**
`/tmp` and `/dev/shm` are tmpfs mounts carrying a size, and a worker that
fills one is stopped by the filesystem. `/output` is an ordinary writable bind
mount, and this deployment applies no byte or entry ceiling over it while a
runtime is running: `workspace_capacity` is checked at admission, `_capacity`
proves the backing filesystem has that many bytes free at that instant, and
nothing measures the workspace afterwards.

So, stated rather than implied: **a worker can fill the workspace's backing
filesystem after it has been admitted.** Size the storage behind
`workspace_storage` for that, and do not put it on a filesystem whose
exhaustion would take something else down with it.

The check is also **not a reservation**. Two assignments admitted against the
same filesystem each prove the whole declaration separately, so admitting both
does not prove the filesystem can hold both.

W71917 ruled this the MVP contract deliberately. A live ceiling over a bind
mount needs project quotas on the backing filesystem, a per-attempt loopback
image, or a storage driver whose size option this deployment can set — each of
which needs privilege or host configuration the rootless launch was built
without. True live byte and entry ceilings are separate, parked v12 hardening.
An earlier draft of this section called the value a quota and declared a
`max_entries` beside it that reached no mount, no runtime and no sweep; both
are gone, because a limit's name over no mechanism is worse than the honest
weaker contract.

### Restart, and what refuses before a start

Restart adopts the exact manager-owned workspace: the roots are re-proved as
this attempt's own real directories at their own paths under the configured
store, the boundary is composed over them again, and the existing mountpoint
is adopted rather than created a second time.

Immediately before the engine is called — on a first run and on a restart
alike — the boundary is re-proved against what is on disk. These refuse there,
with nothing started:

- a nominated source that has become a symbolic link, acquired a linked
  ancestor, stopped being a directory, or vanished;
- a nominated source **replaced** since it was proved: the path resolves to
  the same characters and a different inode, which is what the pinned identity
  is for;
- a workspace that moved, was replaced by a link, or is no longer a directory
  of its own;
- a workspace **replaced** since it was proved, including by another real
  directory at the same pathname: like the source, it carries the device and
  inode this manager observed when it allocated it, and a runtime started over
  a replacement would write its answer into material the manager never took
  custody of;
- a source mountpoint replaced by a link or by anything the manager did not
  establish;
- a foreign workspace root — including a home whose entry is a link to another
  attempt's workspace, which is still inside manager storage and is still not
  this attempt's.

Both roots are proved once more after adoption, immediately before the runtime
binds are derived, which is the last boundary this manager owns. The engine
then resolves each bind source pathname itself, and **that final interval is
not closed**: it is an accepted residual on a trusted host, ruled deliberately
rather than overlooked. Closing it would mean handing the engine an object
rather than a pathname, which needs a daemon that can reach this manager's own
namespace and would make the recorded mount source meaningless after the
manager exits — so the restart comparison below would have to change with it.

What that means for an operator: the deployment's trust boundary includes
whoever can write the parent directories of `nominated_source` and
`workspace_storage` between the manager's last proof and the engine's start.

What a restart deliberately does **not** claim: that the material behind the
nominated path is the material an earlier incarnation saw. The manager holds
no content identity for it, because it is ruled not to take one. A worker that
needs to know which revision it received verifies that itself, inside the
container, over the tree that is really mounted.

### Cleanup never removes what the manager did not create

A mountpoint is not a symbolic link, so a removal walk with `followlinks=False`
would descend straight through a live one. Cleanup therefore refuses any
directory on a different filesystem than the tree it is removing, before an
entry inside it is touched. In the ordinary arc this never fires — the bind
lives in the container's own mount namespace and the host-side directory stays
empty — and it is there for the case that is not ordinary.

## Provisioning the workspace group

A worker runs as the fixed non-root identity `65532:65532`, which is not the
identity the manager runs as. Its workspace is a host directory the manager
creates and the worker must be able to write. The one authority that crosses
that gap is a **group both sides hold**: the manager creates the workspace in
it, and the runtime is given it as a supplementary group.

Approver ruling M34630 fixes what that group is.

**The deployment provisions it. The manager never creates or modifies a host
group.** There is no code in this component that calls `groupadd`, and adding
some would move the authority boundary the ruling draws.

It must be:

- **dedicated** — provisioned for this and nothing else, so that granting it to
  a worker grants exactly workspace write;
- **non-authority** — no file outside the manager's own workspace storage is
  owned by it, and membership in it confers nothing. Concretely: it is not a
  login group, not the manager's primary group, and not a service group such
  as the container engine's socket group;
- **nonzero** — root is refused, and the refusal is not configurable;
- **held by the manager process**, as a supplementary group. The manager
  `chgrp`s workspaces into it, which requires membership.

A worked example, run by whatever provisions the host:

    groupadd --system baton-workspace          # dedicated: nothing else uses it
    usermod -aG baton-workspace baton-manager  # the manager holds it
    # and nothing is chgrp'd into it: it owns nothing until the manager
    # allocates the first workspace.

Verify the two properties the manager cannot verify for itself:

    getent group baton-workspace               # it exists and is named
    find / -xdev -group baton-workspace        # it owns nothing yet

## Configuring it, once

The gid is recorded in the manager's own control store, by the deployment,
before the first execution workspace is allocated:

    from baton_v12.worker_manager import configure_workspace_group
    configure_workspace_group(store, gid)

This commits the operation `workspace-group.configure` to the journal and
projects it into `meta`. It is idempotent: re-affirming the same group commits
nothing new.

**Changing it is refused.** A manager already holding workspaces adopted into
one group cannot be told the group is now another one without those roots
becoming unreachable to the workers they were prepared for. A deployment that
means to change the group initializes a fresh store — the same clean-boundary
rule the schema version is under.

## Using it

Nothing else supplies a gid. Every allocation and every launch reads the
deployment's own record:

    from baton_v12.worker_manager import configured_workspace_group
    group = configured_workspace_group(store)   # a WorkspaceGroup capability
    roots = assignment_workspace(group, storage, assignment_id)
    adapter = OciAdapter(..., workspace_group=group)

`configured_workspace_group` is the only way to obtain a `WorkspaceGroup`; the
class refuses to be constructed. That is what makes "the configured group" a
fact about the deployment rather than about whoever called.

## What the group does NOT give you

**The workspace group buys ordinary group-readable collection. It does not buy
custody.**

Setgid means what the worker creates lands in the configured group, so output
the worker leaves group-readable is output the manager can read, archive and
remove. That is the whole of it. The worker chooses its own modes, and a worker
that writes mode `0600` content — or a directory it alone can enter — leaves
material that the group alone cannot make inspectable, collectable or
removable, because the manager is not the owner and the group bit is not set
for it. This Job's own
`test_an_owner_only_output_fails_closed_rather_than_widening` drives exactly
that case and requires the manager to fail closed rather than widen the mode.

Failing closed is deliberate: a manager that `chmod`ed its way in would be
taking custody the deployment never granted it, and a manager that reported
such an attempt as cleaned up would be erasing material that is still on disk.

**Unconditional manager custody — the property that holds regardless of
worker-selected modes — is NOT what the configured group buys.** Approver
ruling M36166 named the mechanism (a short-lived manager-controlled custody
helper on the exact attempt directory; umask 002 is explicitly not it) and
created **W36540** to provide it.

**That provider has landed.** W36540 and its five children are closed
satisfying, and the manager composes custody into the ended-attempt path:
`custody.normalize_directory` runs on the exact attempt directory and nothing
else, as the same uid the worker ran as. It therefore OWNS every object the
worker created, and an owner may `chmod` its own objects whatever mode they
currently carry — which is what makes the property unconditional rather than
dependent on the worker having cooperated. The helper only normalizes; the
MANAGER still performs the removal, under the containment rules that were
always on this side.

So the two boundaries stay distinct, and it is worth keeping them apart when
reading a refusal: the configured group buys ordinary group-readable
collection, and the custody helper buys reach that no mode a worker chooses
can withhold.

With the group configured, the manager:

- creates the workspace at exactly `02770` in that group — setgid, so what the
  worker creates inherits the group;
- proves the canonical root still carries that group immediately before the
  engine call, because a grant established at allocation is not a grant at
  launch;
- composes `--group-add <gid>` for **execution runtimes only**, leaving
  `--user 65532:65532` untouched. A consent runtime receives no supplementary
  group.

## Credential sources are per-user and private (W52821)

The supervised operator command reads the provider credential it delivers from
**the invoking user's own files**, named by a registry that user owns:

    python3 tools/dogfood_operator.py \
        --grants GRANTS.json --evidence OUT.json \
        --credential-sources /home/<user>/.baton/credential-sources.json

`--credential-sources` replaces the old `--credential-file`. That operand named
one file whose bytes were returned for **every** provider and **every**
reference, so the trusted profile decided what a credential was and the command
then ignored the decision. The registry selects on the exact pair instead.

### Setting one up, per user

The registry and every file it names are that user's own private material.
Nothing here is provisioned by the deployment, nothing is shared, and nothing
belongs to the workspace group:

    install -d -m 0700 ~/.baton
    install -m 0600 /dev/null ~/.baton/anthropic.token
    # ...write the credential into it with an editor that makes no backup copy

    cat > ~/.baton/credential-sources.json <<'JSON'
    {
      "schema": "baton.user-credential-sources/1",
      "sources": [
        {"provider": "anthropic",
         "reference": "op://baton/dogfood-worker",
         "path": "/home/<user>/.baton/anthropic.token"}
      ]
    }
    JSON
    chmod 0600 ~/.baton/credential-sources.json

The `provider` and `reference` of each entry are **exactly** the ones the
grants file's `credential_profile` maps the attempt's slots to. The reference
is opaque — nothing reads a meaning out of it at either end — and it is matched
whole. The reader holds both to the same shape the manager holds them to when
it reads the profile — non-empty encodable text, with no character class and
no width of its own — so a provider like `vault/team`, or a reference longer
than a few hundred characters, is whatever the profile says it is at both
ends. Verify the two properties the reader will insist on:

    stat -c '%U %a %F' ~/.baton/credential-sources.json ~/.baton/anthropic.token
    # <user> 600 regular file   (twice)

### What the reader refuses, and why you may see it

| Situation | Outcome |
|---|---|
| No entry for the exact provider **and** reference | refused — an unknown selection has no fallback: not the only entry, not a provider-only match, not a default source |
| Two entries for one provider/reference pair | refused — a pair with two sources does not say which file backs it, and the whole registry is refused whether or not that pair is the one selected |
| A final symbolic link at the registry or a source | refused — `O_NOFOLLOW`, so a link is refused as itself rather than resolved into whatever it points at |
| Not an ordinary file (directory, fifo, device) | refused at the descriptor, after the open and before any read |
| Owned by another uid | refused — a source this user does not own is one somebody else may replace |
| Any group or other permission bit | refused — mode `0600`, because this material is read by this user and delivered to nobody |
| Unreadable, absent, or wider than the manager's bearer bound | refused — a value this command cannot hold whole is not one it delivers a prefix of |
| An I/O error interrogating or reading the opened descriptor | refused — the failure's kind is named and nothing else, because an `OSError`'s own text carries the filename |
| `--credential-sources` given to `--abandon` or `--retry-handoff` | refused — both endings read no registry and open no source, so the operand is a contradiction rather than a spare word |

Each of these that is *about a selection* names it the same bounded way,
described next: one fixed label and the two values' encoded-byte widths. (The
last row is not — it is refused before either value exists, so it names the
mode and the operand and nothing else.)

### What a refusal from the reader says about your two values

No refusal from the reader names a host path, because a refusal is prose and
prose travels. **For the same reason it names neither the provider nor the
reference** — not the whole of either, and not a leading part of either.

What you get instead is one fixed label and two byte counts — here, for the
`anthropic` / `op://baton/dogfood-worker` entry set up above:

    ... a provider identity and opaque reference of 9 and 25 encoded bytes ...

That is deliberate rather than terse. Holding both values to the manager's own
shape means they carry no width of their own, so a deployment whose profile
legitimately maps a slot to a multi-kilobyte opaque reference would otherwise
have put that reference into a sentence your terminal, your ticket and your
paste buffer all keep. A leading part is no safer: the reference is opaque
precisely because nothing at either end reads a meaning out of it, so nothing
at either end can say which of its bytes are the harmless ones.

**So when you see one, compare rather than read.** The two counts are the
encoded-byte widths of exactly the pair the trusted profile resolved, in the
same unit as the registry's own 64 KiB bound. A count that does not match the
`provider` or `reference` you wrote into `credential-sources.json` is the
column to fix; two counts that both match mean the values differ somewhere
inside, and `credential_profile` in the grants file is the authority for what
they should be.

### Dedicated Claude worker credential (01K)

Do not point a long-running Claude worker at the interactive host's
`~/.claude/.credentials.json`. Refreshing that login can revoke the access token
already copied into a running attempt; an atomic copy does not prevent server-side
revocation. Provision a **separate long-lived worker token**, never a copy of the
interactive login. Baton performs no login, refresh, expiry extension or write-back.

On a trusted operator terminal, run `claude setup-token`. The
[Claude authentication guide](https://code.claude.com/docs/en/authentication#generate-a-long-lived-token)
describes this headless token and its lifetime. Do not record that terminal or
paste the result into commands, deployment JSON, source control, messages or logs.
Use the actual issuance expiry, not a guessed future date. This Baton source uses
the native Claude credential-file representation so the token stays in a
read-only file, rather than a provider environment variable.

Create the source once, owned by the manager user, with mode 0600. For example,
the following reads the token without terminal echo and creates a new file
without overwriting any existing credential. The expiry prompt is Unix milliseconds
from the token's issuance record. The source must fit the existing 4096-byte token
source bound.

```sh
umask 077
mkdir -p ~/.baton
python3 - <<'SETUP'
import getpass, json, os
from pathlib import Path
path = Path.home() / ".baton" / "claude-worker.json"
token = getpass.getpass("Dedicated setup-token (hidden): ")
expiry = int(input("Token expiry (Unix milliseconds): "))
payload = {"claudeAiOauth": {"accessToken": token, "expiresAt": expiry,
                           "scopes": ["user:inference"]}}
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, "w") as output:
    json.dump(payload, output)
    output.write("\n")
SETUP
```

Add an entry to the existing private `baton.user-credential-sources/1` registry:

```json
{
  "provider": "claude-subscription",
  "reference": "dedicated-worker",
  "path": "/home/OPERATOR/.baton/claude-worker.json",
  "format": "claude-worker-oauth"
}
```

Use the exact provider/reference pair selected by the deployment's Claude
`credential_profile`; change that mapping explicitly if adopting the example
reference. The existing `claude` logical slot and `mounted-readonly` provider
contract remain unchanged. Keep the registry private (0600) and never add token
bytes to it. Entries without `format` retain their legacy behavior; they do not
receive the dedicated-source validation or an isolation guarantee.

Before container launch the source reader proves private file ownership and mode,
exact registry selection, bounded unambiguous UTF-8 JSON, a setup-token shaped
access token, inference-only scope, no refresh token and more than 7200 seconds
remaining validity. Missing, malformed, expired, near-expiry, public or ambiguous
sources refuse there with secret-free diagnostics. For provider invocations longer
than two hours, provision enough additional validity for the entire selected limit.
This local validation cannot detect server-side revocation or prove that an
operator supplied truthful expiry metadata; those remain operator responsibilities.

The registry also refuses duplicate JSON members, including repeated `path`,
`format` or `sources` members. It never resolves ambiguity by taking the last
value, and refuses malformed registry JSON before opening a credential source.

Each attempt receives the source as-is through Baton's existing private delivery
and matching read-only Claude consumer mount. Host login rotation does not reread,
replace or refresh that delivery. Existing context and adjacent session state are
unchanged. Renew an expiring dedicated token deliberately, then replace the private
source for future attempts; never rotate/revoke a dedicated token still needed by
a running attempt. Do not register the interactive login as this format or add a
`refreshToken` field to make it pass.

`sh v12/python/verify-worker-credential.sh` uses deterministic fixture tokens and
simulated provider revocation, plus the real source reader, launch credential
preparation and mount-policy checks. It does not prove live CLI authentication or
server revocation behavior. The owner performs the live check with the selected
Claude image: authenticate using this dedicated source, refresh a separate host
interactive login during the run, and confirm subsequent worker requests succeed.
No worker-image or provider-policy change is needed for the source-reader change;
install the reviewed host runtime before selecting the new registry format.

### Removing the shared `/run/baton/credentials` staging

**A deployment no longer stages credential material into a shared host
directory, and any surviving `/run/baton/credentials` staging on a host is to
be removed.** It was a place where one file, readable by whoever the directory's
mode admitted, stood in for every attempt's credential — which is the same
bypass `--credential-file` was on the command line.

On each host that ever ran the earlier arrangement:

    systemctl stop baton-manager                 # or however this host runs it
    find /run/baton/credentials -mindepth 1 -maxdepth 1 -print   # look first
    rm -rf /run/baton/credentials                # host side only
    # nothing is recreated: the manager makes its own attempt-private roots

Three things that path **still** means, and none of them is host staging:

- `/run/baton/credentials` remains the fixed **container-side** mount root,
  `credentials.CREDENTIAL_ROOT`. It is a constant of the manager's contract and
  not an operand, and each authorized slot is mounted at one entry of it.
- The host side of each mount is the manager's own **attempt-private** volatile
  root: mode `0700`, owned by the manager, one per attempt, holding one `0640`
  slot per authorized slot in the configured workspace group. It is created
  after the attempt is activated and removed, proved absent, at every ending.
- The user's own source files are read once, at materialization, and are never
  copied, staged, mounted or named anywhere the worker can see. Neither a
  bearer nor a host source path reaches a grants file, an evidence record, a
  lifecycle record or any worker-visible document.

## What it refuses, and why you may see it

| Situation | Outcome |
|---|---|
| No configuration recorded | `policy/denied` — a group inferred from what the manager happens to hold is not a grant |
| gid 0 | `integrity/schema` — root is the opposite of a dedicated non-authority group |
| A gid the process does not hold | `integrity/schema` — a group it cannot use is not one it was granted |
| Another group the process *does* hold | `integrity/schema` — usable is not configured |
| Reconfiguration to a different group | `policy/denied` — fresh store, not reconfiguration |
| `meta` and the committed operation disagree | `integrity/schema` — including a projection with no operation behind it, and an operation whose projection is gone. The two accounts are not reconciled; a disagreement this manager cannot adjudicate fails closed |
| The workspace root left the group between allocation and launch | `integrity` refusal *before* the engine is invoked |

## Verifying a deployment

The engine matrix takes the group from the environment, so a deployment can
run it against its own provisioned group:

    cd v12/python
    BATON_V12_WORKSPACE_GROUP=$(getent group baton-workspace | cut -d: -f3) \
      PYTHONPATH=src python3 -m unittest tests.manager.test_input_delivery

Unset, the fixture falls back to `os.getgid()`. That proves the mechanism and
says nothing about whether the group is dedicated or non-authority — which is
a property of a deployment and not of any code here. A malformed value is
refused rather than falling back, so a run that meant to prove a provisioned
group cannot silently report a login-group run instead.

## Engines: Docker only

Docker is the product and the acceptance target. Podman-specific support
(engine admission, absence phrasing, inspect vectors, the Podman half of every
engine test matrix and this document's Podman certification notes) was removed
on 2026-10-30 by owner decision under W384870 (T384870 M384888). The shared
OCI abstractions the Docker adapter uses are unchanged. The historical Podman
evidence remains in the Job records it was written to, including the
rootless-Podman workspace-group observation of 2026-08-29; it describes a
configuration this product no longer offers.

## Managed integration

Managed integration carries an ordinary child preparation through retained
candidate custody, independent judgments, private apply and final settlement.
The target repository remains under its local owner's control. A worker answer
alone establishes neither an accepted candidate nor a successful integration.

### Selecting the managed path

Set the boolean `"integration_preparation": true` in the stage-serving document
to select this path. Omission or `false` keeps the direct path; strings such as
`"false"` refuse. The selection requires a serving deployment, its integrator and
configured integration worker, including the actual Authority route/handler and
ordinary runtime, input and output configuration. An already-claimed legacy
parent cannot be converted into a concurrently claimed preparation child.

`v12/worker/Dockerfile.reconciliation` supplies the preparation recipe. It requires
an explicit selected `PROVIDER_BASE` with compatible Python and Git, copies the
ordinary worker and preparation entry/workload, and uses UID/GID 65532 with an
exec-form Python entrypoint. Select a base digest through the deployment's own
qualification process. There is no certified managed-flow image digest supplied
here: configuration selects behavior and does not prove an image is provisioned.

### Deterministic publication worker (REC-9)

An approved retained-output publication recovery is served by one dedicated
worker in the publication lane. It invokes no provider and is delivered no
credential. Install it once per instance:

1. Compose its worker document with
   `pool compose-worker --role publication --deployment <deployment.json>
   --worker-id <id> --participant <dedicated participant> --image-reference
   <image> --image-digest <sha256:…> --workspace-group <gid> --task-document
   <absolute path> --record <dossier path> --template
   output-publication-review/1 --into <new file>` (the recovery template its
   lane serves, named like every worker's template). The provider
   operands (`--cli-build`, `--network`, `--credential-sources`,
   `--credential`, the verifier-layout selection) are refused for this role.
2. Name that document in the instance's install document and run the ordinary
   one-operand bootstrap repeat. The repeat prepares the worker's private
   staging root (`<instance>/publication-staging`, mode 0700) with its other
   roots and registers the participant on the implementation route, where a
   recovery makes its fresh claim on the failed Run's Job. Naming the worker
   in the install document matters: a recovery's Run binding is prepared from
   that document, and a worker admitted only into `deployment.json`
   (`pool compose-worker --admit`) is not carried across that preparation.
   `pool add-worker W --instance I --request-id O --worker <document>` (04S)
   performs this step: it appends the document to the install document and
   runs the repeat.

A deployment configures at most one publication worker, under a participant no
other worker uses. The installed worker names the Job it was installed
against; each recovery is served under its own Job and the original Run's
task, derived per recovery and never written back to the configuration.

`v12/worker/Dockerfile.publication` is the recipe: the reference image's pinned
Python base, the ordinary worker, `publication_entry.py` and the frozen control
schema, UID/GID 65532, exec-form entry, no provider runtime. No image digest is
supplied or certified here; building and selecting one is a separate
deployment act.

A recovery Run is submitted under the ORIGINAL Run's input identity, which is
what the Job's ordinarily configured reviewer serves; no reviewer is
reconfigured for a recovery. The publication stage alone is held to its own
identity (the installed publisher's declarations bound to this recovery's Job
and original task), recorded on the admission. An instance with no servable
reviewer stops the admission, reserved and incomplete, naming the review stage.

**The supported sequence, from decision to verdict.** A running manager serves
the bindings it started with; there is no hot reload.

1. `run publication-inspect R`, then `run publication-decide R --approve`
   with the exact values the inspection returned. The approval records the
   decision, admits one linked recovery Run and amends the installed
   configuration with that Run's binding.
2. Restart the manager (`just start`). The new incarnation serves the amended
   configuration. Nothing is lost by the restart: every act below is derived
   from committed records.
3. The publisher claims the reused Job, adopts the approved original and
   answers. The manager measures and records the adoption, freezes and takes
   custody, and ends the publication by PASSING the Job to the review route.
4. The hand-off commits and the review gate opens. The Job's ordinary
   reviewer is offered the review stage and claims it on the review route.
5. Before the reviewer is started, the development-line owner freezes the
   approved candidate as a review checkpoint under its recovery fence (DESIGN
   REC-9, owner clarification 2026-11-23): the original producer never
   answered and was never released, so the freeze rests on the committed
   removal of its runtime, no later writer, an unmoved line and the exact
   approved head and base. The producer's writer is revoked in that operation.
6. The reviewer is delivered `recovery-review.json` (the hand-off, its digest
   and the reviewer-verification requirement) beside the read-only candidate.
   The whole review invocation runs against ONE absolute 3600-second
   deadline measured from the moment the worker begins it: source
   observation, scratch preparation, the private copy, the required check and
   the provider are all charged to it, and what remains is re-read
   immediately before each launch. Ending a command's descendants may take
   up to 5 seconds, and that grace is charged too: every command's own
   deadline is 5 seconds short of the invocation's.
   EVERY command of the review runs under the worker image's command
   supervisor (`/opt/baton/bounded_command.py`, in the read-only root):
   the worker's own run of the task's verification command in a private
   copy; the provider itself; and each shell-tool command the provider
   chooses to run. The provider CLI is started with that supervisor as its
   shell prefix, so it hands every such command to it -- foreground,
   backgrounded, or moved to the background by the CLI -- and each is ended
   at the owner-selected 900-second per-command bound or the invocation
   deadline, whichever is sooner. A supervisor adopts every descendant of its
   command, including one that left the command's session, ends them all at
   the bound and after an ordinary exit, and records whether a scan of the
   process table then found none; a background process does not outlive the
   command that started it. A supervisor that started and left no finish
   record is an unfinished command. A command still running when its bound
   passes is a timeout whatever status it then leaves: the supervisor reads
   the clock after it sees the command ended and before it believes that
   ending, and the worker applies its own clock to the supervisor's answer.
   This is a bound on work, not a sandbox, and it is not a security boundary
   against the reviewer: the supervisor runs as the same user as the command.
   A supervisor that is killed leaves a start with no finish, which is
   counted; a command that rewrites the supervisors' records is NOT detected
   by them. What still bounds such a command is the provider's own
   supervisor, the invocation deadline and the
   container's cessation. A worker image without the supervisor refuses a
   required review rather than running it unbounded.
   The provider is told the check's outcome. The report must claim the
   hand-off digest. An `accepted` verdict is published only when the required
   command passed and every command of the review was observed to have ended
   with its descendants; the manager additionally holds an acceptance whose
   frozen result does not carry the worker's own passed, bounded run of the
   approved command and a clean account of its commands. Any other verdict is
   the reviewer's own.
7. `run publication-status R --decision-id …` reports the original failure,
   the recovery, the custody, the review (stage, reviewer, recorded verdict)
   and any owner item as separate statements.

**A stopped original must be removed before it can be recovered.**
`settle-stopped` is retain-only: it returns the workspace token and leaves the
producer's stopped container, its pending cleanup and its line's active
writer. `publication-inspect` therefore reports such an original as NOT
eligible, before any approval, and its answer carries a `continuation` naming
the next command. With the manager stopped:

    run settlement-preview RUN --instance <instance.json> \
      --attempt ATTEMPT [--phase PHASE]
    run settlement-remove RUN --instance <instance.json> \
      --attempt ATTEMPT --digest DIGEST --reason "why"

The preview is read-only. It derives the stage, episode, worker, runtime and
allocation from the attempt's recorded state (asking the engine only to
describe the exact recorded container when the record is `uncertain`) and
prints the plan -- what would be removed, the recorded and observed runtime
state and the action -- with its `digest` and the exact removal command.
`settlement-remove` requires that digest: it recomputes the plan under the
instance guard and refuses `stale settlement preview` when the recorded or
observed state no longer produces it, so nothing is removed blind. It then
runs the serving composition's own abandonment ending for that exact attempt:
the runtime is removed and proved absent, the workspace is retained and the
token returned. A refusal names the reason (running, unobservable, never
started, no allocation). The command exits non-zero unless the runtime is then
recorded destroyed with settled cleanup. Repeat `publication-inspect`; an
eligible answer no longer carries a `continuation`. A producer that faulted
and was never settled is ended the same way.

**Engine/runtime loss (02U).** When the engine could not describe an
attempt's container, its runtime is recorded `uncertain`, its allocation
`recovery-required`, and `settle-attempt` and `start-phase` refuse. With the
manager stopped and the engine answering again, `settlement-preview --job
--attempt` asks the engine about the exact recorded container. If it is
stopped (exited), the plan action is `record-stopped-then-remove`:
`settlement-remove` records that positive observation through the ordinary
reconciliation owner, removes the runtime, and -- once cleanup is settled --
releases the `recovery-required` allocation exactly as the scheduler's own
reconciliation would. `settle-attempt` and then `start-phase` (or `cancel-job`)
proceed as for any ended attempt. A container still running, one the engine
cannot describe, or one reported absent while the record is `uncertain`
refuses by name and keeps the allocation.

The engine can also report the exact container absent by id, while the record
says `uncertain`. In that case the preview says the state is UNCERTAIN and plans
`confirm-absent-then-discharge`. The removal asks the engine again, by id, under
the instance guard. It then records that observation (`uncertain` -> `destroyed`,
the one move owner ruling 2026-12-12 admits), settles cleanup and releases the
allocation. An empty listing never counts as absence. An engine that cannot
describe the exact container refuses, says UNCERTAIN, asks you to check the host
and names the exact preview command to run again.

Stopping the manager for these commands does not need `instance lossless-stop`, which
refuses while any runtime is uncertain. Use supervisor control:
`baton-v12-stack instance stop` (or the host's service stop) sends SIGTERM, the tick in
flight finishes, and serving exits.

The command is safe to repeat. The identical command (same Run, attempt and
digest) after success answers the committed result with no new effect,
whatever `--reason` it carries; one interrupted after its intent finishes the
act. The ending is also declared in the control store before anything is
removed, so a fresh preview after a lost reply plans
`finish-declared-removal`, and the removal answers `"replayed": true`: it
uses the declaration's own reason (reported as `reason`), declares nothing a
second time and removes nothing twice. A serving manager, in this or any other
process, excludes the command: it takes the instance's manager guard exactly
as serving does and is refused before it declares or removes anything.

**When the review does not conclude.** A recovery cancelled or expired during
review stops the reviewer through the ordinary cancellation pass. Once the
reviewer is positively stopped the owner who decided is delivered one
`publication.review-item`: the published custody and frozen candidate are
retained, no verdict exists and nothing is retried. Its `remaining` member
spells the `settlement-preview` and `settlement-remove` invocations for the
stopped review attempt, which are the same commands as above. A review-only continuation from a
completed publication is not a command of this build; it needs a new owner
decision.

### From preparation to an honest final result

The scheduler reserves one integration actor. The composition registers one root
and planned prepare/apply memberships, commits immutable preparation intent and
creates the child Job with its replay identity. That child receives an ordinary
offer, claim, attempt, fixed assignment and committed admission before runtime
start. The parent's apply remains planned and unclaimed during preparation.

Read-only accepted inputs and the measured immutable request travel through the
ordinary worker boundary. Separate worker and harness processes derive the
combined, base and isolated trees and run the configured causal sequence. The
coordinator does not run the merge or candidate harness. The measured outputs
include the exact derived Git objects and modes needed for later materialization.
An older collection missing that output cannot be repaired by silently rerunning
candidate code on the coordinator.

Positive quiescence, output freeze, accepted intake, retained custody and ordinary
cleanup precede adoption. Adoption binds the retained report, candidate, request,
task, assignment, source and harness; it survives removal of the execution root.
Frozen output alone is insufficient. The child relinquishes its claim before
the parent claims. The retained derived proposal then becomes the subject of
three configured independent `JudgmentExecution` instances with ordinary scoped
receipts. Preparation success does not substitute for these judgments.

After approval and grant-bound admission, managed apply runs the pinned harness
against the approved candidate in a private checkout. The worker receives the
original Run's inputs and limits, with neither a target mount nor Authority
sessions. After the command, the worker checks the same revision, tree and index,
then compares actual file bytes, types and executable modes with the approved
Git objects, including extra or missing files. A clean checkout of another
revision or a change hidden from Git status fails this proof.

Both preparation and private apply preserve the original Run's per-command
`host_verification` default of 300 s and explicit `verification_command_seconds`
override. Relocation does not substitute the distinct `integration_verification`
default of 1800 s or `provider_turn` default of 3600 s. Git tooling retains its
separate deployment deadline of 300 s. Managed commands use a dedicated process
group with bounded termination; signal exits retain the observed shell-compatible
status (128 plus the signal number). Missing status is neither success nor a
command that never ran.

The manager collects and retains apply output and proves cleanup/exclusion. The
local target owner imports verified objects, rechecks the live grant and
atomically updates the configured Git ref together with its exact publication
receipt ref. Coordinator settlement, the Authority integration receipt, lease
release and fenced parent handoff/gate discharge precede root closure and
capacity release. Only that completed owner chain produces a successful final
result. Automatic scheduler release waits for the integration root's ending;
the transactional release guard and quarantine remain in force.

### Capacity is named, not duplicated

A managed integration runs more than one execution under a single integration
stage allocation. The Job store therefore holds two additive relations:

- `integration_capacity_roots` — one row per registered orchestration, bound by
  foreign key to the stage allocation the scheduler actually wrote. A root for
  a reservation nobody made cannot exist.
- `integration_capacity_members` — one row per phase. `prepare` is the
  configured integration actor's own separate Job, offer and attempt; `apply`
  IS the parent episode's attempt, and registration refuses a plan whose apply
  names anything else.

The scheduler's occupancy is untouched. Other Runs go on seeing one occupied
integrator, and no new lane, principal or pool worker is introduced. At most
one member is admitted or `recovery-required` at a time, enforced by a partial
unique index rather than by a reader that remembers to look.

**What an operator sees.** `integration_capacity_of` answers the root and every
membership, including between phases — the gap after a preparation ends and
before an apply is admitted is capacity that is still held, and it reads that
way rather than looking free.

**Releasing that capacity.** Every registered root's release is guarded inside
the scheduler's own release transaction, including the validated
integration-completed branch. A completed parent stage says nothing about a
preparation still running under its reservation. Quarantine (`require_recovery`)
remains available while members are open, because uncertainty is exactly when
capacity must stay held and visible. Allocations nobody registered keep their
existing behaviour entirely.

### Ending a member takes evidence, not a sentence

A membership is excluded only on a proof resolved from the owner that can
answer it:

- `fenced-before-start` — the attempt was cancelled before it ever ran, proved
  through the Worker Manager's `unstarted_cancellation_of`, which requires the
  fixed assignment, the committed cancellation intent, the Authority's own
  fence, a `cancel-requested` execution axis, no attached runtime and no
  committed `runtime.start`. It is never `quiescent` or `destroyed`.
- `runtime-destroyed` — the runtime was positively observed gone. A
  `quiescent` runtime has stopped executing and still EXISTS; `uncertain` is
  the manager saying it does not know. Neither excludes anything.

`recovery-required` is entered by its own operation and left only through an
ending with one of those proofs. What an execution DID (`succeeded`/`failed`)
is recorded separately from whether it is excluded, and neither is read off the
other.

### The portable phase contracts

`baton_v12.integration.managed_execution` decides three documents and performs
nothing:

- the **task** — the phase's execution identity and assignment, the Run's own
  resolved execution limits (from the Job Manager's own resolver, compared
  against its rebuild rather than re-derived here), immutable content and
  harness digests, the declared command sequence, and for an apply the real
  preparation it follows. It carries no host path, argv, mount or image.
- the **report** — three answers that are never read as each other: a
  **measured** integer status from a command that ran; a report **collected
  without a status**, tagged with why; and **no report at all**. The completed
  prefix and the not-run suffix must together be exactly the declared sequence
  in its order. A missing status never becomes `0`, and no exit code is
  invented.
- the **result** — a claim about one phase, never a settlement. Which target
  verb it earns is still decided by the owners that hold the target, against
  the live grant at that moment.

Documents crossing any boundary — composed here, read back from the store, or
arriving from a relocated node — pass through the same adoption owners, which
rebuild them from their own fields and refuse anything the rebuild does not
reproduce.

### Upgrading the integration coordinator store: 5 → 6

The coordinator schema moved from 5 to 6 to hold two relations:

- `managed_integration_results` — **one portable result**, carrying the same
  result-state vocabulary the existing `integration_results` uses, with the
  same relationships between state and content: a reason belongs to a held or
  blocked record, causal observations are retained whether or not they passed,
  a published result names its own derived proposal, authorization is
  evidence-bound, and an imported result names the entry it came through. A
  managed result is a distinct admitted *representation* of the same thing, so
  an operator reading one state machine is reading both.
- `managed_integration_phases` — the preparation and the apply that produced
  it, one row each, bound to the result by foreign key. They are accounts of
  executions, not results of their own, which is why they do not compete for
  the result key.

**A result is created empty and its phases attach afterwards, each by its own
journalled act.** That is the accepted sequence: a preparation runs, is
retained as a complete readable custody record on its own, and an apply
follows it later — without rewriting the creation act, which replays exactly
whatever has attached since. An apply is bound to the preparation *retained
beside it*: it must name that execution and import exactly the content that
preparation actually collected. Sharing a result row is not parentage.

**Every managed row is bound to the journal that made it.** Reading one
rebuilds the exact signed request from the rows as they stand — the result's
identities, each phase's stored task and report — and asks the journal whether
that is what it recorded. A substituted digest, a deleted phase row or a state
nobody journalled a transition to is refused rather than answered, in both the
read and the replay.

Both hold content-addressed artifacts — digests, declared logical locators and
closed portable documents. A coordinator absolute path, an inode or a container
id is exactly what must not travel in a result another machine will apply.

**The upgrade is an act you choose, and opening the store is not it.** A
writing `IntegrationStore.open` against a schema-5 coordinator refuses and
names the upgrade; it does not migrate. That is deliberate — a process that
migrated on open would upgrade a live deployment at whatever moment some
command happened to run.

To perform it:

```python
from baton_v12.integration.store import upgrade_store

upgrade_store(path, incarnation="operator-1", clock=clock)
```

It answers `{"from_version": …, "to_version": …, "upgraded": …}`. Running it
against an already-current store is an ordinary answer with `upgraded: False`,
not an error — two operators doing the same sensible thing is a thing that
happens.

**What it checks before it changes anything.** The same ownership decision an
ordinary adoption makes: the store's metadata, and its whole owned shape —
missing, extra AND altered objects each refuse, leaving the database exactly as
found. A store this build cannot describe entirely is not one it carries
forward on the strength of a version stamp.

**What it preserves, it preserves by not touching.** The step is CREATE-ONLY.
No existing table is altered, no row is rewritten, no lease is ended. A live
lease held across the upgrade is the same lease afterwards and an entry
mid-import is where it was — which a migration that rebuilt `integration_results`
or `leases` could not promise.

**Read-only opens understand both shapes and upgrade neither.** A status
process can read a schema-5 coordinator and a schema-6 one; ask it
`store.schema_version` or `store.managed_results_available()`. A schema-5 store
has no managed results and never had any, and asking for one is answered as
that rather than raising `no such table` from inside a query.

`result.managed` is a queue custody kind, so the journal walk behind
`lease_of`, `entries_of` and `target_of` reads a coordinator carrying managed
acts normally. The queue names and positions those acts; it does not re-own
them, exactly as with the six older `result.*` kinds — `managed_result_of` is
their owner.

**One result per submission per target snapshot, in either representation.**
That key spans `integration_results` and `managed_integration_results`, and
SQLite enforces uniqueness per table only — so both writers claim it inside the
one target-global transaction, with each table's own constraint remaining as
the structural backstop. **Both readers refuse a double representation too**: a
store that somehow came to hold one submission on both sides cannot be read as
either, because a writer's care is not a property of the bytes a later reader
finds.

### Publishing a collected phase onto a target

`tools/integration_placement.py` is the one local interface that may put a
managed phase's collected bytes on a target, and it belongs to the node that
holds that target. A worker's output carries no Authority session, no target
capability and no authority to refresh a grant.

`LocalTargetPlacement` is composed at the node from what that node already
has: the coordinator, the Worker Manager control store, the wired integration
profile, the configured repository and reference, and **three separate
capabilities that do not substitute for one another** —

- a **materializer**, which turns a collected content digest into a local
  revision. It is a capability rather than a path operand, because a location
  operand would be the worker choosing where the bytes come from;
- an **execution owner**, which obtains positive exclusion from the runtime
  adapter on the node that ran the exact phase, binding the assignment, the
  attempt, the start operation, the runtime identity and the frozen collected
  content. A worker's own stop report, a stop order, an elapsed timeout and a
  runtime belonging to another coordinator can all be true while the execution
  is still writing; none of them is this answer;
- an **authorization owner**, which says whether the derived candidate was
  independently approved. A measured worker report says the harness passed. It
  does not say anybody approved publishing the bytes.

`publish_collected_integration` then proves, in this order, with everything
before the swap leaving the target exactly where it was:

1. the **whole immutable request**, including the settlement, owned through the
   coordinator's own settlement rule — so malformed caller input cannot produce
   a partial effect and then fail validation;
2. the managed result, read through its own owner, which proves it against the
   journal that made it, and which must name this target and the admitted
   revision it was reconciled against;
3. the phase's report, which must be a **measured success with nothing left
   unrun**;
4. **positive exclusion** from the execution owner, agreeing with this
   manager's own durable row about the same attached runtime, and with a
   committed `runtime.start` behind it;
5. the **approved derived candidate**, from the authorization owner;
6. where this publication already stands;
7. the content, materialized locally from its digest — deliberately before the
   grant check, so the step that takes time happens outside the window that
   must hold at the moment of mutation;
8. the **live grant, at the canonical mutation boundary**;
9. the compare-and-swap, **against the admitted old revision** — never against
   whatever the reference currently says;
10. the settlement, the second of the two grant cutpoints.

**An apply is admitted with its grant and its authorization.** Before a managed
apply is admitted into the capacity root at all, the Job Manager proves two
further facts beyond the preparation and the membership: the coordinator's
**live grant** for the target, entry, lease and fence the apply will run under
— read from the coordinator, because a lease id with a fence is a value a
caller can repeat — and an **authorization owner's** answer that the derived
candidate was independently approved over exactly the content that preparation
collected. The grant **and** the approved candidate's identity both ride the
admission's operation signature, and the candidate is retained on the
membership, so an admission under another grant or over another candidate is a
different act rather than a replay of this one. The grant is proved *after* the
authorization owner is asked and immediately before the row is written, because
asking that owner is a call that can change the world. A
preparation carries neither: it writes no target, and capability it has no use
for is capability nobody should hold.

That is a separate boundary from the publication gate below, and neither
substitutes for the other.

**The entry this settles is bound to the submission.** A live grant says this
node may write the target; it does not say which queued work the bytes answer.
The entry's own admitted identities — authority, Job, line, checkpoint,
verdict, proposal, result and their digests — are compared by name with the
managed result's. Content prepared for one submission cannot settle another
entry that happens to hold a valid lease.

**Restart and partial effects.** The publication keeps a durable account of its
own in `managed_publications`: the operands it is about, the revision it will
import, and how far it got (`intended` → `swapped` → `settled`). The intent is
committed **before** the swap, which is what makes a crash in that window
answerable.

The call answers an `outcome`:

- `published` — the swap and the settlement both happened;
- `replayed` — this exact publication is already recorded settled. Nothing is
  materialized and nothing is swapped, and the answer carries the revision this
  publication actually imported rather than whatever the target says now. A
  retry naming a different lease, fence, entry or settlement is refused rather
  than recorded as a second account;
- `resumed` — the swap committed and the settlement did not. The swap is **not**
  performed again: a compare-and-swap that committed cannot be undone by this
  interface, so a resume finishes only what is missing.

Whether the target's current revision is *this publication's own swap* is
decided against the **recorded state**, never against the reference. A
materializer proves what content **is**; it cannot say who moved a reference,
and neither can the reference itself.

**Intent is not proof of effect, and neither is the reference.** A target back
at the admitted old revision is equally consistent with "the advance never ran"
and with "it ran and something moved the target back". So the **target owner**
is the capability that both applies the change and remembers it — one boundary,
because an effect and a receipt written by two acts can disagree. Its closed
answer is one of three:

- `applied`, with an immutable receipt bound to this publication;
- `not-applied`, which is a *positive* exclusion of a delayed effect and the
  only thing that makes a second attempt safe;
- `unknown` — and this interface keeps that uncertainty, refusing rather than
  issuing a second compare-and-swap on the strength of the current reference.

An unavailable owner, an answer about another publication, and an `applied`
answer carrying no receipt all refuse.

**A receipt proves a past effect, not current content.** After a recovery
answers `applied`, the target is re-read: if it no longer holds that revision,
the call refuses rather than settling an entry over content the target does not
have — and it does not repeat its own effect either. Asking the owner to
recover is itself a call that can change the world, so the live grant is proved
**after** that work and immediately before any apply.

**Whatever is checked last is what is true.** The final target read happens
*before* the live grant, and the apply follows immediately with nothing in
between — reading a reference is itself a call that takes time, and a grant
proved before it is already stale by the time the effect runs. And before the
settlement, on **every** path — fresh, recovered or already-recorded — the
target is verified to hold what this publication published: an owner's
`applied` answer can be truthful while the reference moved between its effect
and its reply, and an entry is not settled over content the target does not
have. The effect is retained and never repeated; drift refuses.

Refusals that follow an effect-capable call deliberately do **not** claim
nothing changed: the owner may have done something this interface did not
observe, and saying otherwise would be exactly the unfounded certainty those
branches exist to avoid.

**The local target owner.** The managed composition uses real Git target and
publication-receipt operations. The ref advance and its operation-bound receipt
are one atomic target-side update. Recovery uses that receipt to identify the
effect; a ref pointing at the desired commit is insufficient. Deterministic
qualification exercises this owner against disposable local Git repositories;
it does not certify a remote target backend.

**A recorded swap is never performed a second time.** If the swap is recorded
and the target has since moved, the call refuses rather than advancing again or
settling over a target that no longer holds what was published.

Every one of those states is proved against the coordinator's journal when it
is read: the intent act signed over exactly these operands, each effect act the
state claims, and no effect act the state does not claim.

### Failure, restart and operator recovery

Reopening replays committed identities and owner evidence. Accepted cutpoints
include retained preparation adoption and derived publication, a target effect
before coordination settlement, an Authority receipt or recorded failure before
root closure, and reopening an already completed result. These continuations
finish the missing owner acts without repeating the target update. A mismatching
request or owner record refuses instead of obtaining replacement identities.

A known failed start with an identified runtime uses the actual manager's
cancellation, fence and failed-start cleanup owners. Membership ends only after
ordinary retained cleanup completes; unfinished teardown remains available for
retry with the root held. Final known preparation failure cancels planned apply
and produces an exceptional parent result without inventing a parent runtime.

A measured apply harness failure retains its report and cleanup evidence. A zero
exit with a changed checkout is also a verification failure; its measured zero
stays zero. The failure owner checks the report against sealed bytes and accepted
custody, binds the actual phase and candidate, and journals the reason. It refuses
its own target entry and releases its lease/capacity without a publication.
Success-dependent gates remain closed; the known apply-failure path preserves
its parent fence and Authority gate rather than reporting a successful handoff.
Forged or non-owned failure reports cannot authorize that settlement.

**Unknown runtime means human inspection is required.** When the initial failed
start identified no runtime, the ordinary sweep reports that a worker may still
exist and that human inspection and cleanup are required. Its action detail names
the exact Run, Job, attempt and start-operation identities, and the current
runtime identity or an explicit unknown. Inspect those identities through the
deployment's authorized owner/runtime surfaces and preserve the report. Unknown
does not mean absent. Restart preserves the report and capacity/apply holds.
Later runtime visibility does not rewrite the original receipt or authorize a
second launch. There is no automatic late-runtime attachment, cleanup convergence
or release command supplied here; human cleanup and subsequent release require
their existing operational authority.

**Uncertain target effects remain held.** The target is blocked with the live
lease and root retained, exact publication/result/attempt identities and a human
inspection instruction. The composition does not issue a second compare-and-swap,
roll back, invent a not-applied receipt or automatically repair the unknown effect.

### Qualification and remaining limits

The complete managed flow is qualified with deterministic providers and engine
simulation at their normal boundaries, real local worker/harness processes,
ordinary disposable Authority/Job/Control owners, retained custody, scoped
judgments and actual disposable Git target/receipt operations. This establishes
the selected local behavior, not actual OCI/runtime, live-provider, image or
remote-backend qualification. Other bounded OCI evidence in this manual retains
its own scope; it does not certify this combined managed flow.

General partial-delivery recovery remains unproved. Expanded adversarial
identity/artifact/custody cases, causal/timeout/limit permutations, two-Run
combinations and uncertain-ending/leader-first/TERM-resistant shutdown coverage
are deferred to v13 and unproved. Existing integrity and cleanup checks remain;
deferral neither passes an omitted case nor fixes a known defect. The selected
evidence is not exhaustive recovery or a suite-wide pass.

### Fresh attempts and optional conversation reuse

The minimum recovery path uses a fresh provider conversation in a new isolated
attempt. For this path, implementation worker configuration uses
`baton.v12.single-worker-deployment/4`, with no `provider_context` member and no
reserved `provider-context-receipt` output declaration. The ordinary staged
deployment supports these worker configurations, including multiple configured
workers and per-Run bindings. The worker creates a private provider home and
does not pass session-resume arguments. The repository's retained checkpoint
and attempt lineage are separate from the provider conversation.

This is a configuration for new context-free work, not permission to downgrade
an already context-bound attempt. Its existing context binding cannot be removed
to bypass admission or finalization checks. Unknown previous execution remains
held until positively excluded through the applicable runtime and authority
owners. Recovery is explicit; failed Runs are not automatically relaunched.

Accepted deterministic abandonment evidence stops and fences an unfinished
correction, restores its retained checkpoint, revokes its writer, ends its
abandoned episode, and lets ordinary serving allocate a fresh assignment. The
same recovered Run proceeds through independent review and integration, with
its retained result still bound to the corrected publication. Uncommitted
scratch from the explicitly abandoned attempt may be discarded; the retained
checkpoint and earlier accepted effects remain attributable. The managed
integration recovery described above completes missing settlement without
repeating a recorded target update. Unknown runtime and uncertain target-effect
holds remain manual recovery cases.

Separate deterministic context-enabled evidence proves useful code correction
through independent review, managed preparation, judgments, apply and authorized
import. Its counted manager reopen closes and reconstructs the composition and
Job/Control handles after a durable result and destroyed original runtime.
Positive original provider-call and engine-start counts remain unchanged after
reopen and continued serving; the distinct correction executes once. Synthetic
duplicate observations are rejected. This is manager recomposition within one
process using deterministic provider/verifier subprocesses and simulated OCI,
not host or power-loss exactly-once proof.

Production conversation reuse is optional and remains unqualified by the
deterministic proof. A production profile still requires retained managed
qualification evidence and independent acceptance. A candidate profile may execute
only under its explicitly selected one-run grant (one open and one restore).
The ordinary fresh path is unchanged and does not depend on context receipts.

Contextual open and restore now emit `baton.provider-context-receipt/3`.
Successful process/result status, exact session and invocation identity, accepted
custody, stopped runtime, fenced writer and all other provenance checks remain
required. A missing or changed reported model label does not fail a contextual
turn. The requested model remains bound; `observed_model` holds the actual bounded
safe label when present, otherwise null. `model_diagnostics_digest` hashes the
supplied `model` and `modelUsage` members using UTF-8 JSON with sorted keys,
ASCII escaping and compact separators; absent members remain absent.
`provider_result_digest` hashes the exact terminal bytes. Full usage diagnostics
remain in private provider output. Certification checks these measurements against
retained provider output. Readers still accept historical `/1` and `/2` receipts
under their original strict model contract; historical failures are not rewritten.

For conversation-specific state filenames, select
`baton.claude-context-profile/2` with, for example,
`state_paths: [".claude/projects/-output/{conversation_id}.jsonl"]`.
The manager substitutes only this exact filename marker from its committed
conversation UUID. There is no globbing or directory substitution. All required
files, bounds, immutable generation pins and cleanup checks still apply.
Profile `/1` preserves literal paths, including literal braces. Profile changes
produce new identities; do not reinterpret a retained generation or overwrite a
consumed grant. Changed worker bytes require a correspondingly bound runtime
artifact before any selected live use. Deterministic evidence establishes neither
actual provider restoration nor cache savings, model attribution or production
enabling.

## Runtime-attempt deadlines

The Worker Manager exposes a deadline API for deployment orchestration. The
caller selects a policy before runtime start, decides when to observe expiry,
and explicitly advances its action and any unfinished cleanup. These calls do
not install a background timer or enable a deadline by default. Per-Run
provider-turn and verification-command ceilings keep their existing meanings;
an interrogation timeout still records only that the manager stopped waiting.

### Selecting and preserving the policy

Trusted manager configuration can supply this policy when starting an activated
attempt. The variables below are the deployment's existing store, adapter,
attempt identity, authorized input root and recorded attempt policy digest:

```python
from baton_v12.worker_manager import request_runtime_start

request_runtime_start(store, adapter, attempt_id=attempt_id, inputs=inputs,
    deadline_policy={
        "policy_digest": recorded_attempt_policy_digest,
        "policy_generation": 1,
        "duration_seconds": 900,
        "action": "cancel",
    })
```

The policy has exactly these four members. Duration is a positive whole number
of seconds, generation is a positive integer, and the digest must match the
attempt's recorded policy. The action is `report-only` or `cancel`. The manager
persists the fixed assignment, policy and its own start/deadline instants before
calling the runtime adapter. The duration runs from that persisted manager
instant; a delayed start or manager restart does not extend it.

Omitting `deadline_policy`, or passing `None`, pins no deadline for a new start.
A start retry must supply the same selection: omission after selecting a policy
is a conflicting change, as is replacing a pinned `None` with a deadline. A
committed legacy start without a pin stays unconfigured and cannot acquire a
deadline retroactively. A new start under an already reached `cancel` deadline
is refused.

### Observing expiry and advancing its action

`deadline_of(store, attempt_id=...)` reads the immutable pin. `None` means an
activated attempt is still unpinned; a pin whose `policy` is `None` records an
explicit no-deadline selection. Only a configured deadline can be observed.
For that attempt, the deployment's orchestration can use:

```python
from baton_v12.worker_manager import observe_deadline, advance_deadline

reached = observe_deadline(store, authority_port, attempt_id=attempt_id)
if reached is not None:
    result = advance_deadline(store, authority_port, agent, adapter,
        attempt_id=attempt_id,
        retention_policy_digest=retention_policy_digest)
```

`observe_deadline` returns `None` before expiry and commits the first reached
observation at or after expiry. It accepts no caller timestamp. A new observation
requires the matching live assignment and an eligible unanswered attempt; stale
or terminal attempts cannot acquire one. Repeated observations replay the first
committed fact. Observation alone does not stop execution, cancel an assignment,
discard output or change a worker disposition.

`advance_deadline` requires that committed observation and applies only the
persisted policy. `report-only` returns it with no cleanup or gate discharge.
`cancel` records the cancellation intent and obtains the Authority fence before
cooperative cancellation/stop and exact runtime removal. The agent must support
`cancel`; the adapter must support `stop`, `destroy_deadline` and directory
custody, including its custodian image identity. The Authority port and its
underlying session must support gate discharge (`satisfy_gate`); a callable port
wrapper alone does not establish that the session operation is installed.

An exception from the cooperative agent cancellation or runtime stop is retained
as bounded diagnostic evidence. Deadline cleanup can continue after that failure
only by confirming the same assignment/runtime and committed cancellation intent,
then positively resolving the same Authority cancellation operation again. It
does not require an unreachable worker to recover. Authority or manager failures,
changed identities and unknown runtime facts still prevent unsafe progress. The
ordinary cancellation API keeps its existing error behavior.

### Retention, retries and settlement

A genuine intake receipt continues through ordinary retention cleanup. Without
a receipt, deadline cleanup preserves the untrusted output directory and records
retained custody. It does not invent a worker disposition, intake receipt or
abandonment. Output arriving concurrently holds cleanup for its actual owner.
Uncertain start/engine observations and unsettled credential or launch providers
keep cleanup pending and capacity held. Resolve those facts and retry with the
same attempt and retention policy; a returned advance result alone is not proof
that cleanup finished.

For a runtime that started, local lane release requires positive exact runtime
absence, provider settlement and committed output custody. The Authority's
quiescence gate is a separate durable step. `advance_deadline` attempts its
discharge after cleanup commits; an interruption can leave local cleanup complete
while the remote gate still blocks replacement.

`deadline_cleanup_of(store, attempt_id=..., retention_policy_digest=...)` validates
the committed receiptless deadline cleanup proof. Once it exists,
`discharge_deadline_quiescence_gate(store, authority_port, attempt_id=...,
retention_policy_digest=...)` carries that exact proof to its gate. Retrying this
call, or `advance_deadline`, after a lost remote receipt does not remove the
runtime again. A genuine receipt uses the ordinary cleanup and gate-discharge
owners instead. An attempt proved never to have started uses the existing
six-fact no-start cancellation proof; it does not fabricate runtime absence or
a gate discharge.

## Retained verification recovery

An install document may declare `recovery_verification` with exactly three
members: `context`, `declaration`, and `destination`. `context` is the
`baton.v12.recovery-verification-context/1` document (working directory,
environment, tool and runtime identities) whose digest the owner approves;
`declaration` is the existing validated recovery-analysis worker declaration;
`destination` names the owner for renewed failure items. Unknown members and
context revisions are refused before installation effects.

Bootstrap preserves this configuration when adding successor bindings. The
shipped stage composition constructs the verification runner over the instance's
own stores and private `recovery-verification/` directory. Ordinary manager
sweeps and restart reconciliation drive materialization, execution and the
durable review handoff. Without this explicit configuration the verification
pass is disabled. Compute an approval digest with
`python3 -m tools.recovery_execution context.json`; changing the declared context
after approval cannot authorize execution in the changed context.

A committed verifier result with a missing recovery account is reconciled on
the next pass without rerunning the child. An intent with no committed result
remains unknown; reconciliation does not invent a result or open the review gate.

A recovered reviewer receives `recovery-review.json` in its pinned input root.
It carries the retained candidate identity, attributable verifier account and
handoff digest. The review workload includes it in the provider prompt and
requires the substantive report to echo `recovery_digest`; the host compares
that digest before recording a verdict. Missing or foreign evidence holds the
review, and a rejection remains a rejection. Ordinary reviews retain their
existing three-member report.

The review-line owner can freeze the original released writer after retained
cleanup, using its committed release fence without reopening its assignment.
The line must not have advanced and its frozen base/head must equal the approved
retained candidate. Changed lines refuse instead of reviewing different bytes.

## Retained output publication recovery (W385695 checkpoint 1, REC-9)

`run publication-inspect R` and `run publication-decide R` are the owner's
surface for a Run whose implementation COMPLETED and whose output publication
then failed — provider exit 0, the producer's own required verifier exit 0, and
no frozen result, no custody and no owner item, because the proposal exceeded
its declared byte ceiling and the producer refused it before signalling
completion. Both verbs name the failed Run, its implementation stage and the
episode; the attempt, the original bytes and every digest are resolved FROM
those selectors. There is no `--actor`, no `--scope` and no path operand.

    run publication-inspect RUN --store … --authority-uuid … --incarnation … \
      --control … --authority … --instance … \
      --stage STAGE --episode N [--participant OWNER]

    run publication-decide RUN … --stage STAGE --episode N \
      --participant OWNER --decision-id ID --approve|--hold|--deny \
      --expect-attempt … --expect-selection-digest … \
      --expect-candidate-base … --expect-candidate-head … \
      --expect-output-digest … --expect-output-bytes … \
      --expect-producer-status 0 --producer-verification WORD… \
      --context-digest … --declaration-digest … \
      --profile output-publication-review/1 --profile-digest … \
      --stage-word publication --stage-word review

Inspect is read-only and opens the Job store read-only, the control store
read-only and the Authority read-only. It reports a canonical selection digest
and every standing HOLD rather than the first one: a missing, unreadable,
replaced or substituted original, an unsettled host writer, an uncertain
runtime or resource, a completion envelope, an output inside the original
1048576-byte ceiling or past the selected 104857600-byte one, an unqualified
producer attribution, or a candidate the source owner cannot correspond. The
producer's `result.json` is reported as producer evidence and never as
acceptance; the substantive reviewer still owes its own verification and tests
under 3600 s per invocation and 900 s per command.

Decide records one attributable approval, hold or denial, authorized by the
`approve` capability in the Job's OWN effective scope, bound to the exact
selection digest. The same decision id with the same operands replays; with
different operands it collides. One failed publication has one approved
recovery.

**An approval admits one linked recovery Run when the instance can serve it.**
The boundary composes the real owner ports, re-establishes the trust root and
reuses the original open Job. With a deterministic publication worker
installed and a servable reviewer it reserves, submits and binds one recovery
Run (see "Deterministic publication worker" above for what follows). Without
them it returns a HELD PREREQUISITE naming what is missing: no Run identity is
reserved, no binding is published and no offer is issued, and `reserved` is
`false` — do not read a returned Run id as a Run. Ordinary `create`, `submit` and `fresh-attempt` cannot
name the recovery profile, template or stage vocabulary; each is refused by
name by the owner that holds it.


## Offline Job and Run status

An installed instance needs no running service to answer `status` or `tui`:

```sh
"$DEST/distro/baton-v12-stack" status --instance "$DEST/instance.json"
"$DEST/distro/baton-v12-stack" tui --instance "$DEST/instance.json"
"$DEST/distro/baton-v12-stack" status --instance "$DEST/instance.json" --json > export.json
```

These clients and `manager status` share the durable `read_status` library API.
It opens existing stores read-only and reads recorded results and decisions;
it neither starts execution nor refreshes runtime state. Worker activity retains
its source observation time. Missing or unreadable stores are not replaced by
an old export. `status.json` remains the periodic publisher's atomic export,
with its existing readiness checks. Use `status --snapshot`, `monitor`, or
`python3 -m tools.job_tui --status export.json` for explicit file diagnostics
and replay. Ordinary `job create --schedule` can queue a Run while the manager is
stopped; submitting and reading do not start it.

### Settle an exact ended attempt without starting another phase

Use the installing owner's OS account and the canonical installed selector:

```sh
<installed-command> run settle-attempt <run-id> --instance <instance.json> \
    --phase <declared-phase-or-stage-id> \
    --attempt <exact-attempt-id> --request-id <stable-owner-operation-id>
```

This action works while the manager serves. It requests settlement through that
manager and waits up to 30 seconds; a pending response names the durable request.
Repeat **all the same operands** after a pending response, lost reply or restart.
The receipt identifies the authenticated owner, Run, Job, phase, episode,
attempt, exact runtime/token cleanup and released allocation. Reusing an operation
with changed operands refuses. A retry after a concrete safety refusal rechecks
that same selection; it does not select a later attempt.

The container must already have ended. Settlement verifies its exact identity and
termination, retires it through the engine, proves absence and writer exclusion,
returns its token and releases only its allocation. It does not wait for token
expiry. This includes a review answered `unable` with sealed evidence and no
usable report. Terminal facts, sealed output, findings and prior phase outcomes
remain evidence; settlement supplies no review verdict. A recorded `running` or
`uncertain` runtime is first reconciled through the engine's own answer about
the exact container — an owner `docker stop`, `kill` or `rm` performed while
the manager was down leaves exactly such a stale record, and the settlement
then proceeds over the exited or removed container. A container the engine
still reports running, or one it cannot describe, refuses with the actionable
check and keeps capacity held; an unsettled start, unknown/surviving writer or
recovery-required allocation refuses the same way. Provider health and
eligibility holds are not cleared.

Every declared phase is served, including `design` and `design-review` (owner
ruling 2026-12-07, see [OWNER-ATTEMPT-CONTROL.md](OWNER-ATTEMPT-CONTROL.md)).
The attempt is resolved through its recorded allocation to the worker that
actually ran it: a design attempt settles through the worker that ran it in the
implementation allocation lane, and a design-review attempt through its worker in
the review lane, exactly as implementation and review do. Any worker may run
either; a configured role restricts nothing (owner ruling 2026-12-22). A runtime that an
earlier `settlement-remove` already destroyed proceeds to the same settlement,
which binds the committed ending rather than refusing to revisit it. The owner
may stop or kill a running container directly through the engine, even
mid-write — after `take-manual-control` has fenced automatic continuation —
and then settle the exited runtime; the stop never depends on cleanup having
succeeded, and nothing is fabricated for the interrupted turn.

Settlement neither cancels the Run nor starts/reopens a phase. If another attempt
is wanted, issue a separate deliberate `run start-phase R` after settlement;
that operation retains its own admission, custody and authority checks. For a
superseded phase (for example an interrupted design the owner will not retry),
use `take-manual-control` and `close-job` with an explicit comment; the released
worker is ordinary capacity the next eligible Run claims. The older
`settle-stopped` command retains its existing contract; `settlement-remove` takes
the Run, attempt and preview digest (02U, above).

### Run role assignment (SCH-3a)

Ordinary `job create --schedule` and `job schedule` accept repeated
`--implementation-profile NAME` and `--review-profile NAME` operands. Names must
be installed for that role. The admission freezes their exact profile digests;
when omitted, the existing single-profile requirement is unchanged. Use
`--provider-diversity preferred|required` to state the review requirement.
Different subscriptions to one provider do not satisfy `required`. Preference
ranks available cross-provider reviewers first, then permits same-provider
independent reviewers. Exact profile, principal and context restrictions still
apply. Pool separation labels never grant a fallback.

The first allocation binds a worker to the Run and role. Corrections and manager
restarts keep that binding and wait when its worker is occupied or unavailable.
New assignments choose the least recently assigned eligible available worker,
with never-assigned workers first and stable worker ID breaking timestamp ties.
Continuation does not advance that timestamp. Worker/principal capacity remains
exclusive; subscription references are not capacity slots.

The authenticated installing owner can change one role after the old role's
allocations have settled:

```sh
baton-v12-stack run reassign-worker RUN_UUID --instance /absolute/instance.json \
  --role review --expected-worker OLD_WORKER \
  --worker NEW_WORKER --request-id UNIQUE_OPERATION_ID
```

Retain these operands before dispatch. Exact retries authenticate again and
return the original receipt; changed operands refuse. The expected old worker
fences stale decisions. Live or recovery-required reservations refuse the act.
The target must satisfy the frozen profile and hard independence requirements.
Reassignment changes no source, Job, other role, prior attempt or retained
context. Context restoration still validates producer, principal, profile and
exclusive use through the existing context owner.

New ordinary Runs and parked-Job nominations retain the registered project's
source and the installed starting revision in their admission snapshot. The
starting revision comes from explicit `line_declared_base`, or the single
unambiguous installed Run base when that default is absent. It is frozen before
Job creation/selection and reused on interrupted admission. Moving the source's
HEAD or expanding the worker pool does not change that revision.

`--implementation-worker` selects execution capacity and sticky assignment; its
folder need not be registered as another project source. Additional workers still
need qualified profiles, distinct principals and the applicable Authority route.
Run creation preserves capacity added through `pool admit`. Each Job receives its
own persistent workspace from the frozen project source. A reused Git checkout
must have that exact source as its origin, even when another project contains the
same commit. Existing Runs and historical receipts retain their original source
semantics; pool expansion does not reassign them or move their contexts.


## Take manual control of an ordinary Run

Use the installed owner account and its canonical instance selector:

```sh
baton-v12-stack job take-manual-control J --instance /path/to/instance.json --request-id TAKEOVER_ID
baton-v12-stack run start-phase RUN_UUID --instance /path/to/instance.json --phase implementation --request-id START_ID --body "Optional instructions"
baton-v12-stack run start-phase RUN_UUID --instance /path/to/instance.json --phase review --request-id REVIEW_ID
```

Retain each operation ID for retries. The command authenticates the installing
account and requires its configured owner's `start-phase` capability in the Job
scope. When a manager serves, it processes the request between sweeps. A pending
response is not acknowledgment: retry the same operands for the durable receipt.
After acknowledgment, automatic phase admission is fenced. The receipt's
`in_flight` list identifies already allocated/admitted attempts allowed to finish;
these attempts may still be preparing, running or settling. No successor inherits
that permission. `control_mode` and the takeover receipt remain visible with the
manager stopped, and the text viewer displays the control mode.

Explicit Start selects only the named phase, using the existing custody,
independence, dependency and execution-limit checks. Starting implementation does
not automatically start its downstream review after takeover. Takeover preserves
the ordinary Run UUID, Job, history, failure evidence and all review requirements.
It is also available for an ended failed Run, but does not erase cancellation,
expiry, final integration disposition or unsafe runtime holds. Start can recover
an ended phase without replacing its historical ending.

Start serves implementation, design, review and design-review phase contracts.
The declared template phase name, stage ID or unambiguous kind selects the
existing phase instance; its name does not select new retry semantics. An
implementation Start on a line left dirty by an interrupted writer retains the
partial tracked and untracked edits as the line's own interruption commit
(author `Baton owner Start`) and continues from that exact head. A
design-review Start re-reviews the current retained design after the failed
reviewer ended — before launch, or interrupted after launch and settled with
`settle-attempt`. A `design` retry resumes its draft against the original brief
until owner approval. No draft means reuse the original inputs. Progress is
retained with its attempt provenance and does not count as acceptance.

Takeover is not closure. After execution and runtime cleanup have ended, the
installed owner can explicitly close an ordinary Run under manual control:

```sh
baton-v12-stack job close J --instance /path/to/instance.json --participant OWNER --request-id CLOSE_ID \
  --outcome satisfying --rationale "Candidate landed via independent offline review."
```

`job close J` first checks the Job closure's own operands (outcome, participant
capability, rationale), so a request it would refuse closes nothing. It then
closes each of the Job's Runs that is under owner control, including an open
host Run (an open host phase refuses, naming `run finish-host-phase R`); the
rationale is each Run closure's comment and its operation identity is derived
from `--request-id`. Finally it closes the Job with the stated outcome;
replaying the same operands returns every receipt. It refuses, naming `job
cancel J` and `job take-manual-control J`, while any Run is still live, and
never turns a cancellation or SATISFIED into DONE. Run verbs such as `job cancel
J` act on the Job's current Run (an open host Run, else the selected Run); `--run
R` names another Run of the same Job, and more than one candidate refuses.

The owner needs `close` capability in the Job scope. Direct early closure on an
automatic Run refuses without taking control implicitly. Running attempts,
outstanding allocations, pending phase starts and unresolved runtime cleanup
refuse closure. A failed implementation with an unstarted review can be closed
once these obligations have settled. Closure adds an owner, timestamp and exact
nonblank comment; it does not replace phase results, evidence or receipts.
Retain the operation ID and exact comment for replay, including after restart;
changed operands or a second closure request refuse. Future dispatch and phase
starts remain fenced after restart. Run details show closure alongside the
original execution outcome (including FAILED), rather than reporting success.

Archive and restore remain separate visibility actions, and they apply to
Jobs (code: Works), never to Runs: an archived Job and all of its Runs leave the
default view together and appear with `--archive archived` or `--archive all`.

```sh
baton-v12-stack job archive JOB --instance /path/to/instance.json
baton-v12-stack job restore JOB --instance /path/to/instance.json
```

`JOB` is the display id (e.g. `037`) or the full Job id. A Job is archivable
once it has a terminal outcome (closed, satisfied elsewhere, integrated or
owner-marked DONE) and every one of its Runs has ended (completed, cancelled
and settled, failed or superseded); a refusal names the failing condition and
the command that resolves it (`job mark-done J`, `job close J --instance <instance.json>`,
`job cancel J` or `job withdraw-replacement J`). A Run superseded by
`replace-run` leaves the default view at once (`--archive all` shows it). The retired Run-level `archive-job`/`restore-job`
refuse and name these verbs; their earlier receipts are honoured read-only (a
Job all of whose Runs were archived that way stays archived until restored).
Restore makes the Job visible again; it does not reopen execution. Existing
research-only MANUAL containers keep their `close-job --instance ... --job ...`
command without the ordinary closure operands.

### Prerequisites between captured Jobs

Ordering and nomination are separate. Use full Job identities in the same
Authority and project. Retain a fresh UUIDv4 request and its operands before
invoking a mutation; retry with exactly those operands after an interrupted reply.

```text
baton-v12-stack job prerequisite add J2 --instance I --requires J1 --request-id UUID
baton-v12-stack job prerequisites J2 --instance I
baton-v12-stack job dependents J1 --instance I
baton-v12-stack job prerequisite remove J2 --instance I --edge EDGE_UUID --request-id UUID
baton-v12-stack job mark-done J1 --instance I --request-id UUID --reason "Successful owner disposition"
```

Add edges before nominating J2 with `job schedule J2`. Every remaining
prerequisite must have a selected, fully admitted Run with canonical successful
DONE. Accepted review, manual closure, cancellation, archive and failure alone
are insufficient. A blocked nominated Run consumes no worker allocation. The
manager discovers completion and removal on subsequent scans and resumes its
normal scheduling. An unselected Job stays parked.

Remove an edge while J2 is parked or nominated and waiting, before its first
allocation. Removal preserves history and changes neither J1 nor J1's other
dependents. An interrupted nominated removal retains an admission fence and is
resumed by the manager; an interrupted nomination must first resume its retained
`start-work` request. Request identity collisions refuse without changing edges.

`mark-done` is an explicit successful owner disposition of an existing Run,
including a MANUAL Run. It requires settled execution, cleanup and selections;
it cannot mark an unselected Job or manufacture a Run. It preserves unsuccessful
execution and disposition history and fences future Start/allocation on that Run.
It does not assert integration or independent review occurred. Existing canonical
integration DONE remains authoritative. Status reads show prerequisite evidence,
removal history and observation time; reading status never nominates or schedules.

The same command also accepts a historical preparation failure with the initial
`pending` cleanup value when the runtime owner proves that the exact attempt
failed preparation, has no runtime or start intent, and cannot launch later, and
its exact allocation was released as `launch-failed-before-runtime`. No producer
or reviewer rerun is needed. Missing or ambiguous evidence, live attempts,
`blocked-on-intake` or failed cleanup, and unsettled other episodes still refuse.
This records only the owner's successful Run disposition; it does not change the
attempt's failure, cleanup axis, retained custody or independent review evidence.
Use the existing `job mark-done J --instance I --request-id UUID
--reason "Owner disposition"` (J: the Run's Job) with a retained UUIDv4 request; exact retries return
the original receipt.


### Direct MANUAL review of retained failed implementation

For a settled verification-failed implementation, `start-phase --phase review`
can take manual control, retain one owner message and external verification,
and admit independent review on the **same Run**. It starts no implementation,
analysis or repeated producer verification. It does not turn the failed attempt
into a success. An open ordinary Run under manual control shows **MANUAL**;
its failed phase remains visible. Use the existing `settle-attempt` command when
status identifies an outstanding ended runtime, and `take-manual-control` to
inspect/fence a still-running Run before selecting its next phase. Unknown or
live writers continue to block admission.

The candidate file has exactly these fields (use full retained Git object IDs):

```json
{"attempt_id":"EXACT_PRODUCING_ATTEMPT","base":"FULL_BASE_SHA1","head":"FULL_RETAINED_HEAD_SHA1","correction":null}
```

The verification file is a concise UTF-8 JSON document. `argv` is the command
actually run against that head; `supplier`, `context` and `report` identify who
obtained the evidence, where, and the result. This is an owner-supplied assertion,
explicitly labelled as such, not a claim that Baton's adapter observed that run.
The authenticated supplying owner is recorded separately. The original failed
command and its status remain in the adoption custody receipt.

```json
{"schema":"baton.owner-verification/1","attempt_id":"EXACT_PRODUCING_ATTEMPT","base":"FULL_BASE_SHA1","head":"FULL_RETAINED_HEAD_SHA1","argv":["sh","v12/python/verify-manual-direction.sh"],"status":0,"supplier":"Slawomir","context":"isolated checkout at the exact retained head","report":"6 collected, 6 executed, 6 passed; retained output inspected"}
```

Exact operator invocation, with `INSTANCE` and `JOB` set to the selected installed
instance path and full Run UUID, and the two files prepared above:

```sh
baton-v12-stack run start-phase "$RUN" --instance "$INSTANCE" --phase review --request-id manual-review-20261205 --provider claude --body "Adopt the retained candidate and supplied verification; review independently against the original acceptance criteria." --candidate /srv/baton/manual/candidate.json --verification /srv/baton/manual/verification.json
```

Select a provider that the installed pool declares for this phase. Provider
nomination is checked against the immutable profile and all producer principal
exclusions, then rechecked at allocation. An explicit nomination may reassign an
existing settled role through the normal audited reassignment operation. Running
or unresolved allocations still refuse. Omitting `--provider` preserves the role
binding and normal eligible selection.

The returned Start receipt binds the candidate, original producer/failure/custody,
external evidence bytes/digest, supplier and authenticated owner, phase and provider.
The same message and evidence reach the reviewer's inbox. Review uses the normal
Docker worker, checkpoint, attribution and verdict path. A passed external command
is neither substantive acceptance nor permission to integrate.

Retry exactly the same operation and operands after a pending response or lost
reply; a committed result replays even if the original input file is gone when
using its retained `--evidence '{"path":...,"digest":...}'` reference. The convenience
`--verification` option reads the file to calculate that reference on each call.
Changed operands, foreign/stale candidate or evidence, wrong digests, missing
custody, uncertain writer exclusion and ineligible providers refuse explicitly.
A pending Start retains its exact inputs and must be resumed with those operands.
A non-null `correction` remains the existing prepared-patch input for implementation;
it is never silently applied to the Git candidate covered by external verification.
Owner `close-job --comment` remains a distinct disposition from reviewed integration.

Offline boundary smoke (no host venv, Docker, network or temporary executable):

```sh
sh v12/python/verify-manual-direction.sh
```

The two field-labelled integration tests model reply-size `df82b7b5` and TUI-prefix
`249e09c6` as distinct small candidates with failed original verification and an
externally run syntax check. They are deterministic simulations, not a replay of
private field bytes or evidence of modifying either live Run. Both reach substantive
independent rejection when the supplied syntax check cannot justify the still-failing
required verifier. A lost reply after custody/routing replays the same review.

### Transition a mixed pool to two-hour Run admissions

Use this procedure on a disposable installed copy first. The installing owner's
OS account must control the canonical `instance.json` and installation paths.
Finish or safely settle running attempts, then stop the stack with its normal
`stop` command. Stopping the supervisor alone does not settle a container: the
transition requires the canonical status to show no running or uncertain work.
It also holds the manager-instance and configuration-publication locks.

A pool may contain workers composed against different historical Jobs and
one-hour/two-hour policies. Ordinary creation now compares their shared input
on the newly generated Run's Job, rather than requiring their bootstrap Job
names to agree. Installed manifests and historical Job bindings stay intact.
Other input, task, output, profile and independence checks still apply.

From the installed command (or the prepared interpreter's `tools.pool` module):

```sh
<installed-command> pool policy-identity --deployment /absolute/deployment.json
<installed-command> pool transition-policy --instance /absolute/instance.json \
  --request-id pool-two-hours-001 --expected-configuration PRINTED_IDENTITY
```

Retain the identity and exact command before the second invocation. The command
adds an explicit execution-policy selection to each design, implementation and
review worker in both installation inputs and deployment configuration. Workers
previously added only to deployment are retained in the installation inputs with
their existing configured identities. It
supports only the standard 3600/7200-second provider policies with the existing
900-second ordinary-verification policy. Unknown policies and mismatched
installation inputs refuse. It changes no worker ID, participant, principal,
profile, image, credential reference, installed manifest, Run, attempt, role
assignment or pool generation. This policy selection is deployment authority;
Run data alone cannot authorize an unconfigured policy.

New admissions select the two-hour policy. Dispatch and reconciliation use each
Run's recorded policy and effective limits, including existing one-hour Runs and
historical attempts. This command never extends an existing Run or token. After
success, start the stack normally. Create a new Run with a fresh retained UUIDv4
and request file, selecting `baton.v12.job-template.design-code/2`, installed
Codex design/implementation profiles and an independent Claude review profile:

```sh
<installed-command> job create --schedule <ordinary-instance-and-task-operands> \
  --template baton.v12.job-template.design-code/2 \
  --design-profile CODEX_DESIGN_PROFILE \
  --implementation-profile CODEX_IMPLEMENTATION_PROFILE \
  --review-profile CLAUDE_REVIEW_PROFILE --provider-diversity required
```

Repeat profile flags to select additional eligible profiles. Profile names are
installation-specific; subscription names do not identify workers or establish
independence. The Run freezes its eligible profiles and the scheduler retains
individual worker/principal identities. Design approval and code review remain
separate ordinary workflow gates.

If interrupted, keep `pool-policy-transition.json` and repeat the **same**
transition command, including its original expected identity and operation.
The journal resumes either partial configuration publication, rejects unrelated
drift, and returns the durable receipt. A lost reply after receipt publication
also replays. Do not hand-edit a policy digest, remove the pending journal, run
bootstrap over the instance, or substitute a new operation to bypass a pending
one. Dispatch, stack startup and competing configuration publication are fenced
until retry completes. Repeating a completed transition does not reapply it.
An existing Run's creation retry uses its original UUID, request file and
operands; it returns its original receipt and does not adopt the new policy.
### Abandon an unadmitted ordinary Start

After explicit `take-manual-control`, an authenticated owner may use:

```text
run withdraw-start RUN_UUID --instance /absolute/instance.json \
  --start-operation ORIGINAL_CALLER_OPERATION --request-id RECOVERY_OPERATION \
  --reason 'Diagnosis no longer needed; retain the original refusal and history.'
```

Use the exact original caller operation, not a phase or prospective attempt ID.
The command works stopped or through the existing serving manager. `withdrawn`
is the completed receipt; `withdrawal-pending` retains a permanent admission
fence and reports the existing owner operation requiring settlement. A client
`pending` response only acknowledges a queued request. Retry identical operands
for recovery; never issue a replacement recovery identity. A changed reason or
actor conflicts. Admitted Starts must use their ordinary ending paths.

Withdrawal preserves candidate, verdict, refusal and routing history and creates
no attempt. Once its receipt is complete and other guards are settled, use the
existing `close-job --request-id ... --comment '...'`, then `job archive J` once the Job has a terminal outcome.
Closure remains a separate delivery statement and does not assert execution
success. Status and monitor detail expose pending/withdrawn selections and reasons
without retrying them. This procedure does not authorize operations on a field Run.

For a retained-candidate review Start, withdrawal also checks the producing
attempt, the exact adoption record and any checkpoint frozen from its writer.
If Start changed the reviewer, use the ordinary owner reassignment to restore
the worker named by the original binding, then retry the identical withdrawal.
The Run stays in MANUAL control. Withdrawal of a review Start leaves its
verification evidence in custody. An outstanding implementation-successor input
requires separate custody settlement. When the delivery has already succeeded
independently, the owner's existing mark-done command and evidence determine
the successful disposition after withdrawal.

### Ended-attempt writer trust profile

The approved ended-attempt writer proof targets source base `81f018fd` and local
Linux Docker. Live qualification and field installation are separate selections;
these changes do not retire the field workaround. Claude remains
`mounted-readonly`; Codex was `seeded-retained` at that base. Superseded
2026-12-08 (Work 00H): new Codex launches select `seeded-refreshed`, which
delivers the current subscription credential at every new attempt by replacing
only the credential leaf of the retained home. Live subscription refresh is
verified by the owner after rollout.

A selected instance uses single-worker deployment `/8` (provider `/7` plus
`writer_trust` and `writer_instance`) or `/9` (layout `/6` plus those fields). Every worker in the
instance must select the same absolute administrator-owned manifest path. The
control store pins its digest on first admission and refuses later changes.
Do not change the manifest to bypass an outstanding hold. Existing `/6` and `/7`
instances retain conservative recovery; mixing them with this profile refuses.
Qualification must start with no outstanding legacy launch/token holds.

The manifest is a regular root-owned file, with root-owned ancestry and no
non-owner write access. Its closed shape is:

```json
{
  "schema": "baton.writer-trust/1",
  "profile": "systemd-local-host-observable/1",
  "endpoints": [{"socket": "/run/docker.sock", "engine_id": "PINNED-ENGINE-ID", "pid": 1234, "uid": 0, "gid": 999, "mode": 432}],
  "trusted_uids": [0, 1000],
  "managed_roots": {"instance-one": ["/srv/baton/instance-one"], "instance-two": ["/srv/baton/instance-two"]}
}
```

The numbers and paths above are illustrative, not deployment defaults. `mode`
is decimal (`432` is `0660`). Pin every qualified endpoint and daemon PID,
actual engine identity, explicitly trusted manager/administrator UIDs and disjoint
managed roots keyed by explicit instance identity. Every governed path must fall
inside its instance's physically resolved roots. A daemon restart changes the observation selection and requires
qualification; it does not authorize reinterpreting outstanding receipts.

The bounded unprivileged collector requires a systemd-managed local host
`docker.service` and observable MainPID, ExecStart executable/listener projection,
active/running state and `docker.socket` Listen/active/listening-or-running projection.
PID 1 must report root-owned systemd; the pinned daemon must report root-owned
dockerd through public process status. No executable/fd/namespace proc links are
required. The closed supported startup grammar is direct `/usr/bin/dockerd` or
`/usr/sbin/dockerd`, `-H`/`--host` (or `--host=`), and optional
`--containerd=/run/containerd/containerd.sock`. Wrappers, alternate config paths
and other switches hold as unsupported. `/etc/docker/daemon.json` must be readable
(or positively absent); its hosts and the socket unit must account for every
pinned Unix endpoint. Configured TCP endpoints hold. Public Unix/TCP tables must
be readable and complete; missing pinned listeners and extra observed listeners
matching docker*.sock alternatives in configured endpoint directories hold.
API endpoints are derived from the closed service/socket/daemon projection, never
exempted by a runtime path prefix. Other listeners (such as snapd or internal
Docker metrics/libnetwork sockets) are not attributed as API endpoints by name. Unrelated public TCP listeners
are not attributed to dockerd without fd evidence. Hidden root-created endpoints
remain outside SEC-1. Matching engine ID and physically resolved engine-root
backing corroborate host correspondence. These projections are an explicit
observability prerequisite, verified by preflight as the manager UID, not an
administrator manifest attestation or a claim from simulated tests.

The collector compares bounded mountinfo projections for self, PID 1 and dockerd,
including IDs and roots, and checks initial identity UID maps for all three.
Missing, unequal or changing projections hold; only their digest is retained.
This corroborates the qualified host-context assumption, not general namespace
identity. Private roots, translated namespaces and unqualified host configurations
remain unsupported even if some projections happen to match.

The collector also requires readable Linux process status, complete
local `files` or `files systemd` NSS account/group enumeration, successful
per-account `getent initgroups` lookup, effective POSIX ACLs and
`fs.protected_hardlinks=1`. The selected filesystem semantics are ext4, XFS,
Btrfs and tmpfs; governed persistent storage retains its existing disk-backed
requirement. Rootless/userns-remapped Docker, remote engines, network/plugin
volumes and unqualified filesystem/namespace translations hold. Procfs or ACL
restrictions may make the profile unavailable to the manager UID. Do not add
privilege or change permissions to obtain a passing observation: return the
bounded qualification issue for disposition.

Under a separately selected installation/qualification, run the read-only
preflight as the actual manager UID with its normal Docker context:

```sh
<distro>/baton-v12-stack admin writer-preflight --configuration /absolute/writer-trust.json
```

From source, use the prepared interpreter with `-m tools.stack_command` in place
of the installed executable. The same command owner and collector run in both forms.

It reads only the manifest's managed roots and inventory-derived dependencies;
it accepts no arbitrary proof path. An `absent` result records a safe observation,
not permission to reuse storage. Admission and settlement repeat the checks under
their own durable mount reservations, include every endpoint/container regardless
of state, and retain unknown evidence as a hold. No daemon, account, group, ACL or
credential modification is performed. An administrator can still change mounts
between observations; this is outside the trust-scoped guarantee.

## Execution worker resource caps

New Runs default to 2 CPUs and 4 GiB RAM. See
[WORKER-RESOURCE-CAPS.md](WORKER-RESOURCE-CAPS.md) for per-phase/template requests,
profile ceilings, inspection, historical retry pins and the matched host/image
rollout. Pool composition supports `--cpu-millis` and `--memory-bytes`; neither
setting is Docker's RAM-plus-swap limit.


### End a held direct-integration attempt

As the installed owner, run:

```sh
baton-v12-stack attempt end-integration --instance /absolute/instance.json --attempt ATTEMPT
```

The installed binary defaults to its own instance if `--instance` is omitted.
The attempt resolves its recorded Run and phase; `--request-id` is optional
and defaults to one stable ending identity for that attempt. Repeat the same
command after interruption. It uses the authenticated settlement queue when
the manager is serving and the same settlement owner when it is stopped.
`run settle-attempt R --instance /absolute/instance.json --phase integration
--attempt ATTEMPT --request-id REQUEST` also reaches this owner.

The owner reconciles the exact runtime, fences its Authority assignment,
retires the stopped runtime and destroys its credential slot. A live or uncertain
runtime refuses and names the exact `ENGINE inspect RUNTIME` and
`ENGINE stop RUNTIME` commands for it; stop it, then repeat the ending. An
integration start that is not settled yet refuses too: keep the manager
serving, then repeat the same ending. The target stays blocked, its entry stays held, and its evidence and
output stay retained. This ending does not approve or repeat the target effect.
Managed integration has its ordinary settlement path and is refused by the
`attempt end-integration` verb.

#### An integration start nobody recorded as returned

Docker is the source of truth for whether an integration container exists.
Baton journals the container name (`baton-runtime.start-...`) and the
submitting manager before each integration start. When that manager is gone
without having recorded the start's return (a killed or crashed manager), the
serving manager settles the start on its next tick by asking Docker for that
name. One manager serves an instance, so a start journalled by any earlier
manager is settled this way. You do nothing:

- Docker reports no such container: nothing was started. The attempt is ended
  and its capacity is released.
- The container was created and never started: it is removed, then as above.
- The container is running: it is attached and the Run continues. Nothing is
  started twice, and when the container finishes with a complete result the
  result is accepted.
- The container has exited: it is attached as stopped and ends the ordinary
  way.

If Docker does not answer, nothing is recorded: the Run's status shows
`refresh refused: ...` and prints each command of that reason on its own line
(`Run exactly as shown: ...`), complete, until Docker has answered a refresh.
A start whose launch failed while Docker also did not answer is recorded as a
start failure naming both; the manager keeps serving and settles the start on
a later tick. If a later tick then finds that start's container and attaches
it, the recorded failure no longer counts against the Run: the Run continues
and a complete result is accepted. A manager restart at any point of this
changes nothing about it.

Baton finds the container by its journalled name and from then on acts on it
only by the container id Docker answered. A container that takes the name
afterwards is never stopped or removed by Baton.

`job cancel` of such a Run fences the assignment, records the cancellation,
then removes the container (`docker rm --force` of its id, after keeping its
log), records it destroyed, ends the attempt and releases its capacity, on the
serving manager's next ticks. A container that disappeared before the
cancellation was carried out ends the same way, with `log_unavailable` in the
retained log record. If the log cannot be kept, the container is not removed:
status shows the reason until it is resolved. When a log was already kept for
that container under another identity, the reason prints two commands: the
first keeps that log under another name (`.set-aside`; nothing is deleted or
overwritten), the second repeats the settlement. Until the cancelled integration
is ended, the report's `waiting` member names it as
`start-settlement-pending` with the `attempt resolve-start` command or as
`ending-pending` with the `attempt end-integration` command; a held target
still needs your `attempt end-integration`.

Two cases need you. Each refusal prints its commands under the refusal line,
one per line behind `Run exactly as shown:`, complete for this instance and
safe to paste; the sentence itself names no command:

- Something that does not carry the attempt's `baton.v12.*` labels holds the
  start's container name. Baton does not touch it. Look at it with
  `docker inspect NAME`; when it is not needed, remove it with
  `docker rm NAME`. The next tick then settles the start.
- The start was journalled by a Baton from before container names were
  journalled and names no runtime. Make sure no manager from before the
  upgrade is still running, check `docker inspect NAME`, then run:

  ```sh
  baton-v12-stack attempt resolve-start --instance /absolute/instance.json --attempt ATTEMPT
  ```

These are the only two cases that need you.

`attempt resolve-start` is the same settlement, run now instead of on the next
tick. It prints what that call did: `outcome`, `removal` (`removed` when this
call removed the container, `absent` when Docker answered that it was already
gone, else `null`; `removed` is true only for the first) and `cancellation`
(`committed`, `pending` or `none`). Under a
cancelled Run it commits the cancellation first, so it answers either that the
container was removed and the cancellation committed, or what still holds it.
Repeating it with the same `--request-id` asks Docker again once the attempt
has moved. `run settlement-preview` and `run settlement-remove` do not act on
a direct integration; they refuse and print whichever of
`attempt resolve-start` and `attempt end-integration` applies. A
`run settlement-remove` that was interrupted before an upgrade and is repeated
after it settles the integration start from Docker's answer instead. It
prints what that did in `outcome` (`removed`: a cancelled Run's container was
removed; `absent`: the container was already gone; `attached`: the container
runs on), exits 0 when the settlement succeeded, and prints the command that
is still owed, if any, in `next`. A digest you previewed before an upgrade and
never ran refuses the same way, with the command that applies.

A managed integration (`integration_preparation: true`) that is held for
recovery has no supported command that recovers its capacity. If its phase
attempt names no runtime, you can end the Job:

```sh
baton-v12-stack job cancel JOB --reason "why" --instance /absolute/instance.json
```

The serving manager then cleans up (Job 06A) on its next tick: for each
attempt of the Run it finds the containers by the attempt's Docker label,
stops and removes them by id, returns the attempt's workspace custody,
releases its target lease or entry and its integration capacity. It never
undoes a publication: an apply whose target already carries its publication
is settled by the integration's own recovery. `job status` reads the result
from current facts: `CANCELLED` once nothing is held, or `CANCELLED -- cleanup
needs attention` with, per leftover, the exact commands that clear it:

```sh
docker ps --all --no-trunc --filter label=baton.v12.runtime_attempt_id=ATTEMPT --format '{{.ID}}'
docker rm --force CONTAINER_ID
baton-v12-stack run settle-attempt RUN --phase PHASE --attempt ATTEMPT --request-id ID --instance /absolute/instance.json
baton-v12-stack attempt end-integration --attempt ATTEMPT --instance /absolute/instance.json
```

The first Baton command runs the cleanup again (for a managed apply whose
target already carries its publication, it first runs the integration step the
next tick would, whose recovery settles the publication; nothing is undone);
the second ends an apply held for inspection. Status prints each with its own request id.

`run settle-attempt` refuses with the remaining commands while anything is
still held. `attempt end-integration` on a cancelled Run's apply held for
inspection abandons its lease and releases its capacity; the target keeps its
block and evidence for human inspection. If its apply names a runtime and the
Job is not cancelled, keep the manager serving: the next tick asks Docker
about it and a running apply goes on.
`run settlement-remove` and `attempt resolve-start` do not recover a managed
integration.

A command you must complete first is printed as
`Template, not runnable as shown; first replace <why>: ...`; every other
command is behind `Run exactly as shown:`.

When a request is reported interrupted, the command printed under it carries
the request id you used, so running it repeats the same operation.

Baton asks the engine the configured endpoint reaches and trusts its answer.
It does not detect an endpoint changed since the launch. If a `docker` client
outlives a killed manager and creates the container after the start was
settled as never started, Baton does not see that container; find it with
`docker ps --all --filter label=baton.v12.runtime_attempt_id=ATTEMPT`.
