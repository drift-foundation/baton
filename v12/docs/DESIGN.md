# Baton v12 — normative system design

Status: owner-selected v12 specification. Author: baton.prompt, 2026-09-26.
01L amendment: specification proposal for independent review and owner approval,
2026-12-11; implementation is not authorized by this draft.
Independent review status, findings and exact document digests belong in the
[design record](../../work/records/2026/09/finding-v12-normative-design/PLAN.md).

## 1. Purpose, scope and authority

This document specifies **Baton v12**: the system we intend to build and follow.
It does not describe the v11 deployment currently used to coordinate development,
and does not certify the existing v12 code as conforming. Implementation must
converge on this specification. Existing code, passing tests and historical
acceptances cannot silently redefine it.

The v12 outcome is useful independent parallel Jobs in isolated Docker workers,
durable reviewed results, safe recovery, working context reuse and a lightweight
read-only Job monitor. Initial adoption may use supported fresh contexts before
reuse is complete; reuse remains a v12 deliverable before moving to v13.

`MUST` and `MUST NOT` identify requirements. Concrete wire formats and algorithms
live in versioned component contracts and bounded implementation plans. This
document fixes their responsibilities, safety invariants and observable behavior;
it does not invent compatibility for a schema that has not been revised.

An owner-approved change MUST update this specification and append the decision
and explicit supersession to its owning finding before dependent implementation.
A conflict or missing product decision MUST be brought to the owner, not resolved
by choosing whichever historical text or current code is convenient. Section 19
records the selected enforcement policies and the parameters that a concrete
implementation/profile must pin; it does not supply guessed defaults.

The records have distinct purposes:

| Record | Responsibility |
| --- | --- |
| This DESIGN | Current v12 requirements and component boundaries |
| Job PLAN and checkpoint | Selected scope, next milestone, owned paths, current evidence and blockers |
| FINDING | Chronological observations, decisions, rationale and explicit supersessions |
| Author PROGRESS | Attributable implementation account |
| Append-only review | Independent assessment of exact candidate bytes and evidence |
| Baton authority | Current Job relationships, routing, claims, gates and disposition |

## Primary v12 Run lifecycle — owner selection 2026-09-28

The selected fresh-run path is exactly:

1. **Prepare on the host.** Under exclusive attempt ownership, prepare private
   folders, inputs and initial permissions. Finish preparation before launch.
2. **Start one run container under a lease.** Bind the lease and launch record
   to the exact Docker execution. All execution writers, including agent tools
   and subprocesses, are confined to that container. The host does not continue
   preparation writes alongside it; this path starts no maintenance/helper container.
3. **Confirm it ended.** Observe natural termination, or stop it on expiry,
   cancellation or failure, and positively confirm the exact container stopped.
   Under this confinement, that confirms its run writers stopped. A sent stop
   request, provider exit or expired lease alone is insufficient. Do not require
   a separate hypothetical-writer proof after confirmed Docker termination.
4. **Record execution status and release the gate.** Durably record the exact
   container's observed termination/exit status (including unknown exit status
   honestly), preserve the workspace as it is, and release that attempt's
   execution ownership. No output scan, permission check, manifest/digest
   validation or quality judgment is a prerequisite. A successful container exit
   means execution ended successfully, not that its output is correct, complete,
   reviewed or accepted for integration. Output inspection and acceptance belong
   to the human integrator or an independently selected reviewer/consumer when
   they use the result. Report access or validation failures at that point.
   Preservation does not authorize deletion, overwrite or silent writable reuse.

If Docker cannot confirm the execution state, or an outstanding create/start can
still produce a running container, retain the gate and report that concrete
uncertainty. Evidence of an actual writer outside the selected confinement is
an invariant violation to account for, not a new routine writer-discovery phase.
Restart reconciles these same four steps and their persisted identities/outcomes;
it must not duplicate execution or introduce a second recovery lifecycle.
All filesystem and Docker I/O remains outside DB transactions. Durable identity,
conditional admission, replay and honest status requirements remain in force.

This sequence supersedes earlier mandatory normalization receipts, per-root
maintenance generations and maintenance/custody launches as completion or
recovery prerequisites for this path. No automatic permission repair, retention
copy, deletion or reset is selected. Retain output in its private existing storage;
record where the workspace remains without claiming output validation, a copy
or a freeze that did not occur. Separately selected future maintenance cannot become a gate
on completing this lifecycle. The remaining sections specify its invariants,
not additional mandatory containers or speculative completion phases.

## 2. System shape

**Docker is the source of truth (owner ruling 2026-12-17).** Baton builds on the container engine with trust. Whatever Docker handles or can handle is delegated to it: whether a container exists and in what state (asked by its deterministic name, with Baton's labels as the ownership check), name uniqueness, resource limits (cgroups and `--storage-opt`), stop and kill timeouts, restart policy, removal and health. Baton keeps no parallel record, inference or test machinery for these facts, and does not defend against engine defects or a reconfigured endpoint; those are the engine's and the operator's concern. Baton journals only its own intent (which container it asked for, under which name, for which attempt) and reconciles against the engine's answer. Where the engine's answer cannot be applied (a foreign container holding Baton's name, a legacy start that recorded no name), the owner receives one item naming the exact command.

The trusted host is Python. Provider-specific SDKs, CLIs and model adapters live
inside worker images and may use their appropriate language. A provider's module
layout or SDK objects MUST NOT become host protocol vocabulary.

```mermaid
flowchart TB
    U[Human and interactive copilot] --> C[V12 command and query surfaces]
    C --> A[Job authority]
    C --> J[Run manager and scheduler]
    J --> A
    J --> H[Host Worker Manager]
    H --> T[Durable token and operation ownership]
    H --> E[Docker engine adapter]
    E --> D[One controlled execution container]
    D --> R[Inside-container manager / task runner]
    R --> P[Provider adapter and agent tools]
    I[Read-only declared input] --> D
    D --> O[Private writable output and context use]
    H --> K[Immutable result and private context custody]
    K --> V[Independent review execution]
    V --> U
    J --> M[Read-only Job monitor]
```

The host manager orchestrates resource ownership and physical enforcement. The
inside-container manager runs the assigned task and supervises its local agent
and tools. They are separate responsibilities even if a small deployment starts
several host components in one process. Neither can substitute its observations
for facts owned by another component.

The deployment boundary is one active Host Worker Manager per managed
workspace/DB. Many independent host managers MAY run on the same machine, each
with its own database and managed workspace. Two independent host managers do
not govern the same writable workspace through separate coordination stores.
Parallel workers, attempts and host operations within one instance MUST use that
instance's authoritative ownership state and obey the token and resource-conflict
rules below. This is per-instance exclusivity, not a machine-wide singleton.

| Component | Owns | Must not claim |
| --- | --- | --- |
| Job authority | Job identity, route, claim, assignment generation, authorization and durable workflow gates | That a process has stopped merely because a claim ended |
| Run manager/scheduler | Submitted intent, stages, eligibility, capacity allocation, corrections and ending obligations | That a reserved worker executed, or a producer result was accepted |
| Host Worker Manager | Exact attempts, token ownership, launch journal, runtime reconciliation, delivery, custody and cleanup coordination | Git semantics, provider inference, self-authored reviewer verdicts, or unobserved runtime death |
| Docker adapter | Closed create/start/inspect/stop/destroy operations and correlated engine observations | Job authorization or candidate acceptance |
| Optional separately selected maintenance executor | An explicitly selected future resource operation; not part of the primary Run lifecycle or its completion gate | Automatic launch for normalization/retention/reset, authority DB access, token grants or acceptance of its own output |
| Inside-container manager | Validate delivered assignment, receipt commands, invoke provider, supervise tools, publish bounded events and completion | Host lifecycle authority, direct DB access, token grants or self-renewal |
| Provider adapter/agent | Conversation, reasoning and authorized task/tool work within confinement | Authority inferred from prose or tool success |
| Source/artifact driver | Format-specific acquisition, Git or other payload interpretation, explicit result consumption | Generic Worker Manager authority |
| Reviewer | Independent verdict and evidence on exact retained candidate | Owner approval or official-mainline integration |
| Human and copilot | Select outcomes, resolve product questions, inspect proposals and coordinate owner decisions | A managed claim or runtime proof merely from conversation |

## 3. Jobs, runs, identities and agents

**ID-1. Jobs and job runs (owner 2026-12-09; 01L plan 2026-12-11).**
A Job is one durable backlog item: objective, scope, success criteria, project,
dependencies and stable display ID. A Run is one bounded execution of that Job,
with its own UUID, admitted input, workspace, worker selection, attempts, receipts
and result. Say “job runs”; “instance” continues to mean the deployment.
A Job may have several runs over its lifetime, but at most one Run may act for it
at a time. A parked Job has zero runs. A Run may contain many phase attempts;
replacing a Run is distinct from retrying an attempt inside it. Campaigns roll up
Jobs, and containment does not imply an execution dependency.

| Term | Meaning and identity |
| --- | --- |
| Job (formerly Work) | Durable item; retain its full existing Work ID and stable display ID, such as `00H`. |
| Run (formerly Job) | One execution contract and history; retain its existing Job UUID. |
| Job specification | Objective and acceptance that remain unchanged across replacement runs. |
| Run specification | Frozen source, exact input revision, execution plan, limits and result policy selected for this run of the Job. |
| Execution specification | Provider, role, immutable runtime/profile/image and settings for an attempt within a Run. |
| Attempt | One admitted phase execution, with its own lifecycle, assignment, token and attributed results. |

This is a presentation and user-model vocabulary change, not an identity rewrite.
Existing schema names, serialized `work_id` and `job_id` fields, signatures,
UUIDs, full Work IDs, display IDs, message IDs and receipt bytes retain their
original meaning. In old data `work_id` identifies the Job and `job_id` identifies
the Run. Historical quoted commands, wire symbols and linked document filenames
below keep their original spelling for traceability; prose uses the new terms.
Labels, help, documentation and UI MUST use Job/Run consistently when the
corresponding implementation slice ships. Section 15 defines the target CLI;
old verbs and flags need not remain accepted. Data compatibility is mandatory.

### Job run selection and explicit replacement

**JR-1. Ordinary selection stays single-winner.** `start-work` (target
`job schedule`) selects the first Run once. Its original `selection_epoch`,
operation and receipt remain immutable. Exact retries after interruption or a
lost reply return that same Run, even after replacement; a new request cannot
use ordinary start to obtain another Run. Report the current Run separately.
The existing first-selection refusal for a different UUID remains. Replacement
MUST use the separate authenticated owner operation below, never a reset of
nomination state or an implicit second nomination.

**JR-2. Replace-run acceptance.** `job replace-run JOB --expect-run RUN_UUID`
requires a durable client operation ID, a fresh proposed Run UUID, reason,
unchanged Job objective/acceptance, exact source selection and resolved execution
operands. Atomically compare the expected Run and current selection revision
at the Job authority, record one replacement winner and advance the selection
revision. Two distinct replacements expecting the same Run cannot both win.
Same operation and operands replay its complete original receipt, including the
reserved successor; changed operands or stale expected Run refuse without effects.
The API accepts and durably records a valid replacement while the Scheduler is
stopped or admission is draining. Scheduler availability is not an acceptance
gate. Invalid authorization, closed Job, foreign Run or changed success criteria
still refuse. Acceptance is a pending replacement, never a claim of safe dispatch.
A `--tier` named while the active pool generation is stale is accepted once the
configured pool has been refreshed and validates, and the successor's dispatch
waits for that pool's activation (SCH-3c, tiers recorded under an older catalog).

Authority owns the ordered selection and current selected Run. The run store
owns the successor's frozen contract and admission journal. Reserve inert inputs
and identity before electing the replacement, compose owners through durable
intents, then publish and validate the binding. A losing reservation is permanently
ineligible for dispatch and remains attributable. Restart resumes the same
operation at every cut; no new UUID, receipt, worker or submission is invented.
No cross-store transaction or external I/O under a DB transaction is permitted.
While a replacement is pending, reject another replacement rather than stacking
unbounded pending successors; exact replay remains available.

**JR-3. Dispatch barrier and acting Run.** Acceptance fences further old-Run
admission and publication and records the requested transition. The old Run may
still have physical writers or effects to settle. Keep its acting reservation
until its exact outstanding launches, attempts, tokens, writable workspace/context
uses and publication operations are positively ended or fenced through their
owning APIs. Unknown launch or cessation holds; a deadline, stop request or stale
status is not proof. Retain recoverable output and original failure/hold evidence.
Earlier integration must have an authoritative disposition: completed integration
and final dispositions remain immutable, pending/uncertain integration is reconciled,
and unconsumed candidates remain retained without being accepted. Serialize the
replacement fence against integration admission and commit. If successful final
completion wins first, replacement refuses; if replacement wins, no late old-Run
completion can satisfy the Job or authorize new integration. An already admitted
external integration effect must be accounted for before dispatch, never repeated
speculatively. A committed final outcome that closes the Job prevents successor
launch and leaves its selection visibly unlaunched.

Only after this barrier may authority transfer the one acting reservation to the
selected successor. Allocation and first dispatch also recheck Job openness,
selection revision, prerequisites, approval/owner decisions, admission drain,
worker eligibility, limits and capacity. A queued replacement reserves no worker
before eligibility. Manager restart, two dispatchers and delayed old results MUST
converge on one successor dispatch; stale generations can retain evidence but
cannot publish current results or clear a newer reservation. Reads expose each
outstanding barrier with its exact Run/attempt/operation and required owner act.

**JR-4. Recovery boundaries.** Clarification and routine correction continue the
same attempt chain within the same Run, under its admitted clocks and limits.
An explicit phase retry/settlement remains available under section 12 and does
not silently replace a Run. An owner restarting a failed Run with unchanged
objective and acceptance uses a fresh Run on the same Job. It has a separate
workspace, worker selection, receipts and explicit finite limits; record its
predecessor Run, original review base, exact retained head/tree and producing
attempt. Retained material is attributed input, never a fresh success or accepted
checkpoint merely because it was copied. Validate custody and writer exclusion
before materialization; preserve the original delta for substantive review.
No mutable provider home/context is shared between runs. Qualified context reuse,
if explicitly selected, still requires CTX-2 through CTX-4.

A fresh Run may select a fresh independent reviewer under SCH-3a and REV-2,
including independence from all producers of carried material. Prior review
rounds, unresolved findings, owner decisions and applicable rulings MUST be
delivered and remain visible across runs; replacement is not a way to reset
review escalation or bypass an outstanding decision. New finite execution limits
do not rewrite old clocks, cost, failures or correction history.

Changed success criteria require a successor Job with an explicit relationship,
not another Run pretending to meet the old objective. The owner decides, edge by
edge, whether dependents follow the successor; no automatic retargeting. An
explicit carry to a newer base continues to use CARRY-1 through CARRY-9; replace-run
does not silently rebase a retained line or widen that separate owner operation.

**JR-5. Supersession.** The December 9 selection extends the first-start-only
model in parked nomination below: its permanent winner remains permanent for
ordinary start, but is no longer the only Run the Job can ever have. The old
“later nomination epochs deferred” limit does not prohibit explicit replacement.
REC-7's fresh recovery must use JR-2 when the objective is unchanged; it must not
create an unrelated Job to escape that Job's obligations. REC-8, owner phase
Start, same-Run retry and failed-implementation recovery remain same-Run paths.
REC-9's separately selected publication recovery is a linked Run subject to the
same one-acting-Run exclusion and replacement barrier. These amendments preserve
all earlier identities and receipts; they do not authorize live migration.

Owner ruling 2026-11-28 (M386851), ordinary creation: the client MUST
create a UUIDv4 using operating-system cryptographic randomness and durably
retain that UUID and the original creation operands before first dispatch.
The manager MUST require that UUID and a nonblank display name. Distinct UUIDs
may share a name; a name neither reserves nor selects a Run. Exact retries,
including after a lost reply or restart, MUST resolve the same Run and Job
and return the full original durable receipt without additional effects.
Changed intent under that UUID MUST refuse before additional effects. An
interrupted reservation MUST resume under exclusive instance ownership.
Document-level multi-Run submission replay remains independent. Store migration,
existing-name backfill and general UUID cutover are separately selected work.

**ID-2.** Route, Handler and Next answer different questions: who may claim, who
currently holds the claim, and where the result should go. Only a successful
atomic claim authorizes assignment execution. Ready, offered, reserved, heartbeating
and an agent saying “working” are not claims.

**ID-3.** Durable assignment identity includes authority UUID, full Job identity,
participant and an authority-minted monotonically increasing per-Job generation.
Offer, attempt, provider session, process incarnation and event sequence are
separate identities. None substitutes for assignment generation.

**ID-4.** Every physical execution has a fresh attempt identity, exact role and
principal, selected runtime/profile/image provenance and its original assignment
binding. Reattachment observes that same execution; replacement is a new attempt.
Different authorities MUST NOT collide merely because local Run labels match.

Owner clarification 2026-09-28: one Run may fan out to N providers (for example,
Claude, Codex and Gemini), including providers performing the same role. Sources,
requested task and shared constraints define the common Run input identity;
provider, image, runtime configuration and role-specific instructions belong to
each execution. Each execution has its own attempt, token binding and attributed
results, subject to the existing resource-exclusion rules. Different runtime
identities do not create different Runs. Compare Run inputs with Run inputs and
bind each execution to its exact runtime configuration; do not require runtime
identity equality across executions. This specifies the distinction, not a new
manifest format or permission to weaken identity checks.

The tool-permission and environment policy a Run is admitted under is
provider-neutral and shared by every execution of the Run. Each execution's
provider-specific command and environment configuration is bound to its own
adapter identity and MUST implement that shared policy. Different provider
commands are allowed; a different policy or an adapter that does not implement
it MUST be refused.


Owner clarification 2026-11-24: for Runs under explicit model-attribution
composition, publication recovery MUST carry and validate the original producing
attempt's contributor evidence, bound to that attempt and the exact retained
candidate. The requested model MUST appear in the validated contributor set.
Missing, conflicting or invalid evidence MUST prevent candidate acceptance and
handoff to review, with an honest held/refused outcome for the owner; retained
output remains preserved. A provider-free publication worker transports the
candidate and MUST NOT replace its producer attribution. Existing legacy
admissions retain their existing behavior. See the [owner ruling](../../work/records/2026/11/finding-v12-native-provider-selection/ASSIGNMENT-N1N2-OWNER-B-2026-11-24.md).

Owner ruling 2026-11-25 — bounded Codex configured-model acceptance:
for the explicitly selected Codex adapter/build, acceptance MAY use a labelled
configured-model evidence basis instead of requiring actual contributor evidence.
This exception supersedes the contributor-presence requirement above only for
that selected Codex path; other providers retain their stronger participation
evidence requirements. It MUST NOT silently apply to another provider or an
unqualified build, or reinterpret an earlier record as accepted.

The configured-model record MUST identify the requested model, exact executed
invocation and relevant configuration, CLI build and immutable image identity,
bound to the producing attempt and exact retained candidate. The host MUST
validate those bindings against retained execution evidence; a requested profile
alone is insufficient. Credentials and private prompt content MUST NOT enter
public records; exact private invocation evidence may be retained through a
content-bound safe reference. Missing, invalid or conflicting required evidence,
or an observed model mismatch or reroute, MUST hold/refuse acceptance and handoff.
Successful CLI completion alone MUST NOT satisfy these requirements.

Records, diagnostics and review handoffs MUST label the basis as configured-model
acceptance and actual model participation as unknown unless separately evidenced.
Configuration MUST NOT be inserted into the contributor set or described as
independently attested backend identity. Where the retained observations contain
no reroute indication, report "no reroute observed", never "rerouting proved
absent"; incomplete observations MUST remain explicitly incomplete. Publication
recovery MUST preserve and revalidate the original producer's evidence basis,
record and candidate binding, without promoting its evidence strength. All other
acceptance, independent review and runtime qualification requirements remain.
See the [owner ruling and amendment plan](../../work/records/2026/11/finding-v12-native-provider-selection/evidence/attribution-amendment-386131/AMENDMENT.md).

Owner ruling 2026-12-12 (Work 02P) — owner acceptance of unconfirmed
attribution: a result held only as `model-attribution-incomplete` or
`model-attribution-missing`, whose provider invocation ran, MUST NOT remain
held without remedy. The owner MAY accept it by an explicit action
(`settle-attempt --accept-unconfirmed-attribution`); acceptance is never
automatic. The acceptance record MUST state the requested model, basis
configured-model, actual model unconfirmed, owner-accepted and its operation
id, and is replay-safe; the frozen assessment is not rewritten. Provider and
participant (reviewer independence) remain those proven by configuration. Status
MUST show the accepted-unconfirmed attribution, and the held DECISION MUST name
this action. It MUST NOT apply when the provider invocation itself failed
(`is_error`, authentication failure): that is shown as a provider failure (for
example "provider failure: authentication") to retry, never acceptable work.
Adapters MUST record actual model participation where the provider reports it;
an observation classifier MUST NOT turn an opaque activity payload it can frame
into an incomplete observation.

Native worker instruction delivery MUST explicitly identify the execution as a
Baton native worker and name its assigned role, with that context bound to the
execution contract and visible in the instructions delivered to the agent.
Docker placement, current directory and source-file prose alone do not select
this context. A worker may read repository AGENTS.md; delivered applicability
must distinguish host-only coordination procedures from applicable project
coding/testing guidance. This label does not grant authority or relax task or
protected-main boundaries. See the [instruction-context ruling](../../work/records/2026/11/finding-host-worker-instruction-separation/FINDING.md).

**ID-5.** Principals are distinct from team-scoped role bindings. Capacity and
review independence resolve actual principals rather than counting aliases as
different workers. Organizational hierarchy does not imply shared repositories,
Job containment or dependency. Authorization resolution must be inspectable and
fail closed on ambiguity. Rich hierarchy/inheritance policy is separately scoped.

Owner ruling 2026-11-29, catalog slice of design checkpoint `03bd0ace`
(design Run `abcdaf9e-2596-4071-92ea-e3ec7e705c39`): Authority owns the project
catalog. Each project MUST have a UUIDv4 stable across rename and restart, a
required nonblank display name (duplicates allowed), exactly one stable registered
owning team assigned at registration, and an explicit allowed installed source.
Multiple projects MAY share both team and repository. Slawomir alone registers
projects and performs audited rename by UUID, through authenticated owner authority,
never a caller-supplied actor name. The host copilot MAY submit owner-approved Runs
but gains no catalog stewardship. Supported host operations MUST provide registration,
rename, readback and minimal team provisioning, with durable exact replay returning
the original receipt and conflicting reuse refusing without effects. Rename MUST
preserve registration receipts and durable history. This slice excludes team transfer,
archive/delete, Run admission changes, worker-originated creation, parked Job, TUI,
live migration and deployment. Additive catalog storage MUST preserve existing store
records and their replay contracts; no existing Run or Job is reinterpreted.

**ID-6.** Roles describe intent: design, implementation, research, review, tuning,
integration and approval. Providers/models are independently configured runtime
capabilities. A capable worker may serve multiple intents serially. Implementation and review each retain their assigned worker for the Run under SCH-3a.
*Owner ruling 2026-12-22 (Job 084, Round 12: "workers can fulfil any role, sticky context matters only"; supersedes any reading of this rule, SCH-3, SCH-3a or the nine-worker selection that binds a worker to a role lane):* a role names a stage's intent and chooses no worker. Any worker may serve any stage (research, design, implementation or review), subject only to review independence (judged on canonical principals, never on aliases), provider diversity when the Run requires it, the stage's tier floor and explicit pins (SCH-1c, *Binding and independence*). A worker's configured role stays readable and restricts nothing. "Retain their assigned worker" now reads per binding slot: later stages and rounds of the Run keep the worker that holds their context (sticky context).
Release execution capacity between attempts when settlement permits it. Required independent review
is a hard separation constraint.

**ID-7.** The interactive copilot collaborates with the human; background workers
consume their configured assignments. A deployment MUST NOT run hidden duplicate
consumers under one participant. One claim and its capacity cannot authorize two
concurrent mutable executions.

### Ordinary Run project ownership — owner ruling 2026-11-29

Each newly created ordinary Run and its Job MUST bind to one explicitly
selected registered project UUID, its owning team and its allowed installed
source. Creation is host-initiated only: Slawomir or the host copilot acting on
owner approval. Team membership and worker messages grant no creation authority.
No name, source match or singleton may supply an omitted project selection.
This selects slice B of PROJECT-OWNERSHIP-PLAN and supersedes its proposed
ordinary-actor project creation grants for this path.

The client MUST retain the project UUID with its original Run UUID and creation
operands before dispatch. Direct commands and serving-manager admission MUST
validate the same selection. Authority owns the immutable Job association; the
Run store retains its admission receipt before runnable submission. Recoverable
operations MUST preserve these identities across interruption and concurrent
exact requests. Completed retries return the original complete receipt.
Existing unbound Runs and their original receipts remain readable and exactly
replayable; no historical project association may be invented. Parked Job start,
views/filters, catalog stewardship extensions and live migration are not selected.

### Parked Job capture — owner approval 2026-11-29

Approved design `c1d15c2e`, after independent verdict
`verdict-8129f1b5a81d11cbcbc9bc5a00d4e6720e2b37b62bf7683094d2338d6d202750`:
an authenticated installed owner may capture a nonblank name, immutable objective
revision 1, a registered project and optional ordinary labels as one durable open
parked Job. The client MUST retain a cryptographically random UUIDv4 capture
operation and its operands before dispatch. Exact replay, races and lost replies
MUST resolve the same Job and original typed receipt; changed intent under that
operation MUST refuse without additional effects. Duplicate display names are
valid. Project/source validation and all capture writes belong to one Authority
transaction. Capture creates no Run identity, allocation or runtime launch and
parked Jobs remain unclaimable even with idle workers.

Ordinary nomination permits the first automatic Run on the same Job and project;
JR-2 separately permits later replacement runs.
Same-intent interrupted starts resume; visible holds do not expire. Withdrawal,
automatic repark and manual-mode expansion are deferred. Legacy unassigned Jobs
remain readable and initially cannot be nominated. Planned host surfaces are
`work capture`, `manager start-work` and a read-only Backlog tab. The first slice <!-- historical -->
selects only Authority capture, persistence, replay and public reads; nomination,
CLI, scheduler, read model, TUI and field migration remain later slices. Existing
ordinary creation and historical Job/project reads and receipts retain their
meaning and bytes.

### Parked Job nomination — owner selection 2026-11-30

The selected nomination slice of [PARKED-WORK-PLAN](PARKED-WORK-PLAN.md)
supersedes the capture-only deferral above for `manager start-work` (installed <!-- historical -->
since 01L S6b as `job schedule J`). The
installed authenticated owner MAY select one captured, project-bound parked
Job by its full identity and supply ordinary automatic template operands.
The original Job, project, owning team, immutable objective revision and labels
MUST be preserved. Implementation and independent review receive that Job and
project; nomination MUST NOT generate a replacement Job. Direct ordinary
creation retains its existing behavior and historical receipts.

Owner decision 2026-12-15 (Job 015) supersedes "immutable objective revision"
above and "immutable objective revision 1" in the capture approval: an
authenticated installed owner MAY revise the title (display name) and objective
of a parked Job that has no nominated Run. Each revision is a new append-only
Authority record numbered from 2; the capture receipt and every earlier
revision keep their bytes and stay readable as history, which `job status`
shows. Every reader (status, TUI, viewer, nomination) sees the current
revision. Nomination binds the revision current at reservation, and its
receipt names that revision; it no longer requires revision 1. A revision
replays on its request id like capture. The same id with different text
refuses. A revision refuses on a closed or archived Job, and on a Job with a
nominated Run (that Run executes the bound revision); each refusal names the
fix (`job create` a successor and close the old Job). Nothing else in this
section changes: Job, project, team and labels stay as captured.

Owner ruling 2026-12-20 (Job 08B): a Job's objective is its whole brief, so
filing work needs no project commit and no temporary file. Capture, revise,
`job create` and every schedule or request file admit an objective
(statement) of at most 32768 characters (32 KiB), checked before any request
is retained; each acceptance criterion stays at most 1024 characters and a Job
at most 32 criteria. A longer text refuses with the bound, its length and the
fix (shorten it; a new request id and request file). `job load` carries an
exported objective as recorded; a longer one refuses only when scheduled, and
`job revise` shortens it. The published status document and every live status
read (the Jobs list, `status --json`, the TUI list) carry only a summary of a
longer objective: its first lines and a last line naming its length and
`job status J`, with `objective_length`. `job status J` (its `text`), the TUI
Details of the selected Job (read from the Authority and the Job store) and
the worker's task carry the full text, for a Job created with its first Run
as for a captured one. `job status J`'s
`objective_history` shows the current revision in full and each earlier one
as `objective_sha256` and `objective_chars`; the Authority records keep every
revision's bytes, as above.

Owner ruling 2026-12-16 (Job 05O): labels bundle features and target releases,
so the owner MUST be able to add and remove a Job's labels after capture. The
configured `owner_participant` holds `manage-work-labels` (W29400) in the
deployment scope, where capture and project creation make Jobs, whether or not
any Job is bound; bound Jobs' scopes also carry it with the other owner grants.
Owner rulings 2026-12-21 (Job 08X, pilot D56) extend this to every owner grant.
"We don't ever want to revoke from the owner": the installed owner ALWAYS holds
every owner grant -- `approve`, `integrate`, `close`, `start-phase` and
`manage-work-labels` -- in the deployment scope and in every Job's own scope;
no supported command revokes one, and the repair restores any that is missing.
This supersedes 05O's "a revoked owner grant stays revoked". Before 08X,
scheduling a Job (which binds it and repeats the composition) was what granted
the owner `close` and `approve` in the deployment scope, so a Job never
scheduled -- captured, created parked or loaded -- on an instance that had
scheduled nothing could not be closed or finished. A fresh install now grants
them all there, and no other participant gains a grant. Every composition
grant is written only where missing, so a repeated bootstrap writes no held
grant. An existing instance gains exactly the owner grants it is missing, and
nothing for anyone else, from `instance upgrade-runtime` (which `just deploy`
runs), only where missing, so a rerun writes nothing; on an unchanged runtime it
only adds them. Every refusal for a missing owner `close` -- `job close`,
`job finish`, `job complete-run`, the owner closure and `job satisfied-elsewhere`
-- carries, as argv exits, that repair (when the configured owner lacks the
grant) and, where it can, the same act as the owner; with no configured owner it
says no command grants it and configuring one is an owner decision. `job label J` and `job unlabel J` take `--instance`, defaulting to the
command's own like `job cancel`. Acting as the instance owner, defaulted or
named, passes the installed-owner OS check; the explicit `--authority-store`,
`--authority-uuid` and `--participant` operands still work. One Job per call,
any number of `--label`. A missing grant refuses with complete, shell-quoted
commands for that instance: `upgrade-runtime` then the retry when the owner
lacks the grant, the owner retry alone when another participant was refused
and the owner holds it. With no owner configured, the refusal says that
configuring one is an owner decision (STACK.md reconfiguration) and gives a
read-only `job labels` command; an unreadable or malformed install
configuration is reported as such, with the same command. For a store neither
checked selector identifies, it reports what discovery found, says no
standalone grant repair exists, and gives `job labels` with that store and
UUID. Every such refusal prints a complete, runnable command or says that none
exists and prints a safe read. A half store/UUID pair or both selectors is
refused before the instance is defaulted or anything is opened, naming what is
wrong and printing the verb's `--help`. A configured owner name that is not a
participant is a malformed configuration. The owner route reads the owner's
grant in the Job's own scope: retry alone when held, upgrade then retry when
not, the read-only diagnostic when no owner can be determined.

Owner rulings 2026-12-15 (Job 015 review), refining the decision above:

- Revise only while parked. Once a Run is nominated the Job's text is the
  text that Run executes; a revision refuses and names both exits: redirect
  that Run with an owner ruling (`run thread ruling R`), or create a successor
  Job (`job create`) and close this one (`job close J`).
- A schedule request composed before a revision is refused at reservation and
  stays refused on exact retry, because its request identity is bound to the
  older text. The refusal says to re-read the Job (`job status J`) and retry
  `job schedule J` with a NEW request id. Such a refusal leaves no Run and no
  pending creation behind: the Run store records the request as refused, and
  its Run id stays spent (an inert reservation nothing resumes), as for every
  refusal at the Authority binding.
- Rollback is refused, not silent. The Authority store schema moves from 10 to
  11 with the revision table, so a runtime older than Job 015, which would read
  only the capture and nominate revision-1 text, cannot open the store; `just
  deploy` refuses such a target as too old for the store and names a version
  that serves it. Forward, 10 -> 11 is additive and is performed in place by the
  new runtime's `instance upgrade-runtime` (which `just deploy` runs) in one
  write transaction after its stopped-and-settled checks and durable intent; a
  rerun finishes an interrupted upgrade. Until then the new runtime reads a
  schema-10 store read-only and refuses to write it, naming the upgrade.
  Job 05N (2026-12-16) moves the schema from 11 to 12 the same way: the
  progress-status table and its index arrive only through `instance
  upgrade-runtime` (10 or 11 -> 12 in one transaction), never as a side
  effect of an open; until then a schema-10 or -11 store is read read-only
  (no status) and refused for writing, naming the upgrade; a runtime older
  than 05N refuses a schema-12 store and `just deploy` names it too old.

Owner decision 2026-12-04 supersedes optional nomination pins: the caller MUST
supply a full exact Git commit at nomination. Omitted, unresolved, unavailable
commits and moving references MUST refuse before Run creation or Job reservation.
Verify the commit in the registered project source, expose it in the owner receipt,
and bind the identical commit in the task and worker checkout. Parked Job remains
free of a commit pin. Exact retries replay the original Run; changing the commit under
the same request identity refuses. Successive nominations MAY select different
commits without instance restart or reconfiguration; existing Run pins remain
unchanged. The installed default and HEAD MUST NOT supply a nomination pin.

The client MUST retain the Run UUID, full Authority/capture association and
executable operands before dispatch. Direct and queued requests use the same
instance ownership, permission checks and admission composition. The Run store
reserves identity and retains the resolved inputs before Authority elects one
permanent first-start winner. Before selection the Job is parked with no runs. Once a Run is selected the
Job shows pending admission until its inert binding is published and validated.
Authority activation queues that exact Job;
the manager journals activation before submission. Incomplete selection or
activation authorizes no scheduler reservation, offer or launch. Generic Run
submission and phase Start MUST NOT bypass this selection.

Exact replay, concurrent clients and restart MUST converge on the original
complete receipt, one Run and one submission, without another implementation
launch. A different UUID for the selected Job or conflicting intent under the
same UUID MUST refuse. Pending admission retains its identity and resolved
inputs; changed eligibility, permission or source holds it without expiry,
reparking or replacement. Capture and selection alone start no execution budget;
the ordinary accepted-creation and stage-admission clock origins remain in force.
Ordinary independent review, correction and explicit supported recovery keep
the original line. Withdrawal, implicit later nomination epochs, MANUAL expansion,
backlog/TUI views, live providers and deployment remain outside this slice.

### Captured Job prerequisites — owner selection 2026-12-01

The accepted [dependency design](PARKED-WORK-DEPENDENCIES.md) selects durable
same-Authority, same-project captured Job ordering. B requires A means B MUST
wait until A's selected fully admitted Run has successful canonical DONE, backed
by its integration receipt or explicit authenticated owner successful disposition.
Every remaining prerequisite MUST satisfy this condition. Review acceptance,
phase completion, failure, cancellation, archive and closure comments alone do
not satisfy it. Owner marking retains the entire original execution history,
requires settled runtime and cleanup, and fences further execution. It does not
fabricate integration or review evidence.

Edges MAY be added only while B is parked and unselected. Graph mutation and
nomination serialize in Authority; self and transitive cycles MUST refuse.
The owner MAY remove an exact edge while B is parked or nominated but before
its first allocation. A durable removal intent serializes with allocation;
restart resumes that same intent and retains removal history. Removing B→A
changes neither A nor other dependents. Removed edges are not blockers.

Nomination remains separate. Unselected Job stays parked even when all edges
are satisfied or removed. Nominated blocked Job reserves no worker, role,
offer or runtime. Level-triggered evaluation reads durable selections and DONE
facts outside write transactions and retains observation provenance. Projection
and allocation both gate on readiness; missing new-feature coverage fails closed.
Historical bindings retain explicit no-edge compatibility. Existing cancellation,
deadline, stage and review gates still apply. Races and replay MUST converge on
one initial execution, and read-only status MUST never schedule or mutate Job.
Ordering supplies no source, artifact, integration or input binding.

Dependency observations MUST journal changes to the current facts only. An
unchanged evaluation MUST NOT append an observation or refresh its `observed_at`:
that timestamp means when the current facts were first recorded, not the latest
poll time. A transition from A to B and back to A MUST record both changes.
Unavailable evidence and recovery MUST remain observable transitions. Current
gate reads MUST avoid repeatedly decoding historical observations on aged stores,
while preserving that history. The Run store indexes journal operations by kind
and state, and committed operations by kind and Run. Schema 17 differs from 16
only by the per-Run index; a schema-16 store reaches 17 through the one-time
converter described under DEP-3. Pending removal fences, restart recovery and the fresh allocation-time dependency recheck
MUST remain in force; a retained observation is not a substitute for that recheck.

### Item completion across runs

**JR-6.** Dependencies continue to point at the Job (the existing Work ID), never
at a newly allocated Run UUID. Record which exact Run's canonical DONE and which
integration or authenticated successful-owner receipt satisfied the Job. This
fact is immutable and distinct from the current selected or acting Run pointer.
Failure, replacement acceptance, review acceptance, phase completion, cancellation,
archive and closure alone do not satisfy an edge. Existing satisfied-elsewhere
citations retain their D-g semantics: SATISFIED is an honest closed-Job outcome,
not invented canonical DONE or automatic dependency satisfaction.

A dependent rechecks this Job completion fact at admission. A replacement pending
or running does not unblock it; the replacement's qualifying DONE can do so once
recorded. Job closure, completion, replacement and dependency mutation must
serialize at their owning decision boundaries. A completed Job cannot be reopened
by replacing its Run. Removing or redirecting an edge requires the existing
explicit owner operation and its pre-allocation fence. Integrated source
requirements still require the accepted base containing the actual changes.

## 4. Database use and authoritative facts

**DB-1. No external I/O while holding a database lock or transaction.** A transaction
may read/write its own database and perform bounded in-memory validation. Filesystem
operations—including `stat`, `open`, traversal, hashing, copying and deletion—
Docker calls, subprocesses, network requests, sleeps, application logging sinks,
and calls into another store MUST occur after transaction exit. Database/library
internal I/O is the exception. Read transactions are not an escape from this rule.

**DB-2.** Transactions are short atomic decisions. Do not hold a transaction over
an adapter callback, lazy iterator, context-manager exit, exception cleanup or
profile hook that can perform external I/O. Preloading a callback does not make
its eventual execution safe. State transitions and tests must expose the actual
transaction boundary.

**DB-3.** A resource operation follows: atomically check eligibility and reserve
its token/operation; commit; perform controlled I/O; then atomically settle the
exact operation and token generation. The token preserves exclusivity between
transactions. Moving I/O outside a transaction without durable ownership is not
a fix.

**DB-4.** Each fact has one owning store/API. Job authorization, Run scheduling,
runtime/resource control and immutable bytes have different owners. Multiple
stores MUST NOT pretend to share an atomic transaction. Compose them through
durable intents, idempotent operations and explicit incomplete states; never call
another store while retaining the first store's transaction.

**DB-5.** Evidence obtained before a transaction is not automatically current.
Admission and settlement must compare the relevant recorded versions, identity
and reservations. A cross-store race must leave a safe held/reconciling state,
not an unrecorded effect or premature reallocation. The implementation plan must
show where stale authorization is fenced before writes and publication.

**DB-6.** Use explicit usable store capabilities with the expected authority and
store identity. A closed or wrong-thread connection is a typed refusal. Do not
guess an alternate store from paths, open descriptors or `/proc`, or reopen a
connection implicitly to complete an operation whose authority is uncertain.
Public owner APIs, not raw SQL or private row edits, are the operational boundary.

**DB-7.** Stable operation IDs bind the complete canonical operands and durable
outcome. Same ID/same operands replays; changed operands refuse. Retiring a pending
operation must prevent delayed execution, not merely note that no result was seen.
A timeout or absent row is not proof that an external request never took effect.

Owner ruling 2026-12-05: operation documents permit depth 16 inclusive,
counting the root at zero and each object field value or array element as one
additional level. Validation, canonicalization and participating durable
readers/writers MUST agree and clearly refuse depth 17. Previously admitted
documents retain identical canonical bytes, digests and exact replay behavior.

Owner clarification2026-11-18 (W384870): after resource-token revocation, an exact
same-operation/same-canonical-operands retry may return its already committed
record without restoring permission or repeating effects. This supersedes any
interpretation of revocation as requiring refusal of every committed replay;
new or uncommitted acts and changed operands still refuse. Token state remains
revoked, effects remain prohibited, and replay creates no new generation,
binding or deadline. The accepted stopped-execution settlement fence retains
priority and refuses acting-operation replay. Owner/operation/generation
correlation and renewal-decision integrity remain required; this is not a
blanket bypass of ownership or other lifecycle guards.
Decision: [revoked replay ruling](../../work/records/2026/10/finding-v12-controlled-test-groups/OWNER-REVOKED-REPLAY-20261118.md).

**DB-8. Job run history (01L).** Authority retains every existing item identity
and an ordered, append-only selection history per Job: monotonic selection
revision, operation and original operands digest, predecessor/expected Run,
selected Run, owner, time, and binding/activation/replacement disposition. Keep
separate current-selected and current-acting Run references so acceptance during
a stop/drain cannot imply dispatch. Keep the satisfying Run and its DONE receipt
separately. A parked Job has an empty history and no Run references. Completed
selection history never changes the old first-start receipt or its epoch.

Run records retain frozen inputs, source/base/head lineage, attempts, worker and
reviewer assignments, messages, holds, rulings, deadlines, verdicts, integration
and other receipts. New projections reference these originals; they do not copy
or rewrite history to make a replacement appear successful. The shared read API
joins through authoritative Job/Run associations and reports absent or ambiguous
legacy associations honestly. Never merge historical items by matching names.

Forward conversion under DEP-3 preserves every existing Work ID, Job UUID,
record, receipt, signature and exact replay. For an existing proved one-to-one
selection, add a history entry referencing its original receipt and current
Run without changing that receipt. Historical linked recovery runs are imported
only from proved associations, in evidenced order; ambiguous order or acting
ownership holds conversion/admission rather than guessing. Unbound historical
runs remain addressable and labelled unbound in detail/diagnostics until an
explicit validated association exists. No new display ID is minted for an old
item. Conversion validates before/after identity sets, receipt bytes/replay,
associations, completion provenance and pending operations before cutover; it
must not initialize new execution permission. Older formats remain readable
through their retained build or explicit forward conversion, never silent
migration on open. New schema numbers are selected by implementation, not guessed
from this specification.

## 5. The resource token: Baton's exclusive permission to act

Three mechanisms MUST stay distinct:

| Mechanism | Meaning | Expiry/end consequence |
| --- | --- | --- |
| Offer acceptance token/reservation | One bounded opportunity to obtain a claim | No claim or execution is authorized by an expired offer |
| Job claim and assignment generation | Current workflow authority | Stale generation loses mutation/publication authority; physical execution still requires reconciliation |
| Resource token (“baton”) | Exclusive expiring permission for a controlled execution to act on a governed resource/conflict domain | Revoke, stop the bound Docker execution, prove cessation, settle effects, then permit reset/reassignment |

**TOK-1.** Resource ownership is durable and shared across threads, processes and
manager restarts. Acquisition atomically checks the current operation, resource
identity/checkpoint, existing holds and all conflicting ownership. Aliases and
overlapping resources must resolve to the same conflict domain. Unrelated resources
may progress concurrently; this is not one global lock serializing all Runs.

**TOK-2.** A token binds its unique identity, monotonically increasing resource
generation, resource/conflict domain, exact authorized operation and limits,
owner/principal, assignment and attempt where applicable, expiry and controlled
runtime identity. Image digest is provenance; the exact container instance is the
object that can be stopped. A Docker image name alone cannot fence a writer.

The trusted host is the grant authority and enforcer; the bound container
execution is the permission holder. Its inside-container manager may receive
and use that permission for the declared operation and its supervised descendants.
It cannot issue or renew permission, delegate it to another execution, or use
container-local time to redefine expiry. Before binding, the reservation names
the one intended execution and grants no permission for resource effects.

**TOK-3.** The lifecycle below is a required semantic model, not a new wire enum:

```text
available -> reserved -> bound/active -> returning -> released
                 |            |             |
                 +------------+-------------+-> revoking / held-unknown
                                                   |
                                    positive cessation + effect settlement
                                                   |
                                          safely released/resettable
```

Reserved, active, returning, revoking and uncertain ownership all exclude
conflicting acquisition. Expiry never changes a token directly to available.
The exact persisted representation should reuse existing lifecycle machinery
where it can implement this contract; renaming a flag is insufficient.

**TOK-4.** Reserve before launch. A container ID may not yet exist. Journal the
fixed launch operation, correlate its eventual container, and bind that execution
before exposing the governed resource for effects. A late launch cannot escape
revocation because its start reply arrived after expiry. Launch uncertainty
blocks conflicting replacement until the outstanding launch is conclusively
settled and any resulting container is stopped.

**TOK-5.** Normal return is conditional on the exact token/generation and completed
operation. **V12 requires confirmed termination of the exact outgoing container
before resource ownership passes to another execution, including normal handoff.**
Apply this to implementation, custody/maintenance, review and correction handoffs.
A naturally exited container qualifies only after the same exact positive
termination/exclusion checks. Record and settle the old operation while retaining
any unresolved effects; stop success alone does not make its output acceptable.

Normal completion must save the required workspace/result and provider context
to the declared durable storage before graceful shutdown. The host performs
bounded stop and positive confirmation outside DB transactions. A “done” or
“returned” message, a detached mount or a sent stop request is insufficient.
Unknown termination keeps the resource held. Token settlement and replay must not
repeat the external effect; stale return/completion cannot clear a later token.

The outgoing execution MUST NOT be restarted with writable access after handoff.
A later correction uses a new attempt/container and token generation, restoring
the retained workspace and qualified context. Renewal within the same active
assignment is not handoff and does not require stopping after each tool call,
database operation or heartbeat. Independent resources may still run in parallel.

**TOK-6. Expiry requires Docker shutdown.** Record revocation and block further
admission; stop the exact bound container outside all DB transactions; positively
confirm termination (which proves run-writer cessation under the primary path's confinement); settle known effects
and retain uncertain ones; only then allow reset or a new token generation.
Sending `stop`, seeing a provider exit, or passing a deadline is not that proof.
The holder's voluntary polling is not the enforcement mechanism.

**TOK-7. Writer placement.** The primary lifecycle defines two non-overlapping
writer phases: trusted host preparation, then the one leased run container.
The single Host manager prepares a fresh private attempt: directories, source
mountpoints, task/input/assignment files and initial permissions. Preparation
requires exclusive ownership and current claim/eligibility, finishes before
container launch, and is durably recorded. A failed or interrupted preparation
cannot launch partial inputs; reconcile its actual state before retry. Do not
start detached host writers that can outlive this preparation phase unaccounted.

During run execution all run writes occur inside its confined container. No
maintenance container is required for preparation, completion, access checking
or status settlement. After confirmed termination the host preserves the private storage and records
its authoritative execution outcome. Output inspection is a later consumer act,
not a completion requirement. That control record is not a worker's
self-acceptance and does not require a filesystem normalization receipt.

Other filesystem mutations, such as an eventual retention copy, permission
repair, deletion or reset, require separate explicit selection and bounded
ownership. They are not automatic epilogues or v12 completion prerequisites.
Previously specified container-bound mechanisms remain historical implementation
options, not authority to launch them on this path. This supersedes the former
blanket maintenance-container requirement. Docker lifecycle and control-store
operations remain host duties; all external I/O obeys DB-1.

Owner clarification 2026-10-28 (W371074): the manager provides an explicit,
replayable settlement operation for a failed execution whose exact confined
runtime has positively ceased. It durably fences that execution's permission,
records its failure and returns only its bound resource generation, preserving
private storage and outstanding result-consumption evidence. Settlement does not
require output inspection, a successful review verdict, Authority assignment
closure, normalization or resource destruction. Unknown launch, activation,
writer or engine-effect state keeps ownership held. A committed settlement remains
recoverable across independent Authority disposition without affecting a replacement
assignment or generation. This development work targets fresh current-schema
instances; backward compatibility and old-store migration are not required.
Decision: [W371074 owner ruling](../../work/records/2026/10/finding-v12-workflow-fragility-assessment/findings/finding-stopped-failed-settlement-plan/FINDING.md).

**TOK-8.** Authority fences and physical cessation are complementary. A stale
container cannot publish a result, but it may still damage a mounted workspace;
therefore a DB fence alone is not adequate for filesystem reuse. Conversely,
container termination does not decide whether its partial output is a valid
checkpoint. Cessation, settlement and acceptance remain separate facts.

**TOK-9.** Heartbeats report liveness; they do not implicitly extend a token.
The trusted host's clock/deadline owner decides expiry for every holder, including
an inside-container manager using the container's token. Local runner timers may
stop work earlier; they cannot delay host revocation. Persist enough timing and
execution identity to reconcile restart; never reuse a monotonic timestamp across
boots or reset a timer merely because the manager restarted. Ambiguous timing
means hold/reconcile.

The host MAY explicitly renew a still-unexpired, unrevoked token for the same
resource, generation, operation and execution under the selected bounded policy.
Renewal is an atomic conditional control-store decision with a durable operation
ID, expected deadline revision and recorded new deadline. It does not create a
new writer or reset Run execution limits. Same-operation replay returns the
recorded renewal without extending again. A lost renewal reply grants nothing
beyond the committed authority state.

Renewal and expiry compete against that same current state. A stale expiry
observation cannot revoke a later successfully renewed deadline. Once expiry or
revocation wins, renewal MUST refuse; no heartbeat, late renewal request or
clock adjustment revives the token. Follow TOK-6 before admitting replacement.

**Owner clarification 2026-10-21 — lease policy must support the selected execution.**
A fixed 900-second lease is not a v12 requirement and MUST NOT be an incidental
ceiling that repeatedly interrupts an otherwise authorized longer Run. Select and
record bounded permission durations compatible with the Run's execution limits
and required cleanup reserve. A shorter renewable lease is valid only when the
actual execution path supplies timely eligible renewal; an unused renewal API
does not establish that support. Correct the deployed execution path or its
bounded initial-duration policy rather than repeatedly truncating development
at an arbitrary profile constant. Do not reset or exceed selected Run limits,
disable cancellation/expiry enforcement, revive expired permission, or silently
reinterpret existing tokens. Historical 900-second/four-renewal profile bounds
may be revised through the owned correction and independent verification; they
are not immutable product requirements. Decision: W333485 FINDING, owner
lease-policy correction, 2026-10-21.

**TOK-10.** Failed or unavailable Docker control leaves an actionable held state.
The manager must continue trying the supported termination/reconciliation path
under its recovery policy and report the exact unresolved execution. It must not
claim a hard shutdown deadline was met when its enforcement service was unavailable.
Restart recovery processes overdue and uncertain tokens before admitting conflicts.

**TOK-11.** Cessation evidence is typed and bound to the exact token generation,
launch operation and runtime instance. A stopped generation 1 cannot release an
active generation 2. Revoked or superseded reservations cannot acquire a late
container binding. String truthiness, a caller's boolean assertion, or an old
cleanup receipt cannot substitute for the trusted adapter's correlated evidence.

**TOK-12. Reset is separate work.** The primary Run lifecycle does not perform
an automatic repair/reset and does not require a fresh maintenance generation
before reporting the outcome and releasing stopped execution ownership. Preserve
failed output and report its error. Any later reset/deletion requires explicit
selection, exact resource identity, proven cessation and protection of retained
evidence and unrelated holds. The historical per-root maintenance reset sequence
is not a current completion/recovery gate. No reset mechanism is selected here.

## 6. Host manager and Docker lifecycle

**HOST-1.** Implement the primary four-step lifecycle. Validate selected
contract/profile, inputs and resource policy; reserve eligible capacity and
settle the canonical claim; finish exclusive host preparation; then admit the
lease and bind/launch one exact task container. Admission rechecks prepared
resource/checkpoint identity. An expired offer or lost claim authorizes no new
preparation or task launch. On ending, confirm exact Docker termination, record
the observed execution status and release execution ownership with its exact identity.
Use one shared completion check/record across the selected ending paths while
preserving each caller's authorization and replay rules. Neither normal completion
nor failure recovery requires an automatic maintenance execution.

**HOST-2.** Host orchestration is persistent and recoverable. A restart reconciles
the recorded attempt, token, launch operation, engine object, command receipt and
custody state. It does not redispatch because its process-local map is empty. A
healthy execution may be reattached only with exact matching evidence and current
permission; an expired execution must follow TOK-6.

**HOST-3.** Docker operations use closed trusted configuration and exact object
identity. The selected final image is digest-pinned; mutable tags and container
names are not durable identity. Launch records bind platform, image, adapter,
profile, mounts, network, effective limits and trusted execution identity.

**HOST-4.** Each execution is confined: no privileged container, host PID/device
access, host Docker socket, writable authority DB, writable canonical repository,
or sibling writable workspace. Input/credential mounts are read-only. Drop
unneeded capabilities and apply declared process, memory, CPU and network policy.
Broad freedom inside the container does not imply host-root authority.

**HOST-4a. CPU and RAM caps (owner task, 2026-12-07).** New execution
admissions MUST default to 2 CPUs and 4 GiB RAM. Worker profiles declare CPU
and RAM ceilings; each task template or phase MAY request its own caps,
including different implementation/review caps within one Run and different
caps for the same role in different templates. Precedence is explicit phase
request, then template role setting, then versioned default, independently for
each resource. The effective values MUST be validated at admission against the
profile ceiling, persisted for inspection, and passed to Docker. Excessive or
invalid values MUST refuse, never clamp. CPU uses integer millicpus and RAM
uses integer bytes. RAM is distinct from Docker's total RAM-plus-swap limit;
this selection does not introduce a swap policy. A team sets its own worker
ceilings (Job 099, owner 2026-12-22): `pool add-worker --cpus N --memory SIZE`
(omitted: 2 CPUs / 4 GiB) and `pool set-resources` on a stopped instance, which
recomposes the worker under a new runtime profile and pool generation, remaps
live stages onto it and leaves every admitted Job's caps unchanged.

Historical admissions MUST retain their 2 CPU / 2 GiB defaults and explicit
pins on replay, restart and retry. A new default MUST NOT rewrite an existing
Run, launch or runtime. Missing resource declarations in older profiles have
an explicit compatibility rule; they MUST NOT mean unlimited resources.
Installed pool rollout must preserve workers needed by existing profile pins.
This selection supersedes the fixed 2 GiB execution default for new admissions;
it does not change invocation-time budgets or select live deployment.

**HOST-5.** A trusted configured host/container UID/GID arrangement is permitted.
Validate its declared structure and report actual access failures; do not invent
mandatory startup probe containers or recursive permission normalization. Shared
UID/GID is an access arrangement, not the isolation boundary.

Runs must create files with the configured shared group and modes sufficient
for required host access. No proactive permission scan is required to complete
an execution. If a later consumer encounters inaccessible output, report the
permission error at that operation and preserve the files. Do not repair permissions, run a helper,
or claim successful collection. Once exact Docker termination is confirmed under
the primary path's confinement, permission failure alone does not retain execution
ownership. Any separate resource hold must name a concrete unresolved condition;
it must not disguise automatic normalization as a prerequisite to release.

**HOST-6.** Record cleanup as an owed operation with exact runtime, resource and
retention bindings. Cleanup failure does not erase a valid retained result, release
uncertain capacity, or authorize destructive retries against a different object.
Never repair foreign roots, permissions, store contents or ownership behind the
operator's back to make adoption succeed.

**HOST-7.** The deployment owns manager supervision and overdue-token enforcement.
The serving loop must not depend on agent cooperation or a user opening status to
notice expiry. A manager outage cannot free its resources. Safety is maintained
by retained holds; recovery must expose and resolve lost enforcement availability.

**HOST-8.** Only one Host Worker Manager may be active for a managed workspace/DB.
A second manager configured for that same instance MUST refuse startup with a
clear configuration error before dispatching work or mutating managed resources.
It MUST NOT wait as standby or take over from the active manager. Independent
managers with separate databases and workspaces MAY run on the same machine.
The exclusivity guard MUST NOT hold a DB transaction or DB lock across manager
execution or external I/O. The guard MUST use an exclusive, nonblocking OS file
lock for the instance, with its descriptor held for the manager lifetime and
released on exit or process death. Child processes MUST NOT retain that descriptor.
Aliases for the same instance MUST resolve to the same guard; a held guard file
MUST NOT be unlinked or replaced. File existence, PID metadata and heartbeat age
are not ownership authority. Restart after the prior manager has stopped still
requires the reconciliation and retained-hold behavior in HOST-2 and HOST-7;
release of the manager guard does not release worker tokens or prove cessation.

## 7. Inside-container manager and agent execution

**RUN-1.** The inside-container manager is the task runner between host control and
the provider. Before dispatch it validates exact attempt, assignment, input,
command, profile and operation bindings. Provider-specific code sees only its
declared task and capabilities; host secrets and store handles are not exposed.

**RUN-2.** Receipt of a command is durably recorded before provider dispatch.
Exact replay must not start a second provider invocation. A receipt with no terminal
result after a crash is uncertain, not permission to rerun. Host commands and worker
events have distinct protected namespaces; the worker cannot replace a command.

**RUN-3.** The runner owns the local agent loop, available tool execution, bounded
provider I/O, timeouts, child supervision, progress and final envelope publication.
A CLI-backed agent and a direct model API adapter are both allowed. An API-only
model needs a runner supplying tools/conversation; an inference API is not itself
a complete coding agent. Capabilities must be declared honestly.

**RUN-4.** Inside the certified container the agent may use available shells,
compilers, tests and destructive tools against its private writable area without
per-command human approval. The container's confinement is the security boundary.
Host approval policy is not copied into the inner task loop. The provider CLI MUST run with its inner approval and sandbox bypass activated; no additional agent sandbox or command/tool approval allowlist is imposed inside the container. The owner selects available tools through the released worker image and access through the Docker configuration. This does not expand container access or the assigned Job scope.

**RUN-5.** On cancellation or loss of permission the runner stops dispatching and
drains/terminates its descendants as supported. These are useful cooperative
actions; host Docker shutdown and positive cessation remain the final enforcement.
An exit code or terminal provider frame cannot release a resource token.

The runner may request continued permission; only the host can commit renewal
under TOK-9. Silence, a local deadline estimate or a sent request is not a grant.
The host enforces the current committed deadline even if the runner is hung or
ignores cancellation. Maintenance runners obey this same holder/enforcer split.

**RUN-6.** Agent prose and worker files are untrusted claims. The worker can report
completed, unable, plan-rejected or a typed failure, but cannot mint acceptance,
owner approval, cleanup evidence or manager observations. Plan rejection requires
a revised selected plan before the same rejected work is automatically offered
again; it must not become an endless retry loop.

## 8. Input, workspace, output and custody

**ART-1.** The generic outer contract is artifact-neutral:

```text
/input/                  read-only throughout execution
  input.json             staged input and consumption description
  assignment.json        exact successful assignment and input binding
/output/                 private writable result/workspace until quiescence
  output.json            worker completion envelope, published last
```

Private scratch is runtime capacity, not a third generic artifact role. Explicit
credential, command-exchange and private-context deliveries have separate closed
capabilities; they are not arbitrary extra mounts selected by agent input.

**ART-1a. Worker temporary space (owner 2026-12-16, Job 05J).** Every worker
attempt of every role (implementation, review, integration, research), for its
provider turn and every verification path alike (ordinary, declared-context,
reviewer and managed private verification), gets a private `TMPDIR` on disk,
never on a memory filesystem. The provider's `TMPDIR`, cache home and byte-code
prefix are one fresh 0700 directory on the attempt's disk-backed per-attempt
scratch (`/scratch`). The verifier's `TMPDIR` is the manager's second bind of
the same disk at the fixed target `/scratch-verifier`: a mount point directly
under the image's read-only, root-owned `/`, so no process sharing the worker's
uid can rename or replace that pathname; it is proved before the provider runs,
held by descriptor, re-proved (object and mount identity) before verification,
and emptied of anything the provider placed there. The verifier's `HOME`,
`XDG_CACHE_HOME` and `PYTHONPYCACHEPREFIX` are binds of their own directories on
the same disk at `/scratch-verifier-home`, `/scratch-verifier-cache` and
`/scratch-verifier-pycache`, under the same proofs, so package-manager caches use
the temp space too (owner 2026-12-19, Job 07X); the selected layout's small
tmpfs roots stay mounted and proved but back no variable. The managed private verifier's
`TMPDIR` is its own provisioned `/scratch`. No `TMPDIR` is inside or above a
credential or provider-home root, and each is exported to the provider and every
child. NOEXEC RELAXATION: `TMPDIR` permits execution, like the workspace, so a
build may compile and run programs in its temporary directory; it stays
`nosuid`/`nodev` where the runtime sets them. The size is the pool's
`temp-space` setting, default 20 GiB, changed with `baton-v12-stack pool
set-temp-space --instance I --bytes N` from the next attempt.

THE GUARANTEE, STATED AS WHAT IT IS: polled, best-effort, reserved at admission;
NOT a kernel quota (ART-5). Between two of the manager's measurements a writer
can exceed the setting; that headroom is the reserved capacity, not a guarantee.
A kernel-bounded volume or quota is later work.

ENFORCEMENT IS THE MANAGER'S, THROUGH THE ENGINE (owner 2026-12-16: "workers
shouldn't do killing... we ultimately don't trust it, manager must do it via
docker"). Worker-side mechanisms are untrusted and there are none: a worker
proves at start that its temp space was delivered, refuses if it was not, and
then runs normally. It measures nothing, signals nothing and records nothing.
Anything a worker can write is never the record: every reservation, every
ending, every terminal capacity failure and every stop decision is the
manager's, held in its Job store.

- RESERVATION. The scheduler reserves an attempt's temp bytes in the same
  transaction that reserves its stage allocation (and that publishes the
  exclusion set the decision was made under, SCH-3b): admitted, all commit;
  refused, the allocation and the reservation roll back together. The
  reservation is live exactly while that allocation is (reserved or
  recovery-required). An attempt with no allocation (judgment, analysis) is
  reserved in the Job store before its runtime and is live until its recorded
  release. A fresh reservation fits only if the workspace storage's free bytes
  minus what every other live reservation still holds cover the setting;
  otherwise admission waits.
- MEASUREMENT. What a live reservation still holds is its bytes less what the
  manager measures on that attempt's disk scratch. THE WHOLE SCRATCH IS
  MEASURED, not the names in it: the scratch is bound writable into the worker,
  so a temp root renamed, the verifier's still-mounted directory renamed, or an
  empty directory put in a root's place would hide usage from any measurement
  by name. The one identity a worker cannot change is the scratch directory
  itself (its name lives in a parent the worker has no mount of), so the
  manager pins that directory and counts everything under it; the setting
  therefore bounds everything the attempt keeps in `/scratch`, its `TMPDIR`
  included. The measurement follows no link: every directory is opened
  no-follow relative to its pinned parent, a link is counted as the entry it
  is, each inode counts once, and a file also linked from outside the scratch
  is not credited as used. The walk is iterative with one held descriptor
  however deep or wide the tree is; it returns to a parent by proving the
  parent's identity, so a directory moved under it fails the measurement
  rather than leading it elsewhere. Free space is read before and after the
  measurements and the smaller reading is used; if the two readings still
  disagree after measuring once more, no usage is credited. Whenever a
  measurement is uncertain the WHOLE reservation stays held.
- THE STOP. The manager measures each attached, not yet stopped attempt on its
  serving read (at most one walk per attempt per 10 seconds) and at every gate.
  Usage over the reservation is (1) recorded as the attempt's terminal row, with
  the remedy generated from the manager's own policy, and then (2) answered by
  ordering the exact container stopped through the engine's ordinary stop: the
  whole runtime, every process in it. UNMEASURABLE IS NOT A WAY UNDER THE BOUND:
  after three consecutive measurements that could not be completed the attempt
  is failed and stopped exactly like an overage (cause: unmeasurable, no
  command fixes it), and while its usage is unresolved nothing is started or
  published for it. Any runtime that is not positively stopped is ordered
  stopped, whatever its axis says (`cancel-requested` and `stopping` included),
  and a refusal says what was actually done: confirmed stopped, ordered and not
  yet confirmed, could not be ordered, no runtime was ever requested, or a
  container MAY exist and was not stopped. A MISSING IDENTITY NEVER PROVES
  ABSENCE: an attempt whose start was requested and whose runtime identity is
  not recorded is looked up at the engine by its assignment and stopped if
  found; only an attempt for which no runtime was ever requested has no
  container. MEASURING AND STOPPING DEPEND ON NOTHING ELSE: the serving read
  enforces before it validates the workspace or reconciles runtime state, the
  stop is composed without either, and what those steps then refuse is reported
  after the stop, never instead of it. THE ENGINE'S ANSWER IS WHAT IS HONOURED
  AND IT IS DURABLE: the intent to stop, whether the engine accepted the order,
  and the engine's own observation of the exact runtime stopped are journalled
  in the Job store before and after the engine is asked, so they stand across a
  reconciliation that is refused or unreachable and across a restart. An
  engine-confirmed stop of the recorded runtime is cessation even while the
  control store could not be reconciled. A gate
  that refuses orders that stop BEFORE it refuses, so a
  caller that never reaches the serving read (a judgment or an analysis
  dispatches first) cannot leave the container running. A recovery observation
  of a stale runtime stays an observation and orders nothing. The managed
  private verifier is host-side already: the host resolves the installed
  setting at each exec, has no default, refuses before creating an exec whose
  storage was never prepared, and kills and confirms its own container stopped.
- THE TERMINAL FAILURE. A temp-space failure is terminal for the attempt and is
  a Job-store row classified `temp-space`, whose only sources are the manager's
  own measurement against the reservation and its own failure to measure. No
  worker text enters it. The row outlives the worker and its scratch. From it
  alone the manager starts or restarts no runtime, publishes no command (so no
  later provider turn), and publishes no successful ending. AN ENDING IS
  MEASURED AFTER CESSATION: every ending driver quiesces through the engine
  stop, and the moment that stop is confirmed (no writer left) the manager
  measures, before the seal, the freeze, the proposal, the route and cleanup;
  bytes written during the stop are seen. The row is asked on every entry of an
  ending, a replay included. An answered terminal beside the row is refused and
  the stage shows exceptional with the failure, to be settled by the ordinary
  ending.
- DURABLE BEFORE ACTING, AND ONE FINAL MEASUREMENT. Every enforcement fact is a
  Job-store row written before anything acts on it and read back after a
  restart or a replay: each unmeasurable read (the consecutive count is the
  store's, never a process's), the read that closes such a run, the stop
  intended, accepted and confirmed, the FINAL MEASUREMENT, and what a
  settlement removed and left. An unmeasurable read the store cannot journal
  fails the attempt closed at once. A decision the store cannot take at all (a
  full disk) is left in a manager-owned marker beside the attempt homes (a
  directory no worker has a mount of) and is written to the store before
  anything else is decided for that attempt; the marker's existence alone is
  enough to fail the attempt. THE FINAL MEASUREMENT is the one taken after the
  attempt's writer positively ceased. Until it is durably recorded (or the
  third unmeasurable read is) nothing of the attempt is published, settled,
  removed, released or reported freed, and the evidence stays on disk: an
  ending that refuses removes nothing. This is one gate for the live ending,
  its replay, a restarted manager and every recovery, the answered recovery
  that never stops a runtime itself included: each of them requires the row
  and takes the measurement if the store has none. A ceased runtime is measured
  exactly once more by the serving read. An attempt whose runtime was never
  requested wrote nothing and owes no measurement. KNOWN LIMIT: an overage
  that is gone before the manager's next measurement is not seen.
- WRITE ORDERING (owner 2026-12-16). Every state transition is: intent
  journalled, then the effect, then the durable outcome recorded. A WRITE THAT
  FAILS NEVER TURNS INTO SUCCESS OR INTO A DIFFERENT REPORTED OUTCOME: the
  prior safe state holds and the record is written again on later ticks and by
  a restarted manager over the reopened store. SUCCESS REQUIRES A POSITIVE
  DURABLE RECORD: a stopped attempt is within its temp space only when the
  store holds a final measurement that says `within`; "no failure row was
  found" lets nothing through. A final measurement that says `over`, or a
  third unmeasurable read, fails the attempt even when its failure row and its
  marker could not be written -- the failure is derived from that verdict on
  every read and its row written by the first read the store accepts -- and
  nothing is removed or released until that row exists. AN ENGINE ANSWER THAT
  WAS RECEIVED IS PRESERVED: a stop the engine accepted is reported accepted,
  and a runtime it observed quiescent is measured, whether or not the journal
  could take the answer; an answer the journal could not take is kept in a
  manager-owned marker beside the attempt homes and recorded by the first
  later read the store accepts (if not even the marker could be written, the
  engine is asked again). It is never reported as a refusal.
- FAILURE SETTLEMENT. An attempt that failed on its temp space and whose
  container is confirmed stopped always reaches a terminal cleanup state. A
  stage's attempt is ended by its orchestrator and a bootstrap attempt by its
  serving loop. A derived judgment or a failure analysis has neither: its only
  driver dispatches, and a failed attempt's dispatch is refused. So the
  manager settles it at that refusal, restartably: it journals the intent,
  performs the existing settlement of an exact stopped runtime (which proves
  the runtime stopped and no writer left, retires the container, returns the
  workspace token and retains every exchange and output byte), and journals
  the outcome once the cleanup state is terminal. A refusal or a crash part-way
  leaves the intent; the next ask, a restarted manager's included, resumes it.
  The settled attempt's scratch is then emptied and its reservation released
  like any other, so a later admission is not held by it, and a later poll of
  it names its temp-space failure instead of dispatching again.
- RECLAMATION. NOTHING IS REMOVED EXCEPT THROUGH THE GUARDED SETTLEMENT PATH
  below (owner 2026-12-16): there is no earlier or lighter removal, and before
  an attempt settles nothing in its scratch is removed, by any name. The
  manager empties an attempt's scratch only when its control
  store records no possible writer (the runtime was never requested, or the
  exact container was observed quiescent or destroyed). Reclamation is
  idempotent and is reached from every ending and recovery act of the worker
  composition (answered or refused), from a start that refused before its
  runtime, and from a sweep run before each reservation that reclaims every
  reservation whose allocation is released (or that never had one and is
  confirmed stopped and settled, recorded failed to start, or settled before
  launch), whichever path ended it.
  `/scratch` IS DISPOSABLE AND IS EMPTIED AT SETTLEMENT (owner 2026-12-16). Nothing that must outlive the attempt is kept there: the
  candidate, the review, the logs and every piece of evidence are declared
  outputs, the exchange or the development line, and the manager reads nothing
  back from a scratch (its own delivery document included). The order is fixed:
  the final measurement is durably recorded; the attempt settles (its
  reservation is over: its allocation is released, or an attempt without one is
  confirmed stopped with its cleanup axis terminal, or ended before any start);
  the manager empties the WHOLE
  scratch, whatever its content is called, and leaves the empty directory; it
  durably records what it removed; and it releases the reservation for exactly
  those bytes. The emptying is one iterative walk with one held descriptor; it
  follows no link (a link is removed as the entry it is) and crosses no mount:
  nothing is removed while a filesystem is mounted at or below the scratch or
  the mount table cannot be read, and a directory on another device is neither
  entered nor removed. It runs on the serving loop's tick (at most once per 10
  seconds) and before each reservation, so it does not wait for a later stage.
  Before settlement a stopped attempt keeps every byte.
  HONEST ACCOUNTING, IN THIS ORDER: the removal succeeded; the directory was
  read back and holds NO ENTRY (an entry that occupies no bytes is still an
  entry: "zero bytes measured" is not "empty"); and that is durably committed.
  Only then are the bytes reported reclaimed and THE ACCOUNTING HOLD RELEASED:
  admission keeps counting a reservation after its allocation is released,
  after a release that left something, and after a removal whose record the
  store could not take, until the committed record that its scratch was
  emptied and read back empty. The release row records the bytes removed since
  the final measurement and the bytes the manager measured still there. AN EMPTYING THAT FAILS OR
  IS INTERRUPTED RECLAIMS NOTHING IT DID NOT REMOVE: interrupted before its
  record, the reservation stays whole and the next sweep runs it again; failed
  on some entry, the bytes that stayed are recorded with the reason, stay on
  the storage and so stay counted as used disk against every later admission
  (free space is read, not assumed), the attempt stays listed with what it
  keeps, a stage waiting on that space is told which settled attempts hold it,
  and the manager empties that scratch again on later ticks and after a
  restart (the remainder is a Job-store fact), recording each pass that removed
  something or met a different obstacle, until it reads the scratch back empty
  and has committed that pass. No Baton command removes
  such a remainder; status says so and names the directory to clear by hand.
  A NEVER-STARTED attempt whose reservation no allocation will end has one exit:
  the existing pre-attachment fence ends its assignment at the Authority so no
  start can commit, the existing unstarted settlement proves positive
  never-start, and then the reservation is released. Neither age nor a missing
  runtime id alone releases anything. The exit is reached from stale recovery
  and, for an attempt with no allocation (judgment, analysis), from the
  manager's own tick and restart (Job 05S): the manager reads its ledger for
  such reservations, and ends one only through that attempt's own composition,
  rebuilt from its retained dispatch, and only when whoever would start it is
  positively over (the judged Job is fenced; the analysed failure's owner item
  is delivered). An attempt whose driver may still start it is left alone. The
  intent is journalled before the fence and the outcome after both owners
  answered; a manager that died in between left the control store ahead of the
  Authority, so the declared fence and the settlement's gate discharge are
  carried again by their own identities, whether or not the settled attempt's
  bytes were already released. Every step taken for one attempt or one retained
  dispatch runs inside that attempt's own isolation: reading and parsing the
  dispatch, deriving the attempt identity from it, reading the attempt's runtime
  record, rebuilding its composition, the fence, the settlement, the release and
  reading the outcome back. Whatever refuses or breaks there (the Authority, a
  store, the dispatch, the composition) is journalled for that attempt with its
  cause, does not fail the tick and does not delay another attempt: a healthy
  attempt beside a malformed dispatch is ended on the same pass. A dispatch that
  cannot be read, or from which no identity can be derived, names no attempt and
  is attributed to none: which attempt it was dispatched for is what could not be
  read. Every such dispatch is kept, with its path and its own cause. A held
  never-started judgment that no identified dispatch composes is recorded with
  that as its own cause and, beside it, the whole list of unidentified dispatches,
  which is not shortened to fit the bounded cause; status prints the list with the
  reservation and says that it is attributed to no attempt. Once a dispatch can be
  identified again its attempt reports its own cause and the others list only
  what is still unidentified.
  Two failures are wider than one attempt, because nothing then tells attempts
  apart: a directory of retained dispatches that cannot be listed is the recorded
  cause of every held never-started judgment (and of no analysis); and while the
  Job store itself cannot be read or written, no attempt can be named and nothing
  can be journalled, so the next pass asks again. Every status that reads the Job
  store, text status with no Job listed included, shows the attempt, whether its
  reservation is still held, the cause, and that no command exists because the
  manager repeats the recovery itself. A reservation is held until the ledger
  records it closed (its scratch read back empty, or the bytes a release left
  behind observed gone): until then it is shown as held, as admission counts it,
  and afterwards as closed, and the recovery's own answer says the same. The
  TUI's Job list gives these notices at most three lines and never its last list
  row: when they do not all fit whole, the first line says how many there are,
  how many are shown and that `:workers` prints each one whole, and a shown one
  leads with its attempt and cause and ends in an ellipsis when cut. That first
  line is the longest wording that fits the terminal whole, so no count and never
  the `:workers` pointer is cut, at the smallest supported terminal included. With
  no line to spare, one head line carries the marker whole (how many notices, and
  `:workers`) and gives up its own text for it: the label filter or the search
  text first (the one not being typed, when both are shown), else the project
  filter line, never the title and its counts. An attempt
  that cannot be bound to its own composition (its judge was reconfigured since,
  its dispatch is gone, unreadable or names another attempt) is never fenced on a
  guess; it is listed the same way and stays held until it can be bound again
  (ending it under another configuration is Job 069).
- STATUS. A stage waiting for temp space shows `WAITING` naming the attempts it
  waits for, with the installed policy (storage, bytes, the complete command)
  and the actual live reservations (each at the bytes it was made with and what
  the manager measured it using), read from the Job store, also by read-only
  status. Space that live attempts occupy, and that ended attempts hold until
  they are reclaimed, comes back; a shortage it covers is `WAITING`. Bytes that
  are also linked from outside a scratch do not come back when it is emptied
  and are not counted as space that will. A measurement is a walk, not a
  snapshot, so a file with several links is counted as coming back only when
  every link was met inside the scratch and none of them changed while it was
  measured (the inode's change time); one that moved meanwhile is left out, which
  can only understate what comes back. A stage
  whose attempt has unresolved measurements, a stop ordered and not confirmed,
  or bytes left in its scratch after settlement says so, from the same rows.
  EVERY REMAINDER IS LISTED, whichever attempt left it, with the ABSOLUTE PATH
  of its scratch as the manager derives it (workspace storage, attempt id) and
  the reason it is still there NOW: a stage's current attempt and its earlier
  attempts under that stage; an attempt no stage owns (a judgment, an analysis)
  under every stage that has not ended, or the last one when all have; and all
  of them in the reason of a stage that waits for temp space.
  Only a
  setting the storage could not hold even then is a `DECISION`. Every reader
  that holds no installed policy, read-only status with or without a control
  store included, says the assessment is unavailable to it. A remedy
  comes only from manager-owned policy and is printed verbatim as its own
  command line, apart from every sentence, or the line says that none exists;
  never a placeholder, never worker text.

Every refusal (including an invalid size or a malformed setting document) names
the setting and either a complete command with real installed paths and a byte
value that would be accepted, or states that no supported command fixes the
condition. Nothing is truncated. A build, verify or review worker whose
`/scratch`, delivery document or verifier mount is missing or invalid refuses
before any child; there is no fallback to the 64 MiB `noexec` `/tmp`. Delivery
proves the scratch is disk that permits exec and makes the verifier directory,
and the mount is proved before the start is journalled and again by the runtime
composer. A verifier directory found missing or invalid at delivery or before the
start is journalled ends the attempt, whose scratch the manager empties itself
(Job 05S). For a phase attempt its exit is to cancel the Run and re-run its Job,
which gets a new scratch. An integration attempt or its preparation child states
instead that no supported command repairs it, and the owner ends that attempt
(Job 05R; owner ruling 2026-12-17). The two complete installed commands are printed only when `job
replace-run` would accept the Run, and one function decides that for the command
and for everyone who prints it: the command's own standing checks, on which the
command itself refuses. They are that the Run is the Job's current Run, that no
integration of it was attempted (the command reads no integration's disposition),
and that its frozen project source and resolution exist. Whether the Run has
ended is not among them: the printed cancel is what ends it, and the command
answers that itself. The refusal asks the function when it is made. It prints the
pair if the function accepts. If the function refuses, it names no command and
says that no supported command applies now, with the function's own reason, and
names the status command that asks again. To do this the refusal reads the
instance selector, then the Run's Job, then the function. A failure of any of
these reads, the first included, never replaces the refusal: the attempt's
recorded failure is still the verifier refusal with its own classification and
cause, it names no command, and it gives the failed read's cause. No answer is
recorded. What is journalled with the refusal is the pair, as structured exits
bound to that refusal's exact text. When the Run's Job could not be read, the
pair is composed from the Job the attempt's own stage names, without reading, so
it is journalled all the same and the refusal names the status command that asks
again. When no pair can be composed (the selector could not be read, the instance
has none, or the stage names no Job), none is journalled and the refusal says so
instead of promising a later evaluation; such a refusal has no command in status
afterwards (Job 06A).

All of that is a phase attempt's. A failure-analysis attempt and a derived-result
judgment attempt are no phase of a Run, and one that ends in anything but a valid
success is given up (owner 2026-12-17). One function decides this, from the Worker
Manager's own records alone, and the manager's tick, the stage's observation and
status all read its answer, so they agree. It gives up, naming the cause:

- **refused**: a recorded preparation or start failure, a refused temp space or
  verifier directory included, once the record shows no runtime that could still
  run. The cause is the recorded one, with its own classification;
- **nothing frozen**: the runtime ended and froze no result (a judge that faulted,
  one whose container is gone with no answer written, an attempt the manager ended
  on its temp space);
- **frozen, not completed**: the result was frozen `unable`, `plan-rejected` or
  `cancelled`;
- **completed with no valid result**: the frozen result carries no valid analysis
  report about the same failure evidence, or no closed verdict about the dispatched
  candidate in accepted custody (a judgment whose ending refused after its freeze,
  or whose model attribution is held, has none).

A valid success is the only other ending: a valid analysis report, or a valid
verdict (one that does not accept the result is still a valid success of the
attempt, and is not given up). Validity is decided by the digest check alone
(Job 06L round 3). The worker's answered completion manifest must be the one the
manager validated. The proof is on record either as the retained answered terminal or
as the attempt's sealed intake, which the ending writes only after that comparison
passed. A retained terminal that names another manifest is no valid success, and the
cause names both digests. A completed result with neither proof is unverified, and
unverified is no valid success: a crash after the freeze, or a fallback settlement
that refused before it retained the terminal, is never delivered as a report. The
rule is enforced where the report is written: the delivery reads the digest check again
immediately before it journals a report and its owner item. An unverified or
mismatched result is given up there (`analysis-failed` with that cause), whoever
calls it. A frozen
completed result that is not verified yet is driven once more, so its replayed
ending can make the comparison.

**The give-up rule (owner 2026-12-17, Job 06L).** Whether a stopped analysis or
judgment attempt is given up depends only on two facts. Docker has shown its runtime
stopped or gone (for the refused shape: no runtime was started, or it has ceased),
and the attempt has no valid success. Nothing else blocks or postpones the
give-up. That includes the cleanup axis (`pending`, `blocked-on-intake`, `failed`),
a change of policy generation, a manager restart after launch teardown, and whether
the judge is managed. A runtime Docker has not shown stopped is a wait, never a
failure. Nothing is inferred from age or from one refused tick. Whoever acts on the
answer drives the attempt first in the same pass. A restarted manager refreshes the
runtime from Docker before it dispatches anything. It concludes an answered attempt
and never commands a stopped one. A concluded attempt (frozen and verified or not
completed, or a recorded preparation or start failure with no runtime that could
still run) is never ordered again. A recorded start or preparation failure whose
runtime is attached and not shown stopped is driven, and so asked of Docker, on every
tick until Docker shows it stopped.

A start that names no container (`start-requested` with no runtime identity, for
example when its submitter died before it recorded the start's return) may have a
running container. It is never skipped, never
started a second time, and no sibling's failure ends its judging while it may run.
Its next refresh resolves it from Docker first. A container carrying its labels is
attached and then driven like any other. Otherwise Docker is asked about the start's
deterministic container name, and only Docker's own answer that no such container
exists records that the start started nothing, with that cause. More than one
container carrying its exact labels means a runtime may still run. Every match is
stopped through the engine, and nothing is recorded until Docker shows each of them
stopped or gone. Only then is the ambiguity recorded, with the matches named as its
start failure, Docker's confirmation journalled, and the attempt given up. Any other
answer records nothing, and the next refresh asks again. Every path that resolves
several matches goes through this loop, whether it is a restart, a fresh start whose
label listing found matches, or a failed preparation. An ID-less `cancel-requested`
whose start was submitted is never proof of cessation by itself. It may run until
that confirmation is journalled, and its refresh orders every label match stopped.
A single match left for it is stopped too, not attached. A cancellation with no
submitted start ran nothing. While a match runs, the wait names the matches and the
`docker rm -f` that removes them. Nothing ends a judgment or its integration while
any of its judges may still run.

Cleanup is driven and reported separately. The attempt's own poll settles a stopped
runtime with the existing settlement of a stopped runtime. The temp-space tick
refreshes and settles the stopped attempts it holds reservations for. A cleanup that
fails or has not settled is reported as `its cleanup is not settled yet: <cause>`
and retried. When the temp-space tick meets such a refusal for an attempt whose
driver is over, it journals the refusal as that attempt's current report. It retries
the attempt on every pass, whatever became of its reservation, and clears the report
once the cleanup has settled. It never gates the give-up or the release of the temp space
reservation. For a stopped attempt without an allocation, only a judgment or failure analysis may proceed from a durable final measurement to scratch reclamation and reservation release without waiting for terminal cleanup. There is no
exception: a completed judgment held for its model attribution is given up too,
because no owner acceptance exists for a judge.

A given-up attempt has ended and its temp space reservation is released. No
command is composed, promised or journalled for it, and nothing is read to compose
one. The Run it is about shows FAILED with the cause `failure reason unknown
(analysis failed: <cause>)`, or `failure reason unknown (judgment failed: the
<kind> judge: <cause>)` for a judgment. Its exits are the ones every FAILED Run
already has. They are built from the Run's own Job and never from the attempt's
Work, which is the analyst's or the judge's.

For an analysis, the recovery tick reads the Job's own fence first. A Job cancelled
or expired at any point before delivery is delivered `analysis-cancelled` or
`analysis-expired`, whatever its analysis did. Otherwise the tick drives the
analysis and delivers `analysis-failed` at once for a given-up one. It does not
wait for a deadline or for cleanup, and it does not refuse again. A result frozen
`cancelled` under an uncancelled Job is included, and the cause says so. A valid
frozen report is delivered. Only then does the analysis's own deadline apply. The
owner's recovery decision on that failure (`recovery-item`, `recovery-decide`)
admits the successor Run. An `analysis-cancelled` item delivered before this rule
for an uncancelled Job is still shown with its reason, as a given-up decision.

For a judgment, no further judge of the same result is started. A policy-generation
change that alters the retained dispatch first drives every judge of the retained
result that has a runtime, so a stopped one is settled and given up rather than
stranded. Every judge that has a runtime is polled to its own ending. Then the
integration that asked is held, and its observation carries the cause. That Run is
one whose integration was attempted, so `job replace-run` refuses it like any such
Run (Job 06A). A managed integration consumes the give-up the same way. Its judges
are polled by the same execution, the integration is held with the cause instead
of being refused again at each tick, and its Run shows FAILED with the judgment's
cause.

Status shows journalled exits only while the refusal they were journalled for is
the failure its attempt recorded: the attempt is its stage's current one, the
stage is exceptional, and the recorded start or preparation failure has exactly
that text. The journal is written before the failure is recorded, so a manager
that died in between leaves an entry no failure names. The attempt may then start
and succeed, and that entry is shown nowhere.

Every status read that holds the Authority asks the function again for each
entry it shows: it prints the pair when the function accepts, the reason when it
refuses and the cause when that read fails. To print the pair it reads the
journalled commands again; when that read fails, the entry's own line says so
with the cause and no command, and the rest of status is read as it was. A reader
that holds no Authority prints no command and says so. So a failed read is never
kept as a refusal and never aborts status, a Run that becomes replaceable shows
its commands from then on, and a Run whose Job was re-run stops showing them.

A Run whose integration was attempted is refused by the function, so it has no
exit after such a refusal today (settling it is Job 06A). The pair is run to a successor Run through the installed commands for an
implementation attempt and for a review attempt of a Job's current Run; for any
other phase attempt it is printed on the same rule and not separately run. One lost after
the start was journalled, in the instant before the runtime composer proves it
again, has no exit today either: nothing settles a journalled start that made no
container, so a re-run is refused; cancelling the Run settles it (Job 06A): an
empty Docker label answer for the attempt returns its unbound token and the
reservation is released. That refusal keeps its
classification, names no command and says that no supported command completes the
recovery. The runtime
`/tmp` and `/dev/shm` remain small private `noexec` tmpfs mounts for adapter
bookkeeping only; no tool is directed there. OWNER SPLIT 2026-12-16: the runtime
composer's refusal of any execution start with no scratch bind at all, guarded
`TMPDIR` for integration and managed apply, and the research preflight are Job
05R (requires 05J); 05J delivers build, verify and review workers.

**ART-1b. The same temp space for integration, managed apply and research
(owner 2026-12-16, Job 05R; requires ART-1a).** ART-1a's delivery, reservation,
measurement, stop and settlement are reused unchanged; this pins where they also
apply and what an integration's failure does to its target. ENFORCEMENT IS THE
MANAGER'S (owner 2026-12-16: a worker is not trusted to enforce its own bound):
these roles are given the binds and a disk `TMPDIR` and refuse when the delivery
is missing; they do not poll, measure or kill. There is one enforcement and it
is ART-1a's: a composition that is not an ordinary worker (the direct
integration port) borrows those functions and re-implements none of them, so
the two cannot drift.

(1) THE RUNTIME COMPOSER REFUSES, FOR EVERY ROLE: an execution start that
carries no attempt-scratch delivery is refused before the engine is asked to
create anything, and a delivery without the verifier's directory, or whose
verifier directory is a link, is refused the same way, so no execution runtime
of any role exists without the `/scratch` and every `/scratch-verifier*`
bind. Each refusal states that no supported command fixes it and what the
starting composition must pass, because the omission is the composition's and
no operator setting supplies a bind. A verifier directory that is missing or
invalid, or is a link, is split by role (owner ruling 2026-12-17):
for an integration attempt or its preparation child the refusal states that no
supported command repairs it, with the `none` exit, and the owner ends the
attempt; for a phase attempt its exit is a new Run (Job 05S, above). A consent runtime mounts nothing and is
unaffected.

(2) INTEGRATION ATTEMPTS ARE MEASURED AND STOPPED LIKE EVERY OTHER ATTEMPT.
The integration manager reserves the attempt's temp bytes in the Job store (the
scheduler's reservation when one exists, otherwise its own act before the
runtime), delivers the document and the verifier directory into the scratch its
assignment home provisioned, and binds it. The serving read measures the
attempt's WHOLE scratch (no link followed, no mount crossed; what a directory
is called changes nothing) against that reservation, paced as ART-1a paces it.
Over the reservation, the terminal capacity failure is a Job-store row BEFORE
the exact container is ordered stopped through the engine. UNMEASURABLE IS NOT
A WAY TO KEEP RUNNING: each read that cannot measure is a journalled strike;
while a strike run is open nothing of the attempt is started, settled or
published; a measurement that succeeds closes the run; and the third
consecutive strike is the same terminal failure (source `manager-unmeasurable`)
with the same stop. THE STOP IS ORDERED FOR EVERY RUNTIME NOT POSITIVELY
STOPPED, whatever its recorded state: `running` and `uncertain`, and equally
`cancel-requested`, `stopping` and `start-requested`; the engine's own answer
is journalled, and an order the engine did not confirm is repeated on the next
read. THE STOP KEEPS NO CONTAINER IDENTIFICATION OR RECONCILIATION OF ITS OWN
(owner ruling 2026-12-17; Docker is the source of truth and one mechanism asks
it): an integration start's container is found by its journalled name, and its
runtime recorded, by the start's reconciler and by nothing else. The stop names
the exact id that reconciler attached; it lists nothing by labels and writes no
runtime state. A start not attached yet is stopped on the read after it is.
A SWEEP NEVER FAILS FOR ONE ATTEMPT, AND THERE IS ONE BOUNDARY FOR IT (owner
rulings 2026-12-17). Whatever raises while the manager's sweep serves one
attempt -- its observation or its runtime read; a refusal, an I/O error of a
delivery or assignment read, a store error, a defect -- fails THAT attempt with
the same terminal failure, `<what> failed: <cause>`, recorded once, and the
tick goes on to every other Job's stages. The first fault of EVERY observation
the sweep makes is recorded, whichever of its passes makes it and under the
observed attempt's own id (an earlier released attempt's included), so a
one-off fault is never shown once and then lost (06M). The read's own declared conditions
stay what they were (a refusal of the runtime read is a reason to ask again;
an engine that could not be reached is not an answer). Nothing is contained
that is not recorded: a fault of an attempt that holds no temp-space
reservation to fail it on still raises. Status, a read, shows the same failure
and writes nothing. The failed attempt has the exit every failed integration
attempt has, and no recovery path of its own. IT NEVER RUNS UNENFORCED: the
measurement and the stop read no delivery, and neither waits on the failure
record, so the attempt goes on being measured until it ceases and, failed, is
ordered stopped by the next serving read (06M). A direct
integration's delivery that cannot be adopted, cannot be read (whatever the
fault, a `RecursionError` over deeply nested data included), or publishes no
assignment while a runtime of the attempt may be running is ONE case, and such
an observation raises. What reads no delivery still runs for it, composed over
the coordinator's own lease of the attempt: that measurement and stop, the
start's reconciler and a cancellation's fence. THE OWNER'S ENDING IS NOT HELD BY THE DELIVERY EITHER
(owner rulings: no dead ends; Docker is the source of truth). The hold of the
grant reads the delivery and cannot be made, so `attempt end-integration` has
the reconciler ask Docker for the attempt's container by its journalled name.
Stopped or gone, no writer remains and that stop stands in for the fence: the
entry is refused and its lease released, so the target is open to the next
attempt; the attempt is retired by its exact runtime id; and the delivery stays
where it is, recorded in the entry's settlement and in the command's answer as
unaccounted with its cause, nothing measured or claimed of it. Running, or
Docker not answering, the ending refuses with the inspection by that name, the
removal of the exact recorded id and the same ending to repeat, as exits.
A target ALREADY HELD when its delivery breaks is ended by the same command on
the same confirmation: the held lease is abandoned, the runtime retired and the
delivery recorded as unaccounted with its cause in the command's answer; the
target stays blocked with its held entry, as (4) says of every held target.

(3) NOTHING OF A FAILED OR UNRESOLVED INTEGRATION IS PUBLISHED. The temp-space
record is asked before a start or restart, before the coordinator settles a
result (the Authority receipt, the target finalization and the lease release,
and any replay of them), and before an ending or retirement. ONCE THE WRITER
HAS CEASED THE MEASUREMENT IS UNPACED: the final measurement is taken at that
ask if the store has none, and settlement proceeds only on a durable `within`.
THIS HOLDS ON EVERY START PATH, the first inspection included: an integrator
that is already stopped when its start returns (a first admission, or an
admission over a delivery a restart retained) is measured by that start, before
its caller reads the result; and the coordinator's settlement is itself a
record check, so a claim, integrated or refused, is settled only when the Job
store holds the attempt's `within` final measurement, whichever path reached
the settlement. An attempt the Job store reserved nothing for was delivered no
temp space and has nothing to conclude.
A final measurement the Job store cannot take settles nothing, removes nothing
and releases nothing: the scratch is the evidence and is kept, with its
reservation, until the row is written (ART-1a's rule, unchanged), and the
target's lease stays live.

(4) THE TARGET STAYS FENCED UNTIL ITS EFFECTS ARE RECONCILED. A direct
integrator has the canonical target writable, so one the manager stopped may
have left base bytes, candidate bytes or a mixture. On the read that confirms
it stopped, its grant goes under the accepted interrupted hold: the target is
blocked under the live lease and the delivery is retained. Ending the attempt
(below) abandons that held lease and retires the runtime, and the target
REMAINS blocked with its held entry until an operator reconciles it; it is
never released as untouched. The integration stage is exceptional and owed no
automatic act (an account already completed or held keeps its own answer).

(5) MANAGED APPLY runs as an ordinary worker attempt, so its reservation,
delivery, measurement, stop and gates are ART-1a's. An apply the manager
stopped answers nothing, so it has no report to settle a failure with; its
failure settlement is the owner's ending (below) and is replay-safe: it retires
the stopped runtime, PROVES CESSATION (the control store records that exact
runtime destroyed, and the Job store holds the manager's final measurement) and
PROVES NO PUBLICATION (the coordinator holds no apply publication for the
result; its intent is journalled before any target effect, and the apply
runtime never mounts the target), then refuses the entry under its own live
grant (the lease ends `entry-refused` and the target is open for the next
entry), ends the apply member `failed` behind the destroyed runtime, retains
the failed account with that evidence, and releases the capacity. A
publication on record refuses instead: the lease is kept and the target stays
fenced for inspection. A MANAGED PREPARATION the manager stopped is ended by the
manager itself, as its known failed start already is: it builds a private
candidate, holds no lease and mounts no target, so nothing waits for the owner.
The stop is confirmed and the final measurement recorded, the runtime is
retired, the child's own assignment is ended, its member ends `failed`, the
never-admitted apply is cancelled, and the capacity is released; a pass cut
anywhere resumes from the records. The parent stage is exceptional and status
shows the child's recorded failure. Inside the runtime the approved candidate is
materialized in a fresh directory on the attempt's disk temp space, and its Git
children and the post-import command carry the disk `TMPDIR`; a missing
delivery ends the attempt as `TempSpaceRefusal` before anything is read or
started.

(6) THE OWNER'S EXIT IS ONE COMPLETE COMMAND, STRUCTURED. An integration
attempt that failed its temp space is ended by the owner with `baton-v12-stack
attempt end-integration --attempt <attempt> --instance <instance.json>` (the
request id is derived from the attempt, so running it twice is one act). THE
PRINTED COMMAND ALWAYS NAMES THE INSTANCE the Job store belongs to: the
command's own default is the instance of whichever installation runs it, so an
exit without it, copied from another instance's status, would address the wrong
installation. A Job store inside no installed instance has no such command, and
the exit then says exactly that (`command` is null and the text
states that no supported command exists); nothing incomplete is printed. It
ends a direct integration as (4) says and settles a managed apply as (5) says.
The command travels as an exit of its own, `{label, command, text}`, where
`command` is the argv (a list of the command's exact words): on the manager's
refusals as `exits`, and in the status document as the stage's
`temp_space_exits` (while its allocation is held), which status prints quoted
for a shell (`shlex.join`), verbatim on its own line after the recorded failure
and its remedy. No reader extracts a
command from a sentence. THE OWNER'S ENDING IS ADVERTISED ONLY FOR THE STAGE'S
OWN FAILED ATTEMPT: when the failed attempt is the stage's preparation child,
which the manager settles itself, status carries no ending for the parent even
while that settlement is unfinished (its account recorded, the parent's
allocation not yet released); it carries the explicit statement that no command
is needed and that the next sweep finishes it.

EVERY REMEDY THESE RULES STATE IS THAT SAME STRUCTURE, END TO END. A refusal
that names a remedy carries it as `exits` beside its message, and the sentence
is said from the exit, never the reverse. THERE IS ONE EXIT SHAPE AND ONE
CONSTRUCTOR OF IT IN AN INSTANCE (`integration_retirement._exit`), which these
rules and an integration start's settlement both use: `{label, command, text}`
and `fill` for a template, where `command` is the argv (the command's complete
words, naming the instance) and every reader prints it as those words quoted
for a shell. Every reader of an exit -- the refusal's own (`_exits_of`), the
manager's report, the command's printed lines and status -- reads that one
shape, whichever rule raised it. A remedy that is not a command has a null
`command` and a `label` saying which kind -- `none` (no supported command exists: a temp-space or
scratch delivery that cannot be made, a failed apply with a publication on
record, an attempt of no bound Job) or `automatic` (none is needed: the
manager measures, retires or settles on its next pass). The commands are the
owner's ending (`end`), the Job's re-run after a preparation that ended on its
temp space (`re-run`: `job replace-run <job> --instance <instance.json>
--expect-run <run> --request-id <derived from the attempt> --reason ...`), the
ordinary settlement an ending points to (`settle`) and the pool's own repair
(`fix`: the complete `pool set-temp-space --instance <instance.json> --bytes
<n>`). THE POOL REPAIR IS AN EXIT BEFORE ANY DELIVERY TOO, built where the
setting is validated and where the shortage is assessed: a setting that is not
a valid size and a setting document that cannot be read name the default, a
storage that cannot hold the setting names the largest setting it admits now,
and each refuses the scheduler's admission and an attempt's own reservation
with that argv (A REFUSAL THAT CARRIES ITS COMMANDS AS EXITS BOUNDS ITS OWN
SENTENCE, in its constructor and nowhere else: a command too long for the
sentence is named there instead of printed, a sentence still over the bound is
cut at it, and the exit always carries the command whole; the refusal of a
failed attempt's further launch is one of these, and an integration's wrapping
of it ADDS the owner's ending to its `fix`, never replaces it) -- or with `none`
and the reason, where no command exists (the
deployment is not an installed instance; less than the setting's floor
remains). No path reduces an exit to its sentence: a wrapper that re-raises a
refusal (the runtime start's settlement, the adapter's refused start, a
preparation's ending) keeps its exits, and every denial over a recorded failed
start or preparation, with or without a runtime identity on it, says the
exits that record holds; the manager's sweep report carries them
in the `detail` of the launch, exchange, reconciliation and cancellation
documents; and the owner's command reads them back from the answer the serving
manager recorded for it, so it is refused with the same argv whichever process
performed it. EVERY EXIT IS A FUNCTION OF THE RECORDS, so a replay says what
the first pass said: a failed start's and a failed preparation's durable
record holds its refusal's exits beside its message (`failure.exits`), a launch
report that observed such a record states its exits from the record, and a
launch asked again over that ending -- by a manager that stopped between the
record and its report -- therefore reports the same exits however that pass
itself ended, and so does every later admission of a parent whose managed
preparation ended that way; a settlement interrupted after its failed account was
written resumes with the same re-run exit, and once that settlement has
released the parent the status document carries the re-run as the stage's
`temp_space_exits` on every read -- a manager that stopped right after
settling reported nothing, and status is where the remedy is durable. The
worker image and the single-attempt launcher, which are not the manager's
response path and hold no instance to name, state their remedy in their own
sentence.

(6a) EVERY BOUND JOB HAS THE SAME CAPABILITIES. In a deployment that binds
several Jobs the one integration worker serves each stage under its own Job's
operands, and everything the one-Job integration operations answer is answered
for every bound Job, through the entry of the Job the stage or the attempt
belongs to: the temp-space policy the scheduler reserves under in the
allocation's transaction (so a shortage rolls the allocation and the
reservation back together for any Job), the sweep and tick hooks, the endings
and settlements the owner's command drives, and the cancellations. A capability
is never present for one bound Job and absent for another, and an attempt no
bound Job owns is refused rather than served under another Job's operands.

(7) INSIDE THE INTEGRATION RUNTIME the temp space is preflighted before ANY
child: the target's Git revision read, the provider and the verification. A
missing delivery is a refusal with the whole sentence in the result detail and
no child; the Git read, like every other child, is given the disk `TMPDIR`.
THE VERIFIER'S TMPDIR IS PINNED BEFORE THE PROVIDER AND NEVER RE-PROVED AFTER
IT: the accepted verification revalidates that original object and mount (the
held descriptor, the same device and inode at the name, the same mount) and
empties whatever was left in it before it starts; a name that now reaches
anything else is a temp-space refusal, the integration is held, and no
verification runs. RESEARCH preflights its temp space (verifier mount, delivery
document, disk root) before its first Git operation, and its source read is
given the disk `TMPDIR`.

(8) Each of these roles has a test through the installed entry point, in a
process with no test-harness default, showing that a missing delivery refuses
before any child; the integration one runs the real Git reader. The limits are
ART-1a's: measured and reserved, not a kernel quota; nothing a worker can
write is read back as the record; there is no fallback.

### Uniform worker response — owner selection 2026-12-04

Every provider role, phase, continuation, retry and outcome MUST receive the
identical instruction: “Write your response to /baton/out/response.json. State
the outcome in JSON. List each attachment relative to /baton/out/, including the
attachments/ prefix. For example, if you write /baton/out/attachments/notes.md,
put "attachments": ["attachments/notes.md"] in response.json. If you have no
files, use "attachments": []. Do not embed file contents in JSON.” The response surface is
distinct from the runner-authored completion envelope and the source workspace.
The runtime MUST supply a private attempt-specific writable mount at `/baton/out`;
retries MUST NOT inherit a prior response or attachments, even when they reuse
the development line or provider context.

One shared versioned definition MUST govern prompt rendering, provider adapters,
collection and diagnostics. Readers MUST inspect the one declared response path,
never search other filenames, source trees or provider transcripts for an answer.
Missing, malformed, unsupported or oversized responses MUST produce actionable
diagnostics naming that path and the failed requirement, with retained evidence.
When a provider turn ends with a missing or invalid phase response, the runner
MUST deliver the actual contract error to the same agent for exactly one repair
turn on the same attempt and candidate, within the original limits. A valid
initial response proceeds immediately. Revalidate repaired bytes; success follows
the ordinary settlement path, while repeat failure leaves the Run BLOCKED with
the final validation error in Run detail. Preserve the one-turn bound across
retries. This applies to all supported providers and phase contracts; repair is
not a new execution attempt or a waiver of attribution, custody or verification.

Referenced attachments MUST be canonical relative paths beneath `attachments/`,
regular files reached without following symlinks, with at most 100 attachments
per response, 1 MiB per attachment and 4 MiB across all attachments.
The compact UTF-8 JSON manifest of file names and SHA-256 digests (including
response.json) MUST fit in 60 KiB. Check this before opening any attachment so
an oversized list produces a publishable hold bound to the response bytes.
Collection MUST retain and bind the exact response and attachment bytes to
their producing attempt before a typed
outcome can be consumed. File contents belong in attachments, not JSON strings.

Proposal, clarification/finding request, answer/escalation, review verdict,
review uncertainty and unsuccessful outcomes remain distinct claims. The common
surface grants no new authority: attribution, candidate binding, verification,
writer cessation, custody and independent review remain required. Historical
sealed results and their readers retain their original contracts and bytes;
there is no automatic adoption or conversion of old files found elsewhere.
Research receives one local submission tool in its otherwise tool-free provider profile. It may publish a bounded findings attachment or declare inability, using only the current attempt’s response directory. Source access remains read-only.

MANUAL adoption of historical files remains separately parked. Rollout requires
matching worker images and collector support; this selection does not authorize
a live field deployment.

**ART-2.** The host validates generic shape, containment, identity and integrity.
It does not interpret payload instructions, run Git, clone source, choose a base,
or understand artifact semantics. A source stager/worker/driver owns those tasks.
For nominated source mounts the core manager MUST NOT walk, copy or hash the
source tree. The selected source contract must state how the exact accepted input
is fixed; a read-only bind mount alone does not make a host-mutating source immutable.

**ART-3.** Compose the input and assignment manifests before exposing the root,
and prove their binding before runtime effects. The input digest fixed before the
claim is not rewritten after claim. The post-claim assignment manifest conveys
the minted generation; a path or environment string cannot substitute for it.
Preparing/digesting the pre-claim input manifest in memory is distinct from
installing it in a governed filesystem root. Installation/staging follows TOK-7
and HOST-1: the host stages these files before launch, after the required claim.
It must not become a pre-claim task launch.

**ART-4.** A development line may retain one private disk-backed workspace across
serial correction attempts. At most one writer owns it. Review receives an exact
immutable/read-only checkpoint after confirmed outgoing-container termination;
review output is separately writable. No whole-tree copy is required merely to
change roles, and no writable attachment may coexist with review of that mutable
line. V12 does not use live-container mount detach as the handoff proof.

**ART-5.** Validate object identity and containment, not path spelling alone.
Reject unsupported file types, symlink/traversal escapes, substituted roots and
overlapping mounts under the selected profile. Resource identity checks and
filesystem inspection occur outside transactions under the token contract.
Free-space estimates or declared capacity must not be advertised as enforced quotas.

**ART-6.** The worker publishes its completion envelope last, atomically, naming
declared result paths and generic digests. Required artifacts must actually exist.
A commit/hash/URI without retained resolvable content is not a durable result.
Partial publication is incomplete even if a filename exists or the process exits 0.

**ART-7. Execution completion is not output acceptance.** After confirmed
producer-container termination, record its execution status and workspace locator
in trusted control state, preserve existing files and release execution ownership.
No result/permission/digest scan, normalization receipt, retention copy or helper
launch is required for this transition. Do not claim output bytes were validated,
retained as an accepted artifact or approved merely because the container exited.

The human integrator or independently selected reviewer/consumer later checks
required output, access, identity, declared digests and fitness for its intended
use. Any accepted-result record must bind the actual inspected candidate and
support its claims; missing/inaccessible/invalid output fails that consumption or
acceptance, not the already-proven execution termination. ART-6's publication
contract and independent review requirements apply to claiming a valid result,
not to releasing the execution gate. Preserve material from writable reuse while
it is offered for inspection. This owner selection supersedes earlier ART-7
requirements for proactive host output validation at completion as well as
mandatory maintenance-container retention.

Owner clarification 2026-11-25 — phase ending and substantive judgment:
An observed invocation or phase ending is an execution fact, not an equivalent
of task-success exit code zero. Provider exit codes and structured terminal
signals MAY describe execution; they MUST NOT establish substantive task success.
Generated prose, activity-event types and inferred model status MUST NOT decide
whether the work satisfies its objective. Adapters MUST NOT require a catalogue
of ordinary editing/tool activity events merely to recognize that execution ended.
The worker's disposition is a claim, not the review verdict.

After the existing handoff, containment, identity, attribution and custody checks,
the independent reviewer MUST inspect the exact retained artifacts and relevant
verification evidence and judge them against the task. If that judgment is
uncertain, the reviewer MUST send the uncertainty and evidence to the operator
for decision rather than guessing acceptance. Missing or invalid artifacts and
explicit execution/protocol faults remain recorded honestly; this rule does not
waive structural checks or turn a timeout, reroute or verification failure into
success. A reviewer verdict likewise requires validation and binding to the
reviewed candidate; review-phase termination alone is not acceptance.
See the [owner clarification](../../work/records/2026/11/finding-v12-native-provider-selection/evidence/phase-ending-owner-ruling/RULING.md).

**ART-8.** Normal result publication occurs under the appropriate live generation
and ending contract. Revoked/late output is retained or quarantined as evidence;
it is not published on behalf of a dead assignment. A later authorized consumer
may explicitly adopt useful evidence without pretending the old execution succeeded.

**ART-9.** Retention decisions distinguish accepted candidates, rejected revisions,
partial output, logs, private context and disposable scratch. Preserve existing
output and immutable historical evidence; execution-gate release does not authorize
deletion or overwrite. Any later deletion/copy/reset is a separately selected
operation with exact resource and retention authority. It is not required for
Run completion, and no automatic maintenance container is selected for it.
A digest by itself is not a recovery backup.

### Worker results are files — owner design 2026-12-17 (Job 06O)

Owner: "we cannot have host git trust anything it peeks at, other gits"; "it's
possible that future workers won't even use git - it doesn't matter". Approved
design: `PROPOSAL-worker-results-are-files-2026-12-17.md` with its addenda.

**FILE-1. Two directories per development line.** A line home holds the
worker's mounted workspace (`checkout`, the line path every record names) and
Baton's own line repository (`baton-line`), which is never mounted and which
no worker ever writes. Every host Git act on a line — materialization,
checkpoint freeze and validation, restoration, recovery retention, review and
integration reads — runs on Baton's repository.

**FILE-2. Input.** Before every turn (each writer grant) Baton fills the workspace with the files of
the line's current Baton commit (the declared base, or the current candidate)
plus a fresh Baton-made `.git` holding that commit, for workers that use Git.
Baton never reads that `.git` back. A worker that never uses Git works the
same way.

**FILE-3. Output is the workspace files.** After Docker says the runtime has
stopped, the manager copies the workspace into Baton's repository: regular
files with their executable bit; symlinks as links, never followed; every
`.git` entry at any depth is skipped and the top-level one is kept as an
opaque tarball for evidence, never opened; devices, FIFOs and sockets are
skipped. Paths the line's `.gitignore` rules exclude, as Git interprets them
(negations and nested `.gitignore` files included; a path Baton's commit
tracks is never ignored; a `.gitignore` file itself is always copied), are not
copied; an ignored directory is not entered. Baton's own Git answers which
paths those are, with Baton's line repository as the Git directory and the
workspace as the work tree, and the same rules are applied inside an embedded
repository (a directory with its own `.git`); the worker's `.git` is never
opened for it (Job 09A, owner 2026-12-22). The entry, byte and depth ceilings
count only what is copied -- not `.git` entries, reserved protocol or declared
outputs (recorded beside Baton's repository at each delivery) or special files
-- and every ending-time check uses the same rule; untracked files that are not
ignored count and are copied. The top-level `.git` evidence tarball is bounded
by the byte ceiling; past it the gap is recorded and the turn still captured. A byte-ceiling refusal is judged after
the whole walk and names the largest counted paths; every ceiling refusal
carries its exits, which status prints. How the worker produced its files does not
matter, and its own commits are not imported. No earlier ending step refuses what capture skips or
copies: special files and changed links never end a turn (owner rule B,
2026-12-18). Every other materialization of a turn's files, including the
`/3` Git-line verification view, treats them the same way: specials skipped,
links copied as links, never followed (review 06O r2 item B).

**FILE-4. Baton makes the commit.** Under Baton's fixed configuration (no
system or global config, hooks off, no filters or drivers defined) Baton
stages everything and commits one commit per turn on the line's current
commit. Author is the official vendor model, e.g. `claude-opus-5-5
(Anthropic)`; Committer is Baton. The message carries the trailers
`Baton-Job`, `Baton-Run`, `Model-Vendor`, `Model` and `Model-Level`, all from
Baton's records and never from worker output. No worker name and no account
appear; both stay in Baton's records. A worker summary, where one is given,
appears only as quoted data. A turn that changed nothing commits nothing.
Every commit Baton writes for a turn — the ordinary ending, a settlement or
abandonment, a stopped-turn settlement, historical recovery and owner Start
retention — takes the same Author and trailers from the attempt's records (its
recorded provider selection, Work and Run) and quotes the worker's sealed
recap. A member is `unknown` only when those records lack it: an attempt with
no recorded provider selection, or a model the release catalog does not place
(owner rule C, 2026-12-18). A turn is captured once: its head is pinned per
attempt in Baton's repository, and every later capture of that attempt
(settlement, unable retention, failed-input recovery, owner Start) answers the
pinned head without reading the workspace again, so a later edit never becomes
its input or a second commit (review 06O r2 item C).

**FILE-5. Review and correction start from Baton's commit.** After a
checkpoint freezes, the workspace is refilled from Baton's candidate commit,
and an abandoned correction is restored the same way. Untracked and ignored
files (build output, virtual environments, caches) do not carry over to the
next turn (owner acceptance 2026-12-17). A refill is crash-safe: it is marked
beside Baton's repository until complete, and a capture that finds the mark
finishes the refill from Baton's commit and commits nothing, so a partial
workspace is never recaptured (owner rule E, 2026-12-18).

**FILE-6. Baton's commit is the only head (Job 06R, folded into 06O).** The
worker makes no commit and no bundle; its proposal claim is its recap alone and
its ordinary-test observation names no objects. Baton captures the files once
Docker says the runtime stopped — at every implementation ending whatever the
disposition, and at a settlement removal or abandonment that ended the attempt
another way — so the line head after any turn is that turn's Baton commit.
Publication (`retain_proposal`), verification/review/approval receipts,
unable-turn retention, failed-input and owner Start recovery, publication-fault
correspondence and preparation objects all name Baton's line base and Baton's
commit, read from Baton's records or Baton's own repository; a base, head or
transport a worker reports is never read (older workers' members are tolerated
as opaque). Managed verification, retained-failure candidates and the Run
outcome take the same base and commit; managed verification gets a bundle
that Baton makes from its own repository. No host Git fetches from a worker
repository. A line with no Baton line repository (created before 06O on an
upgraded instance, or whose repository is missing) is refused for new
verification, integration and publication, never served from worker-claimed
objects or transport; the refusal names the fix: cancel the Run and re-run the
Job (owner rule D, 2026-12-18). `job replace-run` never carries a kept
checkpoint from such a line: the new Run starts fresh from the Job's original
base, its reservation records no retained input, and every ancestor lookup
applies the same rule, so a later replacement cannot resurrect it (review 06O
r2 item 1).

**FILE-7. Reviewed-by.** When a review accepts a candidate, Baton attaches a
Git note (`refs/notes/commits`) to that commit in Baton's line repository:
`Reviewed-by: Model-Vendor=<vendor>, Model=<official model id>,
Model-Level=<level>`, from the reviewer's records only. The commit itself is
unchanged, so every recorded head stays valid. Direct integration with a
writable target mount is removed separately (Job 06P).

## 9. Context reuse and correction continuity

**CTX-1.** Provider conversation, process, container, attempt and writable workspace
are separate lifetimes. V12 preserves qualified conversation state and the private
workspace across handoffs, while the outgoing container/process stops and the
next execution restores that state. Keeping the live process across a mount
detach/reattach is deferred; required context reuse remains a v12 deliverable.

**CTX-2.** A reusable context is bound to the actual producer, purpose, Run/Job
line, provider/model/profile and protected context identity. Reuse must be backed
by supported provider evidence. A requested session ID or copied log is not proof
that the provider resumed the intended conversation.

**CTX-3.** Admit only one mutable use of a context. Before restoration, positively
confirm termination of the previous container and settle its use. Preserve immutable context
generations outside worker mounts; expose only the new use's private working state.
Fresh attempts retain fresh execution identities even when they reuse conversation.
Never overwrite the sole accepted context generation during a correction. Stopping
a container MUST NOT erase the sole reusable context or private workspace. A failed
or incomplete final save must remain an explicit recovery condition; do not claim
successful reuse by silently starting a fresh conversation.

**CTX-4.** Restore context only with its corresponding retained workspace/checkpoint
and actual correction handoff. Compare the expected generation, profile, principal,
source and result provenance. Unknown previous invocation, replaced resource,
missing generation or incompatible profile must refuse explicitly. Do not silently
start fresh while claiming reuse worked.

**CTX-5.** Private conversation state is protected custody, not an ordinary artifact
for reviewers or public logs. Retention uses a qualified positive inclusion contract
that excludes credentials. Do not copy an entire provider HOME or infer private
state layout from an unrelated CLI mode. Reviewers get the candidate and selected
evidence, not the producer's mutable context.

**CTX-6.** Routine in-scope review corrections proceed to implementation with the
exact verdict and candidate checkpoint; accepted delivery returns to the owner.
Concrete product/scope decisions return to the owner without fabricating acceptance.
Explicit owner sequencing can override the ordinary next route. Voluntary turn end
or partial progress does not create a new approval requirement.

**CTX-7.** Before supported compaction or context replacement, persist a concise
continuation checkpoint: accepted facts, remaining outcome, exact owned paths,
candidate/evidence, current token/runtime/claim and pending obligations. Never reset
an active context or launch a duplicate consumer to obtain more room. Ordinary
end-of-turn is not evidence of provider exhaustion.

**Best-effort session resume — owner ruling 2026-12-16 (Job 05K; relaxes CTX-2,
CTX-3 and CTX-4 for this path only).** "Best effort resume, meaning we keep the
session ID (attempts store who worked on it) then provide the session ID back. If
fails, oh well too bad but we tried." **Every stage is sticky — owner ruling
2026-12-24 (supersedes "reviews always start fresh" and the cross-worker carry of
2026-12-16).** A worker is used like a person in one continuous chat. Every template
stage resumes its own session unless the owner says otherwise, a review stage exactly
like a coder or researcher stage; a MANUAL operation with no template stage follows the
same rule by its frozen stage key. A session belongs to one worker in one stage of a
Job: a stage resumes only its OWN earlier rounds, on the same worker, never another
stage's session, and a session is never shared or copied between workers or stages.
Resume eligibility is by stage, never by kind or lane. Every attempt under a selected
provider policy records its provider session id (Claude `session_id`, Codex
`thread_id`) with its worker in a settled record. The next attempt of the same stage
(a correction, a review's next round, a retry) resumes the session of the IMMEDIATELY
preceding attempt of that stage, never an older one, in the same worker's retained
per-Job HOME, provided its failure could be undone (below). When the stage's worker
changed (owner tier nomination, reassignment), a different vendor, or a preceding
attempt with no settled session, the attempt starts fresh with that reason ("worker
changed (<from> to <to>)", before any HOME is opened). Resume is decided only on
proof: the source attempt's runtime has provably ceased while it still holds its
HOME, the HOME is locked and identity-verified, and exactly one provenance- and
content-validated transcript (no links, no aliases, opened no-follow) is found; the
decision carries its digest and the worker resumes only when its HOME holds exactly
those bytes. The resumed turn's prompt is the fresh turn's, so a resumed review is
given the new candidate or correction as the next message of its own conversation.
**The transcript proof
rule — owner rulings 2026-12-24 (supersede the earlier record-type and member-name
allowlists, which refused every real Claude and Codex transcript, so context reuse never
ran against the real CLIs, and every scan of a transcript for secrets).** A transcript
holds whatever the session saw, secrets included. Baton does not filter secrets from
transcripts: no scan of names or values could, since any encoding or field name defeats
it. The boundary is where a transcript may go: it never leaves the HOME of the worker
whose stage made it, and is resumed there in place.
The proof itself checks correctness only: (1) every
physical line is exactly one strict JSON object, within the transcript's size and line
bounds, each record nested within the nesting bound and holding at most the member bound
(every object member and array item counted once); (2) every STRING at one of the
provider's enumerated CURRENT-CONVERSATION POSITIONS names this session, and nothing else
is compared (owner ruling 2026-12-24, superseding matching by member name, which misread
Codex's `world_state` integer shell-session ids, a Claude record's `threadId` and a
forked Codex rollout's `forked_from_id` naming its parent as foreign conversations). The
positions are exactly: Claude, every record's top-level `sessionId` (each record of a
conversation is stamped with its session's id); Codex, `session_meta`'s `payload.id` (the
rollout's own thread id, the one a resume names). Every other member -- parent or fork
ids, thread ids, command or shell session ids, ids inside payloads or tool data -- is
content, whatever it is called; and (3) at least one record binds the session: holds it
at one of those positions. Unknown
record types and member names are accepted. A transcript is never edited: one that fails
the rule is not resumed, and the attempt starts fresh. When a resume was possible (same vendor, the
preceding attempt settled with a session) but its proof failed, the decision's reason
names the one failed check (`transcript unproved: <source HOME | holder cessation |
transcript location | transcript> (<why>)`), and status shows it as `WARNING: context not
resumed`, not as a routine fresh start; so is a decided resume that the worker's own
check of the decided transcript ran fresh. The proof reads provider output, so it is
tested against captured, sanitized real transcripts, used as captured and refreshed
whenever a release's worker CLI build changes.
Every physical line of a
transcript is exactly one JSON object, with nothing before or after it but its one line
feed; a blank or whitespace-only line, padding, or any other value is refused like any
malformed record by the decision's digest. The resumed
turn is sent the same inputs a fresh attempt of its stage gets (task, handoff, findings,
attachments, the candidate under review).

**Resume in place, restore on failure — owner ruling 2026-12-16 (design K, Job 05K;
supersedes the half-bound probe, the same-attempt restart and the resume over a copy
of the workspace of earlier review rounds).** One container per attempt. A resume is
an ORDINARY attempt on the Job's ordinary line, with the same mount, the same
container and the same full provider-turn bound as a fresh one; its only difference is
the provider session it is handed. Nothing of the workspace is copied, swapped or set
aside for it. A resume that is proved ends like any attempt. It is proved only when
the turn, and a response repair of it, ended with a complete, successful, non-error
provider result in the requested session, a valid response and an attribution the
worker accepted. Any other ending (refusal, wrong or missing id, timeout, launch error,
error result, failed repair, attribution the worker did not accept, a lost ledger) is a
failed resume and takes exactly these steps, each an existing owner's journalled act:

1. *The manager's abandonment record.* Once the runtime is quiescent, and before the
   worker's answer is recorded, its output frozen or anything in its workspace read,
   the manager decides from the provider-session ledger in the attempt's log room and
   journals, once, that this attempt is abandoned: "resume discarded: <reason>".
2. *The abandoned ending.* The manager declares that reason through the same owner an
   operator's declaration uses (`intake.abandon_attempt`): the generation is fenced,
   the exact runtime removed and proved absent, its roots retained unread, and the
   quiescence gate discharged. Nothing is published. There is no second family of
   evidence: the restore's proof is what it always required.
3. *The restore.* `restore_abandoned_correction` returns the line to the frozen
   checkpoint the correction was based on, validated before any write and proved clean
   afterwards. An execution of it that a dead manager or a failed reset left unfinished
   is first positively settled by its own settlement, then retried.
4. *One fresh successor.* Only behind the completed restore the episode ends
   `resume-discarded`, and the stage opens exactly ONE fresh successor attempt of the
   same correction round over the restored line, with its own container and its own full
   bound. It is decided fresh (a discarded conversation is never tried again), is not a
   correction round, does not count toward the SCH-3c no-progress streak (neither the
   discarded resume nor its successor grows it) and keeps the tier. Status and the TUI
   show two rows.

A manager that dies at any point of this replays the recorded steps to the same single
outcome. While a line cannot be restored (the resume destroyed its repository, or left
entries the reset cannot remove) the episode stays open, no successor runs over a line
that is not proved restored, every tick tries again, and status prints the owner's
exits (cancel the Run, re-run the Job) as complete commands. This is what any attempt
that damages its line costs; a resume adds nothing to it.

A resume is offered only when its failure could be undone, whatever the stage's kind
(owner ruling 2026-12-24): a writer whose line is based on a frozen checkpoint with a
current changes-requested verdict is put back by that restore; an attempt that writes no
line -- a review attached read-only to a frozen checkpoint -- has nothing to put back, so
its failed resume ends its attachment unjudged and one fresh review of the same
checkpoint follows. A first writer, a retry of one, and an owner continue after a
correction-round hold (a new phase on a checkpoint whose verdict no longer schedules a
correction) start fresh: "no reviewed checkpoint to restore the line to"; any other
attempt whose failure nothing undoes starts fresh with "a failed resume of this attempt
could not be undone". A MANUAL report takes the same decision by its frozen stage key,
but its selection authorizes exactly one episode (no retry or replacement), so it always
starts fresh as its stage's first attempt.

**Stopgap, owner ruling 2026-12-16; the reconciliation itself is Job 05T.** A resume
interrupted by a worker or manager restart has no special case. A restarted worker
never dispatches a second turn and answers the discard, "interrupted by restart". A
resumed attempt whose runtime is gone without any answer follows the existing owner
paths for its own ending, like any attempt, and the next attempt runs fresh. Every
provider invocation's start is persisted before it is dispatched, so a turn that died
unreported is shown as incomplete, never as a measured total. Two manager deaths are
ended by the restarted manager itself, because nothing else can end them (review r8,
round 9). A manager that dies after deciding a resume and before starting the attempt
leaves a host preparation no process can continue: behind proof that the attempt never
started (no runtime was ever requested) and that the manager process that was preparing
it has ended (its kernel identity, recorded before it decided, and the instance guard
only the one live manager holds), the attempt is ended "resume discarded: interrupted
by restart", its line returns untouched, and exactly one fresh successor runs. Without
that proof (the recorded manager is of another PID namespace, is still shown by the
kernel, or was never recorded) nothing is ended or taken over (owner decision A,
2026-12-17): the attempt is held, and the hold is never a dead end. Its refusal and
status carry two complete installed commands as structured exits (each command an argv,
in the shape every refusal's exits have), each naming this Run:
`job cancel J --run R` and, once that has ended, `job replace-run J --expect-run R`. A
manager that dies between a restore command's recorded launch intent and its recorded
process group leaves a child that never executed: the child waits at a gate only the
launcher opens, after the group is recorded, so the restarted manager, holding the
restoration's exclusion, settles that launch and the restore runs again.

Attribution is bound to the manager's decision and the worker's settled ledger: a claim
of `resumed` needs both. A proved resume whose attribution the HOST would reject is
discarded like any failed resume (owner ruling 2026-12-16): the host judges the turn
over the worker's envelope before the answer is recorded, journals the discard, the
line is restored and one fresh successor runs. That judgement is made once (owner
decision B, 2026-12-17): it is journalled before the answer is observed with the digest
of the evidence it read, replayed after a restart, and is both the discard decision and
the outcome recorded with the frozen result, so evidence that reads differently later
changes neither. The commit is the step: a judgement that cannot be made, journalled or
verified fails the ending before the answer is observed, nothing is read a second time,
and the next tick asks again. The record is verified against its signed operands on
every read, and a proved resume is never assessed without it; a record that is not this
manager's own act, or is of other evidence than the frozen result, is refused and never
read as an acceptance. While that ending is refused, the refusal and status carry the
same two Run-pinned commands as structured exits. The owner's answered recovery of an
attempt whose runtime is gone has no step before the observation and, only when the
journal has no judgement record at all, is judged once with its frozen result. Whether a
record exists is read apart from its value: every present record is verified, a `null`
one included, and a judgement missing after its commit is refused before the ordinary
observation. A fresh attempt's host-rejected
attribution is held as before, and so is a launched-image hold on a proved resume. An
attempt's own
lifetime is the ordinary one (one provider turn). The extra attempt is paid for by a
versioned allowance, `resume-allowance/1`, recorded beside a Run's controls when they
are admitted: each resumed attempt reserves one provider-turn bound plus cleanup on that
Run's stage and Job walls when the resume is decided, and the reservation is reconciled
exactly once at the attempt's ending (kept by a `resume-discarded` ending, whose
successor uses it; returned by any other). Controls admitted before the allowance
existed are never changed: such a Run decides every attempt fresh ("allowance frozen
before 05K").

On this path the transcript is a cache, not a protected generation: CTX-3's immutable
generation and single-use admission do not apply, and the reviewed checkpoint plus the
correction inputs remain the accepted state (CTX-4). CTX-2's evidence bar is a complete,
successful provider result in the requested session, bound in attribution to the
manager's decision; nothing else is reported as a resume. When an attempt settles, its
record keeps the worker, requested and actual session, outcome and its reason
(resultless attempts too) and per-invocation cost, time and tokens, each marked
measured, incomplete or unavailable; status, attempt detail and the TUI read only that
record. On by default for every stage's worker (owner ruling 2026-12-24); the legacy
qualified-context path is unchanged. Tier
rules (SCH-3c: no automatic escalation, owner 2026-12-17) are unchanged; only the
conversation carries.

## 10. Scheduling, parallelism and dependencies

**SCH-1.** Submission pins one normalized Run contract: objective, inputs, scope,
stage requirements, worker capabilities, limits, test expectations and terminal
policy. Same submission identity replays exactly; changed intent requires a new
explicit revision/operation. Mutable configuration must not reinterpret active Runs.

**SCH-1a. Versioned template creation (owner 2026-10-24).** Ordinary Run creation
MUST accept an explicit template selection, task, source, scope, acceptance
criteria and permitted explicit overrides. Resolve, record and show the exact
template version and resolved selection. The selection is REQUIRED, with no
default anywhere (owner 2026-12-19, 07U): every command that composes a worker
names the template it is composed for (a publication worker: the recovery
template its lane serves), and every command that creates or schedules a Run
names its template (a MANUAL Run: the template its research phases are served
under). Before any effect, a Run is refused when a selected worker's declared
outputs are not the result contract its template binds, compared for every
template (080: a worker declaring the handoff outputs serves no baseline
template, whose Runs carry no handoff context); the refusal names every such worker with its in-place rebuild
for that template, which reads the worker's record again. Nothing may reinterpret an
already submitted Run.
The reusable template defines stages/roles, dependencies and consumed results,
input/output contracts including candidate, verification evidence and review
findings, completion/correction/failure rules, and default execution/verification
limits with permitted overrides. Start with implementation followed by independent
review, not a general workflow framework. Deployment supplies workers, credentials
and capacity; these are not operator-authored per-Run manifests.
*Owner-approved 2026-12-20 (Job 084):* "not a
general workflow framework" is superseded by SCH-1c, as are templates compiled into
the build: templates are files, a team installs its own, and the built-in templates
ship as files of the same format. A template is still not a per-Run manifest: a Run
names one installed template, and deployment still supplies workers, credentials and
capacity.

The Run manager owns validation and admission of the instantiated workflow through
the existing owning APIs. The CLI requests the operation and reports its result.
Ordinary creation MUST NOT require operator-authored manifests or bespoke launch
packets, nor duplicate admission, uniqueness or recovery in a helper. Preserve
source/result provenance, independent review and the resolved limits. SCH-1,
DB-3 through DB-7, REC-7 and OBS-0/OBS-0a continue to apply. This extends SCH-1;
it does not authorize live execution, deployment or authority cutover. Decision:
[template-first creation](../../work/records/2026/10/finding-v12-development-coordination-pilot/FINDING.md#2026-10-24t003647z--template-based-job-creation-follows-accepted-retry).

*Owner rulings 2026-12-20/21 (Job 084; approved 2026-12-21):* under SCH-1c provider workers are
composed for no template: "every command that composes a worker names the template it
is composed for" applies to the deterministic publication worker only, and the
refusal of a selected worker whose declared outputs are not its template's result
contract is replaced by SCH-1c's up-front check, since outputs come from the stage.
"Every command that creates or schedules a Run names its template" stands, and no
build default template remains anywhere (SCH-1c, *No default template*).

**SCH-1b. Workflow phase names (owner 2026-12-16).** A workflow author names
each template phase. A template defines a distinct, nonblank display name per
role; two phases may use the same worker role or provider, and duplicate or
blank names, and names over 40 characters, are refused at template load
with the fix. The TUI index progress cell shows at most 12 characters of a
name, cut with "…"; the detail shows it whole. Registered versions
keep their frozen bytes (SCH-2n): their names are held beside the frozen
declarations, not inside them, and a resolution saved before names existed
remains admissible. The selected template
phase identity and display name are carried through execution and observation:
status, the Run detail, the viewer and the TUI (detail and the index progress
cell) show the template phase name
(for design-code/2: Design, Design review, Code implementation, Code review),
not the raw role, while the stage kind and stage id remain the persisted
identities and command operands, unrenamed. Retries and owner-requested reruns
keep the logical phase name and increment that phase's attempt independently.
The owner approval gate stays its own decision line, distinct from any phase
word. A Run's phase names come from the selection it retained at creation (a
retry from its lineage's original), never from today's registry, so recorded
names survive later registry changes and custom templates no longer
registered. A Run without a recorded template phase name — admitted before
phase names, or by plain submission — is reported honestly under its
role-derived label, marked as such, never relabelled.
*Owner-approved 2026-12-20 (Job 084):* under SCH-1c "the stage kind and stage
id remain the persisted identities and command operands" reads "the stage key and
stage id"; a stage's `kind` names its behaviour, and display names stay display.
Phase names are held in each template file, so names held beside frozen
declarations are no longer needed.

**SCH-1c. Templates are files; teams define their own (owner-approved 2026-12-20, Job 084).**
Owner direction 2026-12-20: Baton supports arbitrary team-defined templates and
stages and does not guess what teams need. A stage's role is the team's word; its
kind is one of the behaviours Baton implements; code branches on kind, never on a
role name.

- *File.* `baton.v12.job-template/1`: UTF-8 JSON, at most 64 KiB, duplicate keys and
  unknown members refused. Top level: `schema`, `template` (`NAME/N`: NAME a slug of
  lowercase letters, digits and single hyphens of 2–48 characters, N a positive
  integer; exact version `baton.v12.job-template.NAME/N`) and `stages` (1–8). A stage
  carries `id` (slug; the stage key, which with the Job makes the stage id and is the
  command operand; built-ins use today's kind words, so their stage ids do not move),
  `name` (SCH-1b display name), `role` (a slug the team chooses, shown and delivered
  to the worker; no behaviour depends on it and it has no reserved word), `kind` (`produce`: a worker changes files and Baton commits them
  as one candidate (FILE-4); `review`: a worker judges a candidate and returns a
  verdict), `depends_on` (stage ids), `consumes` (output names produced by a stage it
  depends on) and `produces` (the outputs the stage itself writes, `[{output,
  max_bytes}]` in Baton's order `proposal`, `findings`, `logs`, `handoff`, `response`,
  1 byte to 100 MiB, default 1 MiB); optionally `tier` (a tier of the instance's tier
  map; the stage runs exactly at it, up or down from the Job's default tier; *owner
  ruling 2026-12-22, Round 13 decision 2, supersedes "exactly": it is the stage's
  floor, see Tier per assignment*),
  `provider` (a provider id; the stage runs on a worker of that provider instead of
  the Run's default producer or reviewer worker), `approval` (`"owner"`),
  `instructions` (at most 4096 bytes,
  frozen in the Run and delivered after the Job's task on every turn of the stage;
  behaviour is never inferred from it) and `resource_limits` (§6 phase caps). Output
  names are Baton's: a produce stage writes `proposal` and optionally `handoff`, a
  review writes `findings`, `logs` and optionally `response`; a template's producers
  write `handoff` exactly when its reviews write `response`. The Run's output
  declaration is the union of its stages' outputs in Baton's order. No phase is
  special (owner 2026-12-21): no behaviour depends on a stage's id, name, role word
  or position beyond what these fields and the request's operands declare. Completion, correction and failure are derived from the kinds: completion
  is the delivery review's accepted verdict, delivering the last producer's
  `proposal`; correction reruns the producer that made the current candidate, then
  the review; failure holds. The terminal policy and the one permitted override
  (`execution_limits`) are unchanged.
- *Approval is a field, not a kind.* An approving stage would have no worker, role,
  outputs or model, and a field keeps the approval its own decision line
  (SCH-1b). SCH-2n governs every stage marked `approval: owner` (see its amendment).
- *Validation.* One validator runs on `template check FILE [--instance I]`, `template
  add`, every creation naming a template and every built-in at load. Beside SCH-1b's
  name rules and the existing graph checks it refuses, naming the fix: a malformed or
  unknown member, a duplicate id or an unknown output; a cycle, or dependencies that
  let two stages run at once; a review that does not consume `proposal` from exactly
  one producer it depends on; a last stage that is not the delivery review (the review
  of the last producer), so every other stage, including any earlier review, finishes
  before it; a producer with more than one review; more than one `approval`, or one on
  the last stage; a stage writing another kind's outputs; a `provider` that is not
  a slug; a delivery review whose `provider` equals a producer's `provider` (*owner
  ruling 2026-12-22, Round 13 decision 1, supersedes this last refusal: another
  provider is preferred and required only by the Run's `--provider-diversity
  required`, which the binding sets check up front; the file may name the same
  provider*). With an
  instance (`--instance`, `template add`, creation) it also refuses a `provider` with
  no installed adapter and applies the up-front check below.
- *Execution.* Transitions are serial and come from the frozen graph: a stage is
  eligible when the stages it depends on succeeded and, past an `approval`, the owner
  approved at the current epoch. Producers build on the Run's one line, the first
  from the Job's source commit and each later one from the line's current checkpoint.
  After an intermediate checkpoint the line admits the next producer's writer only
  when it names that frozen checkpoint, as a correction writer does today.
  The worker receives the Job's task, scope and acceptance, then the stage's id, name,
  role and frozen `instructions`, the outputs it writes and the model and level its
  assignment runs, then any approval receipt. The producer the delivery review
  consumes is the delivering one; a checkpoint of any other producer is
  intermediate: it is frozen and advances the line,
  takes no verification gate, is shown as not verified, and is never
  delivery-eligible. The task, the Job's shared input whose bytes make the Job input
  identity, is unchanged and keeps its verification command; the Job's input manifest
  declares the Run's output declaration. What differs per assignment travels in the
  attempt's assignment context, the host-published read-only document beside the task
  (today's native handoff context, now delivered on every attempt). It gains a
  `stage` member: key, name, role, kind, instructions, the outputs the stage writes,
  the tier, provider and `model@level` the assignment runs, and the checkpoint
  disposition `intermediate` or `delivering`. It is composed before launch and
  journalled under the attempt, so every recomposition and replay of that delivery
  reads the same bytes, and producer and reviewer assignments share one Job input
  identity. For an intermediate assignment Baton prepares no verifier, the
  verification context refuses to build, and the adapter skips its own check and
  returns a successful candidate with verification `not-run` (reason: intermediate
  checkpoint), which the manager accepts without gate evidence. The delivering
  producer takes managed verification and the gate apply to it as to
  an implementation today. The approval fence is checked at dispatch for every stage
  after an approval. A review judges the change since the last accepted review, or
  since the Job's source if none, so a review after unreviewed producers judges the
  complete accumulated change; independence excludes every producer of the Run.
  Correction, correction allowance, no-progress rounds, failure holds and
  cancellation are unchanged and apply to the producer the review consumed from. The
  Run is ready for integration only when every stage of the serial graph has
  succeeded and the delivery review (the last stage) has accepted; integration and
  every reader select that review even when earlier reviews exist.
- *One frozen stage lookup.* One module answers, from the Run's frozen resolution,
  whether a stage produces or reviews, its lane (from its kind, never its role), its
  tier and provider, the producer a review
  judges, the delivering stage, the delivery review, the approval after a stage and
  the next stage. Every behaviour that today tests a role or stage-kind word
  (`implementation`, `review`, `design`, `design-review`, `research`) asks this lookup;
  no other product module compares a stage or worker against such a word.
- *Identity and the Job store.* A template is `NAME/N` plus the digest of its canonical
  bytes. `template add` of an installed `NAME/N` with the same bytes is a no-op, with
  other bytes is refused naming `N+1`, and a built-in's name is refused. The creation
  request and the Run's retained resolution carry the whole file and its digest; the
  Run reads stages, names,
  instructions and rules only from them (SCH-1), and a replacement Run takes its
  predecessor's bytes unless the owner names another template. *Job store schema 20
  (Job 084 round 7, 2026-12-21; supersedes the round-6 text that stored name, role
  and kind as separate columns, waited for every reader and kept the lane
  constraints):* the stages table keeps the stage key in its existing `kind` column
  (the key it has always held, unique per Job, `stage_id(job, key)`); a stage's name,
  role and kind are not stored again but read from the frozen resolution through the
  lookup, so the schema waits for no reader. A pool worker records no lane: a worker
  that serves stages names none and serves both stage lanes, and only the
  deterministic publication worker keeps the publication lane. *Owner ruling 2026-12-22 (Job 084, Round 12: "workers can fulfil any role, sticky context matters only"):* a
  lane or role that an existing pool or install document still names on a worker that
  serves stages is read and restricts nothing: that worker serves both stage lanes too,
  and its configured lane is at most a preference among otherwise equal binding sets.
  Only an operation's lane (publication, integration, a MANUAL report) keeps meaning. An allocation keeps
  the lane of its stage, derived from the stage's kind, and refers to its worker
  without a lane, so one worker can hold a producer allocation and later a review
  allocation (still one live allocation per worker). The same bump creates 08C's
  `conclude_refusals` table (owner 2026-12-21): per attempt, each distinct conclude
  refusal message with its first and last time and its count, at most 8, written only
  when the message changes, never overwritten and kept when the conclude settles;
  status shows them. A release bumps once.
  There is no converter from schema 19 and no in-place branch: the upgrade is
  export/load (DEP-3a); this release's `job export` reads a schema-19 instance
  read-only, and after a fresh install the team loads its Jobs, installs its templates,
  rebuilds its pool and schedules explicitly.
- *Installation.* The six built-ins ship as read-only files packaged with the runtime.
  A team keeps its templates in its repository and installs each with `template add
  FILE --instance I` as an immutable file under `<instance>/config/templates/`, after
  the pool's workers are added and its tier map is set, since `template add` refuses a
  template the pool cannot run. `template check`, `template list` (with each stage the
  pool cannot run) and `template
  show` complete the family. Installing a template needs no image or worker rebuild
  and no restart.
- *Workers.* *Owner rulings 2026-12-20/21 (Job 084; approved 2026-12-21):* a worker is a provider account in an image
  (with its network, resource and workspace settings); its provider is its account's.
  It names no role, template, model or level, and any worker serves any stage of any
  template: a stage's outputs come from its assignment context and the adapter
  declares and writes exactly those; nothing is compared against a worker's
  composition. `pool add-worker` and `pool compose-worker` refuse `--role`,
  `--template`, `--model`, `--requested-model`, `--reasoning-level` and
  `--reported-identity`, naming the command without them, and the 07U per-template
  rebuild is retired. The deterministic publication worker is unchanged. Baton's
  internal operations (the MANUAL report, publication, integration) are keyed by
  their own template or operation identity. A provider is an id with an adapter:
  nothing in templates, the tier map, the picker or the checks enumerates providers,
  so a further provider (for example Gemini) needs only its adapter and its catalog
  vendor entry. `pool add-worker` and `pool check` print each worker's provider and
  account.
  *Owner ruling 2026-12-22 (Job 084, Round 12: "workers can fulfil any role, sticky context matters only"; supersedes "names no role" and the refusal of `--role`):* existing
  configurations load unchanged. A worker's configured role (an install document's
  `role`, `pool add-worker --role`, `pool compose-worker --role`) stays readable,
  is never required and restricts nothing, so `--role` is accepted rather than
  refused. The refusal of `--template`, `--model`, `--requested-model`,
  `--reasoning-level` and `--reported-identity` stands.
- *Tier map.* *Owner rulings 2026-12-20/21 (Job 084; approved 2026-12-21):* a mandatory instance setting: per provider, each tier it
  serves maps to one `model@level` and the identity the provider reports for that
  model. `pool set-tier PROVIDER TIER MODEL@LEVEL --reported-identity ID --instance I`
  sets an entry and `pool set-tier PROVIDER TIER --remove --instance I` removes one,
  with the stack stopped; the map is frozen in each pool generation, so a reservation
  reads no file, and a change mints a generation. The map is kept in the instance's
  configuration (its pool settings). No release ships a model in it; INSTALL shows a
  marked example. Any `model@level` is passed through as stated (owner 2026-12-21):
  the shipped model catalog does not gate which models may be mapped and gives at
  most a vendor or family hint; the level follows 06D's spelling, and attribution
  checks against the entry's `--reported-identity`. The map is the owner's statement
  of what that provider's accounts can run. Readiness has no start-tier rule (owner
  2026-12-21): `pool check` is NOT READY without a map, or when a stage of an
  installed template cannot be run by the pool and the map, naming the `pool
  set-tier` command.
- *Tier per assignment.* *Owner rulings 2026-12-20/21 (Job 084; approved 2026-12-21):* a Job's default tier is the owner's `--tier`,
  else the instance's start tier; a stage's `tier` overrides it up or down and the
  stage runs exactly that tier. There is no review floor, no nearest-lower fallback and
  no design-proposed tier. Each assignment freezes its tier, provider and `model@level`
  in its assignment context, and every reader (argv, attribution, commit trailers,
  status) reads that selection. A tier change never needs another worker.
  *Owner ruling 2026-12-22 (Job 084, Round 13 decision 2; supersedes "the stage runs
  exactly that tier"):* a stage's tier is a floor. Any worker at or above the stage's
  tier may serve it: a worker whose provider's tier map has an entry at the stage's
  tier or a higher one. Not yet ruled (open owner decision, 084L2): which of a
  provider's entries at or above the floor an assignment runs. Teams set tiers
  per stage in the template (in practice design 2, implementation 1, review 1 or 2),
  so a template stage's `tier` is part of the release that carries this rule. The
  Job's default tier still applies to a stage that names none, and no review floor
  over the producer's tier returns.
- *Binding and independence.* *Owner rulings 2026-12-20/21 (Job 084; approved 2026-12-21):* a stage naming `provider` runs on a worker of
  that provider; a stage without one runs on the Run's default producer worker
  (produce) or default reviewer worker (review). A Run binds one worker per kind and
  provider it uses, re-picked only when that worker is removed, held, paused or
  reassigned, and every re-pick keeps these rules. The first dispatch binds the whole
  set at once, choosing only among sets that can run every stage of the Run: each
  stage's tier has a tier-map entry for its worker's provider, no review's worker is a
  producer's worker, and the delivery review's provider differs from every producer's
  provider. SCH-3b ranks among those sets. A model change within a worker starts a
  fresh context.
  *Owner rulings 2026-12-22 (Job 084, Round 12 and Round 13 decisions 1 and 3;
  supersede the delivery review's other provider as a hard rule (O9) and any role
  restriction on a slot):* any worker may fill a producer slot or a reviewer slot. A
  binding set is feasible when each stage's tier floor is met (*Tier per assignment*),
  no review's worker shares a worker, participant or canonical principal with any
  producer of the Run (independence is judged on principals, so an alias of a
  producer never reviews it), and, only under `--provider-diversity required`, the
  delivery review's provider differs from every producer's provider (and from every
  provider that already produced in the Run). Otherwise a delivery review on another
  provider is preferred, not required. Sets rank: the slots a set keeps as bound
  first, then a delivery review off every producer's provider, then SCH-3b's
  identity distance, then a worker whose configured lane matches its slot (a
  preference only), then worker ID; a fresh reservation without a tier map keeps the
  same order (identity distance, then lane), then SCH-3a's least recently assigned. Stickiness is kept (decision 3): a Job waits for its bound
  worker while that worker is busy and never takes a fresh context instead; the
  binding is re-picked only when its worker is removed, held, paused or reassigned.
  *Owner ruling 2026-12-24 (load; refines the order above, stickiness unchanged):* a
  stage's first binding prefers, among otherwise-equal sets, the workers busy with
  fewer other Runs, then worker ID (without a tier map: fewer other Runs, then SCH-3a's
  least recently assigned, then worker ID). A worker is busy with a Run that is not
  terminal (integrated, closed, cancelled or otherwise final) and holds an unreleased
  allocation of it or binds it to a slot; one scheduler function counts it from the
  allocation and binding records. Load is a
  preference only: it never makes a worker ineligible and never moves a binding, so
  every stage, reviews included, keeps its worker afterwards. Observed on a team's
  instance: with four eligible review workers and nothing weighing load, every review
  bound the lowest worker ID and three Jobs waited for that one worker.
- *Checked up front, never mid-Run.* `template check --instance I`, `template add`,
  `pool check` (for every installed template, so a tier-map or pool change that
  strands one is reported) and creation (`job create --schedule`, `job schedule`,
  `job replace-run`) refuse when no binding set exists, naming the stage, its tier and
  the provider, and the fix (`pool set-tier` or `pool add-worker`). Stages without a
  `tier` are checked at the Job's default tier at creation and at the start tier
  elsewhere. A worker removed or paused after creation takes SCH-3c's existing
  DECISION hold, not a template refusal. Workers composed before this change are
  rebuilt with the pool at the upgrade.
  *Owner ruling 2026-12-22 (Job 084, Round 12: "workers can fulfil any role, sticky context matters only"; supersedes the rebuild sentence):* workers composed before this
  change load unchanged and are not rebuilt: their configured role restricts nothing,
  and a design adapter keeps its recorded roles while serving any stage.
- *No default template* (owner 2026-12-21). Creation, scheduling and template
  resolution take no build default. `job export` records each Job's template and
  `job load` records it on the Job, recording design-code/1 as design-code/2; an
  export entry without one is refused, naming the `template` member to add.
  *Owner ruling D5 2026-12-23 (Job 09J; amends the refusal sentence):* a CLOSED Job
  never runs again, so its entry needs no template: `job load` accepts null for it and
  records none. `job load --template T` names T, one `template list` names, for every
  OPEN Job whose entry has none (another T is refused, naming that list). Without
  `--template`, an open Job lacking one is still refused, and the refusal carries
  `--template T` as a structured exit. `job export`'s printed next step and the move
  guide show the `--template` form.
- *Status.* Every surface shows the frozen stage name keyed by stage key, counts
  attempts per stage, shows the approval on its own line and intermediate
  checkpoints as not verified, and reads the declared delivery review.
- *Built-ins.* implementation-review/1 and /2 share one graph and one baseline
  validation; /3 adds the handoff outputs and /4 the 100 MiB candidate cap.
  design-code/1 keeps its approved continuation as two explicit producer/reviewer
  pairs reusing the `implementation` and `review` roles, so one sticky implementer
  writes the design and the code; design-code/2 is the same graph with a `design`
  role. Both carry `approval: owner` on their design review. Each file is proved
  against the former tables before those are removed; design-code/1's explicit pairs
  and display names are the one intended difference.
  *Owner rulings 2026-12-20/21 (Job 084; approved 2026-12-21):* design-code/1 is retired (owner
  2026-12-21), leaving five built-ins; a loaded Job that used it continues as
  design-code/2, whose design and implementation run on the Run's default producer
  worker and whose two reviews run on its default reviewer worker. No built-in names
  a `tier` or a `provider`.
- *Out of the first version.* Parallel stages; several reviews of one producer;
  sending work back from an approval point; approval by anyone but the owner;
  outputs other than the two kinds' own; retiring installed templates; templates
  including templates; per-Job stage edits.

**Creation on a serving instance (owner 2026-11-26).** The same ordinary
creation command MUST work whether or not the instance's manager is serving.
While it serves, that manager is the instance's sole owner: the command MUST
durably record the request without taking manager ownership or performing any
creation effect, and the serving manager MUST perform it through the same owning
APIs, record the answer or the typed refusal, and serve the created Run without a
restart. By default the command waits up to 30 seconds for the answer; it MAY be
told to return once the request is recorded. A request not yet answered MUST be
reported as pending with its request identity, and repeating the same request
MUST report its status without creating a second Run or Job. Running and stopped
managers MUST honor one durable intent: a recorded request reserves its Run
identity before any creation effect, so a different request under that identity
is refused before anything is created, and the recorded request still recovers
exactly one Run and one Job with the same receipt. Every ordinary initial Run
MUST be created under its own Job, so independent Jobs never share a claim; Runs
created earlier keep the Job they recorded. JR-2 permits later replacement runs
on that same Job, with only one acting Run. Decision:
[submission while serving](../../work/records/2026/11/finding-v12-submission-while-serving/FINDING.md).

**Development role-contract admission (owner 2026-10-28).**
A versioned development template MUST bind its supported task/source and
role-specific consumed and produced result contracts, including concrete output
declarations and results required for successful stage consumption. Before fresh
creation effects, the Run manager MUST validate that contract against trusted,
versioned capabilities of the installed role adapters and the actual composed
inputs. The selected contract and capabilities MUST be retained with the Run's
resolved provenance and checked against the selected execution before dispatch.
Unsupported or changed contracts MUST refuse without silently reinterpreting
admitted Runs. Shared optional declarations MUST NOT waive role-required result
validation. This compatibility validation uses closed data and owning APIs,
without provider imports into the generic host or external callbacks inside
database transactions. Run-scoped identity and per-execution runtime identity
remain distinct; execution cessation is not result acceptance.
Decision: [selected admission contract](../../work/records/2026/10/finding-v12-workflow-fragility-assessment/findings/finding-template-adapter-admission-plan/FINDING.md).

**Ordinary creation while serving (owner 2026-10-28, W371075).**
Ordinary creation MUST work while the single instance manager serves, through
shared direct/queued admission ownership. Before new admission effects, retain
the complete owned request and its validated immutable selected contract and
configuration snapshot. Direct and queued entrypoints share eligibility, replay
and permanent retirement of pending request identities; a retired identity MUST
NOT later execute. A wait timeout does not cancel the request. Partial creation
effects recover under their original identities and selections rather than
rederiving changed defaults. Admission, configuration publication and dispatch
use a common ownership fence; while serving, configuration changes are limited
to unrelated additive Run bindings that preserve existing selections. HOST-8's
single-manager exclusion and the role-contract checks above remain required.
This development targets fresh supported schemas, with no migration or
backward-compatibility work; replay and identity safety within the supported
schema remain mandatory. Decision: [joined startup ruling](../../work/records/2026/10/finding-v12-workflow-fragility-assessment/findings/finding-routine-startup-prerequisites-plan/FINDING.md).

**SCH-2.** Persistent scheduling advances eligible stages without a human manually
driving each ordinary handoff. Admission reserves real principal capacity and checks
stage gates atomically. Capacity uncertainty remains occupied; liveness timeout
alone cannot release it. Unrelated healthy Runs remain observable and can progress
when one Run is held.

**SCH-2m. Owner-paced MANUAL Runs (owner 2026-11-25).** The operator may opt a Run into MANUAL advancement. Each named phase needs its own durable explicit selection before admission. Only ready phases may be selected. Concurrent independent selections are permitted within existing capacity and isolation boundaries. A new selection cannot arise from predecessor completion or manager restart. The Run wall budget counts the union of intervals beginning at selection, including capacity waits. End each interval at the attempt’s verifiable frozen-result time when available, otherwise at settlement. An authenticated owner can finish a held phase by Run and phase name with success or failure. Preserve the worker evidence and record the authenticated identity on the final decision. After final disposition and confirmation that the same attempt’s runtime stopped, return its worker capacity automatically while retaining the evidence and decision. Replay an exact retry and refuse a conflicting decision. On explicit closure show MANUAL · CLOSED with counts of completed, failed and never-selected phases. Intervals with no outstanding selection cost zero. Restart preserves charged time, active selections and attempt identity. Provider, phase and verification limits still apply. Publish mode and open/closed state beside the Run headline. Display each phase's actual progress, dependencies and retained results. An open idle Run remains on the operator's to-do list, including when all planned phases have finished. Permit further scoped assignments and require explicit owner closure. Routine idle waiting does not require an owner decision item. The first MANUAL assignment contract is report-only research over pinned, scoped inputs. Completion retains the findings and attempt evidence. Closing a Run settles no outstanding selection and preserves unselected phases as unrun. See the [owner ruling](../../work/records/2026/11/finding-v12-owner-paced-manual-jobs/FINDING.md).

*Owner ruling 2026-12-24:* a MANUAL research phase runs the tier map's entry for its worker's provider at the Job's tier: the owner's `--tier` when one is recorded, else the instance's start tier, the same default every template stage naming no tier of its own runs. The reservation journals that selection and the assignment context delivers it (an `operation` member: tier, provider, model, level and reported identity). *Owner rule 2026-12-24 (no special roles for stages):* the operation is delivered, journalled and attributed by exactly the functions a template stage uses, the one selection projection, the one delivery journal and the one attribution reader, differing only by its frozen key; the worker reads the member exactly as a stage's. When the map has no entry for that provider and tier, the reservation is refused with the `pool set-tier` remedy. A pool with no tier map runs the worker's own selection, as for every stage. *Owner ruling 2026-12-24:* a template stage, an operation or an addressed answer review whose worker's provider has no tier-map entry at its tier is refused at its reservation, before anything is reserved, with one structured refusal whose exits are the stack's stop, that provider's own setter `pool set-tier PROVIDER TIER <model>@<level> --reported-identity <identity> --instance I` (the model, level and identity left for the owner to fill; the map changes only with the stack stopped), and the start.

**SCH-2h. Host phases in MANUAL Runs (owner 2026-12-14).** Work done on the host by the owner or host agents, outside any worker, is a MANUAL Run in Baton so that Baton state alone shows what was done, where its evidence is and what is next after any restart or host loss. A MANUAL Run may carry phases of kind `host` beside `research`. A host phase is free-form: implementation, coding, research, review, integration or any other activity, in any order the owner chooses; no implementation→review→integration progression is imposed. Starting a host phase dispatches no worker and reserves no capacity; it records the authenticated actor, the phase statement and the start time. Notes and findings may be appended to the phase while it is open. Finishing records the authenticated actor, an explicit outcome, one or more evidence locators (paths, commits, digests) and a note; an exact retry replays and a conflicting finish is refused. Host phases are charged to no worker or provider limit. A MANUAL Run may be created for an existing captured Work without any automatic dispatch window. Status, monitor and TUI show each host phase with its state, actor, outcome, evidence locators and latest note. The existing research contract of SCH-2m is unchanged. A host Run ends with its Job: closing or archiving the Job finishes any open host phase `superseded` and closes the host Run (OBS-J2a, owner ruling 2026-12-16).

**Ordinary Run manual takeover (owner selection 2026-11-30).** The authenticated
owner may take manual control of an ordinary Run on the same UUID and Job,
including an ended failed Run. Acknowledgment durably fences automatic phase
admission across dispatch races and manager restart. Identify attempts whose
admission has already started and allow those exact attempts to finish. Each
later phase requires an explicit owner selection, with optional instructions.
Preserve phase outcomes, evidence, independent review requirements and receipts;
takeover neither supplies acceptance nor rewrites the original failure. Show the
control mode on reads. Takeover alone does not close the Run. The separately
selected early-closure Job depends on takeover and provides explicit closure
with an owner comment. Existing ordinary execution limits and safety gates still
apply; takeover does not convert the Run into a research-only MANUAL container.

**MANUAL phase direction (owner 2026-12-05).** This work takes priority now;
waiting for the nine-worker pool is superseded. An authenticated owner MUST be
able to give one reason/message, exact retained candidate and externally obtained
verification evidence, and select the next declared phase and eligible provider
on the same Run. A held verification-failed implementation may advance directly
to substantive independent review without another implementation or analyst turn.
The manager validates attempt, base/head, retained bytes, command, evidence digest,
producer attribution, settled runtime and writer exclusion before admitting review.
External evidence is explicitly owner-supplied, never adapter-observed verification
or independent acceptance. Preserve its supplier, original failure and candidate,
owner reason, and all prior receipts. A prepared correction remains attributed input;
it never silently changes the candidate covered by verification. Exact operation
replay returns the original result; stale or conflicting inputs refuse actionably.
Provider selection cannot waive role eligibility, immutable profiles, principal
separation or review independence. Normal Docker execution and custody apply.
An open Run under manual control has MANUAL as its headline, with failed phases
still visible. Owner closure is distinct from successful integration. This extends
ART-8 and REC-8 for explicit owner adoption; automatic recovery remains unchanged.
Decision record: [manual direction](../../work/records/2026/12/finding-v12-manual-phase-direction).

**Ordinary Run owner closure (owner selection 2026-12-01).** Early closure
requires an explicit existing manual takeover; direct closure of an automatic
Run refuses without effects. The authenticated owner may close the same Run UUID
and Job with a nonblank comment once execution and runtime cleanup have ended,
including failed implementation with review never started. Persist the exact
comment, owner and timestamp separately from original outcomes and receipts.
Exact replay returns that receipt; conflicting reuse refuses. Closure fences
future dispatch and owner phase starts across restart and scheduling races.
Show closure alongside execution history and make it eligible for the separate
archive/restore visibility actions. Existing MANUAL Runs retain their lifecycle.

**SCH-2n. Owner approval of a reviewed design.** Select the design-to-code workflow by frozen template version at Run creation. It carries design, independent design review, owner approval, code implementation and independent code review with correction. Existing ordinary template versions retain their bytes and outcomes. Only an opted-in Run with a matching accepted design verdict shows “Awaiting design approval” and the reviewed revision.

*Owner-approved 2026-12-20 (Job 084):* under SCH-1c these rules govern every stage a template marks `approval: owner`, and the Run shows “Awaiting owner approval: NAME”. Commands: `run approval R` writes the approval document and `run approve R --document FILE` approves it; `run design-proposal` and `run approve-design` are refused naming them. <!-- historical --> The approval may follow a producer, with no verdict: it then binds the Run and its Job, the stage key, the exact producer checkpoint (id, head and tree), the next assignment (stage key, role, tier, provider and `model@level`, work scope, test scope and verification; owner rulings 2026-12-20/21, proposed, replacing the worker template), the owner, the ID and content digest of each active ruling, and the epoch. After a review it binds the same plus that review's exact accepted verdict ID. Decision identity (Run and epoch), exact replay, refusal of conflicting content and of a stale epoch, checkpoint or ruling, epoch invalidation by recorded replacement chains, the single-transaction receipt and continuation, and exactly one launch of the next stage after restart apply unchanged to both. The next stage's worker receives the receipt.

Through v12, show the proposed implementation assignment and accept approval from the authenticated owner. Bind the Run and its Job, design checkpoint, head and tree, exact accepted independent verdict ID for that design, owner identity, implementation work scope, test scope and verification, and the ID and content digest of each active owner ruling. Commit the receipt and one pending continuation together in a single Run Store transaction. The decision identity is the Run and the continuation’s approval epoch, which starts at zero. The rest of the binding is the decision’s content. Only an authenticated owner request reaches the lookup, which runs in this order. An existing decision under that identity with identical content returns its original receipt and leaves launch eligibility unchanged, even after its epoch is superseded. Different content under an existing identity refuses and names the recorded decision. With no decision recorded under that identity, a stale or unknown epoch refuses. Otherwise refuse a stale design revision, a foreign or unaccepted verdict, or a ruling digest that is no longer current; else commit, rechecking the epoch inside the transaction. No refusal changes a receipt, the epoch or eligibility.

Deliver the approved design bytes, scope, verification and frozen ruling snapshot to the code worker. New rulings arrive through the inbox. Before launch, invalidation follows the recorded replacement chain from each ruling message bound by the latest approval. The chain is that message, the message recorded as replacing it, the message replacing that one, and so on. Each recorded replacement or withdrawal event on a chain advances the epoch once and holds dispatch until a fresh owner approval at the new epoch binds the current snapshot. Identify an event by its recorded replacement or withdrawal message, not its text. Replaying or redelivering an event, including after restart, returns the recorded hold without advancing the epoch again. A ruling outside every chain is a new ruling delivered through the inbox. It does not advance the epoch, even if its text matches a bound ruling. For example, R0 binds message A0, B1 replaces A0, and A2 restores A0’s text by replacing B1. Each replacement advances the epoch once, leaving it at 2. A delayed approval for epoch 1 is refused at epoch 2. Replaying R0 returns R0 and keeps dispatch held. Only a fresh approval at epoch 2 binding A2 makes the continuation eligible. Launch authorization requires a committed approval at the current epoch whose bound rulings are all current. Retain every receipt and the same continuation. Replaying an earlier receipt cannot reinstate a superseded approval. After restart between approval commit and dispatch, the eligible continuation launches exactly one implementation attempt on the original Run and Job. Preserve the design verdict while the code candidate receives its own independent review. The owner retains integration authority. See the [owner ruling and acceptance case](../../work/records/2026/11/finding-v12-approved-design-continuation/FINDING.md).

Owner amendment 2026-12-05 (finding-v12-manual-phase-direction): a native
reviewer response MUST support up to and including 65,536 UTF-8 bytes PER FIELD
for both `body` (the answer) and `rationale`, simultaneously. The emitting
adapter, manager validation, durable persistence/replay and continuation delivery
MUST preserve both fields intact. Bounds apply to decoded UTF-8 text, not character
counts or JSON escaping. Response instructions and field refusals MUST name the
field and the inclusive 65,536-byte limit. Response transport envelopes MUST allow
JSON escaping and metadata overhead for both fields together; unrelated request,
evidence, escalation, attachment and other outcome limits remain unchanged.

**SCH-2a. Native handoffs and discovery (owner 2026-11-20).** Configurable routing and ownership transitions are system-enforced; agents choose permitted destinations. Routine implementation, review and correction handoffs MUST NOT require a human courier or mandatory coordinator-agent intermediary. Durable Job/Run messages carry decisions, questions and candidate/evidence references; a message alone does not transfer execution ownership. Clarification requests, submission for review and requests for correction are distinct transitions. A clarification answer does not itself approve code or silently revise the specification.

The first discovery slice permits an implementer to yield a retained candidate and continuation with a finding needing disposition, distinct from completion or failure. An authorized reviewer classifies it: continue within scope; record/link nonblocking Job and resume; record/link a blocking prerequisite and hold; or request an authorized design decision. Blocking disposition MUST coherently record the prerequisite relationship and dependency gate so the affected execution waits without losing its continuation. Only the required satisfying accepted outcome makes it eligible to resume; rejection or cancellation cannot silently satisfy that gate. Containment alone is not a dependency. Filing Job does not launch a Run. Retries/restarts preserve attribution, messages, dispositions and ownership without duplicate Job or effects. Existing cessation, admission, accepted-base and human integration requirements remain. Worker discovery initially returns through the worker/host protocol, not direct host-store access. See [owner decision](../../work/records/2026/11/finding-v12-native-agent-handoffs-discovery/FINDING.md).

Owner clarification: ordinary pipeline transitions and design-resolvable questions MUST proceed without human relay or renewed confirmation. The responsible agent resolves them within accepted design and delegated authority. Escalate to the human only a concrete decision that those sources do not determine, or an explicitly reserved owner action, with evidence, options and a recommendation. Status remains observable without demanding acknowledgment. This does not transfer human Git ownership or expand selected execution authority.

**SCH-3.** The intended useful parallel configuration supports at least two coder
and two independent reviewer lanes. Smaller pools are valid configurations but
do not prove that target. Contention on one resource serializes that resource;
independent Runs may share an immutable base and run concurrently.
*Owner ruling 2026-12-22 (Job 084, Round 12: "workers can fulfil any role, sticky context matters only"):* the lanes above count capacity, not roles: any worker serves
either kind of stage. Because a Job waits for its sticky bound worker, a team adds
workers per account (several may share one subscription) so that sticky waits stay
short; the subscription and the host set the ceilings.

Owner selection, 2026-12-02 UTC. The Baton-v12 project pool target is nine distinct workers. Each of the codex-default, codex-pushcoin and Claude subscriptions backs one designer, one implementer and one reviewer per project. Design phases select from designers. Each worker has its own ID, context and serial execution capacity. Independent workers may execute concurrently on the same subscription. Smaller configured pools remain supported. [Decision record](../../work/records/2026/12/finding-v12-nine-project-workers-79800f5a/FINDING.md).

Owner-approved nine-worker workflow, 2026-12-03 (reviewed design at
`48abfea211309f18f67f053820ae671f371c1161`). `design-code/2` MUST declare
separate design, design-review, implementation and code-review stages. Their
assignment roles are design, review, implementation and review respectively.
One independent sticky reviewer serves both phases; corrections retain the
relevant producer and that reviewer. `design-code/1` remains the legacy workflow
with one implementation assignment producing both design and code. New design
Runs without eligible designers wait or report missing eligibility, never fall
back to implementation workers.
*Owner-approved 2026-12-20 (Job 084):* under SCH-1c both workflows are files.
design-code/2's stages are design (role design), design-review (role review,
`approval: owner`), implementation (role implementation) and review (role review).
design-code/1 has the same four stages with the design stage on the implementation
role, which keeps one sticky implementer for design and code. The shared review role
keeps one sticky reviewer, and the fixed independence pairs become SCH-1c's rule
(every producer of the Run is excluded).
*Owner rulings 2026-12-20/21 (Job 084; approved 2026-12-21):* design-code/1 is retired and roles choose
no worker (SCH-1c, *Built-ins* and *Binding and independence*).
*Owner ruling 2026-12-22 (Job 084, Round 12: "workers can fulfil any role, sticky context matters only"; explicitly supersedes "Design phases select from designers" in the
2026-12-02 selection and "New design Runs without eligible designers wait or report
missing eligibility, never fall back to implementation workers" above):* any worker
may serve a design stage. A design Run waits only for its bound worker, or when no
worker meets the stage's independence, required diversity, tier floor and pins, and
then it reports that as a DECISION. The nine-worker pool remains a valid
configuration whose configured roles restrict nothing.

Each worker MUST have a distinct canonical principal, private writable home,
execution checkout and provider context. Context identity includes Authority,
Run and exact worker; neither a subscription nor a phase transition permits
sibling context inheritance. Review independence excludes every design, code
and publication-recovery producer. Rank review diversity against the candidate
being reviewed. With required diversity, code assignment MUST exclude the
sticky reviewer's provider and wait if none qualifies. With preferred diversity,
the existing reviewer remains assigned even if the code producer uses the same
provider. Two Codex subscriptions never constitute provider diversity. Preserve
accepted design verdicts, exact approved bytes, scopes, verification, rulings,
epoch invalidation and exactly-once continuation across the phase boundary.

**SCH-3a. First assignment and continuity (owner 2026-11-30).** Assignment stickiness is per Run. JR-4 governs fresh selection on a replacement Run and carries forward review history and independence obligations. At first assignment for a Run role, consider available project workers satisfying the Run’s allowed profiles and all hard independence requirements. For review, prefer a provider different from the implementer’s. Distinct subscriptions to the same provider count as one provider for this comparison. If only same-provider reviewers are available, select one when the Run permits it. A hard cross-provider requirement waits for a qualifying reviewer. Within the highest eligible rank, select the worker least recently given a new assignment, considering never-assigned workers first. Break an exact tie by ascending stable worker ID. Continuing an existing assignment does not count as a new assignment.
*Owner ruling 2026-12-22 (Job 084, Round 12: "workers can fulfil any role, sticky context matters only"):* a "Run role" here is a binding slot (SCH-1c); every worker is a candidate for every slot, and "the Run's allowed profiles" are explicit pins, never a role lane. A cross-provider review is required only under `--provider-diversity required`.

**SCH-3b. Ranking by worker identity (owner 2026-12-16; refines the provider comparison in SCH-3a).** Every worker profile declares an identity: vendor, model family and model. Account and worker ID come from the pool. The model is the model at its reasoning level, `model@level` (owner 2026-12-16, Job 05Q): the same model at two levels is two identities that differ in model. Each attempt records that identity as configured; a provider-reported actual model is recorded when available, and otherwise the attempt is labelled unconfirmed. Until its result is assessed it is pending instead, saying why: the provider has not started, the report is read when the Run hands in its result, or the handed-in result awaits assessment; a Run that ended without handing in a result is unconfirmed (Job 08A, PushCoin D50, 2026-12-21). For a fresh review assignment, rank each eligible reviewer by its first identity attribute that differs from the reviewed candidate's author, in this order: vendor, then family, then model, then account, then worker. A reviewer differing in vendor outranks one differing only in family, and so on, so the picker mixes identities as far as the pool allows. Within a rank, SCH-3a's least-recently-assigned rule and stable tie-break apply. Hard rules are unchanged: author exclusion, exact profile eligibility, context separation, and a required cross-provider review (`--provider-diversity required` is a floor at the vendor level). A same-vendor pairing is a lower rank, not forbidden, unless such a floor applies. Stickiness for context reuse is unchanged; ranking applies only to a fresh choice. Later work, not part of this rule: a configurable floor and rank, a deliberate exploration share and a pairings report judged by escaped defects (FINDING review-pairing, Job 05C).

**SCH-3c. Cost tier (owner 2026-12-16: "a simple gradient and see how it works"; no automatic escalation, owner 2026-12-17).** Every worker profile has a cost tier taken from a model catalog: a versioned data file mapping each model at a reasoning level (`model@level`, Job 05Q) to a tier. Adding a model or a tier is a data change, not a code change. Price sets the initial order only, as the quality gauge until measured evidence exists (owner 2026-12-16). The owner may place any model at any tier by editing the catalog, e.g. a cheap model that proves best at a task. Room is reserved for fit (owner 2026-12-16): a catalog entry may carry an optional `fitted_for` list of task kinds the model suits, and a Job may carry an optional `fit` naming its kind. Both are empty today and have no effect. When fit is defined later, the picker applies, in order: hard rules, then fit, then tier, then SCH-3b identity rank. A strong fit can select a model regardless of tier. The fields exist now so that adding fit later changes data and the picker, not the catalog or Job schema. A Job's creator names its kind at creation (`job create … --fit <name>`), and `job revise` may change it while the Job is parked. A design phase may propose a kind, as it proposes a tier. A name is a short slug. While the catalog declares no kinds, any slug is accepted and recorded. Once kinds are declared, an unknown name is refused, and the refusal lists the declared kinds. The Job detail shows the kind. Initial catalog (owner 2026-12-16, Job 05Q; catalog version 2): three tiers, and a tier follows the ACTUAL reasoning level a worker runs at ("it's strong because it runs at high"). 1 everyday, the start tier (Claude Sonnet at any level; Claude Opus at low or medium; GPT-6.x Astra at low, medium or high; GPT-6.x Sol and Terra at any of their levels); 2 strong (Claude Fable at low, medium or high; Opus at high or xhigh; Astra at xhigh); 3 hard (Fable at xhigh or max; Opus at max; Astra at max or ultra). "Default" is never a placement: every worker names its level (Job 06D, owner 2026-12-18), and the pair it names is what is placed, so Opus at medium is tier 1 and Opus at high tier 2 whatever its version; no two rules overlap. Haiku and Luna are not placed: they are untiered and never chosen unless an instance overlay places them. Tier numbers are non-negative ordered integers with no fixed maximum: an overlay may add tiers above 3. Tier 0 is reserved: the release places nothing there, an overlay may define it, and it is used only when explicitly asked (a Job's `--tier 0`, a design-proposed tier 0, or an instance `start_tier` of 0), never as the nearest lower tier of a Run that asked for another. A model missing from the catalog is refused when a worker is added, with the fix of adding it to the catalog. A tier reflects both token cost and latency. With subscription logins, cost means plan quota, not dollars. A Job carries a starting tier, from 0 up to the highest tier the instance's catalog places. The design phase records it with a one-line reason; a Job without a design phase gets it from its creator. The default is the instance's start tier (owner 2026-12-16, Job 05Q): the catalog's `start_tier`, the everyday tier, which is tier 1 in the release catalog; an instance's catalog overlay may set its own `start_tier`, which must be a tier the merged catalog places. A Run starts there and stays there: no rule moves a Run's tier automatically (owner 2026-12-17: "tier-1 everywhere ... tiers 2+ are per nomination, not automatic ever"). A higher tier is the owner's nomination: `job revise J --tier N` while the Job is parked, or `job replace-run J --tier N` for a Run that has ended. A tier below the Run's start is used only when asked: by the Job (an owner `--tier` or a design-proposed tier) or by the instance (a lower overlay `start_tier`). An owner override always wins. The owner can retry a Job at a chosen tier in one command (`job replace-run J --tier N`), and a later attempt can be re-tiered without new history being rewritten. The Job index shows a TIER column, so the owner sees and steers it at a glance: only the Job's tier number, since tiers are per Job and its phases may run different workers; the Job detail lists, per phase (implementation, review, ...), the worker that served it: provider and `model@level` (owner 2026-12-20, Job 083, superseding the start→current tier and implementation `model@level` cell).
- **Implementation:** a fresh implementation attempt uses workers of the Run's current tier. If none of that tier exists in the pool, it uses, only when the Job asked for its tier, the nearest lower one; it never uses a higher tier (owner 2026-12-17: tiers above the Run's run only by the owner's nomination). When no worker is at the Run's tier (and no lower one was asked for), the Run holds DECISION with the cause and SEPARATE exits, never one chained action (review r2): add a worker at that tier (`pool add-worker`; no command is printed, since the model, level, account and worker id are the owner's choice); or, when a higher tier is placed, nominate it with the two complete installed commands, run in order, that cancel this Run (`job cancel J --run R`) and re-run the Job at it (`job replace-run J --expect-run R --tier N`), else cancel it; or set `start_tier` in the instance's overlay to a tier present and run `pool refresh`. A Run's authorized tier comes only from the owner's `--tier`, the approved design's tier or the start tier: an automatic `escalation` record journalled by an earlier build is history, shown in the Run's tier history and never read as its tier (plan, reservation, recovery, status and nomination; review r3). A role binding to a worker above the Run's tier (inherited from an earlier build) is revalidated on every reservation and by recovery: it is dropped and the role is re-picked at the Run's tier, or the Run waits; `run reassign-worker` refuses such a target. An untiered worker (the catalog knows its model but places its `model@level` nowhere) and an unknown one (the catalog does not know its model) are excluded: neither is ever picked for a fresh or tiered Run, a bound worker that lost its tier is re-picked, and when no eligible worker has a tier while at least one runs a model the catalog knows, the Run shows DECISION naming the overlay entries that place those pairs, the unknown workers, and the `pool refresh` command (one unknown worker never lets such a Run through untiered). A tier-0 worker is a candidate only for a Run whose own tier is 0. Two cases stay untiered and silent, with no tier choice at all: a pool generation activated before 05Q (it froze no catalog) and a Run that reserved a worker before 05C. A third is decided per eligible phase and made visible (review r3): a phase (design, implementation or review) none of whose eligible workers runs a catalogued model has nothing to tier by, so tier selection is not applied to that attempt; the attempt journals `attempt.untiered` (apart from a legacy Run, which has no record), and status and the Job detail say "untiered: tier selection not applied" with the commands that end it (`pool check`, the overlay file, `pool refresh`); the TIER cell of a Run with no tier says `untiered`. Such a Run is not legacy: every later phase decides again for its own eligible workers, so once a catalogued worker is eligible the phase is a fresh tier choice at the instance's start tier (a review of an untiered attempt uses reviewers at or above the start tier) and never takes an untiered worker such as Haiku or an unasked tier 0. An attempt that enters tiering after an untiered attempt of its phase is a fresh selection whatever its role is bound to (review r4): the worker bound while nothing could be tiered is not sticky, so one the overlay has since placed below the Run's tier does not keep the role. Untiered attempts stay visible when other phases or attempts of the Run recorded tiers: the status keeps them beside the tier (`untiered_attempts`, phases, workers and the fix), and each such attempt's detail says tier selection was not applied. Recovery follows the same rule: the reassignment a held worker's recovery names, and `run reassign-worker` itself, take only a worker the next reservation would keep (tiered, not the reserved tier 0 unless the Run's tier is 0, and for a review at or above its floor; when that reservation re-tiers -- a restart on a new catalog version, a design tier, entering tiering -- only a worker of the tier it will choose, review r4); another target is refused before it is bound.
- **No-progress rounds (owner 2026-12-17, superseding the 2026-12-16 escalation rule):** a correction round counts as no progress when its changes-requested findings repeat the previous round's or its attempt fails without a candidate. The count includes the round whose repeated verdict the correction-round allowance holds the Run on. Tiers are compared on one catalog scale: a Run whose tier was recorded under another catalog version is compared as the start tier it restarts at. The count is shown in the Run's status (`cost_tier.no_progress_rounds`), in `job status J` (`cost_tier`, per current Run) and in the Job detail and, when a higher tier is placed, with the owner's nomination (`nominated_tier`, and `nominate`: structured exits whose commands are complete installed command lines, `job cancel J --run R` then `job replace-run J --expect-run R --tier N`, from the same builder as the credential hold's exits, each printed verbatim and never cut). Nothing moves the tier: an unchanged candidate takes Job 054's hold, and the correction-round allowance and hold apply unchanged at every tier.
- **Review:** a fresh review assignment uses a reviewer whose tier is at least the tier of the attempt being reviewed; SCH-3b ranks within that set. An untiered or unknown reviewer meets no floor and is never picked for a tiered Run (05Q). When the reviewed attempt's tier was recorded under another catalog version (or it has none), the two are never compared: the review's floor is the instance's start tier, so an untiered, unknown or unasked tier-0 reviewer is not picked for it either.
- **Recording:** each attempt records its tier and why it was chosen (start, design or owner), and the Job records its starting and final tier.

Tiers never override hard rules or the SCH-3b floor, and stickiness for context reuse is unchanged. Re-tiering to a new worker starts a fresh context, except that a same-vendor worker change tries the best-effort session resume of §9 (owner 2026-12-16, Job 05K).

*Owner rulings 2026-12-20/21 (Job 084; approved 2026-12-21):* for every template stage, which from
14.3 is every Run's stage:
1. "A worker is a model at a reasoning level" (06D) becomes "an assignment runs a
   model at a reasoning level", taken from the instance's tier map (SCH-1c).
   `pool add-worker`'s `--model`, `--reasoning-level` and `--reported-identity` and
   `pool compose-worker`'s `--requested-model`, `--reasoning-level` and
   `--reported-identity` are removed, superseding the 06D bullet's flag requirements
   and clarification 1's `--model` requirement. Every rule here or in SCH-3b about a
   worker's model, level, identity or tier reads as the assignment's.
2. The Job's default tier is the owner's `--tier`, else the start tier, and a stage's
   own `tier` overrides it up or down. The review floor (05C), the nearest-lower
   fallback and the design-proposed tier (clarification 8) are retired.
3. The tiers are those the frozen tier map names. The catalog's tier placements
   (`models[].tier`) are no longer read; the catalog keeps model identity, vendor,
   family and level evidence as hints and gates no tier-map entry: a mapped
   `model@level` runs as stated and its attribution is checked against the entry's
   reported identity (owner 2026-12-21). The start-tier readiness rule (clarification
   9) is retired: `pool check` asks only whether every installed template's stages
   can be run by the pool and the tier map (owner 2026-12-21). A map change takes the
   same refresh validation and dispatch hold as a tier-list change today.
4. Untiered and unknown workers no longer exist, since workers name no model. "No
   worker at the Run's tier" becomes "no binding set for the Run" (SCH-1c), with the
   same DECISION hold and exits.
Unchanged: level spelling, verbatim passing, no default, not confirmed by the
provider; non-negative tier numbers, with tier 0 used only when asked; owner
nominations (`job revise`, `job replace-run --tier`); no-progress rounds; every
record.

**SCH-3c reasoning levels and the start tier (owner 2026-12-16, Job 05Q).**
- **A worker is a model at a reasoning level, and names both (owner ruling 2026-12-18, Job 06D; supersedes the optional level and the provider-default level of 05Q).** Every provider worker carries BOTH a model and a reasoning level; there is no default anywhere. `pool add-worker` (`--model`, `--reasoning-level`) and `pool compose-worker` (`--requested-model`, `--reasoning-level`) refuse a worker of any role but publication that lacks either. The one check (`next_run_bindings.provider_choice`) runs where the installed pool's composer builds a worker's runtime identities (`deployment_identities`, for `pool compose-worker` and `pool add-worker`), and on a precomposed `--worker FILE` and in `pool check`, so no path creates a worker without both; a level is one token of lowercase letters and digits in words joined by single hyphens, so the argv, every display and the `Model-Level` trailer carry it byte for byte. Every template a refusal prints comes from one builder: the owner's own command, in the owner's flag spelling, with each missing flag (`<model>`, `<level>`) inserted before any `--`; a precomposed document lacking either is refused with the one recomposition template (`pool compose-worker` generated from the flags that command requires and the operands the document records, a placeholder for each value it does not record), and `--reasoning-level` with `--worker FILE` is refused (recompose it). The deterministic publication worker has no provider and is exempt. The provider selection carries the level as `reasoning_level`, and Baton passes the model and the level verbatim on every fresh and resumed start: Codex `-c model_reasoning_effort="LEVEL"`, Claude `--effort LEVEL`, after the model argument. Baton does not validate a level against its catalog: the provider CLI is the authority, and a CLI refusal at start is reported as is. The level lives only in the selection, and every reader (argv, status, the TUI, `pool check`, tier, the commit trailers `Model` and `Model-Level`) reads it and nothing else: `model@level` as passed, and a worker naming none reads as `model@unknown`, untiered, `Model-Level: unknown`, everywhere. A level is what Baton requested: no provider confirms the level it served, so attempt detail says "not confirmed by the provider". Every worker but publication that names no level (with a selection or without one, any role) is NOT READY in `pool check`, with the one recomposition template naming `--reasoning-level <level>`; nothing is stopped or rewritten.
- **Level facts in the release catalog.** The release catalog's `levels` list (per provider and model pattern; an overlay may not carry `levels`) is retained provider evidence only: nothing validates, shows or tiers a worker by it (06D). Every refusal prints the complete command to run, operands quoted, or a template naming the words to replace. The vendor of the entries naming the worker's model and pair is validated when a worker is composed, added, checked (`pool check`, with `--instance` or `--inputs`), activated and selected for a Job, never by calling a provider.
- **A tier belongs to the pair, follows the actual level, and is never derived.** An entry `MODEL-GLOB@LEVEL-GLOB` places the pairs both globs match at its tier; an entry without `@` places the model at every level (also a level the release does not know); an entry with `"tier": null` gives a model its identity and no tier. The catalog never keys on "default": the pair looked up is the named level (a worker naming no level is `model@unknown` and placed by no entry), and a pattern `MODEL@default` is refused on load, naming the level pattern or the bare model to write instead. Tiers are never computed from a level's rank or a model's version, since an older model at its highest level may match a newer one at medium; overlay entries may therefore interleave across models (e.g. `gpt-6-astra@max` at the tier of `gpt-6.3-astra@medium`). A pair no entry places is untiered: it is accepted, never picked by tier, and `pool add-worker` and `pool check` print the overlay entry that places it and the `pool refresh` that applies it; a pool whose implementation workers include a catalogued model but no tiered one is not ready to schedule, and `pool check` prints the entries to add.
- **The start tier.** The catalog's `start_tier` (release: 1, the everyday tier) or the instance overlay's own is where a Run starts when its Job names no tier. The effective start tier, declared by the overlay or inherited from the release, must be a tier the merged catalog places, else the catalog read is refused naming the file to correct (an overlay that re-places every pair of the release's start tier must name its own); nothing clamps or substitutes it. A lower tier is used only when a Job asks or the start tier is set lower, and the reserved tier 0 only when it is the tier asked for. The catalog version, start tier, placed tiers and the instance's selector and overlay paths are frozen in each pool generation (`catalog`), so a reservation reads no catalog file; `pool check` reports a pool with no implementation worker at the start tier as not ready. The Run's status carries the start tier and the `model@level` its latest implementation attempt ran, and each phase's worker identity names its provider; the index's TIER cell shows the Job's current tier number only, and the Job detail names each phase's provider and `model@level` (Job 083).
- **Tiers recorded under an older catalog.** The tier numbers of an earlier release's catalog (version 1: 1 cheap and fast .. 4 premium) mean something else on version 2. Every Run and attempt tier record carries `catalog_version`; a record without one is version 1. Status, attempt detail and history show a tier of another version as `N (catalog vV)` (the TIER cell shows the number alone, Job 083); current-version tiers are shown with their names (1 everyday, 2 strong, 3 hard). A Run whose latest tier record is of another version restarts at the start tier of the current catalog on its next fresh implementation attempt (recorded as a start). Tiers of two versions are never compared (review r2): an owner `--tier` and a design-proposed tier are recorded with the catalog version they were named under and one of another version is an obsolete override, ignored; review-round records carry the version too, so a no-progress count and the review floor only ever use records of the current version (a version-1 attempt's review floor is the current start tier). An owner `--tier` is validated and recorded against one scale, read before the command changes the Job: the instance's catalog, which an active pool generation normally froze exactly. The scale's identity is the configured pool generation, never the tier list alone (owner ruling, review r5): a configuration change that moves a model to another tier while version, start tier and tier list stay the same (Sonnet from tier 1 to tier 3) mints another generation and takes the same refresh validation and dispatch hold as a tier-list change. A stale active generation (activated by an earlier build, or before an overlay edit) is not an acceptance gate (JR-2; review r4): once `pool refresh` has re-derived the configured pool, the command validates that configured pool as start would (nothing is activated or written), accepts the tier against its scale and records it with the generation it waits for (`awaits_generation`); until that generation is active no Run of the Job reserves a worker -- it shows DECISION saying the stack must be restarted -- so the tier is neither applied on the stale scale nor dropped, and the receipt says so (`tier_awaits_pool_generation`). Only a configuration not yet refreshed refuses, naming the `pool refresh` command; the stack need not run for the rerun. A request that already recorded its tier replays that record before today's catalog is read (One retry identity, §15), so an overlay edit never refuses or re-tiers a completed request. Every selection filters obsolete history: the latest owner tier of the scale in force, and only the Run's tier records of that scale. An attempt's review floor and its basis (`floor`, `floor_basis`) are kept in the status document, and the start-tier fallback is said as such in current and earlier attempts. A catalog that places no model at any tier is refused on load, and a pool generation's frozen catalog must name at least one placed tier with its start tier among them. Owner and design tiers are checked against the tiers the active pool generation froze (design approval reads nothing else), and a worker of a generation activated before 05C takes its vendor from a constant, so no reservation or approval transaction reads a catalog file. The status document keeps `catalog_version`, `model` and `level_basis` for the current attempt (`attempt_tier`) and for every earlier one (`attempt_tiers`, by attempt id), and the attempt history renders each. Nothing recorded is rewritten.

**SCH-3c clarifications (copilot 2026-12-16, recorded in FINDING review-pairing; the owner may override).**
1. **Catalog.** One model catalog file maps a model to its vendor, family, tier and `fitted_for` (`v12/python/src/baton_v12/job_manager/model-catalog.json`, bundled with the release). `pool add-worker` requires `--model`. It refuses a model the catalog does not know, and the refusal names the entry to add to the instance's catalog overlay `<instance>/config/model-catalog.json` (never the release catalog). The identity is resolved from the catalog when the pool is activated and frozen in that pool generation. The provider selection document and its digest are unchanged. **Instance overlay (owner-pinned, 05C review rounds 1 and 2):** the release catalog lives inside the installed runtime, which must not be edited, so each instance may carry its own overlay at `<instance>/config/model-catalog.json` with the same schema. Its entries override or extend the release catalog by pattern (overlay entries match first): they may set tier, family, model and `fitted_for` and add new models, and its `kinds`, when present, replace the release's; it is validated on every read. **Vendor is not overridable:** vendor decides required reviewer diversity (SCH-3, §11), so the overlay may not carry `providers`, and every catalog entry (release or overlay) that resolves a worker must name the vendor the release `providers` map gives the worker's adapter provider (for an unmapped provider, the release entry's). Otherwise activation, `pool add-worker`, `pool check` and creation refuse, naming the entry to correct; a relabelled or catch-all (`"*"`) entry therefore cannot move any worker across vendors. Creation computes vendor from the release alone, so it always agrees with the identity frozen in the pool generation. An unknown-model refusal names that file and the command that applies it. **Re-minting:** because identity and tier are frozen in the pool generation, a new runtime or an overlay edit changes the pool document. `instance upgrade-runtime` (and so `just deploy`) re-derives the configured generation as an image upgrade does, and `pool refresh --instance I` does the same after an overlay edit; `pool check` reports a stale configured generation with that fix, and start's generation refusal names it.
2. **Vendor.** Vendor values come from the catalog (`anthropic`, `openai`). The provider id (`claude`, `codex`) remains the adapter, and the catalog maps it to its vendor. Required diversity compares vendors, so two Codex subscriptions are still one vendor.
3. **Account.** A worker's account is its credential-source reference.
4. **Unknown model.** A worker whose model the catalog does not know counts as the same as any author in family and model: it gets the lowest rank. Its vendor is still its provider's, so a known vendor difference still ranks first (a deliberate refinement of the literal rule, kept so a provider-only legacy pool keeps its cross-vendor preference; coordinator 2026-12-16). It has no tier, so the tier choice never picks it. `pool check` lists it.
5. **Existing data.** Identity is derived when a pool is activated, from each worker's provider contract. Nothing persisted is rewritten. A worker of a pool generation activated before this rule has its provider's vendor and an unknown family and model, so a frozen Run's required diversity keeps its meaning.
6. **Catalog matching.** Patterns are globs matched against `--model` with any `[...]` suffix stripped; the first entry whose model glob matches gives identity, and the first entry placing the pair gives the tier. A pattern with `@` also matches the worker's level (05Q). A bare pattern places every level; no pattern names `default`. Initial tiers (version 2): 1 `claude-sonnet-*`, `gpt-6*-sol*`, `gpt-6*-terra*`, `claude-opus-*@low`, `@medium`, `gpt-6*-astra*@low`, `@medium`, `@high`; 2 `claude-opus-*@high`, `@xhigh`, `gpt-6*-astra*@xhigh`, `claude-fable-*@low`, `@medium`, `@high`; 3 `claude-opus-*@max`, `gpt-6*-astra*@max`, `@ultra`, `claude-fable-*@xhigh`, `@max`; untiered `claude-haiku-*`, `gpt-6*-luna*`.
7. **Re-tiering and stickiness.** A re-tiering (a design tier, a restart on a new catalog version, entering tiering) is an intended exception to implementation stickiness: it rebinds implementation to a worker of the new tier. A bound reviewer below the reviewed attempt's tier is re-picked, and the re-pick is recorded. A bound reviewer at or above it stays bound for context reuse.
8. **Design-proposed tier.** A design proposal may carry an optional `tier` and `tier_reason`, recorded when the design is approved. An owner `--tier` given at creation or replace-run always overrides it.
9. **No workers at the start tier (owner 2026-12-17; retired 2026-12-21 by the Job 084 rulings, item 3 above: readiness asks only whether every installed template's stages can run).** A pool with no implementation worker at the start tier is not ready (`pool check` names the fixes: add a worker at that tier, or set `start_tier` to a tier present), since a higher tier is used only when the owner nominates it and a lower one only when asked; a Run there holds DECISION naming the same fixes and the nomination.
10. **No-progress rounds (coordinator 2026-12-16; escalation removed by owner ruling 2026-12-17).** A round makes no progress when its changes-requested findings have the same content digest as the previous changes-requested verdict of the Run, or when its attempt was abandoned without a candidate; the count is shown, never acted on. An unchanged candidate takes the Job 054 hold, and the correction-round allowance and its hold are unchanged at every tier. A Run that reserved a worker before this rule stays untiered and keeps its frozen meaning (no tier choice, no review floor). A replacement Run starts at the owner's tier, else its design's, else the instance's start tier (05Q). Every record is journalled in the Job store (no schema change): the Run's tier records (start, design), each attempt's tier and why, each round's findings digest, the owner's tier and the Job's `fit`. `job create`/`job revise --tier N --fit KIND` (parked) and `job replace-run --tier N` record the owner's tier for the Job; the Job status carries `cost_tier` and `fit`, each phase its attempt tier, and the index shows TIER (blank for an untiered Run).


Owner selection 2026-12-02: an unpinned Run MUST freeze its registered project
source, starting revision and eligible role profiles independently of execution
worker identity. Ordinary creation and parked-Job nomination MUST NOT require a
worker name merely because several qualified workers exist. First dispatch MUST
atomically reserve one available qualified project worker; all eligible workers
busy means wait without taking an assignment. A worker's configured checkout is
not the Run's input: delivery and private line materialization MUST use the exact
frozen project source and revision, never an unrelated checkout with matching
profile or commit bytes. Different workers may serve that input in distinct
private workspaces. Keep hard independence, provider diversity, and recovery holds.
Multiple distinct workers in a project may use the same provider or subscription;
neither identity substitutes for worker ID. A sticky role retains that exact
worker's context; sibling workers MUST NOT inherit or share it. Provider identity
remains separate for diversity ranking.
Explicit worker pins constrain first assignment. Authenticated owner reassignment
after safe settlement changes execution selection without changing project input.

Compatibility: existing sticky assignments remain authoritative. Existing queued
Runs with explicit worker pins retain those pins. Historical admissions without
an explicit durable record of pool selection retain their original source-worker
restriction; absence of a pin in ambiguous historical data MUST NOT be interpreted
as permission to widen eligibility. Restart and exact creation retries reuse the
recorded selection and frozen source, rather than deriving them from today's pool.

Persist the chosen worker for that Run and role across handoffs, corrections and manager restarts. When the assigned worker is unavailable, the attempt waits until that worker is available or the authenticated owner explicitly reassigns the role. Execution capacity is serialized per worker. Independent workers may execute concurrently using the same subscription. Context restoration remains subject to CTX-2 and CTX-3.

**SCH-4.** Dependencies name the stage they constrain: an outcome needed for all
useful work, implementation eligibility, or later acceptance/integration. Planning
may proceed ahead when its inputs are already valid. Recheck the gate at admission.
Containment, filesystem ancestry or a role name cannot supply a dependency.

**SCH-5.** A dependent Run that requires integrated predecessor changes waits for
the accepted base containing those exact results. Producer termination or even
technical review alone does not supply that base. Record omitted/rejected results
honestly. Private retained directories are not implicit inputs for later Runs.

**SCH-6.** Pool/profile changes are explicit immutable configuration generations.
Existing allocations keep their original identities and recovery obligations;
new policy affects new admissions. After worker failure, offering the assigned role to another worker requires
explicit owner reassignment under SCH-3a and safe resolution of the old offer or execution.

**SCH-6a. Worker lock (owner 2026-12-16, Job 02Y).** The operator may lock one worker (`pool lock W --instance I --reason TEXT --request-id ID`) or every worker that delivers one account (`pool lock --account ACCOUNT ...`), for an exhausted subscription or a provider outage, and release it with `pool unlock W` / `pool unlock --account ACCOUNT` (`--instance I --request-id ID`). The lock is instance state, journalled in the instance's one Job store, so it covers every team and project of that instance (never another instance). It survives restart and replays by request id; reusing an id with other operands is refused. An account lock is recorded as an account lock: it may be taken before the account's first worker exists, a worker added later on that account is locked too, and unlocking the account leaves a worker's own lock in place. Each lock records its free-text reason, instant and authenticated owner. A locked worker gets no new admission, bound or not; its live allocations finish, and the lock receipt names each live stage with the existing `run settle-attempt` and `run reassign-worker` commands that move it off. Reassignment onto a locked worker is refused. A ready stage whose bound worker is locked, or whose every eligible worker is locked (others closed or retired), is a DECISION (05B) naming the lock and its `pool unlock` command, plus `run reassign-worker` for a bound role; it is never QUEUED or WAITING. Status, `pool check` and the TUI workers page show LOCKED with reason, time and who locked it. Status classifies a stage over the same eligible set reservation uses, including the serving deployment's exclusions: the scheduler keeps ONE current, versioned exclusion set per stage (a change, a reversal or clearing it is the next version; an unchanged set writes nothing). A reservation publishes its set inside its own writer transaction, with its admission or, for a refusal, with an observation of that refusal before the writer lock is released, so sets commit in decision order: a concurrent publisher cannot starve admission, an older refusal never overwrites a newer decision's set, and a failed publication never masks the refusal. A printed command is one act, runnable verbatim and safe to paste: the installed executable, the instance's selector, real operands, shell-quoted, and a request id derived from that act (a reassignment's from the binding's current revision, so a later move is a new id); alternatives are never joined into one line with `;` or `|`, but listed and shown one per line, and the steps one worker needs together (every lock holding it, and its closure where closure stops it; a bound role or an addressed answer needs the unlock alone) are joined with `&&`. Display never escapes a command; a viewer too narrow for it splits it only between shell words with ` \` continuations, and when even one quoted word is wider than the screen it hard-wraps the command at the screen edge, by display cells (wide characters count two, combining marks none), under a note saying it is one command whose lines join with nothing between them. An addressed answer is never offered a role reassignment. A request id reused with other operands is refused with the same requested command under a fresh id. Where no supported command exists, or the store is not inside an installed instance so none can name it, only the explanation is printed; the stage is still a DECISION with its cause. A lock is not a pool generation: unlocking recomposes and recertifies nothing. A lock never touches the broker, its token refresh or any credential. Not part of this rule (parked): automatic locking on observed exhaustion, and permanent cancellation of a subscription.

**SCH-6b. Account pause for one instance (owner 2026-12-16, Job 05U).** To conserve a subscription that several instances and the copilot share, the operator may pause one broker account for one instance (`account pause ACCOUNT --instance I --request-id O`, optional `--reason TEXT`) and end the pause with `account resume ACCOUNT --instance I --request-id O`, without stopping the instance, removing or re-accounting a worker, or removing the account. The pause is that instance's scheduling state, journalled in its one Job store with the authenticated owner and instant, so it survives restart, is safe while the stack is serving, and never touches the broker root, a credential, the registry or another instance. It replays by request id; an id reused with other operands is refused with the requested command under a fresh id. Pausing a paused account and resuming an unpaused one change nothing and say so. A pause is recorded for the account, so a worker added later on it is covered. While an account is paused, no new attempt is admitted on a worker that delivers it, bound or not; attempts already running finish normally and nothing is recomposed. A pause is a WAIT, never a decision, because the account exists and one command frees it: a ready stage whose only candidates (its bound worker, its addressed reviewer, or every worker open to a first assignment) are paused shows WAITING with `account <A> is paused`, who paused it and when, and the exact `account resume` command, in status, the viewer and the TUI; it is never DECISION and never a silent QUEUED. When other candidates exist the scheduler uses them under its unchanged rules (independence, required provider diversity, tiers, SCH-3b rank), and may then legitimately wait for their capacity; that wait names each paused account with its resume beside the capacity cause, because either frees it. A worker that is both paused and locked is locked (SCH-6a decides); a stage with a merely paused candidate waits, since resuming is enough. `account list`, `account check`, `pool drain-status` and the TUI workers page show PAUSED with actor, time and the resume command; a pause is the operator's choice and is never counted as an account fault. The installed `job status J` lists, for the Job's current Runs (read from the Authority's Run selection whether or not a nomination exists, so a replacement Run is read; the nomination is never used in its place, and a selection that cannot be read is reported as UNKNOWN with the command that lists every Run, never as no wait), each phase that waits on a pause (`waiting`: the Run, WAITING, `account <A> is paused`, the resume command), and a Run whose design is approved but whose code phase waits on a pause reads WAITING, not "design approved". ACCOUNT is the broker account, not a label: a worker's credential reference may be an alias and a worker composed without a provider contract carries no pool identity, so the canonical broker accounts of each configured execution (every pool worker, the analysis worker and each judge; the broker directory its registered source lives in) are resolved outside the store and frozen in the Job store journal by the serving deployment when it composes and by every fresh pause; the pool document and its generation do not change. A mapping that cannot be resolved (no registry, an unreadable registry, an unregistered reference) refuses a fresh pause before anything is recorded, naming every such worker and reference with its own remedy. The remedy is proven or it is not a command: `account add REFERENCE` is named only where it would write exactly the missing `operator-file` reference into the one registry that worker reads (it answers already registered when the account's directory is registered under another reference, and it writes one registry); otherwise the refusal says that no supported command resolves the mapping and what to do (remove and re-add a pool worker; correct the deployment for an analyst or a judge). A worker frozen with an unresolved mapping is held by every open pause, as its own cause with its own fix. Every fresh physical attempt (ID-4) passes the pause at its own admission (owner 2026-12-16, round 3). An attempt that takes no pool reservation of its own (a recovery analysis, a derived-result judgment, and a managed integration preparation child, which runs inside its parent stage's reservation and is still its own attempt) passes one journalled admission in the same store before anything of it exists: a pause recorded first admits nothing and is a WAIT naming the resume; an admission recorded first is a running attempt that finishes. That admission binds the role, the actual worker id and the canonical broker accounts as resolved at that moment. One selection, proven per delivery (owner 2026-12-16, round 4): an attempt's canonical account selection is decided once and journalled, by that admission for an unpooled attempt and by its reservation for a pooled one (the worker's mapping frozen when the reservation was journalled; a reservation older than any frozen mapping binds its first delivery). Every delivery, pooled or not, asks the same gate again with the worker's mapping as the registry resolves it at that moment, and the credential it materializes is held to the journalled selection pair by pair, in the same registry read that selects the source (owner 2026-12-16, round 6, replacing round 5's per-reference rule). The gate binds each `(provider, reference)` pair the worker selects to the exact target its own just-validated registry read resolved: for a broker account its exact source (Job 06F: the account's name; the login file's path under the broker root with the root's links resolved, so two roots whose account links meet stay two sources; the device and inode of the root and of the account directory as the broker opens them, where only a directory that does not exist is absent; a source that cannot be examined or parsed (a directory or plain file that answers anything but itself or its absence, also after it opened, a token endpoint that is not an https URL with a host, a client id that is not text, a registry that cannot be read) is no identity at all: ONE examination answers either a comparable identity or a hold with its cause, and every point (admission, the gate, the second decision, the read, the broker's opened descriptors) asks it and holds with that cause, which the advice and the WAITING view say unchanged; it is never recorded and equals nothing, itself included; an attempt whose source cannot be examined at admission is held right there with the cause and the cancel and re-run commands, and is admitted by the first pass that can examine it (owner 2026-12-17, Job 06F rounds 4 and 5); and the token endpoint and client id its refresh token is sent to and as (owner 2026-12-17, Job 06F round 2), each recorded and said bounded, the endpoint as scheme, host and path only, never its user, query or fragment, with a digest of the whole value that tells two apart; not the file's inode, because the broker and `account login` replace the file by rename at every refresh); for a plain source the real path and the device and inode of the file (which file it is, never a byte of it); or unresolved. That binding is journalled with the selection (member `bound`); a pooled attempt's selection is its reservation's and is journalled, with the binding, by the first delivery pass that validates it. The reader must then find, for the pair it is asked for, the same broker source, or the same real path and the same file by the device and inode of the descriptor it actually opened. The broker opens the broker root and the account directory once, compares both descriptors with the binding before it reads the root's contract or reads or creates anything in the account directory, and does everything else (the contract, the lock, the marker, the login, a refreshed login) through those descriptors, so the same account name under another broker root, another file of the same account directory, a link moved between the comparison and the read, or an edited token endpoint or client id (no refresh is sent with it) delivers nothing else (Job 06F). Two bindings say less and are held to what they say, so nothing in flight stops: one journalled by an earlier build names the account only, and one whose account directory did not exist yet (`absent`; `account login` creates it) names its path. Neither is rewritten, and each read is held to the exact source the gate of its own pass validated. A restore exit is printed only when restoring lets the attempt continue (owner 2026-12-17, KISS): a hold met inside a provider home's first credential initialization, whose receipt the home keeps, and every later hold of that attempt print only cancel and re-run. Every FINAL output of a credential hold (the refusal message, the journalled advice, each WAITING observation as composed or joined, and each printed WAITING line) is bounded once, after it is composed, never in pieces: one within the message bound is said as it is; in one past it a value longer than 256 characters is said as its head, its tail, its length and a digest of the whole, prose still past the bound is cut with a mark, and every command it quotes (in backticks) is printed whole or not at all, while the journalled exits always carry every command whole (Job 06F round 5). `account add` is offered as the repair only when the source it would register is the admitted one; when no registry names a broker root the printed command names the admitted root (`--broker-root`). So neither an alias re-pointed after the admission (to another account, to the account of another reference of the same worker, between a brokered and a plain source, or behind a reference name another provider also uses), nor one plain file replaced by another, nor a frozen snapshot that disagrees with the registry can deliver anything else. A pair the registry no longer names, a pair the selection never bound, an admitted plain file that is gone, and a registry that is missing or unreadable are the same change and are held, not ended. Only a pair bound as unresolved that still resolves to nothing remains the reader's ordinary refusal, by the exact pair; if it comes to resolve it is held until the selection is decided again. That second decision obeys the merge rule (owner 2026-12-17, round 7): it may only give targets to pairs the journalled binding holds as unresolved. It is made only when the pass names exactly the journalled pairs and every pair journalled with a target still has that identical target, and it journals the journalled binding with only the formerly unresolved pairs replaced; otherwise nothing is decided again and the pass is held (a binding of no pair is a binding (owner 2026-12-17, round 8): it is journalled as an empty list, never as no binding; whenever the selection journalled a binding, a later pass's binding is compared with it as a map in which a missing or empty binding names no pair, at the gate, at the second decision and at the read, so a read that finds no pair is a change of every journalled pair, is held, and never discards an admitted target such as the plain file's path and inode) with every changed pair stated, so a redirected account or a replaced plain file is never adopted together with a pair that newly resolves. Every later pass of the gate is held to the same binding, so a change the accounts as a whole do not show is one stable wait that names each changed pair, what it was admitted as and what it resolves to now. A selection journalled without a binding is never rewritten and is held to the binding of the gate's own read of that pass. A plain file the owner rewrites in place keeps its inode: that is the owner's own update and is accepted (owner 2026-12-17). No credential hold is a dead end (owner 2026-12-17, round 7; cancel is the acceptable worst case): the hold at the read and the hold at the gate, including a rotated plain file whose admitted inode is gone, a plain file that was absent when the attempt was validated, and an admitted file that vanished, each state both exits in the hold itself, in its journalled record and in the Run's WAITING view: restore the admitted target (the proven command, or the plain statement that no supported command restores it and what was admitted), or cancel the held Run and re-run the Job, as two complete commands (`job cancel J --run R --instance I --reason ...`, then `job replace-run J --instance I --expect-run R --request-id ID --reason ...`) that name the instance, the Job and the held Run and replay when pasted twice. The cancel names the Run it was printed for (owner 2026-12-17, round 8), so pasting it again after the Job was re-run answers the old Run's cancellation and never reaches the successor Run. Commands never travel inside prose (owner 2026-12-17, round 8): the journalled record and the status cause carry the exits as a structured list `exits` of `{label: restore | cancel | re-run, command, text}`, where `command` is one complete shell command or null and `text`, like the cause's `detail`, is prose with no command in it; every reader prints each command verbatim on its own line (as it prints a `fix`) and may escape only prose, so a command quoted for a selector containing an apostrophe or a space pastes and parses exactly as printed. A refusal in that read is journalled there, with what the reference resolves to now and the proof that no byte was delivered, before the hold is raised; the held attempt keeps its launch document and is asked again. Cleanup, recovery or adapter construction that reaches an attempt whose runtime never started materializes no credential at all. A journalled launch intent does not skip this: only a runtime the control store already holds, which is positive durable evidence that the delivery happened, is not asked, because nothing is delivered to it again; a crash after the intent is asked like any other delivery. A role, worker or account mapping that differs from the selection is refused before anything is prepared or delivered. The one selection that may be decided a second time is one that bound an unresolved mapping, which delivers nothing: when it resolves, it is decided once, against the pauses open then. Every refusal of this gate, a pause or a changed mapping, before or after dispatch, is an ordinary wait and never an ending. It journals proven non-delivery and a diagnostic that the Run shows as WAITING in the status document, `job status`, the viewer and the TUI with the admitted and the actual identity and its remedy: a command proven to restore the admitted mapping, or the plain statement that no supported command does and what to restore. The next ask that passes journals the clearance before it delivers, so the diagnostic ends with its cause and the attempt continues. A recovery analysis whose delivery was refused after its dispatch intent is therefore not an unknown launch: on that proof the recovery pass re-enters the same execution, and at its Job deadline it ends as the owner's `analysis-expired` item saying that nothing was delivered. A repair command's request id is fresh for each recurrence (the first id of that repair with no kept receipt), so a reference that goes missing again is never answered by replaying the receipt of its last repair; and `account add` and `account remove` re-freeze the workers' accounts in the Job store journal, so a worker held for an unresolved mapping is released by its repair without a restart. A refused admission records, in the refusal's own transaction, what the attempt waits on; while a pause still holds it and the attempt is still owed, the Run shows WAITING with `account <A> is paused` and the exact resume on the phase it belongs to (the failed phase for its analysis, the integration phase for a judgment or a preparation), in the status document, `job status`, the viewer and the TUI. That observation is derived on read from the pause journal, never from a refusal's prose, and a resume ends it with no further write. A recovery analysis still counts its queue time: at its Job deadline it ends as the owner's item, paused or not (REC-8). WAITING is decided over the eligibility reservation itself uses (deployment exclusions, a tier re-pick, an addressed answer regardless of binding and closure, locks, closure, and an underway Run during a drain), also in a Job-scoped read. A WAITING observation publishes its causes as a list, each with its own fix, and renderers show every cause with its own command. The instance selector a refusal prints is resolved before the reservation transaction opens (DB-1). Request ids are one namespace across every `account` verb: `pause` and `resume` refuse an id a file-receipt verb used, and a fresh `add`, `remove` or `refresh` refuses an id the Job store journal holds (and refuses when that store exists but cannot be read, or when its path cannot be shown absent: an inaccessible path is said apart from an absent store and is never read as one); each names the requested command under a fresh id. Two different verbs first using one id at the same instant are not serialised against each other: request ids are random UUIDs (owner ruling 2026-12-16). Only a fresh pause reads the registry, so registry damage blocks neither resume nor a replay. Not part of this rule (parked): pausing automatically on observed exhaustion, a pause that expires by itself, and one pause spanning several instances.

A stopped instance may explicitly replace one configured provider worker’s image and CLI build while retaining its Runs. Match the selected image’s installed adapter and entrypoint to the provider contract. New admissions for affected stages use the selected worker profile. Existing attempts remain bound to their original generation, and an interrupted replacement is safe to retry. A reserved or recovery-required allocation on the selected worker holds replacement before any write and identifies the stage and attempt to the operator. Other workers keep their configured images.

## 11. Review, acceptance and integration

**REV-1.** Verification, independent technical review, owner acceptance and target
integration are separate acts, each tied to exact retained content and provenance.
An agent's confidence, a passing exit status, or a green test subset cannot stand
in for another act. Failed, absent and unrun tests remain visible.

**REV-2.** An independent reviewer receives a frozen candidate, selected requirement
and test contract, actual evidence and relevant history. It must not share the
producer's mutable workspace/context. Compare actual worker/participant/principal
identity; satisfy any explicitly selected provider/model separation. A verdict
must enumerate limitations and bind the candidate digest/checkpoint it assessed.

**REV-3.** A changes-requested result records concrete defects within the selected
scope. Routine repairs may iterate directly. Materially distinct unstarted work
becomes a separately selected bounded Run rather than an endless enlarged thread.
Earlier review journals remain immutable; a changed candidate requires a new
review disposition for those exact bytes.

Native Codex review qualification (2026-11-30): a separately configured Codex
worker MAY perform ordinary review on the same Run's exact frozen checkpoint,
including a Codex-produced candidate when the frozen selection permits
same-provider review. It MUST use a distinct participant/principal, allocation,
review runtime profile, credential reference and its own private context: never the
producer's session, only its own earlier review rounds (owner ruling 2026-12-24). Use the
existing worker pool, review report, attribution and verdict owners; account
names confer no capability. Declare and deliver the review role through the
shared adapter policy and worker instructions. Configured-model attribution
retains its stated limitations for both roles.

Capacity pressure MUST NOT change frozen review requirements or installed
selections. A Run bound to a provider-diverse reviewer remains ineligible for
Codex reviewing Codex, even with a different subscription. Exact review profile
eligibility and all hard identity/context separations remain mandatory. A pool's
descriptive provider-diversity label is not a per-Run grant or a fallback policy.
Deterministic qualification MUST exercise ordinary composition, worker protocol,
checkpoint/verdict binding and actual allocation with Claude capacity occupied;
live credentials, provider behavior and deployed image qualification remain
separate operational selections.

**REV-4.** The default delivered product is an independently reviewed PR-like
proposal: actual retained artifact/commits, exact base, changed paths, test evidence,
review and provenance. Hosting-service PR creation is optional. Completion means
that the selected reviewed proposal is durably available, not silently merged.

**REV-5.** Human plus copilot may inspect and combine proposals. In this project
Slawomir alone owns the canonical Git index, commits, branches and mainline changes.
Certified isolated Git workers may create their own private output commits when
their Run contract permits; that does not authorize host repository Git mutations.

**REV-6.** An integration Run is optional ordinary isolated work: consume selected
proposals against a named base, resolve the specified conflicts, verify and return
a new proposal for independent review and human acceptance. No permanent singleton
integrator or automatic integration stage is required after every producer.
Generic manager code remains Git-neutral.

**REV-7.** Git-aware consumers use ordinary commit ancestry and preserved object
transport. Producer model attribution is manager-bound provenance; Git names and
trailers are useful display metadata, not authority. Import only reviewed content
after checking base, target, path ownership and drift. Never improvise a correction
while claiming it is the already-reviewed candidate.

**REV-8.** Owner amendment 2026-11-28 (W386746, declined integration): for an
ordinary Run whose accepted, importable candidate the owner deliberately does not
import, the owner records a final `decline-integration` disposition bound to the
Run, that accepted candidate and the owner's reason. It is final for the Run: one
owner integration disposition per Run, either the integration receipt or the
decline, never both. If `record-integration` and `decline-integration` race,
exactly one succeeds; an identical retry returns the original receipt, also after
restart, and a conflicting decision is refused naming the disposition that exists.
Status, monitor and TUI show NOT INTEGRATED with the candidate and reason, also
with every service stopped. The accepted review, its verdict and the candidate
stay readable; no stage, attempt, line, custody or verdict changes.

**REV-9.** Owner ruling 2026-11-30 (VCS-independent ordinary Run integration):
`record-integration` and DONE remain the owner operation and resulting status.
The Run manager binds the current exact accepted verdict/candidate to a selected
opaque target identity/revision and proof issued by its configured trusted adapter.
Caller-asserted proof is not evidence. Repository object syntax, commands,
ancestry and delta semantics belong inside that adapter. Existing Git exact-tree
receipts, CLI usage, old data and exact retries remain compatible. A native
non-Git proof can use opaque references without introducing a production backend.

For Git advanced-target proof, retained trusted evidence establishes immutable
reviewed base/candidate, possibly in a different repository. The selected branch
must list the named target revision. Owner-approved correction 2026-12-01:
whole-file preimages may differ only for regular text files with unchanged mode
and type, where every exact reviewed change has uniquely located unchanged
context and intervening edits are provably disjoint. Overlap, missing or ambiguous
context and drifted binary/mode/type preimages MUST refuse. Otherwise the adapter
verifies unchanged whole-file preimages, exact additions/removals/modes/content
and preservation of all unrelated target content by comparing the reconstructed complete result
to the actual target. Unsupported or ambiguous histories refuse without a receipt.
The operation never mutates the target repository or performs merge automation.
One final disposition, owner authentication and byte-identical replay after restart
continue to apply.

Job 04D acceptance (batched owner integration): one owner commit
may land several reviewed candidates at once. The advanced Git proof is per
reviewed path: every path the accepted candidate touched must end in the
candidate's reviewed result — its exact bytes, the strict reconstruction over
intervening parent history above, or a provable three-way merge of the reviewed
delta with other content the same commit carries on that path (each reviewed
change with its uniquely located unchanged context, exactly once, consistent
with the candidate/target alignment; removing and replaying the reviewed edits
MUST reproduce the target bytes exactly). Other paths the commit changes are
permitted; the receipt lists them as other content next to the merged reviewed
paths. A lost or altered reviewed change — a dropped or re-added reviewed file,
a drifted mode, an altered hunk, an unprovable merge — MUST refuse, naming the
path and a runnable fix. The 2026-12-01 strictness is otherwise unchanged: a
reviewed path whose target-parent content differs from the reviewed base accepts
only the exact reconstruction, never a same-commit merge.

Job 04D acceptance, round 2 (host review 2026-12-15, the d97dca02c batch
shape): when every reviewed edit on a path is a pure insertion, other lines
the commit inserted between a reviewed block and its anchoring context are
accepted when ALL hold: every base line survives, in order; each reviewed
block occurs exactly once, contiguously, after its preceding base lines and
before its following ones, in the reviewed order; and removing the reviewed
blocks leaves only additions over base. A split, reordered or duplicated
reviewed block, or a removed base line, refuses naming the path, the reason
and the fix. A path with any reviewed replacement or deletion keeps the strict
located-context proof.

### Job satisfied elsewhere — owner selection D-g (2026-12-08)

An authorized owner may close a Job whose objective was delivered elsewhere
as `satisfied-elsewhere`, recording a rationale and typed delivering evidence
(a main commit, another Job, or a Run identity). This is distinct from
`cancelled` and from `satisfying`, which accepts this Job's reviewed candidate.
The disposition, evidence and rationale remain visible in status, the Job read
model and durable operation history. An identical close replays without another
effect; conflicting replay refuses. Existing closure outcomes retain their
behavior. This owner citation creates no review or integration receipt and does
not itself establish a Run's canonical DONE or satisfy a Run prerequisite.

### Carrying reviewed work to a newer base (owner ruling 2026-12-01)

**CARRY-1, CARRY-2.** Development-line bases are immutable. Only the authenticated owner may select a successor Job and Run on an exact upstream revision. A worker may request a carry. The predecessor retains its line, custody, checkpoints and verdicts.

**CARRY-3, CARRY-4.** Carry only a frozen checkpoint with exact base, head and tree, while the predecessor has no running attempt. The successor starts at the selected upstream revision. Its first commit contains the carried change with recorded provenance. Final review covers the entire delta above that upstream base.

**CARRY-3 extension and CARRY-8 disposition (owner ruling 2026-12-06).** A settled predecessor attempt may also supply an exact recoverable Git commit when its proposal was never sealed. Bind the Job, Run, producing attempt, base, head and tree and supply the commit as unreviewed input. The derived Job has its own stable ID. Its worker may resolve port conflicts on the selected base. The resulting delta requires verification and independent review. Keep the predecessor open until a durable takeover receipt establishes admission of the derived Run on that base and availability of the exact carried input to its worker. Then record the predecessor as DISMISSED with a link to the derived Job. Replay converges on the same successor and disposition.

**CARRY-7.** Reuse of an approval or verdict requires byte identity of the carried material it certified and a recorded justification. A doc-only design always qualifies. Changed material requires fresh approval or review.

**CARRY-9.** Bind a stable owner operation ID to the actor, predecessor Run, Job, line and checkpoint, successor base, delta and bundle digests, port outcome and approval reuse. Exact replay returns the original receipt, conflicting reuse refuses, and recovery converges on one successor. [Owner carry decision](../../work/records/2026/12/finding-v12-work-carry-over/FINDING.md).

## 12. Failure, cancellation and recovery

**REC-1.** Keep workflow, runtime, permission, provider invocation, artifact,
verification, review and cleanup axes separate. A failed Run may still own a live
container. A stopped container may have an unresolved result. A retained reviewed
candidate may still have cleanup owed. Status must show these combinations.

**REC-2.** Cancellation revokes the exact assignment/permission and installs the
required exclusion gate. Docker termination and positive absence discharge physical
ownership. Workflow claim release and resource/capacity release are not equivalent;
no next conflicting execution bypasses unresolved runtime or launch uncertainty.

**REC-3.** Every external-effect boundary has durable before/after intent and a
defined recovery observation: before launch, after possible launch with lost reply,
before dispatch, after receipt with unknown provider outcome, during freeze,
during retention, after verdict, during handoff, and during cleanup. The plan must
show how restart resumes or holds each cut without repeating an uncertain effect.

**REC-4.** A stopped executor can leave partial effects. After cessation, reset or
repair acts under new explicit exclusive authority and a known recovery input;
it does not clear all holds or erase original evidence. “Unknown” is an actionable
state with exact operation/resource references, not a synonym for “safe to retry”.

**REC-5.** Reattach only supported exact executions. Otherwise use a fresh isolated
attempt from known inputs after exclusion, preserving earlier output and context
evidence. Lost transport does not authorize a second provider turn or automatic
session re-prompt. Fresh recovery remains supported alongside context reuse.

**REC-6.** Endings are owed durable work: quiescence, result disposition, freeze,
intake, retention, authorized routing and cleanup. Their exact ordering follows
the selected normal or cancellation contract. A partial ending cannot manufacture
a passed review or erase an allocation. Each substep has its own stable replay.

Owner decision 2026-11-26 (W386413): each Run has a durable default thread named main, with stable identity and implicit selection in ordinary clients. Notes carry no scheduling effect. An owner reply identifies one open request, its Run, phase and checkpoint. Clients can record and read the reply with instance services stopped. The manager reconciles that answer once across retries and restarts, delivering it to the requesting phase; other requests remain open. Status exposes outstanding owner questions, and clients use the same library API. [Decision and field case](../../work/records/2026/11/finding-v12-job-main-thread/FINDING.md).

Owner amendment 2026-11-26 (M386423, worker inbox): a native worker of either provider reads its own Run's main thread through one provider-independent, Run-scoped read interface backed by the shared library API. Phase start delivers the relevant main-thread entries and the last sequence delivered. During the same turn the worker can fetch entries after a sequence without a restart, and its delivered instructions tell it to check before handing off a candidate or verdict. Entries posted later remain available to the next attempt. The interface never exposes another Run's thread, Authority or control-plane state. The last sequence fetched by each attempt is recorded and shown in status and TUI as delivery evidence only; it implies neither comprehension nor action. Notes keep no scheduling effect; targeted owner answers keep the W386413 semantics. [Ruling](../../work/records/2026/11/finding-v12-job-main-thread/FINDING.md).

Owner amendment 2026-11-26 (M386442, inbox publication order): inbox sequences follow first-publication order within each Run. Gaps are valid; a store-wide counter is fine. Once sequence N is visible, no entry for that Run may later become visible at or below N. Retries reuse the original sequence. Each attempt fetches its own Run after its cursor. Keep existing main-thread display order. [Ruling](../../work/records/2026/11/finding-v12-job-main-thread/FINDING.md).

Owner amendment 2026-11-27 (W386530, standing rulings): a Run-scoped owner ruling stays available to every later implementation and review attempt of that Run until the owner supersedes it. Resuming a held attempt is a separate matter: only a targeted owner answer to the matching request, phase and checkpoint can do that. A standing ruling never resumes or releases anything by itself. Supersession is explicit. An owner ruling may name one or more earlier owner rulings of the same Run, each by its stable message ID. The named rulings stay readable as history and are marked superseded. Every other standing ruling stays active. A replacement should state the full rule that now applies. If active rulings conflict and no explicit replacement exists, the attempt asks the owner. Supersession alone has no scheduling effect. The owner can publish a standalone ruling or explicitly designate a targeted answer as standing. [Ruling](../../work/records/2026/11/finding-v12-job-main-thread/findings/finding-v12-owner-decision-continuity/FINDING.md).


### Mandatory inbox catch-up (owner 2026-12-08, D-j)

R1. Every phase of every role (design, design-review, implementation, review,
research) reads its Run main thread after the delivered last_sequence and the
standing ruling history at phase start, at each agent turn end, and immediately
before any terminal response (proposal, verdict, request, unable). Use
`python3 /opt/baton/worker_inbox.py --after SEQUENCE` and
`python3 /opt/baton/worker_inbox.py --rulings --after SEQUENCE`, paging each until
an empty page. Start ruling history at 0; preserve active conflict handling.

R2. Owner notes and rulings can arrive while the attempt runs, without interrupting
it. Apply new entries before turning over, or explain why not. Conflicts without
explicit supersession use the existing escalation path. Delivery is not action.

R3. Before accepting a terminal response the worker compares agent-recorded
cursors and handling with all delivered inbox entries and ruling history.
Omissions trigger at most two continuation turns in the same provider session
where resume is supported (Claude and Codex), sharing the original deadline.
Two turns cover a late post and a second post racing the first continuation
without permitting an unbounded owner/provider loop. Persist dispatch intent;
uncertain dispatch cannot be replayed. If omissions remain, accept the response
with an explicit unread_at_exit observation. Do not infer that delivery was read.
A missing resumable session refuses terminal acceptance and retains the unread
observation; it never substitutes a fresh session. The current Claude JSON adapter exposes only process
return; Codex exposes turn.completed at that return. Tool completions are not
agent turn boundaries. Check at every observable return; inside either provider
invocation, the agent follows the per-turn rule above.

R4. List `attachments/inbox-catchup.json` in the response. This bounded (65536-byte)
JSON attachment has exactly `last_sequence_read`, `last_ruling_sequence_read`
(integers, 0 when empty), and `entries`. For every entry newer than the phase-start
delivered cursor, include exactly `sequence`, `disposition` (applied,
not-applicable, or escalated), and a nonempty `reason` (at most 4096 characters).
These are agent claims, never fabricated by the worker. The worker separately
retains `attachments/inbox-exit.json` with the delivery comparison, continuation
count and unread_at_exit. The attachment choice preserves the existing closed
response schema and empty proposal body. A zero-entry invocation adds only the
cursor observation and does not need a continuation.

Research keeps its report-only tools: `mcp__baton__inbox` supplies the same
paged reads through `after` and `rulings`; `mcp__baton__submit` accepts the handling
object as `inbox_catchup` and writes the attachment. An authorized bounded
continuation can update that research submission. No shell capability is added.

Both provider profiles deliver these same canonical instruction bytes. Rollout
requires `instance upgrade-runtime --worker-images`; a host-only upgrade is insufficient.
Owner amendment 2026-12-08 (D-i, Job 016): authenticated owner posts on the
Job's threads, including standing owner guidance, reach every attempt of that
Job's Runs through the same read-only inbox and cursor at phase start and
mid-run. Preserve authorship, label Job/thread origin, deduplicate replay and
retain the existing size bounds. Non-owner Job messages are not rulings.
Inbox sequence semantics remain first publication per Run; existing Run main
behavior and scheduling boundaries remain unchanged. Instance-wide ruling
delivery remains separately scoped.

**REC-7. Manager-owned fresh-attempt admission (owner 2026-10-23).**
Routine fresh-attempt retry MUST be a supported deterministic Run manager operation
exposed through the CLI, without a model preparing the run. A new Run identity is
permitted; preserve the selected Run specification and link the fresh execution to
the prior failed attempt and its retained evidence. The manager MUST allocate or
validate Run identity uniqueness atomically at its owning store boundary and own
admission, replay and binding consistency. Compose Job authorization and host
runtime/resource exclusion through their owning APIs under DB-3 through DB-5;
this does not imply a cross-store transaction or transfer physical runtime facts
to the scheduler. Unknown prior execution must not permit conflicting effects.
The CLI requests the operation and reports its outcome. Script-side prechecks
cannot substitute for manager enforcement or require copied/directly inspected
live databases. Resolve current credentials through the supported launch boundary.
Reuse installed configuration; no per-retry installation or bespoke packet is
required. This supersedes completing a pilot script's duplicate admission checks
before implementing the manager operation. Exact syntax is an implementation
choice; preserve deterministic verification and independent acceptance.

**REC-8. Retained verification-failure recovery (owner 2026-11-22).**
A failed required verification with successful provider output and a validated
retained candidate MUST produce one attributable analysis per execution failure
and an owner-facing diagnosis, options and decision item. The analysis role uses
declared worker/profile configuration, without binding the role to a provider
or model, and may inspect evidence and author its report;
it cannot change the candidate, verifier or execution, or authorize recovery.
Analysis failure, expiry or cancellation retains partial evidence and goes directly to the owner, without
automatic retry or recursive analysis. Duplicate ending delivery is not a new
failure and MUST NOT create another analysis or decision item.

A candidate failing identity or digest validation MUST be reported and is not
recovery input. Verification output MUST NOT become a new candidate.

The owner approves the exact verifier correction and independent review scope
against the retained candidate identity and digest. For the same Job and scope,
the manager MUST admit a fresh isolated verification attempt in the original
Run under its existing nomination. Preserve the original task, failed attempt,
candidate and historical evidence. Implementation is never redispatched by this
operation. Successful verification hands the same candidate and attributable
evidence to independent substantive review automatically. Before advancing
review, the manager MUST confirm that the verification attempt, candidate and
approved request are still current for this action. A superseded result remains
in history. Unrelated comments and priority changes do not invalidate the result.
Renewed verification failure produces one new analysis and owner item. A further
attempt requires a new owner decision.

When an earlier recovery already reserved a successor Run identity for the same
decision, reconcile the existing intent before admission. If the reservation
has produced no admission or launch and competing effects have been excluded,
consume the existing approval on the original Run and durably retire the old
reservation from dispatch. Restart and replay MUST converge on one verification
attempt and one review handoff. Unknown or already-started execution requires
reconciliation before the manager can launch another verifier.

Expiry after successful verification but before review completion MUST preserve
that evidence and hold an owner item, not trigger verification-failure analysis
or automatic retry. The owner may authorize a new linked review-only execution
against still-valid exact candidate/verification evidence. Neither implementation
nor verification is repeated while that evidence remains valid; invalid or unknown
evidence requires explicit disposition, not blind re-verification. Old deadlines
remain unchanged. Analysis and recovery profiles MUST be owner-selected before
use, with immutable identities/digests; the owner selects any subsequent change.

Admission, effects and handoffs MUST preserve exact input/decision bindings and
stable replay identities across restart, with intent before external effects.
Compose authority, custody and runtime/resource exclusion through their owners
under DB-3 through DB-5 and REC-1 through REC-6. Cancellation and unknown prior
cessation cannot authorize conflicting execution. Persist explicit finite limits
and clock origins for each new admission under LIM-5; do not reset or extend old
admitted deadlines or silently change a phase plan. General exceptional-ending
classification remains a separately delivered capability, not an expansion of
this first verification-failure trigger.

Decision record: [W9901 Stage 1 rulings](../../work/records/2026/08/finding-v12-isolated-agent-workers/findings/finding-v12-team-hierarchy-shared-approvers/FINDING.md#owner-selected-stage-1-analysis-role--2026-11-22),
including retained recovery, post-verification expiry and approved finite profiles. The [2026-12-05 owner decision on same-Run verification](../../work/records/2026/11/finding-v12-retained-recovery-verification/FINDING.md#2026-12-05--owner-decision-on-same-job-verification-recovery) supersedes the separate Run requirement for same-Job, same-scope verification.

**REC-9. Owner-approved retained-output publication recovery.** After completed implementation fails at output publication, the owner MUST be able to inspect the failure and retained output, approve an exact corrective publication disposition, and resume publication, collection and independent substantive review without redispatching implementation. The original Run, accepted task identity, admitted inputs, terminal, deadlines and historical evidence MUST remain unchanged. A new linked recovery Run reuses the original open Job and effective scope, with fresh execution assignments and separately selected finite limits. It MUST NOT publish as the stopped producer or claim that the failed Run succeeded.

The trust root is the original attempt output held by the host owner, resolved from that attempt and read through its owner under positive writer cessation and exclusion. Dossier or other copies MAY be used only after byte-for-byte agreement with that original is established. A missing, unreadable, substituted or unverifiable original MUST hold recovery; an agent-authored manifest or copied artifact MUST NOT become the sole trust root. Original bytes MUST be protected from writable reuse and delivered read-only to the new execution.

The owner decision MUST bind the exact failed execution/command, candidate and output bytes, adapter-attributed producer verification and context, corrective output declaration, selected stages, profile identity/digest and reviewer requirements. Producer verification evidence is valid for reuse only when the adapter's command from the read-only task and exit status from process wait are attributable to the exact candidate and context. It is producer evidence, NEVER independent acceptance. Reuse means the recovery pipeline does not repeat that producer verifier. The substantive reviewer MUST still perform required independent verification and investigation, including tests, under the selected command and invocation limits.

The manager MUST validate owner authority, exact evidence, positive cessation and resource exclusion through their respective owning APIs. A separately selected deterministic publication worker uses no provider and invokes neither implementation nor the producer verifier. It adopts exact retained bytes under its own fresh assignment and declaration, preserving original producer and recovery provenance. Normal completion, custody and collection checks apply to this new execution. Review MUST remain non-runnable until attributable publication custody and the exact candidate handoff are validated; it MUST then proceed automatically to the configured independent substantive reviewer. Structural checks or reused producer evidence MUST NOT establish acceptance.

Admission and all effects MUST have stable replay identities, durable intent and defined restart reconciliation. Cancellation, expired authority, uncertain cessation, invalid or unknown evidence MUST prevent new conflicting effects and be reported explicitly. Old clocks MUST NOT reset. Failed/expired recovery retains evidence and returns an owner item without automatic retry or recursive analysis. Status MUST distinguish original failure, recovery progress, custody and review outcome. ART-7 execution release remains independent of result acceptance; ART-8 explicit adoption, DB-3 through DB-5 and REC-1 through REC-6 continue to apply.

Owner clarification (W385695, 2026-11-23): for this recovery only, the development-line owner MAY freeze the exact owner-approved recovered candidate as a review checkpoint for the original writer although that writer was never released, under a separately typed recovery fence. Required before the freeze: the original attempt's runtime is positively absent with settled cleanup, read through the control owner; no later writer was granted on the line; the line is still at the checkpoint that writer was granted on; the candidate head equals the approved original's and its base equals the line's declared base. The old writer is revoked in the same owner operation that establishes the fence and checkpoint, with atomic exclusion; a retry returns the same committed checkpoint without new effects. Unknown or conflicting evidence MUST hold. Checkpoint readers MUST validate this fence kind explicitly. The original failure and the existing Authority-side assignment ending are preserved; no producer disposition or success is fabricated. This adds one recovery proof beside ART-4's released-writer proof and does not weaken ordinary checkpoint rules.

Decision record: [W385695 R1 approval](../../work/records/2026/11/finding-v12-output-publication-recovery/FINDING.md), section "2026-11-23 — owner approves R1 recovered line checkpoint (M385914)".

Decision record: [W385695 consolidated owner selection](../../work/records/2026/11/finding-v12-output-publication-recovery/FINDING.md#consolidated-owner-selection--2026-11-22).

**REC-10. A settled removal ends its episode (owner amendment 2026-11-28, W386766).**
A settlement removal (`settlement-remove`) of a positively stopped attempt destroys
its runtime and settles its cleanup; that episode is over and MUST NOT be offered,
dispatched or reported as starting again, also across restart. An attempt with no
readable exchange stays `starting` only while its runtime can still be coming up.
Before the removal takes the attempt's exchange, the Worker Manager MUST retain the
attempt-bound terminal facts when they are readable (ending, fault code, answered
operations, disposition, manifest, command and sequence identity); first write wins
and a replay never overwrites them. Known outcomes are preserved: a completed
attempt stays completed. For a removal that predates this retention only what the
product recorded is reported: `Stopped — runtime removed by settlement. Original
ending unknown.` When a fault was retained, the phase shows that fault and the
settlement reason. A recorded failure keeps FAILED priority, with the Run's
cancellation shown separately, whatever the cancellation target history (an
`ended-before-request` or a `ceased` target); a legacy unknown ending whose Run
cancellation has completed reads CANCELLED. A removal is reported as done
("Runtime removed by settlement") only once the attempt's runtime record confirms
it: runtime `destroyed` with its cleanup settled. A removal that has only been
declared shows the recorded runtime and cleanup state, and the attempt's current
fault and runtime evidence stay visible (owner follow-up 2026-11-28, M386780). [Ruling](../../work/records/2026/11/finding-v12-settled-attempt-phase-state/FINDING.md).

Owner amendment 2026-12-02: for the exact attempt and runtime ID, quiescent,
destroyed or absent execution, or committed settlement/removal intent, fences
dispatch as exceptional on ordinary sweeps and restart, including before the
runtime state update. Missing exchange or uncertainty alone retains existing
behavior; known outcomes and genuine startup remain unchanged. The reservation
stays held until safe settlement. A dispatch refusal becomes historical only
when cleanup is settled and its allocation released, including pre-amendment
episodes; retain the refusal as history. The dispatch guard remains mandatory.

### Standalone owner settlement — owner selection 2026-11-30

The authenticated installed owner may request `run settle-attempt R` for a
Run, declared phase and exact attempt, immediately and while the manager serves.
Eligibility follows execution facts for any phase, including an answered `unable`
review with sealed evidence, no accepted verdict, an exited exact container and
an outstanding unexpired token. Settlement MUST prove exact termination, retire
the stopped runtime through the engine, verify absence and writer exclusion,
preserve terminal facts and sealed evidence, and return the exact token before
releasing its reservation. Missing proof MUST name the failing check and retain
the reservation. Recovery-required allocations and provider health/eligibility
holds remain separate and MUST NOT be cleared by settlement.

The action MUST journal attributable intent and a durable receipt. Exact retries,
concurrent callers and interruption/restart converge without duplicate effects
or release of a later assignment. It MUST NOT choose a verdict, alter prior phase
outcomes, reopen/start a phase, cancel a Run or discard evidence. A later deliberate
`start-phase` remains a separate owner operation. This extends the stopped and
already-absent settlement paths; token expiry and manager shutdown are not
prerequisites for this action.

Owner ruling 2026-12-07 — owner attempt control (supersedes the narrow 00K
capture title): for any selected Baton attempt in any declared phase and on any
provider, the owner can take MANUAL control and stop or kill the runtime, even
mid-write. Stop MUST NOT depend on successful cleanup; a runtime that is already
exited or removed proceeds to settlement. The act MUST NOT cancel the entire
Run; the original attempt identity is kept and automatic continuation is fenced.
Settlement resolves the attempt through its RECORDED allocation and that
allocation's actual worker: a stage kind is routed to its lane through the
declared stage-lane table and is never compared raw against the lane, so a
design attempt (implementation lane) and a design-review attempt (review lane)
settle exactly as implementation and review do. Recoverable work is preserved
and the interruption recorded honestly; the exact writer, allocation and
runtime are reconciled under the existing safety checks, and cleanup that
cannot complete names the outstanding obligation and stays under owner control.
Exact retries and interrupted operations are safe. After settlement the owner
can retry the Run through a deliberate `start-phase` where that contract serves
the phase, or dismiss it through `take-manual-control` and `close-job`; a
dismissed phase's released worker is ordinary capacity a different eligible Run
may claim. A settlement selecting a foreign attempt or allocation MUST refuse
by name and MUST NOT stop, settle or release any other attempt.

After an owner stop, kill or removal performed while the manager is down, the
durable record still reads `running`. `settle-attempt` MUST ask the engine
about the exact recorded container and reconcile that stale record before its
settlement gates read it — observation only, stopping nothing. A container the
engine still reports running refuses (settlement is not a way to stop work);
an engine that cannot describe the exact container holds with an actionable
reason naming the container and keeps the reservation, and the same exact
settlement retries once the engine answers.

The deliberate retry MUST serve every phase the Start contract serves, with
partial work preserved and no automatic restart. An implementation retry on a
dirty private line captures the interrupted writer's workspace files into
Baton's line repository as one Baton commit labelled as an interruption, never
as the worker's answer (FILE-3/FILE-4), and freezes that exact head. A design-review retry accepts a reviewer that ended before launch or
one that launched and settled; both are the same positive cessation. A Start
naming an unknown phase MUST refuse actionably without opening an attempt.
The former design-phase refusal is superseded by the same-Run retry ruling below:
design resumes its retained draft under its original brief.


### Ended-attempt writer proof — owner selection 2026-12-01

The approved [carried design](ENDED-ATTEMPT-WRITER-PROOF.md) and
[binding addendum](ENDED-ATTEMPT-WRITER-PROOF-ADDENDUM.md) target base
`81f018fd19abfcd9a16454ee44f5542ff09c47e7`. Owner ruling
`main.ruling:515f209aa19cba969e5f0469e5904cdded1b57054dd2e4dee2525d6ea791469f`
applies C1–C3. Claude uses `mounted-readonly`; Codex uses `seeded-retained`.
Fresh Claude launches MUST deliver refreshed credentials read-only at the consumer
path without copying credentials into the writable home.

For this explicit recovery path, absence means no surviving writer an untrusted
actor could construct under SEC-1. All containers, including stopped, foreign and
lost-create containers, MUST be inventoried. Physical aliases and prospective
missing tails count. Baton-labelled writable mounts MUST resolve fully. Only an
unlabelled mount beneath physically checked all-root-owned ancestry with no
effective group/other write access may receive the administrator-controlled
classification; inaccessible protected roots never qualify. Unknown metadata,
ACLs, accounts, topology, inventory or attribution MUST hold.

Owner clarification 2026-12-08 (D-b): unrelated containers without any
`baton.v12.*` ownership label are outside this proof's filesystem qualification
scope, whether running or stopped. Inventory them and retain their skipped IDs.
Before excluding them, prove their bind and volume backing disjoint from Baton
protected regions (instance, repositories, workspaces, launch and credentials)
and engine sockets. Anonymous and named local volumes without Baton ownership
labels qualify alike; names alone do not establish ownership. Baton-labelled
containers or volumes still require the existing full proof. Unreadable engine
answers, unproven backing and potential protected writers still hold.

Owner ruling 2026-12-20 ("we trust Docker"; finding D45, pilot-pushcoin
FINDINGS/RULINGS, Drift Job 003 cancel) amends the physical-alias
requirement above for one case: a writable `local` volume with no driver options
whose inspected Mountpoint is exactly `<engine root>/volumes/<name>/_data` is
judged lexically at that path; Docker's answer is trusted, and an engine root
this operator cannot traverse does not hold. Binds, option volumes, other
drivers and mismatched mountpoints keep the physical proof.

The selected profile is a systemd-managed local Linux host Docker service.
The manager UID MUST be able to observe bounded systemd MainPID, executable,
active/sub-state and socket Listen projections, world-readable process status,
and public Unix/TCP listener tables. Packaged preflight MUST verify this prerequisite
as that UID; configuration alone is not evidence. Root-owned dockerd status,
root-owned sockets under root-only ancestry, the host service projection, matching
pinned engine identity and physically resolved engine-root backing establish
profile correspondence. Ptrace-gated executable, descriptor and namespace links
are not prerequisites. Configured daemon hosts and socket-unit listeners MUST
account for every pinned endpoint. Configured TCP endpoints, missing listeners,
and unaccounted observed listeners at configured/engine locations hold. This
proves no configured TCP endpoint, not absence of hidden root-created endpoints.
Unavailable projections mean an unsupported profile and unknown proof. Simulated
metadata tests do not establish actual unprivileged host observability.
The host context check MUST compare bounded, nonempty mountinfo projections
(including mount IDs and roots) for the manager, PID 1 and dockerd, and require
initial identity UID maps for all three, before and after observation. Differences,
unreadable evidence or changes hold. Retain only the projection digest. Matching
mountinfo corroborates the qualified host-context assumption; it is not a general
proof of namespace identity or protection against administrator substitution.
An active socket unit may be listening or running. API endpoints MUST be derived
from the closed service/socket/daemon configuration and corroborated by physical
socket and listener observations. A runtime-directory prefix alone never exempts
an API endpoint. Unrelated listeners, including internal Docker sockets not named
by that configuration, are not API endpoints merely because of their names;
unpinned docker*.sock alternatives in an endpoint directory still hold.
Local `files` and stock `files systemd` NSS are supported only with successful
account/group enumeration, per-account effective group lookup and process access
checks. Other or incomplete lookup evidence holds. These bounded observations
remain subject to the qualified local-host and trusted-administrator assumptions.

Versioned administrator-owned configuration pins engine identities, endpoints,
managed roots and trusted administrator identities. Bounded unprivileged metadata
observation MUST check daemon listeners, socket ownership, permissions and ACLs,
accounts and effective process memberships, context overrides, and socket exposure
through all container mounts (including read-only and parent-directory aliases).
Projected metadata only may be retained; no raw process arguments, environments,
service files, inspect documents, secrets or recursive endpoint discovery. An
endpoint manifest is a checked trust assumption, not an attestation. Unsupported,
inaccessible or incomplete observations MUST hold without privilege escalation.

Actual launch mounts define physical reservation and reuse domains, including
nested writable provider directories and read-only single-file credential binds.
Intentional nesting within one attempt is allowed; cross-attempt writable overlap
is fenced atomically before preparation and create, surviving restart and uncertain
launches. Inherited regions require a fresh proof before preparation, followed by
applicable custody checks. Historical release evidence never authorizes reuse.
Fresh endpoint/inventory/root evidence and exact runtime absence are required
immediately before cleanup commitment. Observed changes invalidate uncommitted
proof; interrupted proof is repeated. Disjoint Runs remain independent.

Settlement order is fresh proof, cleanup commitment, exact token return,
attributable ending of the exact Authority Job/participant/generation, then
scheduler capacity release. If the current claim differs, its historical ending
MUST be verified through `assignment_events`; any legitimate ending owner counts.
Missing evidence holds and newer claims MUST remain untouched. Replay resumes
committed owner transitions without rewriting history or clearing health holds.

Administrator actions between observations are outside this guarantee; double
scans do not fence root. Reuse detects surviving observable aliases, while existing
custody seals cover only their declared bytes. This rule adds no output acceptance,
automatic retry, credential refresh, permission repair or live qualification.
Independent code review and separately selected engine/field qualification remain
required before retirement of the field workaround.

### Integration start reconciliation: Docker is the source of truth (owner ruling 2026-12-17, Job 05L)

Owner ruling, 2026-12-17: "DOCKER must be the source of truth and I'm vouching
for it." "if Docker has a problem, let them worry (authors of Docker), we need
to build on top of it with trust."

Whether an integration container exists is what Docker answers at the
configured endpoint when asked for the start's journalled container name.
Baton builds on that answer and does not defend against a Docker defect or a
reconfigured endpoint. For integration attempts this supersedes the 2026-12-12
ruling that an `uncertain` runtime leaves that state only by owner
confirmation, and the 2026-12-16 name-fence rulings (placeholder container,
daemon-identity gate, pending-activation fence, fence-resolution replay); none
of those is part of this design. Every other stage kind keeps its existing
rules unchanged, including `uncertain`, `run settlement-preview` and
`run settlement-remove`.

- **The name and the submitter are journalled first.** Before an integration
  start is journalled, Baton journals the container name, derived from the
  start operation's identity, and the manager incarnation submitting the start
  (process id, kernel start time, process namespace, boot). The create is sent
  under that name, so a repeated create fails at the engine instead of making
  a second container. That name conflict is the only duplicate check: an
  integration launch asks the engine no label listing first.
- **One reconciler decides every integration start.** It runs on every
  serving manager tick, which covers restart and status refresh, in a
  cancellation, in the submitting call itself when its start returns or
  faults, and in `attempt resolve-start`. It decides from the journal and from
  `docker inspect <journalled name>` and from nothing else:

  | Docker's answer for the name | Decision |
  | --- | --- |
  | no such container | nothing started: recorded, the attempt is ended, its lane and capacity are released |
  | this attempt's labels, `created` | removed by its inspected id without force, asked again by that id, then as above; one that started meanwhile is attached instead |
  | this attempt's labels, running | attached running; the Run continues, nothing is started again, and a complete later result is accepted |
  | this attempt's labels, exited | attached stopped; the ordinary ending applies |
  | other `baton.v12.*` labels, or another id than the one attached | owner item; Baton does not touch the container and records nothing |

  **One ownership check.** A container is this attempt's when it holds the
  start's journalled name, its `baton.v12.*` labels are exactly the attempt's
  and its id is the one the attempt attached, when it attached one. Every
  inspection the reconciler makes goes through that one check, so anything
  else found under the name is the owner item and is never attached. An
  attached runtime that Docker reports absent is recorded `destroyed`.

  **The name finds, the id acts (owner ruling 2026-12-17, review round 3).**
  A Docker name is for finding a container; a container id is for acting on
  one. Once the ownership check has answered this attempt's container, every
  later operation on it (keeping its log, stopping it, removing it, asking
  about it again) names the id that inspection answered, never the name. A
  container that takes the name after the check is therefore never removed,
  stopped or attached by this attempt's reconciliation: the inspection after
  a removal asks for the removed id, and Docker's answer for that id settles
  the start. A removal is reported as what that command did: `removed` only
  when that command removed the container; Docker's "no such container" for
  the id is `absent` (gone, by whatever cause) and is never reported as
  removed.
- **The submitter is the manager.** The instance lock admits one live manager
  per instance and the reconciler runs only under it. A launch record whose
  submitter is not this manager incarnation (another process id, start time,
  boot or process namespace) is therefore a start whose submitter is gone,
  and it is reconciled; no other process is asked about. The one start that
  is not reconciled yet is one this incarnation is still inside the
  submission of: that call records the return itself.
- **A re-attached container is a continuation.** A restarted manager that
  finds the start's container under its journalled name with this attempt's
  labels continues it as the incarnation that started it would: while it
  runs, and once it has stopped leaving a result. The permission is derived
  from the journal (the launch record, the recorded return, the attached
  runtime) and the delivery's published assignment. A container that stopped
  and left no result is held for the owner as before.
- **`uncertain` is never recorded for an integration runtime.** An engine
  that does not answer, or answers something unreadable, is not an answer:
  the reconciler refuses with the exact `docker inspect` command and records
  nothing. The serving manager keeps that refusal as the stage's outstanding
  `refresh` reason, status shows it for as long as it holds, and only a
  refresh the engine answered clears it. An integration row an earlier build
  recorded `uncertain` leaves that state on Docker's answer for the name:
  present is recorded as observed, absent as `destroyed`. No owner confirms
  an absence.
- **Cancellation is committed first, then removal by id, then the same
  reconciler.** The order is fixed: the Authority fence, then the journalled
  cancellation of the attempt, then the stop order. Only a journalled
  cancellation lets the reconciler remove a container with force, and the
  reconciler repeats the fence before it does, so no container is removed
  under an assignment the Authority still calls live, whatever a restart
  finds. A tick or command that finds the Job cancelled commits the attempt's
  cancellation before it reconciles; a container that disappeared meanwhile
  therefore ends through the cancellation (cleanup committed, capacity
  released). An absence recorded before the Job was cancelled already held
  the target for the owner: the cancellation is still committed on the next
  tick, the evidence is kept, and `job cancel` names `attempt end-integration`.
  The reconciler finds the container by its journalled name, keeps its log,
  removes it with `rm --force` by its inspected id and asks again by that id:
  absent means `destroyed`, and the attempt is ended in the same pass. A log
  that cannot be kept (a retained log naming another identity, an engine that
  could not be asked) refuses: the container is not removed and nothing is
  recorded. A cancelled start that created nothing ends the same way without
  a removal. When the stop order raises and the reconciliation then refuses,
  the refusal is what is raised, with the stop's own exception as its cause,
  and nothing is written; that holds on the tick and in
  `attempt resolve-start` alike. A log already kept for the runtime under
  another identity is never overwritten: its refusal names the command that
  sets it aside under another name, then the command to repeat. A deployment that binds several Jobs to its one
  integrator cancels through the same shared integration port, so the fence,
  the reconciliation and the release are the same as with one bound Job.
- **Start failure.** An adapter fault whose reconciliation then refuses (the
  engine does not answer, or a foreign container holds the name) is journalled
  as the start's one typed failure with cause `both`, naming the fault and the
  reconciliation refusal. The serving sweep continues, the start stays
  unsettled and the next tick reconciles it. A later attachment of the
  start's own container supersedes that failure: the reconciler journals
  "start failure superseded by attachment", the failure record stays in the
  journal and no longer answers for the attempt, the stage leaves
  `exceptional`, and a complete later result is accepted and concluded. The
  failure record decides this on every tick: one that names no runtime was
  journalled before the attachment and is superseded, so a manager that stops
  between the attachment and the supersession repairs it on restart. A
  failure the submitting call journalled with its container attached names
  that runtime and is never superseded.
- **Ending.** An attempt the reconciler recorded as never started, or as
  destroyed under a cancellation, has nothing left to decide and is ended by
  the reconciler: evidence retained, lane returned, allocation released, each
  exactly once. A held integration target is not ended automatically; its
  evidence is kept for the owner's `attempt end-integration`. A container
  removed before its log was captured ends with the log recorded unavailable.
  The write that commits an ending's cleanup also journals that its Authority
  gate discharge is owed; every tick discharges an owed gate, for an attempt
  already ended too, exactly once. A manager that stops between the cleanup
  and the discharge repeats nothing else.
- **Restart repeats no effect.** Every step is decided again from the journal
  and Docker's current answer. A reconciler that stops before or after a
  removal, after a record, before the returned record or inside the ending is
  resumed by the next tick to the same result: one container removed, one
  record of each kind, one release. A runtime recorded `destroyed` whose
  start return is not recorded (the manager stopped between the two) gets
  the return repaired from the journal on the next tick, with or without a
  runtime id, so its retirement proceeds.
- **Owner items.** Exactly two exist, and each refusal names complete commands:
  - *Foreign labels on the start's name:* `docker inspect NAME` and
    `docker rm NAME`. Once the owner removed the container the next tick
    settles the start.
  - *A start journalled before container names were, naming no runtime:* the
    serving manager does not settle it. The refusal names
    `docker inspect NAME` (every launch has derived the same name from the
    start operation) and `attempt resolve-start --attempt A`, which settles
    it by that name on the owner's word that no manager from before the
    upgrade is still running. If the journalled start cannot be read back as
    this attempt's, the refusal says that no supported command settles it and
    prints the listing command by the attempt's label.
  Status prints each command of such a reason on its own line, verbatim and
  uncut, whatever the length or the characters of the instance path. An
  attempt that has ended is an answer: when an owner command ends it between
  two ticks, the next tick clears the reason and its commands.
- **Owner commands.** `attempt resolve-start` is the same reconciler, run now.
  The owner's word counts for one thing only: the start journalled before
  container names were. It commits a pending cancellation of the Job first and
  answers only what that call did: `outcome`, `removal` (`removed`, `absent`
  or none; `removed` is true only for the first) and `cancellation`
  (`committed`, `pending` or `none`). A repeated request id replays its answer
  only while the attempt has not moved (no new observation, no cancellation of
  its Job); after that the same request asks Docker again.
  `run settlement-preview` and `run settlement-remove` do not act on a direct
  integration: they refuse and name `attempt resolve-start` while the runtime
  is not settled and `attempt end-integration` once it is recorded stopped,
  absent or never started. A `run settlement-remove` that an earlier build
  journalled for a direct integration and did not finish is routed to the
  reconciler when repeated: no owner absence confirmation is reachable for an
  integration. It reports what the reconciliation did to the container
  (`removed`, `absent` or `attached`) and exits successfully when that work
  succeeded. Guidance printed for an interrupted request names the request id
  the request was made under, so following it selects the same operation.
  `job cancel` reports a cancelled integration that is not yet
  ended with the one of those two commands that applies. A digest previewed
  by an earlier build and repeated with no journalled removal gets that same
  refusal and command, never "stale, preview again".
- **A managed integration held for recovery** (`integration_preparation`) has
  no supported command that recovers its capacity, and every refusal and
  status says so instead of naming one that refuses. Its preparation runs
  under another attempt than the phase's. While the phase attempt names no
  runtime, the command that works is the Job's cancellation, which ends the
  Job; its cleanup (below, Job 06A) then stops and removes the integration
  workers and releases the held capacity. Once the apply names a runtime, the serving manager asks Docker about it on
  every tick and a running apply goes on; only the read-only `status` is
  offered. Neither `run settlement-remove` nor `attempt resolve-start`
  recovers a managed integration.
- **Capacity.** Capacity is released as `launch-failed-before-runtime` only
  on positive non-submission without a runtime id: the runtime owner records
  `not-started` or `destroyed` with no id, or a preparation failure recorded
  before any start was requested. A failure record alone releases nothing. A
  start that names a runtime id is released only by its committed retirement,
  and a recovery-required allocation is never released on a failure record.
  An ending that finds the allocation already released by the scheduler
  reuses that release.
- **Commands are data (owner ruling 2026-12-17, review round 3).** An owner
  command is never extracted from prose. A refusal or reason on this path
  carries its commands as a structured list of exits (`label`, `command` as
  an argv list, `text`); its sentence names no command. Every Baton command
  is built with the installed command renderer, with `--instance` and exact
  operands, and is stored and published as its argv, apart from the reason's
  sentence and outside that sentence's length bound. The installed CLI prints
  each exit under the refusal line, and status under the reason, as one
  verbatim line that splits back into that argv and parses in the installed
  CLI. Text inside a reason (an engine's words, a path, a backtick) can never
  become a command, and a reason cut at its bound loses no command. A command
  with words only the owner or an earlier command can supply is a template:
  its exit lists those words, it is printed under a label that says it is not
  runnable as shown and names them, and it is never counted among the
  commands that run as shown.
- **Known limits, accepted with the trust ruling.** Baton asks whichever
  engine the configured endpoint reaches; an endpoint changed since the
  launch is not detected. The submitter is the manager process: an engine
  client that outlives its manager and creates the container after the start
  was recorded as never started is not detected, and that container is the
  owner's to find with
  `docker ps --all --filter label=baton.v12.runtime_attempt_id=A`. The mount
  comparison of a running integration is made by the retirement, not by the
  reconciler.

### Owner-directed Start phase — owner selection 2026-11-29

The authenticated host CLI MUST support an explicit Start action selecting a
declared phase of an existing Run, optionally with an instruction and exact
candidate and evidence references. Each admitted deliberate invocation creates
a fresh attempt on the SAME Run and Job. Exact replay MUST return the original
receipt and attempt across restart and concurrent callers. Ordinary thread notes
MUST NOT schedule work. With no instruction, the selected phase uses its normal
role, inputs, process and output contract. An optional instruction MUST reach the
Run thread/inbox, bound to the selected attempt, before its provider starts.

Start MUST use actual manager dispatch, the phase-specific worker, Authority
assignment, writer exclusion, verification and independent review gates. Read-only
operator views MUST expose the selection, fresh attempt and state. Historical
results, failures, approvals and verdicts remain readable and unchanged. MANUAL
support and existing-store read/upgrade compatibility MUST be preserved.

Owner rerun ruling 2026-11-29: the new phase overrides the previous outcome,
positive or negative. At committed Start the new attempt is current and the old
result is historical. Dependent dispatch and integration MUST wait while the new
outcome is pending or unresolved; only the new outcome decides the next transition.
An unintegrated exact checkpoint MAY receive a fresh independent review with new
instructions/evidence after any verdict. Preserve every old attempt, message,
verdict and receipt unchanged and attributable. A stale verdict or receipt MUST
NOT authorize a new effect. Completed owner integrations and final dispositions
are immutable: Start MUST refuse to undo them, including when the decisions race.
Ordinary owner selection MUST work while the instance serves, through the existing
single manager and durable operations; stopping a supervisor is not a routine
Start prerequisite. Active or uncertain conflicting phases/writers still exclude
Start. These rules supersede the initial one-verdict-per-checkpoint restriction.

For a settled failed publication with retained candidate and no manifest, normal
review remains blocked. A previously recorded publication approval MUST remain
historical evidence without admitting a conflicting successor. A selected
implementation attempt MUST have a supported, identity-validated way to access
the original retained Git commit, a prepared correction and separate evidence.
Unsafe or ambiguous imports and conflicting execution or approvals MUST refuse.
After corrected handoff, native independent review receives the exact smaller
candidate on the original Run. Ordinary output caps remain unchanged; bulky test
logs belong in worker evidence areas, with concise references in the proposal.

Start admission retains the original Run and stage deadlines and clock origins
under LIM-5. It passes the unchanged Run-control gate; expired, cancelled,
fenced, uncertain or writer-unsafe Runs refuse without launch. Exact committed
replay returns before re-evaluating admission. No new budget or profile is
created. Subsequent review uses the same Run budget and its stage's earliest
execution-admission origin. Any deadline exception requires a separate explicit
owner ruling; none is selected here.

Deliberate owner Starts have their own journal operation kind and do not consume
automatic correction rounds or continuation allowances. They introduce no counted
allowance pool and do not modify historical controls, fences or limits.

Owner retry ruling 2026-12-07 (Job ba2410b7-W222363668025047995574513278866249514604):
**Owner clarification 2026-12-08:** retry addresses an existing phase instance,
regardless of its name. Resolve that instance through the admitted template and
use its phase contract for inputs and outputs. Preserve original inputs and any
recoverable draft with producing-attempt provenance; without a draft, reuse the
original inputs. Only explicit owner action starts a replacement. A newly named
template phase does not require a manager branch for its name.

Retry opens ONE replacement attempt for the same phase of the same Run, for every
supported role and phase, through this Start operation. The original inputs,
approvals, discussion, attempt history and recoverable progress are preserved.
A replacement is admitted only after the exact prior writer can no longer write,
proved through the accepted settlement owners; a retry held on that proof MUST
name the specific outstanding settlement to the operator. Committed and mid-write
progress are preserved without treating either as acceptance: an interrupted
never-released writer's retained head is frozen as its recovery checkpoint, never
as a reviewed result. The owner may instead hand a settled writer that never
published in to review: a review Start naming its exact retained candidate with an
owner-verification document publishes that checkpoint through the same freeze and
opens review on it, the verification being review input, never a verdict (Drift
00J, owner 2026-12-24). Implementation resumes its edits against the original base;
review stays pinned to the exact candidate and can resume notes or test evidence;
design resumes its draft against the original brief, and is served by Start until
owner approval — an approved design is final for its Run. Replaying the same
retry, including across manager interruption and restart, yields exactly one
replacement attempt. A deliberate change of base or objective uses derived Job,
never a retry. The demonstration cases are the 008 shape (a retained
implementation commit one commit past its entry checkpoint — the c5d81fe0-on-
b1b7e347 shape — with a mid-write interruption, and a reviewer pinned to its
original candidate) and the 00V interrupted-phase cases; settlement reuses the
accepted 00V work unchanged. `sh v12/python/verify-same-job-retry.sh` is the
selected deterministic verification.

### Withdrawal of an unadmitted owner Start — approved 2026-12-02

An authenticated owner with scoped `start-phase` authority and explicit ordinary
manual takeover MAY permanently withdraw one exact unadmitted Start by original
caller operation and Run. The approved [recovery contract](REFUSED-START-RECOVERY.md)
is normative. A durable withdrawal intent fences that Start against admission in
the same Run Store decision transaction. Shared instance ownership excludes
cross-owner preparation/routing effects. A separate completion receipt requires
accounting for all historical runtime, token, allocation, writer, checkpoint and
routing effects. Preserve safe forward effects; uncertain effects hold. Never
rerun checkpoint validation or launch the obsolete selection to abandon it.

Incomplete withdrawal remains a scheduling, integration and closure blocker.
Only the completed receipt removes this exact Start from effective pending
selections. Retain original intent, inputs, refusals, attempts, verdicts and
routing history. Retirement binds the Start operation and intent digest, never
its prospective attempt ID. Admitted Starts cannot be withdrawn. Exact recovery
replay returns the original receipt after restart, closure and archive; conflicting
operands or competing recovery identities refuse. Retired Start replay cannot
prepare, route, admit or dispatch. Reads expose withdrawal history without effects.

Withdrawal neither closes the Run nor proves successful delivery. Existing
commented owner closure and archive retain all guards and remain separate actions.
No live repair, failed implementation resumption, research MANUAL change or new
budget is implied.

## 13. Security, credentials and trust

**SEC-1.** This v12 deployment uses trusted selected worker images with strict
cross-Run and host confinement. It does not claim protection against a malicious
kernel or engine administrator. Agent tools may damage their private attempt;
they must not acquire authority or writable access outside the declared boundary.

**SEC-2.** Provider credentials are selected through a trusted registry of logical
slots and exact host files. The single-operator profile may bind the exact existing
provider credential file read-only for one container. Never mount the containing
host state directory or bake credentials into an image. Teardown removes exposure,
not the provider-owned host cache.

Owner ruling 2026-12-01 (Claude credential binding): every fresh or resumed
Claude implementation/review attempt MUST receive the currently selected source
read-only at the exact provider consumer path. Host login/refresh ownership
remains on the host; retained context and writable adjacent session state survive.
Under exclusive home custody, preparation MUST reconcile the legacy correct slot
symlink or stale regular credential leaf without following unexpected components
or reading/logging stale secrets. The consumer file and its parent state directory
MUST be mount-protected against replacement. Before provider invocation the adapter
MUST validate the read-only delivered source and consumer mounts and their common
file identity. Incompatible old manager/image pairs MUST refuse explicitly, never
fall back to a writable credential. This supersedes Claude's legacy symlink
realization; Codex's selected seeded-retained behavior below is unchanged.

Owner amendment 2026-12-09 (01K, dedicated Claude worker credential):
Claude workers MUST support a dedicated long-lived credential source independent
of interactive host login refreshes. Deliver that source as-is per attempt,
read-only and never logged. Do not add per-attempt Claude credential refresh
machinery. Misconfigured dedicated sources MUST refuse before launch. Deterministic
fixtures prove independence from host credential rotation; live authentication and
provider-side independence are the owner's check. This narrows "currently selected
source" above, without changing Claude's mount or retained-context protections.

For a selected seeded-retained provider credential, configure the source once.
The host manager MUST automatically initialize each Run/worker home once, retain
provider-refreshed credentials across restart without reading the original
source, and preserve that home for separately supported resume. Missing
credentials after initialization or incomplete lifecycle evidence MUST produce
an explicit recovery condition, never automatic reseeding. Qualification
launchers MUST automate the selected copy under the same rule. No copy is
written back to the source; credential access and live execution still require
explicit selection. See the [credential lifecycle ruling](../../work/records/2026/11/finding-v12-native-provider-selection/FINDING.md).

Owner selection 2026-12-08 (Job 00H, Codex credential refresh): every new
Codex attempt MUST receive the current credential of its assigned subscription,
including when it reuses a retained private provider home. The Codex
realization is `seeded-refreshed`: the first use of a home seeds it under the
seeded-retained rule above; each later attempt replaces ONLY the ready
credential leaf, atomically, with a fresh private copy of the currently
delivered subscription file, without opening, comparing, logging or exporting
the retained bytes. Conversation and workspace state elsewhere in the home and
subscription isolation MUST be preserved; the refreshed value resolves through
the attempt's own authorized slot and trusted profile, never another
subscription's. Recovery of the SAME attempt re-registers its existing
delivery and resolves nothing anew; incomplete or disagreeing initialization
evidence still refuses rather than reseeding. This supersedes, for Codex, the
2026-12-01 statement above that its seeded-retained behavior is unchanged and
the one-initialization retention at attempt boundaries; explicitly selected
seeded-retained use (including qualification launchers) keeps the
configure-once rule. Live subscription refresh is verified by the owner after
rollout.

Owner selection 2026-12-13, approved (Job 03B, one refresher per subscription account):
for a subscription account whose credential source uses a brokered format
(`claude-oauth-broker`, `codex-oauth-broker`), the host credential broker is the
ONLY refresher of that account. The account's refreshable login lives in one
dedicated, private (owner-only 0600) host source per account. That source MUST
NOT be shared with any interactive host CLI or any other process that may
refresh it; a second refresher reintroduces refresh-token reuse revocation.

Owner ruling 2026-12-24, approved (one broker login per running worker). A
refresh grant revokes the access token delivered before it: a worker was refused
mid-run with "OAuth token revoked" because, 36 s earlier, the broker refreshed
the same broker login to deliver a token to a second worker. Separate logins of
one subscription (one per computer, or several broker accounts) refresh
independently and never revoke each other. So:

- A broker account (`claude-<label>`, `codex-<label>`) is ONE login. Several
  broker accounts may belong to one subscription, and nothing assumes one login
  per subscription. Give each worker that may run at the same time as another
  its own login: `account add claude-<label>` (which logs it in), then add the
  worker with `--account claude-<label>`. Usage limits belong to the
  subscription, not to the login, so more logins do not raise them.
- The guard lives in the BROKER, per login, because several instances (teams)
  share one broker root and judges and preparation children receive tokens too,
  so no one instance's records can see every holder (copilot rule 2026-12-24).
  Every delivery from a broker login takes a LEASE recorded in that login's
  account directory (`<source>.broker-leases`), under the same exclusive source
  lock as the read and any refresh: the holder (the credential root the token
  is delivered into, which names the instance and the attempt or child) and the
  delivered token's own expiry (for Codex its JWT `exp`, not the broker's earlier
  eight-day refresh age). A lease is live while its holder's credential root
  exists and its token has not expired: teardown removes the root after the
  container, which ends the lease, and a crashed holder's lease is void at the
  token's expiry, so nothing blocks for ever. A delivery that would REFRESH the
  login is refused while any other live lease exists; one that needs no refresh
  shares the current token. There are no exemptions: every delivery, pooled or
  not, takes a lease and is held by the others'. Sharing a login therefore
  degrades to one refresh epoch at a time, never to a revocation. The held
  attempt is an ordinary WAIT (never an ending) journalled with proven
  non-delivery: the admission gate asks the broker before each delivery (and
  the read the broker refuses journals the same wait). That ask is the broker's
  own decision read without acting (the same directory proof, contract, marker
  and source read under a shared lock; it creates and writes nothing), and it
  names the asking attempt's credential root, so a lease the attempt itself
  left behind (a crash between materialization and its runtime start) never
  blocks its own retry; and the Run shows
  `waits: login claude-<label> is in use by attempt A`, the
  advice to add a login per worker, and the exact `account add claude-<label>-2`
  (the first free `-2`, `-3`, ... within the 57-character label) as its fix.
  The next pass that the broker lets through is admitted and clears the wait.
  An operator's `account refresh` takes no lease and is refused the same way
  while a holder is live.
- `pool check` lists each login (by its full source identity) two or more
  current workers share (`SHARED LOGIN`, with every worker on it and the
  `account add` of another login), and the TUI Workers page says it on each such
  current worker. Sharing is not a readiness fault.

Owner ruling 2026-12-13, approved (Job 03H): archiving applies to Jobs only, never Runs. A Job is archivable once it has a terminal outcome and none of its Runs is active or unfinished (a Run ended by completion, cancellation, failure or supersession does not block). Archiving is an owner action; it hides the Job and all its Runs from the default view, deletes nothing, and is reversible with restore. A Run superseded by replace-run leaves the default view automatically (shown with --archive all) and is never archived on its own. Refusals name the failing condition and its resolving command. Legacy Run-level archive receipts are honoured read-only.

Every delivery takes an exclusive lock on the source and re-reads it under that
lock. When the access token would not outlive the minimum worker validity (at
least the selected provider bound) plus a margin, the broker performs at most
one refresh grant. It writes the newest refresh token durably and atomically
(0600) into the source BEFORE validating the rest of the answer, then stores
the rest. A refusal after a successful grant keeps the newest refresh token and
is secret-free. The broker delivers an access-only derivative:

- Claude: the 01K access-only shape `{claudeAiOauth: {accessToken, expiresAt, scopes}}`.
- Codex: the native `auth.json` with an empty `refresh_token` and the broker's
  `last_refresh`, refreshed before the CLI's own age-based refresh would fire.

Workers MUST NOT receive or retain a refresh token and MUST NOT be able to
refresh. A token that cannot outlive the provider bound refuses before launch.

Crash during refresh: a durable in-flight marker brackets each grant. If the
grant may have been spent without its answer being stored (process crash,
timeout, unreadable or unusable answer), the marker remains and every later
delivery for that account refuses with an explicit "re-login the broker source"
recovery. The operator replaces the source with a fresh login and removes the
marker. Only a provider-authored rejection (a 4xx answer, e.g. OAuth 400/401
`invalid_grant`/`invalid_client`, or 429) is definite and clears the marker.
Every 5xx, every other status, any failure without a status, and any answer
that is not one storable JSON object is uncertain: the marker stays and
deliveries refuse with the re-login recovery.
The broker never reuses a possibly spent refresh token.

Supersession: for brokered formats this supersedes 00H's "fresh private copy of
the currently delivered subscription file". The Codex retained-home leaf is
replaced per attempt with the broker's access-only derivative; the leaf-only
atomic replacement and the preservation of the rest of the home are unchanged.
It also narrows 01K's "do not add per-attempt Claude credential refresh
machinery": refresh is host-side, per account and serialized, never per attempt
or inside a worker. Dedicated non-refreshable 01K sources are unchanged.
Mid-attempt re-delivery is not provided. A provider bound longer than the
guaranteed validity of the delivered token MUST refuse at admission until it is
specified. The owner verifies live refresh after rollout.

Explicit audited recovery MAY withdraw a failed first-initialization receipt
only when retained evidence establishes that initialization never succeeded,
the home is verified unchanged, and no runtime can write to it. Otherwise the
hold and evidence MUST be retained. Withdrawal MUST preserve the original
receipt and the recovery decision as audit history; it is not automatic reset,
reseeding, or authorization to access credentials or launch a runtime.

Subscription-login credential files MUST use a consistent maximum of 1,048,576
bytes across selected copy paths, including qualification launchers. Accepted
files MUST preserve exact bytes, without text decoding, normalization or
re-encoding. The bound counts bytes, including multibyte content; over-limit
refusals MUST be secret-free. Existing legacy token limits remain unchanged.

**SEC-3.** Secret bytes, bearer tokens and private transcripts do not belong in
argv, labels, public events, persisted protocol operands, ordinary artifacts or
logs. Closed context deliveries exclude credentials from snapshots. A read-only
credential that requires refresh yields an actionable failure; it does not grant
permission to mutate host credentials.

**SEC-4.** Same-UID processes inside one credential-bearing container are not
separate kernel security domains. HOME separation alone must not be described as
credential isolation from arbitrary code in that container. Independent review and
cross-Run secrecy rely on their separate runtime and delivery boundaries.

**SEC-5.** Validate all external documents, worker events and artifact references
against closed versions, size limits and exact identities. Unknown versions or
unsupported required capabilities refuse; do not optimistically downgrade or
reinterpret data under another contract. Discovery proposals enter trusted intake,
not direct authority mutation by the worker.

**SEC-6.** (owner approval 2026-12-15, Job 04S.) An instance's credential-source
registry has exactly one writer, `account add` / `account remove`, which proves
the whole amended document with the registry's own validator before an atomic
`0600` publish, and names only paths, modes and public endpoint identities.
No `account` command prints, copies or persists credential contents; timing,
custody and login go through the existing broker, custody and login owners.

**SEC-7.** (owner design 2026-12-17, Job 06O.) Host Git only ever opens
repositories Baton created and no worker ever wrote. Anything a worker wrote,
its `.git` included, is data: Baton copies it without following links, keeps
it as opaque evidence, or deletes it, and never opens it with Git or anything
else that reads settings out of it (FILE-1..FILE-7). Owner repositories named
by the owner (`--repository`, release, `job finish`) remain trusted. Every
host Git runs with Baton's one fixed environment (`baton_v12.host_git`): no
system or global configuration, a HOME and XDG directory no worker can have
written, no terminal prompt (owner rule A, 2026-12-18). Before host Git
opens an integration workspace, managed private store or target, Baton proves
from the file system alone that it is physically distinct from every producer
checkout, Baton line repository, protected source and target (real path and
device/inode of it and its ancestors, so no alias, symlink or nesting); a
failure refuses before the first Git call (review 06O r2 item A).

## 14. Limits, clocks and resource accounting

**LIM-1.** Per-Run provider-turn and verification-command timeouts are distinct
positive per-invocation limits, with explicit units and effective runner values.
Use Run-wide overrides initially and preserve the selected versioned runner
defaults when omitted. Corrections/restarts keep their original resolved settings.
Do not impose a universal five-minute total-working-time limit.

Owner ruling 2026-12-02 (Job f86a9f41-W110529270421642282022911999812729168220):
new Runs omitting `provider_turn_seconds` MUST pin compatibility generation 2,
whose unpinned default is 7200 seconds for each provider invocation. Admission, status,
launch delivery and the actual provider runner MUST agree on that effective
value. Generations 0 and 1 remain frozen at 3600 seconds; existing Runs, reopen
and exact submission replay retain their admitted generation and explicit
settings. Explicit Run overrides remain authoritative. Verification defaults
(900 ordinary, 1800 integration, 300 host seconds) and stage/overall Run ceilings
are separate and unchanged. This supersedes the previous default for new
admissions only, not historical records or explicitly selected control profiles.

The context-free worker fallback (`claude_agent.PROVIDER_SECONDS`, also inherited
by the Codex adapter) remains 3600 seconds for legacy launches without Run
context. It is not the default for newly admitted Runs: those carry their resolved
limits. Opt-in `job_control.PROFILES`, including `native-handoff/1` and
`native-handoff-heavy/1`, retain their explicit provider, stage and Run limits;
profile selection is distinct from omission of a Run provider limit. This ruling
selects no field deployment.

Owner clarification 2026-12-02 (W154601309775194903127514179320037994051),
option B: for generation 2, an omitted provider-turn setting resolves from the
immutable selected control profile when present, otherwise to 7200 seconds.
Admission materializes that profile pin in the stored execution settings and
launch carrier, while preserving the original creation/submission operands for
exact replay. A matching explicit setting is accepted; a conflicting explicit
setting is refused. No immutable profile revision changes. Historical generations
retain their exact stored settings, resolution bytes and replay behavior.
Verification-command defaults and overrides, stage deadlines and overall Run
limits remain separate and unchanged.


**LIM-2.** Offer expiry, claim settlement, resource-token expiry, provider timeout,
test timeout, engine-client timeout, heartbeat freshness and OCI capacity are
different mechanisms. Expiring any budget does not prove process death or release
a token. Resource-token expiry specifically requires the shutdown sequence in
section 5; older report-only liveness policy cannot weaken that rule.

**LIM-3.** Cumulative budgets, independent role pools, token/currency accounting and
advanced shared-capacity scheduling require separately selected contracts. Seconds
are not monetary cost; repeated per-command ceilings are not a cumulative ceiling.
Measured, estimated and unknown usage must remain distinguishable.

**LIM-4.** Safety supervision, stopping, evidence retention and settlement remain
owed on task timeout. A timed-out test is not passing evidence. Ordinary development
verification accounting must not become an extra owner gate merely because an
old cumulative stopwatch allowance is exhausted or historically unknown.

**LIM-5. Finite native Run control (owner 2026-10-29, W321608).**
A versioned per-Run contract MUST persist the admitted correction-round allowance
and stage/Run wall deadlines. The selected first documentation profile permits
one implementation and one independent review with zero correction rounds,
4800 seconds per stage, 9960 seconds per Run, 3600 seconds per provider invocation
and 900 seconds per verification command. Stage time starts at execution admission,
before preparation; Run time starts at durable accepted creation and includes
queue time. These explicitly selected limits may end an otherwise valid long
invocation earlier than its native resource-token expiry; they do not enlarge or
replace that expiry. A changes-requested verdict remains a verdict, not acceptance
or authority to open a prohibited successor. Reuse existing correction-policy
owners where applicable.

An explicit cancellation that observed the exact implementation episode may retire its attribution-held, frozen `unable` result when custody and retention are verified. “No new candidate” here means no candidate is published or accepted by retirement; retained failed-turn commits are preserved under the retained-proposal extension below. The manager fences the exact assignment, excludes all remaining writers, releases the implementation line, and finishes governed cleanup against the original reservation. Uncertain identity or writer safety holds settlement across restart. The frozen failure and prior review verdict remain readable. This retirement publishes no candidate and schedules no further work.

The retained-proposal cancellation assignment (2026-11-29, Job
94f6c0a9-W167218635092623103689962756918744341401) extends that ending to an
unfinished proposal from the same frozen `unable` turn. Before releasing its
writer, prove the exact retained envelope, output custody, proposal base and
head, bundle correspondence and original line ownership under writer exclusion.
An advanced head is preserved as failed-turn evidence, without checkpointing,
acceptance or integration. Replay settles the original reservation once and
preserves the timeout, attribution failure, prior checkpoint and review history.
The unchanged-entry no-proposal ending remains supported.

**Cancel cleans up (owner ruling 2026-12-17, Job 06A; supersedes 05L-D's
"job cancel stops no preparation worker and releases no capacity"; re-scoped by
the owner 2026-12-19 12:30).** Baton may fail to finish
a cancel automatically; the owner and copilot always have a supported path
(Baton or Docker commands, never store edits) to finish it safely.
- **H1 (happy path, automatic).** Every tick, for each attempt of a cancelled
  or deadline-ended Run, the serving manager runs the cleanup in order: finds
  the containers by the attempt's Docker label
  (`baton.v12.runtime_attempt_id`), stops and removes them by inspected id,
  returns the attempt's custody and workspace token, releases its target lease
  or entry and its capacity. A journalled start whose label query lists no
  container returns its unbound workspace token on that empty answer.
- **H2 (final check).** `job status`, `job cancel` and the TUI read the result
  from current facts on every read: the runtime axes as Docker last answered,
  the token, the allocation, the integration capacity root and members, the
  target lease and entry (also an entry still queued with no lease), a
  preparation worker's container, custody and token, and an attempt fenced
  before it started. Only when nothing is held does the Run show
  `CANCELLED` with its cleanup done; never otherwise.
- **H3 (hiccups).** Once the cleanup has run and anything is still held (a crash
  or restart mid-sequence, Docker unavailable, an unidentified container, an
  apply held for inspection, an apply already published, a failed final
  check), the Run shows `CANCELLED -- cleanup needs attention` and prints, per
  leftover, the supported commands as argv: `docker ps --all --filter
  label=...` and `docker rm --force <id>` for a container; `run settle-attempt
  R --phase P --attempt A`, which runs the same cleanup again whatever is
  recorded and then the final check (refusing with the remaining commands),
  for custody, token, membership, lease, entry or capacity (for a managed
  apply it first runs the integration step the tick owes it, so an already
  published apply is settled by its own recovery; an attempt fenced before it
  started is settled by the fence's owner first); and `attempt
  end-integration --attempt A` for an apply held for inspection. Later ticks
  retry by themselves; there is no special resume logic.
- **Never undone.** A published apply is settled by the integration's own
  recovery (the next tick, or `run settle-attempt` driving it), never by cancel. An apply held for inspection keeps everything
  until the owner's `attempt end-integration`, which abandons its lease and
  releases its membership and capacity; the target keeps its block and
  evidence (no supported act reopens a blocked target; pre-existing for every
  held integration ending).
- **Nothing ends it early (owner ruling 2026-12-20, Job I141).** Every path
  that records a terminal outcome for a cancelled Run (`job complete-run`, `job
  close`, `job finish`, `job archive`, `job satisfied-elsewhere`, the owner
  closure, mark-done, integration record and decline) refuses before any
  receipt or effect while its cleanup is outstanding (the H2 final check is not
  done), naming the leftovers and their commands (`run settle-attempt`). One
  guard decides it, from the same facts status reads.

D-l / Job 01I (2026-12-08) exercises both orders of these existing owners:
cancellation before ordinary cleanup, and cancellation resumed after explicit
owner settlement has already returned the exact token and released capacity.
The latter still owes retirement of the original line writer and the composed
ending, using the committed settlement custody and fresh writer exclusion. It
MUST NOT cancel a later assignment, publish the retained commit, invent a review
verdict or erase the original attribution assessment. Completed cancellation
makes that assessment historical, rather than an actionable Run hold.

For an attribution-held unable review, settlement alone remains distinct from
retry. The existing deliberate `start-phase` operation opens one fresh review
attempt on the same candidate; its old hold and any prior review rounds remain
historical. Independence, current admission gates and original clocks still
apply. See [operator recovery](STACK.md#held-unable-attempts).

**Correction-round bound — owner decision 2026-12-15 (Job 054).** After the
04R incident (Run e34175e3: 25 consecutive `changes-requested` rounds, each
re-dispatching an implementer that resubmitted the identical commit), EVERY
implementation-review Run has a finite correction-round allowance. A Run
admitted under a control profile keeps that profile's `correction_rounds`
(unchanged, immutable). Every other Run is bounded by the deployment's
configured `correction_rounds` (stage-execution configuration beside
`correction_policy`, set through install inputs; 0..100), default **5**. The
count is the existing committed correction operations over the replacement
lineage; owner-directed Starts and continuations do not count. No per-Run field
is persisted, so Runs admitted earlier read the default without an upgrade.

When the allowance is spent, a `changes-requested` verdict opens no round: the
Run HOLDS for the owner (a durable `run.correction-hold` record, a closed
`correction-hold` gate on every stage, write-side refusal at reservation). An
implementation attempt after `changes-requested` whose frozen candidate has the
same commit or tree as the rejected checkpoint holds immediately, before review.
A hold and a correction round from the same rejected checkpoint exclude each
other under the Run store's lock: exactly one outcome. Status publishes
`correction_hold` and the shared decision classifier shows DECISION with the
rounds used and allowance, the last verdict and its findings reference, and the
exits `run start-phase R --phase implementation` (exactly one more round; a
hold is current only while its bound episodes are live), `run thread ruling R`
(revise direction) and `job cancel J`. This applies to profiled Runs too: their
spent zero allowance now holds visibly instead of only declining. See
[operator guide](STACK.md#correction-round-holds).

**Correction receives the complete review (Job 05H; owner 2026-12-16).**
Every implementation attempt that answers a `changes-requested` verdict (a
correction round, a restored conversation, a retry of either, and the owner's
continue after a correction hold) receives that verdict's findings text and
every attachment its review response listed, read-only beside the task, from
the review attempt's sealed response custody and each bound by SHA-256 digest
in a journalled index (`correction-attachments.json`). The prompt names each
file, where to read it and its digest, and asks the implementer to answer every
finding as fixed or disputed with its reason in
`attachments/correction-answers.md`. The bounds are the uniform response
contract's; past them delivery refuses with its fix and never truncates. A
review whose findings cite an `attachments/...` file its response does not list
is refused at publication with the fix the reviewer's repair turn can make.
The attachments are journalled before the findings and before a restore's
binding, and findings are never delivered without the index. Absence of
attachments is legitimate only when the journal positively says the attempt's
correction was composed before this rule (its findings delivery or restore
binding is journalled and no attachments delivery is): that attempt keeps its
findings-only prompt and continues across the upgrade. Every other input root
or binding lacking the index refuses before launch, naming the exit filled in
for its Job and Run: `job cancel J --reason <reason>` then `job replace-run J
--expect-run R --request-id <id> --reason <reason>`, the request id derived
from the refused attempt.

**Proposal for owner decision — provider failure classification (not selected).**
Prefer a typed faulted exchange for a positively observed provider deadline kill
with no usable response, and for a positively identified authentication failure
such as HTTP 401 with no response. This would distinguish execution failure from
an answer that failed attribution and make failure-oriented settlement diagnostics
more direct. It must still retain partial commits, stdout/stderr and attribution
observations, and must not infer absence of effects from empty stdout. A 401 must
come from a structured provider/adapter classification, not arbitrary stderr
matching. The trade-off is a change to exchange/retention contracts and historical
compatibility, including preserving partial work before a fault with no manifest.
Keeping answered/unable plus an attribution hold avoids that contract change but
requires the explicit retirement/retry paths above. This implementation keeps the
current classification; owner selection and separate implementation are required
before changing it. Neither classification authorizes automatic retry or proves
runtime cessation.

Owner 2026-11-22 additionally selects immutable `native-handoff-heavy/1` for
future implementation/review Runs: 7200 seconds per provider invocation,
9000 seconds per stage and 21600 seconds per Run including queue time; ordinary
verification remains 900 seconds. Preserve the existing clock origins, zero
correction rounds, one resolved clarification continuation, retry and shutdown
policies. Select the matching per-Run provider override through existing
admission; do not change verification defaults or reinterpret any old admission.
The existing `native-handoff/1` and Stage 1 recovery profiles remain unchanged.
Decision: [approved heavy profile](../../work/records/2026/11/finding-v12-heavy-native-profile/FINDING.md).

The first deadline or explicit cancellation MUST durably fence future admission
and order cessation of the exact active execution through existing owning APIs.
Expose installed instance/Run-addressed cancellation: pending/queued cancellation
retires admission; active cancellation targets the exact generation. Persist stable
request identity and fences before external effects. Replay, late launch replies,
concurrent admission and restart MUST NOT reopen cancelled work or stop a
replacement generation. Supervisor stop is not cancellation.

Allow 120 seconds for a bounded shutdown attempt after the trigger, reported
separately. If cessation cannot be proved, report unresolved shutdown, retain the
hold and continue supported reconciliation. Neither that interval nor a manager
outage proves cessation, frees capacity, deletes output or supplies a hard shutdown
guarantee. Persist trusted elapsed-time evidence across restart and correction;
never reset admitted deadlines. Ambiguous timing or runtime state holds admission
and reports uncertainty. Independent review, human acceptance, retained results
and stopped-failure settlement remain distinct.

This explicitly selects bounded aggregate Run control under LIM-3, superseding
its previously unselected status for this contract only. General cumulative cost
accounting, role pools and advanced shared-capacity scheduling remain separately
scoped. It authorizes development, not build, installation, live execution or
cutover. Decision: [W321608 owner ruling](../../work/records/2026/10/finding-v12-development-coordination-pilot/FINDING.md#2026-10-29--owner-selects-finite-native-job-control-e383183).

## 15. Operator surfaces and durable records

**OBS-0. Routine task startup (owner 2026-10-20).** Routine preparation and
startup MUST take at most 60 seconds from receiving the task description and
selected input files to the assigned agent starting substantive task work.
The routine path MUST NOT require script authoring, test writing or bespoke
execution-packet engineering. Task thinking, coding and verification after
startup are separate and may take 30 minutes. Do not exclude per-run packet
engineering by calling it task work. Acceptance measures the whole routine
path, including input handling, configuration, validation and launch, rather
than only helper runtime. Report interval endpoints and supported-environment
assumptions explicitly; do not hide preparation outside the interval.
This supersedes an interpretation that a reusable preparer alone meets the
startup outcome while routine runs still require programming. Existing
isolation, enforcement, execution selection and independent acceptance remain
required. Decision: [rapid startup](../../work/records/2026/10/finding-v12-standard-next-run-path/OWNER-RAPID-START-20261020.md).

**OBS-0a. Install once, automatic preflight and recovery (owner 2026-10-21).**
Privileged account, credential, ACL, storage and narrow admission provisioning
MUST be handled by installation tooling as one-time installation. Routine
starts, failures and retries MUST NOT require operator-authored shell/Python
procedures, repeated account creation, credential copying, ACL setup or sudoers
editing. The launcher MUST create and validate required output directories and
other launch prerequisites before consuming a run selection. Supported recovery
MUST preserve evidence and isolation without repeating installation. Routine
preparation remains input-only and subject to OBS-0's whole-path 60-second limit.
Further manual reprovisioning requirements are product defects, not normal
operator steps. Historical manual provisioning acceptance does not establish
this product outcome. This supersedes interpreting those procedures as the
routine workflow; it does not authorize a live invocation, clearing consumed
receipts or weakening isolation. Decision: [install once](../../work/records/2026/10/finding-v12-standard-next-run-path/OWNER-INSTALL-ONCE-20261021.md).

Owner clarification 2026-10-28 (W371075): fresh installation prepares and
validates the configured launch/storage prerequisites and initializes required
stores through their owning APIs before reporting success. Existing-instance
prerequisite validation is application-read-only and reports failures without
repair or implicit migration. Standalone observation accepts the installed
instance selection without operator-authored environment setup; conflicting
selections refuse. Whole-path startup measurement includes work before queue
insertion and ends only at attributable substantive task activity. Dispatch,
receipt and query timestamps alone are insufficient; absent endpoints remain
unknown, and simulated evidence does not certify live startup latency. These
requirements preserve OBS-0's 60-second bound and OBS-1's SQLite sidecar allowance.
Decision: [joined startup ruling](../../work/records/2026/10/finding-v12-workflow-fragility-assessment/findings/finding-routine-startup-prerequisites-plan/FINDING.md).

**OBS-1.** Structured command/JSON surfaces own mutation. The initial v12 monitor
is read-only and shows Jobs, with runs, stages, workers, attempts, tokens/expiry, gates,
activity, results, diagnostics and outstanding cleanup in detail. Merely viewing status
must not claim, renew, reconcile, acknowledge, retry or delete anything.

Owner clarification 2026-10-18 (W316915, 01:24:52Z) supersedes the earlier
filesystem-no-writes clarification: status opens existing databases through
validated SQLite read-only connections and does not change application data or
schema, initialize or migrate stores, or fall back to writable access. SQLite's
normal sidecar and locking behavior is acceptable. If read-only access fails,
report the failure clearly; successful reading of every filesystem permission or
WAL/sidecar configuration is not required. No custom snapshot reader is required
merely to avoid SQLite-managed filesystem effects.

### Jobs are the everyday user model

**OBS-J1 (owner 2026-12-09, reaffirmed 2026-12-11).** Users create/schedule,
inspect status, mark done, close and archive/restore a Job by its stable display
ID. The normal list, monitor and TUI have one row per Job, including parked Jobs
and closed unarchived Jobs. The Job name and display ID survive every replacement.
Runs, their UUIDs, phase attempts and lineage appear in detail and explicit
recovery actions. Do not create a second index row when a new Run is selected.
An active row uses the selected/acting Run's evidenced progress and names a
pending replacement barrier; it must not hide a still-unsettled old Run merely
because the successor is queued. Unbound historical runs have a separately
labelled diagnostic view, not fabricated Jobs in the normal list.

Closed Jobs show exactly one of **DONE**, **SATISFIED**, **CANCELLED**,
**REJECTED**, **UNSATISFIED** until archived. These are presentation outcomes
from authoritative disposition, not new wire states: DONE is qualifying canonical
success under JR-6; SATISFIED is `satisfied-elsewhere`; CANCELLED is owner
cancellation; REJECTED is explicit rejection (including declined integration);
UNSATISFIED is closed without delivery or another qualifying disposition.
Retain the original disposition code, reason, failed phases and receipts in
detail. A failed Run alone does not close its Job. A conflicting or missing
historical closure outcome is reported as unavailable, never guessed as DONE.
Run-level historical wording such as NOT INTEGRATED, DISMISSED or MANUAL · CLOSED
remains evidence in detail, not the closed Job's index headline. Mode, archive
filter and historical failures must not lengthen that one-word outcome.

**OBS-J2. Job archive and restore (owner 2026-12-09; reaffirmed 2026-12-11).**
Archive applies to the Job (formerly Work), hiding it and all its runs from
normal lists. Authenticated `job archive JOB` and `job restore JOB` are CLI
visibility operations with stable operation IDs and exact replay, shared across
all read surfaces and restart. Only a closed Job whose every Run has ended may
be archived. Pending replacement, active/uncertain runtime, outstanding launch
or unfinished ending refuses by naming the Run/operation; closure alone cannot
prove these have ended. A closed Job with zero runs may be archived. Archive
never closes, cancels, settles, marks done, deletes or frees resources. Restore
only restores visibility; it never reopens the Job, clears a hold or dispatches.

Default views hide archived Jobs; archived/all filters and direct Job lookup
show them with full run history. History, receipts, dependencies, completion
provenance, source, result and review evidence remain unchanged. Archive and
restore serialize with closure/replacement at the Job authority and preserve
original operation receipts on replay; changed intent refuses. The TUI remains
read-only. Archiving an individual Run is at most a detail-view nicety, never
the Job lifecycle or an eligibility gate.

This explicitly supersedes the November 30 per-Run archive model and its
December 6 DONE extension, and the December 9 initial 01L brief's “archive stays
per-run visibility” sentence. The later December 9 archive ruling, reaffirmed
December 11, selects Job-wide visibility. Existing per-Run archive receipts and
flags remain unchanged historical detail; they MUST NOT silently archive an open
Job or all of its sibling runs. New Job archive state defaults visible unless
there is an explicit Job-level archive decision. Conversion may expose the old
flags in detail without inferring a new owner act.

**OBS-J2a. Host Runs end with their Job (owner ruling 2026-12-16, Job 057).**
"SATISFIED is done, so archive should just work out of the gate." A Job with a
terminal outcome (closed satisfying, satisfied-elsewhere, done or any other
close) archives with one owner archive command. A MANUAL host Run (SCH-2h) has
no worker to stop, so the owner's archive of such a Job, or the Job's closure,
ends it: each host phase still open finishes with outcome `superseded`, the Job's
outcome (and a satisfied-elsewhere Job's typed evidence) as its evidence and the
act's reason as its note, then the host Run closes; every step is an ordinary
attributed host record and an exact retry replays. Archive ends host Runs only
after every other archive condition passes, so a refused archive ends nothing.
This narrows "Archive never closes": archive still never closes a Job, cancels,
settles, marks done, deletes or frees resources, and only a Run with worker
stages that are admitted, running or queued blocks archive, naming `job cancel`
(07H, OBS-J2d: so does every other Run that is not terminal, naming
`job complete-run`).
Closing a host-fixed Job is one owner command: `job close J --outcome satisfying
--evidence <commit>` on a Job whose only Runs are host Runs takes no Baton
candidate; it ends the host Run and closes the Job with the existing
satisfied-elsewhere citation (kind main-commit unless `--evidence-kind` says
otherwise), shown SATISFIED. A Job with scheduled Runs still closes satisfying
only with its reviewed candidate.

**OBS-J2b. One owner command finishes a Job (owner ruling 2026-12-16, Job 059).**
"A Job closes (and archives) as soon as its fix is committed on main, without
waiting for a deploy." `job finish J`, `job archive J` and `job restore J` take
only the Job ID: the instance is the command's own installed instance, the
participant the installed owner binding, the request id is generated (and
printed) when omitted, and the rationale is defaulted; reruns report
`already ...` and exit 0. `job finish J` records what main proves, then
archives: an accepted Baton candidate (the same accepted state the status
headline INTEGRATE reads) found on the Job's source branch, also
inside a batch commit (04D), is recorded integrated; a host-fixed Job closes
satisfied-elsewhere with the commit its host phase recorded, or else the newest
commit on the branch whose subject ends with a parenthesized Job list naming
it, e.g. `(057, 058)`; an already closed Job only archives. A Job that never
had a Run closes satisfied-elsewhere with `--message` as its reason and the
typed `owner-statement` evidence naming the stating owner (owner ruling
2026-12-21, 08X): there is no commit, Job or Run to cite. The message is the
owner's decision, so a commit on main naming the Job does not override it
(only an explicit `--commit` does); `--message` and `--rationale` together are
refused, the message being the recorded reason; a statement names the closing
participant and no one else; and a finish by a participant without `close`
refuses with the owner repair and the same finish as the owner. Export, load,
`job status` and the status row (`SATISFIED · owner statement (<owner>)`) carry
and show it. Anything main cannot
prove refuses with nothing changed, naming where it looked and the missing
operand (`--repository <path>` or `--commit C`). Main is read, never fetched or
changed, in `--repository <path>` (remembered for the instance once a finish
succeeds), else the recorded repository, else the Job's source mirror and each
local-path `origin` behind it. When main names the Job
but holds other bytes than the reviewed candidate (a host fix or an edited
batch), the refusal names `job complete-run <J> --run <R> --message <text>`
and then `job finish <J> --commit <C> --repository <R>` (OBS-J2d supersedes
the decline this paragraph described: finish never declines a candidate). A branch lists a target revision when the revision is reachable
from its tip in the target repository itself, never in a source mirror.
`job decisions J` takes only J and derives the due owner act from the same
accepted state, so it agrees with the status headline.

**OBS-J2d. Every Run terminal before a Job closes; the owner completes a Run (owner RULINGS 2026-12-17, 2026-12-18, 2026-12-19, Job 07H).**
ONE decider: `admission_drain.run_states(store, runs, observation)` answers
`(live, terminal, disposition)` for exactly the Runs asked about (it reads only
their rows, never the whole store), and NO other code decides Run liveness,
terminality or disposition. Every reader asks it: `job complete-run`, the owner
closure, the close, satisfied-elsewhere, finish and archive gates and their
exits, `job decisions`, archive's Job outcome, `pool remove-worker`, `pool
check` (also `--inputs`), worker retirement, the producer check, deployment
preparation and manager pool activation. **terminal**: a final disposition --
COMPLETED or closed by the owner, integrated, declined, DONE, superseded, a
closed host or MANUAL Run -- or a committed cancellation whose shutdown the
cancellation owner reports `complete` (only once its final check finds
nothing left: a fenced never-started claim becomes terminal on the pass that
releases its custody and capacity; every reader judges that from the same
cleanup facts, its workspace token included), or, when not live, a failure of
a Run with no cancellation (a cancellation whose cleanup is not done is never
terminal). **live**: otherwise, a worker executes R
(an unreleased allocation, a pending dispatch intent or episode ending of an
attempt whose allocation is not released, an executing stage whose observed
runtime has not ceased) or execution is still owed (a stage not ended, not
held and not failed). Anything else is neither (INTEGRATE, an owner
hold, an identical-resubmission hold, an offer that lapsed before claim with
nothing owed). The disposition names a terminal Run's final disposition
(`completed`, `closed`, `integrated`, `declined`, `done`, `superseded`,
`host-closed`, `manual-closed`, `cancelled`, `failed`). It is read with the
manager's observation wherever a control store is held. A terminal Run pins
nothing: its role bindings and unreleased allocations are not counted by
removal, recomposition, the producer check or activation.

A Job may be closed (`job close`, `job satisfied-elsewhere` -- whose
`--authority-store` is resolved to its real path before deciding whether the
gate applies), finished or archived only when EVERY Run is terminal. Each
refusal names, as argv exits, `job cancel J --run R --reason <text>` for a live
Run and `job complete-run J --run R --message <text>` for any other, and
nothing is done. `job finish` takes no historical shortcut: on a closed Job --
archived or not -- it refuses the same way while any Run is not terminal (the
field's closed, archived Jobs), and every refusal where a commit cannot be
found also names the per-Run exits. No command closes a Run implicitly: a Run
the owner holds is refused naming `job complete-run`. The ONE exception is a
MANUAL host Run (057, OBS-J2a): it is not counted, and the closing or archiving
act ends it.

`job complete-run J [--run R] --message TEXT [--request-id O]` is the supported
way to make a Run that is not live terminal: on an open or closed Job it
records the Run COMPLETED with the owner's free-text message (a commit or
anything else), attributed to the owner, with no commit proof and no retained
candidate. A failed Run may be completed too (its work was done elsewhere);
any other terminal Run answers `already terminal`. It is an owner closure of
the Run (no take-manual-control is needed; the scheduler admits nothing more
for it); a live Run refuses naming `job cancel`. An exact replay is looked up
by its request id BEFORE a Run is selected, so it returns the original receipt
even after another Run (a host Run) was opened; a rerun with the same message
answers `already completed`. Status, `job status`, the TUI and the viewer show
the Run COMPLETED with its message, and `job decisions` reads the Run's
disposition from `run_states`: a terminal Run (completed, cancelled -- even
with an older accepted verdict -- or any other) makes closure due, never
INTEGRATE. `job record-integration` refusing because the kept
candidate is gone names `job complete-run`. With every Run terminal, `job
finish J` succeeds in one command and never goes through candidate proof: a
closed Job archives; an open Job closes satisfied-elsewhere citing the
delivering commit (`--commit C`, else the newest commit on main naming the
Job), else the owner's `--message TEXT` (else the newest completion message)
citing its Run (evidence kind `job`) -- or, when its only Runs are ended MANUAL
host Runs, citing the last of them -- then archives; with neither it refuses
naming both forms. A Job whose one unsettled Run has an accepted candidate is
still finished by recording that candidate integrated, unchanged; when main
does not prove it, the refusal also names that Run's exit. Finish never ends or
declines a Run itself.

**OBS-J2c. A closed Job's row is its outcome and evidence (owner ruling 2026-12-16, Job 05A).**
A closed Job's row (TUI list, `status`, viewer list) shows only the Job's
outcome and its evidence: the satisfied-elsewhere citation, else the commit its
Run was integrated at, e.g. `SATISFIED · ef0e36a4` or `DONE · 2357e7c3`;
cancelled and rejected show the word alone. A Run candidate's disposition
(declined, not integrated, integrated) belongs in the Job detail under its Run.
Only a Run still executing (cancellation not shut down, an open host phase, a
live or admitted attempt) keeps its headline in the row after the Job's word.

**UX-V1. User vocabulary is Job and Run only (owner ruling 2026-12-16, Job 05A).**
Every user-facing command, flag, help text, message and JSON key says Job
(display ID) or Run. Old spellings refuse naming the new one; no alias is kept.
Renamed flags: `--job-id` (a new Run's UUID) is `--run-id` and `--work-scope` is
`--job-scope` on `job create` and `job schedule`; `--work-id` is `--job` on
`run fresh-attempt` and `pool compose-worker`; `view --job` is `view --run`.
`job decisions J` reports the Job under `job` (`id`, `display_id`, ...).
Persisted identifiers and schema names (`<8hex>-W<n>`, `work_id` columns,
evidence kind `work`) are unchanged.

### Worked Job 00H example

This is a normative worked scenario, not a claim of a live run or settlement.
Use `e91df7bc` only as the supplied shortened reference; all operations resolve
and bind its full existing UUID. Initially Job `00H` has that Run with its
recorded credential/recovery hold. The index has one row, `00H`, and its detail
shows the hold, original input/review base, retained head, attempts and decisions.

The owner records `job replace-run 00H --expect-run <full-e91df7bc-uuid>` with
operation R and a fresh Run UUID S, unchanged acceptance and explicit input pins.
The API records R and S even with the Scheduler stopped/draining. The same R
returns S; a competing request expecting e91df7bc loses. The single `00H` row
shows replacement waiting; detail shows both e91df7bc's hold and S's barrier.
Old `start-work` replay still returns e91df7bc, not a third Run.

Prove the original runtime cannot write, fence publication, account for any
integration, retain the failed output, and settle the exact old reservations.
After drain ends and other gates pass, S obtains its own workspace and eligible
workers exactly once. A fresh independent reviewer receives prior rounds and
outstanding decisions; the old hold remains historical once actually resolved.
S's failure would leave 00H unresolved. If S instead receives qualifying canonical
DONE, record S and that receipt as 00H's satisfying Run. Dependents pointing at
00H now observe completion without an edge rewrite (and still check their exact
source requirements). The one index row shows DONE. `job archive 00H` hides that
row and both runs only after closure and all run endings; `job restore 00H`
returns the same DONE row with both runs and receipts unchanged.

**OBS-2.** Separate configured/reported activity from manager-observed evidence.
Show reserved, starting, command-published, receipted, running, answering and
retained-result states with observation time and freshness. A live container or
claimed Job alone must not be rendered as proof the model is doing useful work.

Owner clarification 2026-11-19 (W385263): the installed publisher's versioned
JSON snapshot is the shared observation interface for status, monitor and the
future TUI. Their shared read model owns interpretation and freshness; readers
do not independently collect Run activity. The selected first increment reuses
existing schemas and sources, keeps CLI execution and existing service-health
checks, and adds no telemetry collector or TUI. Snapshot observations at least
30 seconds old are stale (owner 2026-12-16; was 15), independent of UI refresh frequency. Reads do not
refresh timestamps; publication time does not refresh old activity. Preserve
attempt attribution, known zero versus unknown, and distinct snapshot/activity
ages. This selects Option A, not the original full-envelope migration or later
CLI event parsing/metrics proposals. Decision and bounds:
[shared liveness approval](../../work/records/2026/11/finding-v12-shared-work-liveness/FINDING.md).

Owner selection 2026-11-25 (W386308): a single-instance read-only TUI is the
first operator interface built on that snapshot and shared read model. It reads
the published document only, takes every word from the read model, and performs
no act; leaving it does not affect execution. Decision:
[read-only operator TUI](../../work/records/2026/11/finding-v12-readonly-operator-tui/FINDING.md).

Owner revision 2026-11-26 (W321608) supersedes the periodic file as the normal client interface selected by W385263 and W386308. The shared read model still owns interpretation and freshness, including the 15-second staleness threshold. Observation remains read-only. Retire the periodic publisher only after accounting for its remaining consumers and service readiness checks. The shared library MUST expose durable Run state through a read-only API with all instance services stopped. CLI and TUI query that API for normal operation. A caller may serialize the same read as versioned JSON on demand or replay a retained export. Reads must preserve original observation times, report unknown live activity honestly, and never start services or execute work. The acceptance case includes a newly queued Run and prior results with no published status file. [Owner ruling and adoption plan](../../work/records/2026/10/finding-v12-development-coordination-pilot/FINDING.md).

Owner clarification (W385263): operator surfaces MUST distinguish a
planned phase from an admitted attempt. An identity that exists only
because a phase was planned MUST NOT be presented as an attempt or as
execution. A phase's plan position is reported from the plan and its gates
and is independent of execution evidence.

Admission is reported only from recorded evidence of an admission act.
Where the reader's evidence is insufficient the answer is `unknown`;
absence of evidence MUST NOT be reported as never admitted or never
started, and a reported state alone MUST NOT stand in for that evidence.

Every fact reported about an attempt MUST be bound to that exact attempt
by recorded evidence. Surfaces keep these facts distinct and report each
only from its own evidence: a runtime was recorded; a command was
accepted; execution started; a provider invocation started. An attempt
MUST NOT be described as started or running before its execution start is
attributably recorded; a recorded runtime or an accepted command is not
execution start. Provider start is reported only where a provider
invocation is recorded. Phases that execute without a provider are
reported from their own execution evidence, and the absence of provider
evidence MUST NOT be reported as execution not having started. Observed
activity and recorded output are observations and MUST NOT by themselves
be presented as proof that a model ran.

A requested or ordered stop is reported as stopping. An attempt is
reported as stopped only when its cessation is positively recorded. An
attempt fenced before its execution began is reported as cancelled before
start, which describes that attempt and not the cancellation of its Run.
An exceptional execution ending without such evidence is reported as
failed, with its recorded reason.

Decision record: [W385263 A1 approval](../../work/records/2026/11/finding-v12-shared-work-liveness/FINDING.md).

**OBS-3.** Failures have a bounded typed cause, exact attempt/operation, originating
component, observed time and safe diagnostic locator. Missing authority, engine
unavailability, malformed worker output, provider failure and genuine code defects
must not all become an unexplained “failed”. The manager must report failures even
when the agent cannot send a final message.

**OBS-3a.** Known role-adapter declaration failures cross the current matched
worker/host boundary as a closed versioned payload: declaration-set-invalid,
declaration-name-unsupported, role-output-missing or other-role-output-required.
Bind the payload to the exact commanded operation and validated attempt history;
arbitrary exception text, provider content and rejected values never become public
diagnostic prose or identifiers. Existing attempt diagnostics and read-only reports
expose this evidence separately from cessation, token release, cleanup and acceptance.
Observation time is not failure occurrence time. Missing evidence stays absent or
unavailable; unsupported formats refuse without downgrade. This delivery targets
fresh development instances with independently evidenced current worker/host pairs,
not legacy execution, historical-format compatibility or migration. Existing artifact
identity and release evidence bind the matched pair; no separate general qualification
framework is required. A refusal report neither proves cessation nor authorizes retry,
resource release, acceptance or success.

**00S owner clarification (2026-12-08).** The terminal and declaration codes
remain closed. An optional diagnostic bound to the same attempt and operation
may additionally show a quoted, source-labelled exception message (one line,
at most 2 KiB). Preserve Baton refusals and known adapter reason codes. For a
provider or library message mask credential-shaped text. Protect registered
credential values on both surfaces. The full, bounded traceback belongs only
in the attempt's permission-controlled worker.stderr log.

**Job 024 owner ruling (2026-12-11).** A new unable response requires a
cause category (`dependency/tooling`, `environment/resource`, `test-failure`,
`other`), a one-line reason, the failing step and known failing test IDs.
Owner option B (2026-12-11): task verification MUST run with provider
credentials absent or unreadable to that process before its bounded stdout/stderr
tails may enter the result. Masking is a backstop, not the credential boundary.
Where credentials remain readable (including agent-turn output), preserve the
existing withholding. Status, published observations, TUI and review input carry the same
one-line cause. Raw attempt logs survive settlement; unavailable storage must
be reported truthfully. Historical results without these fields remain readable.
This supersedes the earlier exclusion of verification output from result
artifacts only for these bounded redacted diagnostics; it grants no permission
to disclose credentials or turn producer claims into acceptance.

**OBS-4.** New v12 dossiers are a flat set of stable canonical locations. Job
containment, dependency, promotion and routing live in authority, not directory
ancestry. Existing permanent records retain their locators. Disposable navigation
indexes are views, never lifecycle state. A dossier has one owning Job.

**OBS-5.** After resume, read the current canonical scope, checkpoint, handoff,
latest review and new discussion/obligations. Expand into history when those are
stale or contradictory. Human-owned WIP commits are useful after major accepted
milestones and before context replacement; recommend them with a useful message.
They are recovery aids, not acceptance evidence or mandatory continuation gates.

Owner ruling 2026-12-11 (Job 021): a ready stage waiting only for reserved
worker/principal capacity MUST display WAITING (one word), never BLOCKED.
This supersedes the earlier QUEUED wording for that display case; scheduler
QUEUED semantics remain unchanged. BLOCKED means an action is needed. Status
text and the TUI MUST name a pending owner act and its command, including owner
Start after an answered request on a MANUAL Run. Outstanding deferrals MUST
show their act and message in Run detail and a short reason on the index line.
These are read-only observations, not scheduling authority.

Owner ruling 2026-12-24 (Job 0AN): an observed agent exit with no recorded
refusal is HANDOFF, `<phase name>: agent exited N min ago; recording its
hand-in`, the normal gap while Baton records the phase's end. N runs from the
exit as first observed to the snapshot's one instant and is left out when not
known. No timer changes the word: a HANDOFF that stays is itself the alarm. A
recorded refusal of the owed act is BLOCKED naming it. The rule is the model's;
the TUI shows its word and detail.

Owner ruling 2026-12-16 (Job 05B): QUEUED means one thing, waiting for a
resource (a worker, account or capacity) that exists and can free up. A Run
whose phase can never be admitted with its frozen inputs is not QUEUED: it is a
pending owner decision naming the filter that emptied the candidate set
(profile, independence, provider diversity, nomination, a bound worker that left
the pool, or only closed/retired workers) and the commands that resolve it.
Nothing may sit silently stuck. Creation and `job schedule` refuse a selection
whose review no eligible worker could ever take, naming the fixes (change or
drop `--review-profile`, add a reviewer of another provider, or
`--provider-diversity preferred`). Busy capacity remains WAITING. A ready phase
whose only candidates deliver an account paused for this instance (SCH-6b, Job
05U) is WAITING too, naming `account <A> is paused` and the exact
`account resume` command.

Run headlines aggregate the published phase facts. Failure has first priority,
then a pending owner decision (with its cause on the following line), a recorded
cancellation request, active work, confirmed admission and ready work, in that
order. ADMITTED applies when admission is the furthest confirmed progress.
BLOCKED requires a closed dependency path from each unfinished phase to a named
external dependency. Each phase retains its own position,
dependency and attempt cessation evidence. A stopped attempt alone does not
imply a pending owner decision. When every phase of an ordinary Run is done, the
headline is ALL PHASES COMPLETE (owner 2026-11-26, W385263). It replaces the
earlier UNKNOWN for that case. When a durable review verdict is bound to this
Run's own review attempt and to the candidate checkpoint the review examined,
which is still its line's current checkpoint, show the verdict beside it, for
example ALL PHASES COMPLETE · REVIEW ACCEPTED. A missing, ambiguous or unreadable
verdict, or one for another attempt or checkpoint, shows no verdict and never
yields REVIEW ACCEPTED. The [M386422 headline ruling](../../work/records/2026/11/finding-v12-shared-work-liveness/FINDING.md) (owner 2026-11-26) adds two headlines
for an ordinary implementation and review delivery:
- INTEGRATE (owner 2026-12-24: the status word formerly READY FOR
  INTEGRATION; its detail, the accepted candidate and the command that writes
  its diff, is unchanged) applies when all required phases have finished, the
  exact current candidate is retained and importable (the line's
  integration-eligible accepted checkpoint), its matching verdict is accepted,
  no blocking hold remains, and no integration disposition has been recorded.
  ALL PHASES COMPLETE stays the fallback when only
  completion is established.
- DONE applies once the owner records integration of the Run's accepted
  candidate through the shared API or CLI (`job record-integration J`).
  REV-9 defines the adapter proof for the selected target revision. An exact
  retry returns the original receipt. The recorded disposition replaces
  INTEGRATE with DONE for an integration receipt or NOT INTEGRATED for
  a decline. REV-8 governs conflicting dispositions.
  The verdict and phase evidence stay readable.

Neither headline is produced by phase completion alone. MANUAL Runs keep their
owner-close rules (SCH-2m). Status, monitor and TUI read the verdict and the
receipt through the one shared read API, also with services stopped. Snapshot
freshness qualifies the entire observation (W385263).

A review held for no usable report MUST expose the worker's closed observation
(missing, empty, malformed, unclassified, usable or not-read), read only from
sealed and re-measured review-log evidence. Status, monitor list and monitor
detail MUST share their phase-row wording. Missing, empty and malformed have
specific sentences; unclassified and qualifying historical logs show
"Review held: no usable report". Unbound evidence stays unknown and supplies no
sentence. The held conclusion carries the same typed observation and words.
Attribution holds keep priority, with both evidenced facts visible when present.
This observation changes no verdict, retry, owner item, cleanup authorization or
Run headline (owner ruling M386301, 2026-11-25).

### CLI realignment — complete installed command inventory at 58c2f95c

This is a target layout, not a claim these verbs are implemented. The installed
entry is `baton-v12-stack`; omit that prefix in the table. Revalidated against
`tools/stack_command.py`, its delegated parsers and
`tests/fixtures/command-entry-points.json` at
`58c2f95c089bc522f1090dce0dbf6733074dacf9`. The fixture omits top-level
`identity`, help and version because they do not take mutation operands; include
them here. Capture exists as an Authority API, not an installed `work capture` <!-- historical -->
parser at this base. No new behavior may be inferred from a renamed parser.

Notation: **J** = existing full Work ID or its exact stable display ID;
**R** = existing Job UUID; **A** = exact attempt ID; **P** = admitted phase name;
**O** = retained request ID, spelled `--request-id O` on every command (035); **I** = installed instance selector.
Every mutation still requires its authenticated authority and replay identity.
A display ID resolves exactly in the selected Authority; ambiguous/foreign IDs
refuse, never prefix-select a Run. Names are not identifiers. Target Job actions
resolve and pin the current selection revision once; a concurrent replacement
must refuse/reconcile, never retarget the effect to the new Run silently.

**Installed, 2026-12-15 (01L S6a-S6e; owner RULINGS 2026-12-15).** This
supersedes "This is a target layout" above: the third column now records the
INSTALLED spelling, generated from the one rename table
(`tools/cli_renames.py`), and the first column the former spelling, which is
refused naming the full installed command line. Rows still marked "not
installed" or "pending" name a later slice. The owner's 2026-12-15 rulings: the
host-run verbs are `job open-host-run J` and `run add-/start-/note-/finish-host-phase R`
(owner 2026-12-18, 07D: `job end-host-run J` ends the Job's open host Runs, an
open host phase finishing `superseded`, without closing the Job, which is listed
by its own row again, PARKED for a parked Job; `job cancel J` on a host Run names it);
(owner 2026-12-18, 07H: `job complete-run J [--run R] --message TEXT` marks a
Run that is not live COMPLETED with the owner's message, OBS-J2d);
`job withdraw-replacement J --expect-run R`; `run recovery-item` and
`run recovery-decide` take no R (keyed by `--failure`); `run settlement-remove R`
requires R; there is no `run retry-attempt`; `run fresh-attempt R` keeps every
current operand; and the instance lifecycle and admission drain have no
exception (`instance VERB`, `scheduler drain|resume|drain-status`).

**One retry identity, 2026-12-15 (Job 035; owner RULINGS 2026-12-13).** Every
owner and operator command that takes O spells it `--request-id O`, with one
help text: a fresh UUID you generate; the same id with the same arguments
replays the original result; the same id with different arguments refuses.
Replay comes before current-state validation (Job 05Q, review r4): the command
authenticates its owner, then reads the request's own receipt, and only a
request not yet recorded is checked against present configuration. A completed
`job create`, `job revise` or `job replace-run` carrying `--tier` therefore
replays with the tier it recorded even after the instance's model catalog or
overlay changed; the same id with another `--tier` refuses.
One request id, one complete request (owner ruling 2026-12-16, Job 05Q review
r6; it replaces case-by-case matching). For `job create`, `job revise` and
`job replace-run` the owner is authenticated and the id is then matched by
the Authority, in one transaction, against the command's full canonical
argument set: the command itself, every argument and every omitted one
(project, title, objective, labels, tier, kind, the Job, the expected Run,
the reason). This happens before anything is journalled and before any
selection or state check -- the catalog or scale, the project selection,
whether the Job is still parked, the Run selection, in the command and in
the router that resolves J. An id bound to exactly this request returns its
original receipt, even after the Job has moved on. An id that means another
command or other arguments -- one added, dropped or changed, a completed
request of another kind -- refuses, names the difference and writes nothing.
A new id is checked against present state (only a new action is) and is bound
to its arguments in the Authority transaction of the command's own act, so of
two different requests racing under one id exactly one succeeds, and a
refused new request leaves its id unused. The Job's tier and kind records are
derived from the binding, written in one act and completed by an exact retry
with the scale facts the binding kept. A request journalled by a build before
bindings is matched by what that build recorded (its capture, revision or
reservation, and its tier and kind records) and is never bound afterwards. The
former operands `--operation`, `--operation-id` and `--request` are not aliases;
each refuses naming `--request-id`. `run thread answer --request` keeps its
name: it names the phase request answered, not O. A printed receipt names O
`request_id` (shown from the owner's `operation_id` when it is the caller's
id); stored receipts, identities and derived operation ids are unchanged. A
runtime's `identity` reports `cli_spelling` 3; tooling speaks each runtime's
own spelling (2: the S6 nouns with the former operands). `job integrated
--evidence-operation-id` names a separate citation act and is unchanged. Every J/R verb's
`--help` usage line prints J or R directly after the verb, the only place the
router takes it.

| Former command(s), each leaf included (refused, naming the installed line) | Noun acted on; identity | Installed command and identity (01L S6) |
| --- | --- | --- |
| `work capture` (API only; no current CLI leaf) <!-- historical --> | Parked item; capture O and project UUID, returns J | Not installed (no CLI leaf); target `job create` without a Run, returning J with zero runs |
| `manager create` (automatic and `--mode manual`) | New Run and item; request/Run UUID, project UUID | `job create --schedule` (automatic, or `--mode manual` for a MANUAL Run), returns J and initial R; optional manual control retained |
| `manager submit` | Admission document; request O and document Run IDs | `job submit` with its admission document, explicitly identified batch Jobs/runs and replay O |
| `manager start-work` (both forwarding paths) | Captured item; `--work` J, new R, exact commit | `job schedule J`, first selection only; exact replay always original R |
| `manager fresh-attempt` | Recovery admission; `--prior-job` R, optional successor R/full Work ID | `run fresh-attempt R` with every current operand (`--job-id`, `--submission-id`, `--work-id`, `--project`, `--source-commit`; an interrupted admission finishes on the same operands); `job replace-run J --expect-run R` is the ordinary same-objective path under JR-2 |
| `manager replace-run --job J --expect-run R --request-id O --reason TEXT` (Work 034; refuses a live current Run) | Expected current Run of J; new O; Baton mints the successor Run | `job replace-run J --expect-run R --request-id O`; no alias |
| `work list`, `work show` | Item list or J | `job list`, `job status J` (detail includes runs) |
| `work label-work`, `work unlabel-work`, `work labels` | Item labels; J and O for mutation | `job label J`, `job unlabel J`, `job labels J` |
| `work tag-work`, `work untag-work`, `work tags` | Item key/value tags; J and O | `job tag J`, `job untag J`, `job tags J` |
| `work open-thread`, `work post`, `work discussion` | Item thread; J, thread identity and O | `job thread open J`, `job thread post J`, `job discussion J` |
| `work upgrade-display-ids` | Authority-wide existing ID allocation; Authority UUID | `admin upgrade-display-ids`; never renumber existing display IDs |
| `work prerequisite add`, `work prerequisite remove`, `work prerequisites`, `work dependents` | Item edges; dependent/prerequisite J, O | `job prerequisite add J`, `job prerequisite remove J`, `job prerequisites J`, `job dependents J`; edges keep full item identities |
| `manager mark-done` | Successful Run disposition; `--job` R, O | `job mark-done J`; bind exact current R and receipt under JR-6 |
| `disposition pending`, `disposition approve`, `disposition deny` | Item's proposal decisions; J plus proposal/review/digest and approval IDs | `job decisions J`, `job approve J`, `job reject J`; preserve exact candidate/Run pins and existing approval semantics |
| `disposition integrated` | Item proposal integration evidence; J, proposal, integration/evidence O | `job integrated J`; pin the exact R/proposal/target evidence, never infer integration |
| `disposition close`, `disposition satisfied-elsewhere` | Item closure; J, outcome/reason, evidence and O | `job close J`, `job satisfied-elsewhere J`; preserve closure and dependency semantics |
| `manager close-job` | Manual/owner Run closure; R, comment and O | `job close J`; compose applicable Run closure and Job closure safely, retain manual-takeover requirements. A MANUAL Run that belongs to no Job closes with `run close R` |
| `manager archive-work`, `manager restore-work` (retired: `manager archive-job`, `manager restore-job`) | Job visibility; J and O | `job archive J`, `job restore J` (059); J only, instance, participant and request id defaulted, reruns report "already ..."; the old spellings refuse naming these. Archiving applies to Jobs only, never Runs (owner 2026-12-13, Job 03H) |
| `manager cancel-job`, `manager cancel-status` | Run cancellation and its exact episodes; R | `job cancel J`, `job cancel-status J`; pin selected R/episodes and await all required endings before closed outcome |
| `manager take-manual-control` | Run advancement mode; R and O | `job take-manual-control J`; pin selected R and fence automatic admission |
| `manager add-phase`, `manager finish-phase` | MANUAL Run plan/phase; R, P and O | `run add-phase R`, `run finish-phase R`; explicit detail/advanced control |
| `manager start-phase` (ordinary owner `--request-id` route and MANUAL route) | Attempt in Run; R, P, O and retained candidate/evidence | `run start-phase R`; there is no `run retry-attempt` (owner RULINGS 2026-12-15) |
| `manager settle-attempt` | Attempt ending; R, P, A and O | `run settle-attempt R --phase P --attempt A`; never settle another Run by current-pointer lookup |
| `manager withdraw-start` | Unadmitted selection; R, original Start O and withdrawal O | `run withdraw-start R`; exact operation tombstone retained |
| `manager reassign-worker` | Sticky Run role assignment; R, role, worker ID, O | `run reassign-worker R`; existing independence and settlement gates |
| `manager design-proposal`, `manager approve-design`, `run design-proposal`, `run approve-design` | Run owner approval (084E1: any stage a template marks `approval: owner`); R and the exact approval document | `run approval R`, `run approve R --document FILE`; current owner approval required before the next stage |
| `manager recover-answered` | Exact answered implementation attempt; R, A, completion/head | `run recover-answered R`; retained-output recovery, no implicit rerun |
| `manager record-integration`, `manager decline-integration` | Run's accepted candidate and final disposition; R and target/candidate evidence | `job record-integration J`, `job decline-integration J`; bind current R, update Job completion/closure only through the owning APIs |
| `manager thread read`, `manager thread note`, `manager thread ruling` | Run main/named thread; R, thread, message/O | `run thread read R`, `run thread note R`, `run thread ruling R`; Job detail also displays inherited applicable history |
| `manager thread withdraw`, `manager thread answer` | Run ruling/request; R, exact message/request, phase/checkpoint, O | `run thread withdraw R`, `run thread answer R`; preserve targeted continuation and supersession |
| `manager credential-recovery-withdraw` | Failed credential initialization receipt; `--attempt` A, receipt and decision IDs in the control store | `run credential-recovery-withdraw`; retain exact credential receipt selector, no Job-ID shortcut |
| `manager review-uncertainty-items` | Run review decision items; Run store/optional runs selection | `run review-uncertainty-items`; read-only list with R and J links |
| `manager recovery-item`, `manager recovery-decide` | Failure recovery decision; `--failure` key, decision ID and evidence pins bound to R/stage/episode | `run recovery-item`, `run recovery-decide`, with no R: keyed by `--failure` (owner RULINGS 2026-12-15); JR-2 applies if a fresh Run is selected |
| `manager publication-inspect`, `manager publication-decide`, `manager publication-status` | Publication recovery; R/stage/episode, expected A and decision ID | `run publication-inspect R`, `run publication-decide R`, `run publication-status R`; preserve original producer and exact output |
| `manager settlement-preview`, `manager settle-stopped`, `manager settlement-status`, `manager settlement-remove` | Exact stopped episode; I, R/stage/episode or emitted request document/O; removal preview and `settlement-remove` take R and A (optional P) and the preview digest (02U) | `run settlement-preview R`, `run settle-stopped [R]`, `run settlement-status [R]` (exactly one of R or `--document`), `run settlement-remove R` with R required (owner RULINGS 2026-12-15); retain request-document identity and runtime proof |
| `manager status`, top-level `status` | Run-store/instance observation; store or I | `status` for instance and Job list; `job status J` for item; `manager status` remains the publisher's internal Run-store read; target `run status R` not installed |
| `manager serve` | Scheduler service; store/incarnation/Authority UUID | `scheduler serve`; no Job/Run selector |
| `manager drain-admissions`, `manager resume-admissions`, `manager drain-status` | Instance dispatch drain; I and O | `scheduler drain`, `scheduler resume`, `scheduler drain-status`; gates dispatch, not Job/replacement acceptance |
| `manager prepare-stop`, `manager lossless-stop`, `manager resume-execution` | Instance execution lifecycle; I and O | `instance prepare-stop`, `instance lossless-stop`, `instance resume-execution` |
| `manager close-worker`, `manager reopen-worker`, `manager retire-worker` | Worker lifecycle; I, worker ID, O | `pool close-worker`, `pool reopen-worker`, `pool retire-worker` |
| `manager open-host-run` | Host-executed Run of an item; J and O | `job open-host-run J` (owner RULINGS 2026-12-15) |
| `manager add-host-phase`, `manager start-host-phase`, `manager note-host-phase`, `manager finish-host-phase` | Host phase of a Run; R, P and O | `run add-host-phase R`, `run start-host-phase R`, `run note-host-phase R`, `run finish-host-phase R` (owner RULINGS 2026-12-15) |
| `manager withdraw-replacement` | Unadmitted replacement Run of J; expected R and O | `job withdraw-replacement J --expect-run R` (owner RULINGS 2026-12-15) |
| `manager credential-sweep` (Work 04C) | Attempt credential slots; I | `instance credential-sweep`; removes only slots whose runtime the control store shows destroyed (or not-started with cleanup complete/retained); keeps running, quiescent, uncertain, pending and unknown slots with a reason; reports paths only, never contents; idempotent; also runs at manager startup and between owner-request rounds |
| `record bind`, `record read`, `record cite`, `record verify` | Item dossier association; J, record locator/citation and O for writes | `job record bind J`, `job record read J`, `job record cite J`, `job record verify J` |
| `record recovery-manifest`, `record recovery-check` | Durable recovery set; record root/manifest and Authority | `admin recovery-manifest`, `admin recovery-check`; preserve recorded J/R identities |
| `logs locators`, `logs read`, `logs follow` | Attempt log/stream; A, stream/locator | `attempt logs --logs L --attempt A locators`, `attempt logs --logs L --attempt A read`, `attempt logs --logs L --attempt A follow` (`--attempt` is a required option, not a positional; L is the worker log root) |
| `attempt-diagnostics` | Attempt projection; status document, attempt selector | `attempt diagnostics <status-document.json>` (one positional retained status document, nothing else; the attempt is selected inside it); retain document replay mode |
| `snapshot`, `upgrade` | Instance snapshot and forward upgrade; I and retained recovery evidence | `snapshot`, `upgrade`; existing maintenance contracts preserved |
| `view` | Retained status document; path and optional `--job` R | `view`; Job list by default, explicit Run detail filter |
| `monitor`, `tui` | Instance/retained read model; I and filters | `monitor`, `tui`; one Job row, runs in detail, no writes |
| `start`, `stop`, `publish`, `repository`, `upgrade-runtime` | Deployment/runtime; I, build/image selections where applicable | `instance start`, `instance stop`, `instance publish`, `instance repository`, `instance upgrade-runtime`; no Job/Run ID. A runtime's `identity` reports `cli_spelling`; deployed justfiles are rewritten for the runtime installed, and cross-version tooling addresses each runtime in its own spelling (01L S6e) |
| `job-store convert`, `job-store verify`, `job-store cutover`, `job-store show` | Existing execution store conversion; I, source/output/settled evidence | `admin run-store convert`, `admin run-store verify`, `admin run-store cutover`, `admin run-store show`; physical data identities unchanged |
| `authority-store convert`, `authority-store verify`, `authority-store cutover`, `authority-store show` | Authority conversion; I and settled evidence | `admin authority-store convert`, `admin authority-store verify`, `admin authority-store cutover`, `admin authority-store show` |
| `bootstrap` | Installation inputs/destination, optional build | `instance bootstrap`; existing input contracts preserved |
| `writer-preflight` | Configured writer proof; installed instance/configuration and proof inputs | `admin writer-preflight`; no inferred Job authorization |
| `pool add-worker`, `pool compose-worker`, `pool upgrade-image` | Pool worker/profile/image; I, worker/profile IDs, image | `pool add-worker`, `pool compose-worker`, `pool upgrade-image`; any historical Work binding remains a Job binding |
| None: new (04E slice 1's standalone installer script was never shipped) | A release's worker images; O, worker-context and state directories | `pool install-images --request-id O --state DIR`; `--context DIR` defaults to the `worker-context/` unpacked beside the runtime. Builds each provider image once through the one build owner and writes `DIR/worker-images.json`; the same O and context replays, the same O with another context refuses (04T, owner-approved 04S design 2026-12-15) |
| `pool transition-policy`, `pool policy-identity` | Pool policy generation; I, policy identity/O | `pool transition-policy`, `pool policy-identity`; no Job/Run reinterpretation |
| `catalog list-projects`, `catalog list-teams`, `catalog show-project` | Project/team catalog; Authority, project UUID for show | `catalog list-projects`, `catalog list-teams`, `catalog show-project`; same IDs |
| `catalog register-team`, `catalog register-project`, `catalog rename-project` | Team/project registration or rename; UUID and O | `catalog register-team`, `catalog register-project`, `catalog rename-project`; same owner authorization |
| `identity`, `--version`, `--help` (including delegated help) | Build/parser metadata; no item ID | `identity`, `--version`, `--help`; target vocabulary and ID types in every help surface |
| Source recipe `just broker-accounts status` (retired, 04S) | Broker accounts of the instance's broker root; I | `account list --instance I`; read-only |
| Source recipe `just provider-checks` (timing mode; retired, 04S) | The instance's registered sources; I, optional accounts | `account check --instance I`; read-only: broker contract, custody guard, timing; nonzero names each fix |
| Hand-written registry entry and `mkdir` of the account (04S) | One account in the instance credential registry; ACCOUNT, I and O | `account add ACCOUNT --instance I --request-id O`; logs in only when the broker root lacks the account or it needs login |
| Source recipe `just broker-accounts login` (retired, 04S) | Interactive provider login of one broker account; ACCOUNT and I, no O (owner 2026-12-15: an interactive login is not replayed) | `account login ACCOUNT --instance I` |
| Source recipe `just broker-accounts refresh` (retired, 04S) | Threshold refresh of the instance's accounts; I, optional accounts and O | `account refresh --instance I --request-id O` |
| Hand edit of the registry (04S) | One registry entry; ACCOUNT, I and O | `account remove ACCOUNT --instance I --request-id O`; refused while a configured worker maps the account; the broker root is untouched |
| None: new (05U; before it, stopping the instance, removing each worker and `account remove`) | One instance's use of one account for new attempts; ACCOUNT, I and O | `account pause ACCOUNT --instance I --request-id O` and `account resume ACCOUNT --instance I --request-id O`; journalled in the instance's Job store with actor and time; the broker root, the registry and other instances are untouched (SCH-6b) |
| `pool add-worker --deployment D --worker W` (04S S4; the deployment.json-only admit is `pool compose-worker --admit`) | Pool growth through install-inputs and the bootstrap repeat; worker ID W, I and O | `pool add-worker W --instance I --request-id O` with the S3 defaults (`--role`, `--account`, and for the first worker `--images DIR`, `--network`, `--workspace-group`, `--verification`), or `--worker DOC` for a precomposed document; a stopped instance only |
| Manual install-inputs edit and bootstrap repeat (STACK.md, 04S S4) | Pool shrink; worker ID W, I and O | `pool remove-worker W --instance I --request-id O`; refused while a live Run pins the worker |
| `pool check --inputs PATH` (04S S4 adds the instance form) | Pool-change preflight and readiness; I | `pool check --instance I`; read-only: today's faults plus readiness (an implementation and a review worker, distinct participants, every mapped account registered and not needing login) |
| (none; 04S decision 8) | Minimal valid install-inputs document | `instance bootstrap --example-inputs` |

**Job progress status (owner rulings 2026-12-16, Job 05N).** A Job carries a
progress status: one dated "what is happening now" sentence of at most 255
characters. It is not a phase; it belongs to the Job, survives Run replacement,
may be set in any phase (parked included) and has no scheduling effect. Longer
text is refused, naming how many characters to cut and the complete retry
line; it is never truncated. Every refusal of the verb names every fault and
one complete, shell-quoted retry that fixes them all at once (a fresh request
id, the owner as author, the text cut or replaced; a valid delegated author is
kept), checked by the same validator as a real call before it is printed; a
fault no retry can fix is said plainly instead. Whitespace-only text is blank.
A value that begins with "-" (text such as `--help`) is printed joined to its
option as one quoted word, `--text=VALUE`, so the installed parser reads it as
the value.
An exact retry of an accepted status returns its original receipt; author
eligibility is checked only for a new act. Every status is kept (`job status J` lists them, oldest
first); snapshots carry only each Job's latest. Details shows the latest in
full, wrapped, with its author and age, and the Job's live labels on one line,
never clipped: a narrower terminal continues it between labels, and only a
single label longer than a whole line is hard-wrapped by character. Status and
labels are wrapped by terminal display cells (a fullwidth character takes two),
so what the frame holds is what is painted. Every Details line is reachable at
any terminal size: a parked Job's Details scroll over exactly the lines they
paint (End shows the last field), and in a Run's Details the Job information
(identity, objective, status, host phase, labels) is the first row of its Phases
list and is read, line by line, in the pane beneath it, like a phase (owner
2026-12-23, Job 09R, superseding the scrolling block above the phases). It is not a
thread post: posts are unbounded and reach a running worker's inbox. Installed
command: `job progress J --text TEXT --request-id O [--as P]`. The status is
not on the list row. A MANUAL host Run's row drops only the open host phase's
name (e.g. "implementation (host)"), which its host/phase column already says;
the rest of its reason (the latest host note, a finished outcome, a planned
summary) stays, and Details shows the phase next to the status. Labels (owner
ruling 2026-12-16): the index row shows the Job's labels in a LABELS cell right
after the title, space-separated in stored order, all or none. The cell is as
wide as its widest content, at most a quarter of the row (at least 8 columns)
and always wide enough for its row's whole "+N", taken from the title's width.
The title keeps at least 2 columns (its first character and "…")
unconditionally, with or without labels and however long the row's status is
(a host note included); a row that then does not fit wraps. It shows the whole labels that fit with
"+N" for the rest; when no whole label fits beside the count, "+N" counts them
all; only a lone label wider than the cell is cut, with "…"; no labels, an
empty cell. Search and the L filter are unchanged; Details lists them all.
AUTHORSHIP (owner ruling 2026-12-16, option A): the act is the authenticated
installed owner's; omitted `--as`, the owner is the author. With `--as P` the
status is recorded with author P and attested_by the owner, and both are
shown. A worker participant -- any participant handling a route (what install
and the bootstrap repeat register, `pool add-worker` included) or any worker
the instance's deployment configuration lists (`pool compose-worker --admit`
publishes one there) -- is refused at the Authority's own mutation boundary.
The membership is bound inside the Authority and never supplied by a caller:
the setter takes no worker set, finds the deployment configuration by its own
store's place in the instance, and accepts it only as a regular file owned by
the authenticated owner account that names this Authority and this store;
otherwise the membership is unavailable and every delegated author is refused
(fail closed). A new delegated act holds the deployment's publication lock,
shared, from before its transaction until after its commit, so no worker is
admitted between the check and the record; a publisher that keeps the lock
past a short wait gets the act refused with the same line to retry. The
owner's own status and every exact retry need neither the membership nor the
worker configuration: with `deployment.json` missing they still record and
replay, and only a new delegated author is refused, saying that no retry can
keep that author and naming the owner retry. A worker's status arrives only
through its own output channel (slice 2, after Jobs 05K and 05J), attributed
to the worker.

Command and flag backward compatibility is **not required** (owner 2026-12-09).
Remove old verbs/flags when the corresponding target ships; do not preserve a
second ambiguous public Work/Job vocabulary. Wire/data compatibility **is
required**: retained request documents and receipts keep their original parser-era
operands and signatures for owning-API replay. Renaming flags must not rewrite
those operands. Unknown legacy invocation can fail with the replacement command;
it cannot silently reinterpret an old `--job` Run UUID as a Job identity.

The common target entry selects `--instance I`; routine actions use `job VERB J`.
Run/attempt recovery commands require explicit typed selectors and retain exact
phase, operation, candidate and receipt pins. `job create --schedule` composes
capture and first schedule with retained sub-operation identities; a crash after
capture resumes that same J. `job close` must not silently convert cancellation
or SATISFIED into DONE. No action in this table waives manual takeover, finality,
independence, cessation, source, authentication or owner-approval gates.

Host callers are part of the CLI follow-up: inventory and update
`recovery/*/nominate.sh`, `recovery/*/rollout.sh` and `rollout.sh` alongside the
new entry/help/runbook examples, including retained request-file handling. These
host paths are absent from this admitted private tree and outside this design
patch; the host owner supplies them to that implementation slice. Do not claim
those scripts were changed or silently leave them invoking removed flags.
Source-only build, test, qualification and worker-internal Python modules are
not additional public command aliases; retain their contracts and update any
calls into the installed dispatcher in the CLI slice.

### Release onboarding — owner approval 2026-12-15 (Job 04S)

The owner approved the 04S proposal on 2026-12-15 with all eight
recommendations except the second, which the owner replaced: the 035 rule
stands, so `--request-id O` is on every acting command (`account add`,
`account remove`, `account refresh`, `pool add-worker`, `pool remove-worker`),
with the same replay and conflict behaviour as every other O; only the
interactive `account login` takes none. Goal: a team holding only a release
tarball reaches a checked worker pool and its first scheduled Job with
installed commands only, and every refusal names its fix.

- **Accounts (S2).** The `account` noun serves the rows above. ACCOUNT is a
  broker account directory name (`claude-*` or `codex-*`) and is the first
  operand after the verb. The broker root is the one the instance registry
  names (`broker_root`), else `--broker-root` on the first `account add`, else
  `BATON_BROKER_ROOT`, else `~/.config/baton/broker`. The registry is the one
  the instance's workers name, else `<destination>/<project>/instance/config/credential-sources.json`.
  `account add` and `account remove` are its only writers (SEC-6). A request's
  receipt is kept under `<destination>/<project>/instance/config/account-requests/`; it holds the
  selection, exit code and printed lines, never credential material. The
  `account pause` and `account resume` (SCH-6b, Job 05U) are scheduling state,
  not registry or broker state: their receipt is the instance's Job store
  journal, and they read and write nothing under the broker root. The
  source recipes `just broker-accounts` and `just provider-checks` are retired;
  live checks of interactive homes stay source-only
  (`python3 tools/provider_checks.py --live`).
- **Installed refusals (S1).** A refusal reachable from the installed bundle
  names the installed command line (the running executable when frozen), never
  a source-only recipe. Frozen, `instance bootstrap --project` installs the
  running bundle when `--distro` is omitted, and refuses without
  `--repository-source` or `--no-repositories`, because a bundle is no
  repository.
- **Pool (S3, S4).** `pool add-worker W` composes with defaults, each
  overridable by its explicit operand: image reference, digest, CLI build and
  verifier marker from the provider's entry of `DIR/worker-images.json`, the
  record `pool install-images --state DIR` wrote on this machine (a release
  copy beside the instance runtime must name the same worker-context and the
  same CLI build and marker, else it refuses); registry and
  `<provider>=operator-file:<ACCOUNT>` slot from the registered account;
  participant `worker.<W>`; the instance-owned task document
  `<destination>/<project>/instance/config/task.json`, written once from the first worker's
  `--verification`; the instance-owned record `config/pool-record/` (FINDING,
  PLAN), written once and bound with root `baton-instance` (`--record` keeps
  the repository binding for a development instance); `--images`, `--network`
  and `--workspace-group` named for the first worker and remembered in
  `config/pool.json`. A workspace group of 0 or the caller's primary group
  refuses, naming `groupadd`. Only implementation and review workers are
  composed this way; other roles use `pool compose-worker` and `--worker DOC`.
  The worker is appended to install-inputs, held to `pool check`'s faults and
  applied by the one-operand bootstrap repeat, which derives
  `pool_generation`. Each worker is applied on its own (owner ruling below). A manager or publisher that
  may be running refuses the change, naming `instance stop`. Receipts are kept
  under `config/pool-requests/`. `instance bootstrap --example-inputs` prints
  the minimal valid inputs document (an empty pool, naming `owner_participant`
  so catalog registration and owner decisions authenticate).
- **Owner rulings 2026-12-15 on the S3–S5 findings.**
  1. *No role or worker count is required of a pool or of a subscription.*
     "There shouldn't be any constraint on number or types of workers per
     subscription. We may have a model that is good at coding only and only use
     it for implementations, leaving reviewing to other workers." Supersedes the
     rule that a non-empty pool must configure an implementation and a review
     worker (bootstrap's `held` and the manager's configuration validator no
     longer refuse it), and the staging of first workers that rule forced.
     `pool add-worker` installs each worker on its own; `pool remove-worker` may
     leave a role unserved. `pool check --instance` reports it as readiness
     ("no review worker: Runs cannot complete review"), beside distinct
     participants and registered, logged-in accounts. A worker a live Run pins
     cannot be removed, so no admitted Run is left without its role.
     *Admission — owner ruling (015 cutover), superseding the 04S
     implementation choice:* the check belongs to SCHEDULING. A Run that owes
     a stage no worker serves is refused when it is scheduled (`job schedule`,
     `job create --schedule`; `creation_ports.DeploymentDerivation`), and a
     parked `job create` records no Run and needs no worker. It is refused
     before any effect, naming the
     role and the `pool add-worker … --role <role>` line, rather than admitted
     as a Run that waits naming the role. *Owner ruling 2026-12-22 (Job 084,
     Round 12):* a role restricts no worker, so a stage is unserved only when
     no binding set exists (SCH-1c, *Checked up front*); the refusal names the
     stage, its tier and provider and the `pool set-tier` or `pool add-worker`
     fix, never a `--role`. The Jobs an install document carries
     are created by `instance bootstrap` directly, outside that port, so
     bootstrap's `held` holds the same rule to them: it refuses a document
     whose non-terminal `jobs` owe a stage no worker serves, naming the same
     line. This constrains Jobs, never the pool. The 015 cutover moved
     this check to `job schedule` / nomination, where a Job first owes its
     stages to the pool.
  2. *The declared base is derived.* When the inputs omit `line_declared_base`
     or `canonical_target_id` and `--repository-source` is named, the
     destination install records the source's HEAD commit (or the other named
     member) and prints it (`base`); an explicit value wins, and a document whose
     Jobs name their own bases derives nothing. A source with no HEAD commit is
     said (`base not derived`, naming both members), not refused. A creation on an instance without a base
     still refuses naming both members and the repeat that applies them.
- **An installed instance takes new project commits (owner ruling 2026-12-19, Job 07S).** One
  owner-run command, `instance repository update [--commit C] [--source PATH]`, brings a commit into
  an installed instance; nobody deletes and re-bootstraps per commit. It reads the repository source
  recorded at bootstrap (the target's `origin`, which the mirror clone of `--repository-source`
  records; `--source PATH` names it for an instance whose target records none): its HEAD, or exactly
  the full commit C. The source is only read. The commit is fetched into the instance's own
  repositories the way bootstrap seeded them -- the target from the source, the workspace and every
  worker source from the target -- under the one tag `refs/tags/baton/base/<C>` (a tag, because a
  worker's line and a later worker source are plain clones, which carry branches and tags only); no
  branch, HEAD or other ref moves. C then becomes the instance's declared base in its one owner, the
  install document's `line_declared_base` and `canonical_target_id` (the `/2` configuration carries
  bases only inside Job bindings), written under the creation port's writer lock. What that means
  for Jobs: a Job created and scheduled afterwards with `job create --schedule` starts from C with
  no further operand; a Job parked earlier (`job create` without `--schedule` pins no commit) is
  scheduled from C with `job schedule J --source-commit C`; a MANUAL Run (`job create --schedule --mode manual`) names
  `--source-commit C` (admitted because the registered source now holds C); Jobs already bound keep
  their own bases. *A serial lane (owner, Drift 2026-12-25, Job 0AK):* `job schedule J --source-base
  ready` is the explicit alternative to `--source-commit` (exclusive with it, never a default). J is
  nominated now (its Run selected, so it can no longer be revised) and waits on its prerequisites,
  reserving nothing; only the source and the rest of the Run's creation wait, its creation request
  pending. When the prerequisites are met (`work_dependencies.evaluate`), its first Run
  takes the instance's declared base at that moment, checked as any nomination commit, and freezes it
  in the request exactly once: a replay or a later `instance repository update` never moves it. Status
  and rounds say `source <8 hex>, taken when prerequisites were met`. A base that cannot be taken (none
  declared, or not a commit in the registered source) holds the request, never refuses it, naming the
  `instance repository update` command that fixes it. What satisfies a prerequisite is unchanged
  (integration receipt or `job mark-done`); `job finish J` that leaves dependents waiting names the step
  that releases them: `job mark-done J --run R ...`, or for a Job with host Runs only each dependent's
  `job prerequisite remove D --edge E ...`.
  `instance repository` lists C. No stop is needed: no ref a serving manager reads moves, and the
  base is read only when a Job is created. The same C again is the same answer with no new effect
  (`unchanged`). It prints the commit, both next steps and the `instance repository` line. Only the
  installed owner may run it (authenticated as `job create` authenticates). Before the first fetch
  it refuses, with nothing changed, when: the instance has no target (installed with
  `--no-repositories`); a configured workspace or worker source is absent; no source is recorded and
  none is named, or the source is not a Git repository; the source is, contains or sits inside one
  of the instance's repositories or its Git directory -- by path, link, bind mount or a linked
  worktree (`host_git.shared_storage`); the source has no HEAD, or C is not a full id whose object
  is itself a commit (an annotated tag's id is refused); a destination cannot be read as the
  repository bootstrap made (a probe that does not succeed, e.g. an empty `.git`); a destination
  already holds a different object under the tag; or a pending runtime upgrade, pool transition or
  image upgrade holds the instance's configuration. Each refusal says what is wrong; a runnable
  command is printed only where one repairs it -- the retry with the operands given, the bootstrap
  repeat for absent worker sources, `git clone --no-local <target> <workspace>` for an absent
  workspace -- and otherwise it names the manual repair. A failure of Git itself during a fetch
  comes after the fetches already done; those are kept, harmless, and the same command completes
  them.

### Cross-team mail — owner approval 2026-12-23 (Job 092, D1)

*Supersedes* the ruling that kept teams apart (RULINGS.md:1189). Teams whose instances share one host exchange
messages. [MAIL.md](MAIL.md) is the reference. The format has one owner, `baton_v12/mail.py`.

**Rules.**
- **MAIL-1. One message, one file and one post.**
  - **The file.** A message is one canonical-JSON envelope `baton.mail/1`. Its member set is closed:
    `message_id` and `thread_id` (UUIDv4), `in_reply_to` (a list of at most 16 ids), `from {team, job}`,
    `to {team}`, `subject`, `regarding` (at most 8 `{team, job}`), optional `closes`, `created_at` and `body`.
  - **The body.** At most 14 800 bytes of UTF-8. A longer one is refused with the fix: several messages in the
    same thread.
  - **The post.** On each side the message is one Work discussion post in the thread `mail-<thread_id>` of its
    conversation Job:
    - line 1 is the record `baton.mail-post/1` (at most 1 024 bytes, `dir` `in` or `out`);
    - then a header of at most 512 bytes, then the body.

    A post is mail only when both its thread and its line 1 say so. Posts are immutable and exported, so every key
    survives a move.
- **MAIL-2. Mailbox, publication and ownership.**
  - **Directories.** A team's mailbox lies outside its instance, at `<config root>/mail/mailboxes/<team>/` by
    default. It holds `new/`, `done/`, `bad/`, `outgoing/`, `sent/` and `receipts/`. Each is a private directory
    of the owning user, checked by the one owned-path check (`provider_policy.home.private_directory`).
  - **Publication.** A file is published once with `durable.create`: an existing name is never replaced.
  - **Ownership.** Only the owning instance reads its mailbox. Other teams only publish into it.
- **MAIL-3. Registry and configuration.**
  - **The registry entry.** `<config root>/mail/registry/<team>.json` (`baton.mail-registry/1`) names the
    team's mailbox, the formats it reads and its instance. The instance is named through the 08D team name, so the
    entry stays right across a move.
  - **The configuration.** `<instance>/config/mail.json` (`baton.mail-config/1`) is the instance's one mail
    configuration, with no environment override. `mail setup` writes both files.
  - **Registration.** The manager rewrites the registry entry each time it starts serving, so an idle team stays
    registered.
- **MAIL-4. Sending** (`mail send`, owner rulings 2026-12-23).
  - **The conversation Job.** `--job J` posts the message in J's `mail-<thread>` thread, and replies come back
    there; without `--reply-to` or `--thread` the thread is new. Without `--job`, the send captures a new parked Job
    titled with the subject, labelled `mail` and `later`. A closed Job never takes mail, checked again inside the
    recording transaction. Only the instance the team name names uses the team's mail; any other is refused before
    anything is written.
  - **The steps.**
    1. Bind the request id to the complete arguments and what they composed (time, thread, replies, and the
       capture project when there is no `--job`).
    2. Persist the envelope in `outgoing/` before the post and the publication.
    3. Record the `out` post in one Authority transaction (with the capture, when there is no `--job`).
    4. Publish once into the receiver's `new/`.
    5. Move the copy to `sent/`.
  - **Identities.** Message, thread and act ids are derived from the request id (`authority.identity.derived`,
    shared with `job load`), so a rerun publishes the same bytes. The same id with other operands is refused.
  - **Unconfirmed publication.** A copy left in `outgoing/` is "publication not confirmed", never "unpublished".
- **MAIL-5. Receiving (Job 092 slice M2, owner rulings 2026-12-23).** The serving manager (between two sweeps,
  when the end-of-interval check finds mail) and `mail receive` run one intake under one mailbox lock. Only the
  instance the team name names scans. Each message in `new/` is recorded in ONE Authority transaction (the owner
  request `derived(message_id, "mail-receive")` with its act) on exactly one conversation Job:
  - the open Job holding the thread, also after a `closes` message (the thread reopens);
  - when only closed Jobs hold it, a new parked Job titled with the subject, labelled `mail` and `later`, naming
    the closed Job, with every earlier mail post of the thread copied with its original author and time. A closed
    Job never takes mail;
  - for a new thread, the one open local Job `regarding` names (closed ones are not counted);
  - otherwise a new parked Job titled with the subject (objective = the rendered first message), `mail` + `later`.

  The destination is decided inside the transaction. Whether a message is recorded is read from the records (the
  thread name, `Authority.work_of_thread`, and line 1 of each post), never from a request binding, so a stop at any
  step and a move (`job export`/`job load`) give one Job and one post; the same read lets a `mail send` rerun on a
  new instance publish its kept bytes without recording twice. Invalid messages go to `bad/` with their reason.
  Identities (owner rules 2026-12-23): a sent message's is its kept envelope (a retry without a binding must reproduce
  every resolved operand, else it is refused before anything is bound); a received message's is its message id
  (`done/` first, whatever the thread; a differing copy is a conflict in `bad/`); mailbox ownership is positive (only
  the instance the registry entry names, which only `mail setup` writes). `job thread open|post` refuse the reserved
  `mail-` and `mailr-` names. The manager also publishes recorded
  `outgoing/` copies a finished send left and rewrites a registry entry an hour old.
- **MAIL-6. Delivery to workers (Job 092 slice M3, owner approval 2026-12-23; per-message rules 2026-12-23).**
  - **At launch.** The assignment context of an implementation, design or review attempt carries a `conversation`
    member (`threads` of `thread_id`, `team`, `records` of `record`, `header`, `body`): the mail posts of the Run's
    Works, a thread this team closed with a summary from that summary on (a peer's closing shortens nothing). One
    renderer composes it for host and worker, so the bound prompt digest agrees; it is labelled cross-team mail,
    never owner guidance or a ruling.
  - **During a turn.** Mail posts reach the worker inbox as entries of kind `mail.message` (origin `mail` with
    thread, team and message id); owner posts stay `main.ruling`. The same-session catch-up accounts for them.
  - **Exact bytes.** A launch carrying mail whose complete prompt is over 64 KiB is not launched: the worker
    measures the exact assembled prompt (stage lines, receipt, correction, conversation, inbox section, label)
    immediately before the provider would start and refuses with reason `mail-prompt-too-long`; the host keeps no
    size estimate and holds the Run on that refusal (record `mail.conversation-held`, 09S): DECISION with exits
    `mail send --closes` with a summary per thread, only where that send would be accepted (else `mail setup`, or the
    unregistered team named), and `job cancel --run`. The worker places the conversation inline
    (`conversation.placed`). A prompt longer than one provider argument, mail or not, travels on the provider's stdin
    (`conversation.carried`), never refused; a context-served turn's bound argv digest and a selected turn's
    attribution record name the vector actually executed (prompt on stdin). A launch without mail is unchanged.
  - **No false READY.** The cutoff is part of the acceptance itself. Incoming mail is recorded only by intake under the
    mailbox's one intake lock (`mail.locked`); right before the delivery verdict's Control transaction opens (DB-1)
    the acceptance takes the same lock (blocking, when mail is set up), publishes the Job's posts and samples the
    Authority position (the highest post `seq` on the Run's Works), records it IN the verdict's transaction
    (`review_driver.end_review_from_result(on_verdict=)`, `review_cycles.record_verdict(cutoff=)`), and releases the
    lock once that transaction ended, so no message is recorded between the sample and the commit. Mail set up but
    unusable refuses the acceptance with `mail setup` (never read as absent); with no mail set up no lock is taken
    and the Run owes no mail hold. Status, the READY guard, integration and recovery compare each message's Authority
    position with that recorded position, never sample again (09T): mail recorded
    before the acceptance is this Run's, mail recorded after it belongs to the Job's next Run. An incoming message up
    to it holds the accepted candidate until settled BY NAME only: delivered at a launch of the Run
    (`conversation.message_ids`), named by the worker's catch-up report through its inbox entry, or `mail settle`
    (record `mail.settled`). No closing, later, reply or summary message settles another. Status shows DECISION and
    `accepted_candidate` refuses (decline excepted). While a replacement is in progress (reserved, not withdrawn,
    `run_replacement.pending`, the one predicate integration refuses on) an accepted Run stays DECISION independently
    of mail, naming the replacement with `job withdraw-replacement` while it is not admitted, until it supersedes the
    Run (09T). Exits are offered only while their command accepts them: `mail settle`, and `job
    replace-run` only where `run_replacement.acceptance` admits the Run now and no replacement is in progress.
  - Display (M4, owner 2026-12-23). One count, `mail.counts`, over a Job's records: total every mail post in and
    out, new the incoming ones no reply of ours answers. The status snapshot copies line 1 of each mail post only and
    publishes `mail = {total, new, waiting}` on each Job with mail. The TUI Jobs list shows `MAIL total/new`, blank
    without mail, blinking while new > 0; its header says `· N for us`; key `f` and `status --for-us` list only the
    Jobs with new mail, whatever the label filter. `status` prints one `mail` line (for us, waiting, this mailbox's
    waiting intake, bad and unconfirmed entries, Runs held by unhandled mail), also the `status --json` instance
    member `mail`; the mailbox is read only live and only by its owning instance. A closed Job counts nothing new or
    waiting (its continuation does), in every view (`mail.owes`). The shared status read composes the instance `mail`
    member `{team, waiting_intake, bad, unconfirmed, for_us, jobs, waiting, held_unhandled}` once, before any filter,
    and every surface reads it; unreadable mail is `{team?, unavailable}` with no count. The Messages tab tags each message with its id, its thread, its
    turn and each attempt it
    reached (delivered at launch, published during a turn, handled by a catch-up); `mail show --job J` prints the
    conversation (`mail.threads`). MAIL.md, "Seeing the mail".
  - Transition receipts and the worker outbox come later (092 plan, round 3, section 6).

## 16. Deployment and compatibility

**DEP-1.** Separate installed code/images, mutable operational stores, managed
workspace/context/custody and source checkouts. Select explicit absolute config
and storage roots and exact authority identity. Do not derive live deployment
paths from a guessed source-tree location or rewrite old deployments in place.

Every Baton development worker image, including Codex, Claude and future specialized workers such as Drift, supplies Python with working venv and pip bootstrap and a pinned just executable usable by the non-root worker. Project dependencies come from the selected checkout. [Worker image baseline ruling](../../work/records/2026/11/finding-v12-approved-design-continuation/FINDING.md).

**DEP-2.** Pin coherent host package, worker image, adapter, profile and contract
versions. Image records include upstream base digest, architecture, OS/runtime,
provider package and build provenance. Base-image changes are deliberate updates,
not consequences of a moving tag. Current vendor/model versions are deployment
selections rather than architectural constants in this specification.

**Release version scheme (owner ruling 2026-12-19, Job 07J).** A new release is numbered
`12.<release>.<patch>` (numeric, no leading zeros); a re-cut of the same release bumps the
patch. There are no new rc releases: the rc-named releases already made stay readable
as history, are not renamed and sort before the scheme's names, and an rc VERSION or operand
refuses. The version lives in ONE place, the plain text file `v12/python/VERSION` (exactly
one line, final newline optional; one parser reads it everywhere); a patch release changes
that file and nothing else, and no code or test copies the number. The package metadata
reads it, and the build embeds it in the build stamp the bundle carries, so every installed
command's `--version` prints exactly `baton <version> (<commit>)` with no checkout. Every TUI
page (Jobs, including while the first snapshot loads; Workers; Help; a Job's Details and
inbox) has the same two-row header and no fixed product prefix (owner 2026-12-23, Job 09Q,
superseding the one title line of 07J/083/098). Row 1: a tab bar listing every view in
brackets, left-aligned, the current one in reverse video (in capitals on a terminal without
that attribute; a page that is not a view marks none), each tab led by its direct key in
bold and underlined (owner 2026-12-23, Job 09R: `J`, `W` and `?` open them from any page,
`Tab`/`Shift-Tab` cycle them, and every page's bottom key line names the same keys first),
then, right-justified to the terminal width, the host's load and memory and that version line, e.g.
`[J Jobs][W Workers][? Help]      load 17.57 10.60 5.56 · mem 29% (9/30 GB) | baton <version> (<commit>)`.
Row 2, right-justified: the page's own words (a view's counts, a Job's name and headline)
and the instance's team and project, e.g. `1 Job · 0 need a decision · 0 without a Run |
pushcoin · pushcoin-v5`. Each row shortens on its own, by whole forms fitted by display
cells: on row 1 the host shortens and goes first, then the version line drops its commit
detail, then the commit, then itself, and the tabs are never shortened while they fit; on
row 2 the team and project go before the counts take their shorter form, and the page's
words are never dropped. Everything beneath starts one row lower; page sizes and scroll
limits count the header through one shared height. The tabs come from the TUI's one list
of views, so a later view gets its tab by being added there (owner 2026-12-20, Job 083).
**A Job's Details (owner 2026-12-23, Job 09R).** Under the header, a Job's Details have two
tabs, `[1 Phases]` and `[2 Messages T/N]` (the Job's published MAIL total/new, owner 2026-12-24, Job 0AF), opened by `1` and `2` (and `m` on the Jobs list
opens the selected Job on Messages); their keys lead the bottom key line. Phases is two panes
stacked full width: a compact list, one row per attempt of each phase in the order they
opened (number, phase, worker, started, took, status,
outcome such as `REJECT · 5 findings`, `proposal · 14 files` or `handoff` for a yielded
attempt; only explicitly marked findings count; worker, started and took only from that exact
attempt's own provider-session record and attributed provider invocation, `—` without them; the
Job's information is its first row), above
the selected row in full: what it was asked (the Job's brief; for a later producer round the
corrections the previous review requested; for a review the producer result it judges and its
attached files) and its result (the report or verdict, each marked finding numbered as its own
block, each attached file); the phase's current reason and commands appear only on its current
attempt. Moving the list shows the row below; Enter gives the lower pane the keys, Esc returns
them to the list. Messages is the Job's whole conversation (owner and worker posts, mail,
guidance inherited from a replaced Run, the Run's main thread) in time order, each message
whole and tagged only from recorded evidence: `during 2 · review` when recorded inside that
attempt's execution (its attributed provider invocation's start to that invocation's end or,
without one, the attempt's terminal record; only an attempt without a terminal record is
running), `delivered to 3` when that attempt's launch delivery carried it, else `between
phases`; mail
addresses the Job. `T/N` is the Job's published mail member, the Jobs list's MAIL cell: `T`
every mail message of the Job, in and out, and `N` the new mail (incoming mail no reply
answers yet); the TUI counts none of its own (Job 0AF). The label blinks while `N` is above zero. A focused pane takes vim's keys (`j`/`k`, `Ctrl-d`/`Ctrl-u`,
`Ctrl-f`/`Ctrl-b`, `gg`/`G`, `]`/`[` between sections; `/` searches, `n`/`N` go on from the
last match, matches are highlighted and a search round an end says so); lists keep their own
`n`, `g` and `G`. `?` is Help on every page, focused panes included, so there is no `?`
backward search (`/` then `N`), and every footer shows `J`, `W` and `?`, notices above it, their rows
reserved before the pane is placed (copilot 2026-12-23, open to an owner ruling); `n`/`N` go
on from the last match only until another key acts or the pane's content changes. `d` shows diagnostics on the Phases tab only. Both tabs read only
what Details already read (the snapshot, the recorded rounds, the main thread, the Job's
discussion and the attempts' launch deliveries); nothing is stored, each phase summary, row, phase
pane, mail body and message is formatted once per content (id and content digest) and width, so
an unchanged refresh formats nothing, and only what is shown is laid out (the selected row's content and the messages in
the window), so a Run with many rounds costs one row per frame. `just release` takes NO version (owner ruling 2026-12-19 10:25): it reads VERSION
from the clean main commit it releases and says `releasing <version> from <commit>` before
anything runs. A typed version refuses ("the version comes from v12/python/VERSION; edit it
and commit, then run `just release`"); a malformed, rc or missing VERSION refuses, a version
already released refuses (edit VERSION to the next version, commit, `just release`), and a
staged build that does not embed the version is not reused or released. Living
documentation states the scheme, never a concrete version.

**Release worker images (04T, owner-approved 04S design 2026-12-15).** A release
archive carries `distro/`, `worker-context/` (the worker image build inputs: the
provider recipes, their COPY sources and the locked Python wheels, every file pinned
by `CONTEXT.json`) and `INSTALL.md`; MANIFEST.json pins `CONTEXT.json`. One owner
runs `docker build` for worker images, `tools/worker_image_install.py`: the release
build (`just build`, `just release`) and the installed `pool install-images` both
build each provider recipe of a verified context through it. Each writes one
`worker-images.json` (`baton.v12.worker-images/1`): `context_sha256` and, per
provider, `reference` (the local tag), `digest` (the image ID), `cli_build` (the
provider CLI version the recipe pins) and `marker` (the verifier-layout marker
document the recipe copies to `/opt/baton`, or null). A release's record sits in
`distro/` beside the executable, bound by the runtime digest (built without images,
its `reference` and `digest` are null); an installation's record is in the state
directory it names, because image IDs are local build results and need not match the
release's. `pool add-worker` (04S) reads these four fields as defaults. The command
refuses a context whose `CONTEXT.json` differs from the one its own runtime's record
names. The clean-install gate is not yet part of `just release`.

A stopped, settled instance can upgrade its host runtime, selected provider images and
adapter policies together. The installed build validates the prior pins and the
incoming build qualifies every replacement before publication. An interrupted change
can be resumed from the incoming build. New launches use the selected policies;
historical attempt identities and stage submissions remain inspectable.

**Instance location (owner 2026-12-12, 2026-12-15, 2026-12-17; Job 061).** An
instance is named by the project it serves and is installed directly at
`~/baton-instances/<project>/instance`, with its snapshots beside it at
`<project>/snapshots/<date>-pre-<version>/`. It is a real directory: no
timestamp in its name and no `current` link selecting it. Records hold absolute
instance paths, so an instance never moves: an upgrade replaces the runtime in
place (`just deploy`), and there is no instance directory per version. An
installation made under an older directory name keeps that real path and is
named by a `<project>` symlink beside it. **The destination of an installation
is the folder its project's directory is placed in** (owner 2026-12-17): the
instances root (`BATON_INSTANCES_ROOT`, else `~/baton-instances`) unless
`--destination <folder>` names another, and the instance is always
`<destination>/<project>/instance`, so a project name is one valid directory
name. The installer (`instance bootstrap --project <project>`) and the source
recipe keep that rule by one check; no operand, abbreviation or repeated option
replaces the project's placement, and an installer option is taken only in full
and only once. A source recipe that takes an
instance, `just bootstrap` for its project included, takes the bare project
name and nothing else (owner 2026-12-17): a project name is
`^[a-z0-9][a-z0-9._-]{0,62}\Z`, the whole word, and is not `current`. There is
no path selector, so nothing in the word is tidied, resolved or followed, and
any other word is refused as an invalid project name, with why; nothing renames
an installation (owner 2026-12-17). The instance is
`<instances root>/<project>/instance`, where `<project>` is a real directory or
that one link: a link whose target is exactly the name of a timestamp directory
directly under the root that holds an installation. A link to anything else is
refused, and nothing names `current`. An instance kept elsewhere is selected by setting the instances
root. The instances root is absolute, is resolved once, one component at a
time, and is refused when its path or a link on it names `current` or a
timestamp, before anything under it is read.
Baton never expands a `~`: an unquoted one is the shell's, and a quoted one is a
directory called `~`. The entry point that takes a typed path resolves it once,
where it was typed, to a full path; every later step is handed that path, and
no component resolves typed text again (owner 2026-12-17). A refusal of these
commands says what is wrong and prints the command's fixed form with its words
to fill in; no retry is rebuilt from what the operator typed (owner 2026-12-17).
The forms are one table, the installer's own command included, and each is
complete: filled in, it runs. A manual step that needs an instance's path takes
it from `just instance <project>`, which makes the recipes' check of the root
and the name and changes nothing, so the name is validated before the step runs.
Every command Baton prints or writes into a generated script passes each operand
as one quoted shell word.


**DEP-3.** Store/document evolution has explicit compatibility and migration
contracts. Refuse unsupported versions without silent repair. Preserve operation
signatures, immutable evidence and original attempt identities across migration;
an upgrade cannot turn an unresolved old runtime into free capacity.

Owner policy 2026-12-03 (Run store): upgrades move forward. The serving engine
(manager, status reads, publisher, TUI and owner commands) opens only the
current Run store format. It refuses an older store unchanged and neither
migrates on open nor reads older formats. For the immediately preceding format
it names the converter; for an older one it says the converter requires that
preceding format and to use the documented forward conversion for the store's
own version. Moving a store to the next format is an explicit operator action.
The existing build stops the instance and shows it settled in a complete status
view. A one-time converter shipped with the new build then writes a separate
store, created from the outset with the source's permission bits, owner, group
and access ACL. Before cutover, the new engine validates it: its shape, every
row with its rowid, receipt replay, indexed reads, its access, and a status
equal to the settled read whose exact bytes the conversion accepted. A
verification run first withdraws any earlier pass, durably, so a refusal or an
interruption requires a new successful verification before cutover. Cutover
atomically puts the validated store at the store's path and keeps the source as
a record. An interruption during the
upgrade is recovered by rerunning the same step. A stop before validation
leaves the source authoritative and the partial output ineligible. A stop after
validation leaves either the untouched source or the validated store at the
path. Rollback after the upgrade is not supported: once the new engine accepts
writes, the new format is authoritative. There is no downgrade command, reverse
converter, dual writing or post-cutover restore. Historical formats and their
converters are retained as release records. Other stores keep their own
contracts.

**DEP-3a. Job export and load: the release upgrade path (owner rulings 2026-12-17
and 2026-12-19; Job 06C).** A team on a release has no in-place upgrade. It
moves by export, then a fresh install of the new release, then load: "if I can
export/import then the rest is easy - some importer will be written or hand
rolled" (2026-12-17); "export/import as THE upgrade path" (2026-12-19). After
06C, legacy record handling lives only in an importer; new work adds no
in-place legacy-compatibility branch without the owner's approval.

- **What is carried: Jobs only.** `job export --instance I --output FILE` writes
  every Job of the instance (open, parked, closed and archived) to one JSON file.
  Each Job carries its canonical ID and display ID, its title and objective at
  the current revision, its owner tier and kind (`fit`), its labels, tags,
  prerequisite Jobs (canonical IDs), its state (`open` or `closed`) with the
  outcome and the owner's rationale prose, and its threads with every message
  (thread, author, time, body) in one publication order across threads.
  A satisfied-elsewhere closure keeps its typed evidence when it names the same
  thing in every instance (a main commit, or a Job, whose ID is kept); receipt,
  candidate and Run identities of the source are not carried, so an acceptance
  line is dropped and a satisfied-elsewhere closure citing a Run is exported as
  `satisfying` with its prose (review r1 C-c). A Job created with its first Run
  takes its title and objective from that Run's creation receipt, or from its
  retained request when the creation never committed. Runs, attempts, evidence
  records, credentials, pool and catalog configuration, projects and earlier
  objective revisions are not carried. Archive visibility is carried (owner
  ruling 2026-12-21, Job 08Y): an archived Job carries its archive time
  (`archived_at`, optional in export version 1), and load records it archived
  at that time through the archive owner. Owner 2026-12-22 (Job 093, PushCoin
  D57, superseding 08Y's "an open Job never loads archived"): the archive is
  carried open or closed alike, and an archived open Job with a recorded
  integration (an earlier finish archived it open) is exported closed
  `satisfying` with the prose `job finish` closes it with. Export is
  read-only: the Authority's read API and the Job store's readers, through the
  one read-only instance opener (`instance.read_stores`).
- **Export reads an earlier release's instance (owner ruling 2026-12-20,
  option A).** `job export` is the one command allowed to cross versions, and
  only to read: the NEW release's export is run against the OLD instance's
  `instance.json`. It verifies no runtime, opens the stores read-only and
  starts, stops, migrates and writes nothing there. A source is named by its
  store formats, never by a release number: any instance whose stores are in
  the formats this release reads (`source_formats` in `tools/job_export.py`,
  printed by `job export --help`); a store it cannot read is refused, naming
  why. Knowledge of older formats lives only in export and
  load, never in another command.
- **Schema and version.** The file is `baton.v12.job-export` with an integer
  `export_version` (currently 1). It is stamped with the producing release's
  `VERSION` (`app_version`), the source Authority UUID and the export instant;
  only these stamps are instance-specific. The schema is published as
  `v12/docs/job-export.schema.json` and described in `v12/docs/JOB-EXPORT.md`;
  a release ships both under `docs/`, so an outside importer can be written
  against it.
- **Load.** `job load --instance I --input FILE --request-id O [--project P]`
  reads a file of the current `export_version` only. Any other version is
  refused, naming the version found, the version supported and that an importer
  must convert the file first; Baton has no built-in conversion chain. The whole
  file is checked first, then every new Job is recorded in one Authority
  transaction under O, so no Job is half loaded. Each Job's tier and kind are
  then journalled in the Job store, where they live; an interrupted load
  completes them only when that same load (its O) is rerun; a later load
  never adds a tier or kind to an existing Job. A Job keeps its canonical ID,
  display ID, authors and message times. A loaded open Job is scheduled under
  that full ID, whose prefix is another Authority's (owner 2026-12-22, Job
  096): the Authority's own load record of the Job (its capture receipt's
  `load_request_id`) is what makes it this Authority's Work. The prefix rule
  is decided where the Authority is known (`authority.capture.relate_own_work`,
  at nomination and for `pool compose-worker --job`), not in the pure manifest
  checks, and still refuses, with its original message, a
  foreign-prefixed Work id the Authority never recorded. A closed Job loads closed with its
  outcome and rationale. An open Job loads parked, because no Run is carried.
  All loaded Jobs belong to one project of the new instance.
- **Idempotent by canonical ID.** A Job whose canonical ID already exists with
  the same carried content is left unchanged, so loading a file twice creates
  no duplicates. A Job whose canonical ID exists with different content, or
  whose display ID is held by another Job, refuses the whole load. Nothing is
  written, and the refusal names the Job and the fix: load into a fresh
  instance, or remove that Job from the file. The same O with the same file
  replays its first result. A file's null display ID asks the instance to
  assign one and matches any ID on a later load.
- **Round trip.** Export, load into a fresh instance and export again yields the
  same Jobs: every carried field is equal, and only the stamps differ.

**DEP-4.** Rollout and authority cutover are explicit operational decisions.
This v12 design neither prescribes the running v11 architecture nor authorizes
a migration, backlog copy, deployment replacement or live execution. A v12 Run
store is not a second source of truth for the same Job authorization.

## 17. Conformance and verification

Requirements are proved at real owner boundaries with disposable stores, controlled
clocks and deterministic provider/engine adapters by default. Mocks must not write
authority receipts or invent quiescence for the implementation under test. Use
real Docker/provider execution only for a selected question that needs that boundary;
label simulated and live evidence accurately and reuse applicable accepted proof.

| Boundary | Required focused evidence |
| --- | --- |
| DB exclusion | External-I/O probe observes every affected transaction already exited, including refusal, exception, cleanup and replay paths; another connection can make unrelated progress |
| Token admission | Two real callers/processes compete for one resource; one wins; aliases/overlap conflict; unrelated resources proceed; changed checkpoint/resource refuses |
| Token return/handoff | Every normal role/resource handoff, including maintenance, waits for confirmed exact outgoing-container termination and settlement; done/output/detach/stop-request alone refuse; unknown/stale termination and surviving writers keep the hold; replay returns once without repeating effects |
| Expiry | Still-live container cannot be replaced; exact stop and positive cessation precede reset/new acquisition; delayed launch, engine failure and unknown helpers remain held |
| Renewal | Valid same-execution renewal is recorded once; competing expiry/renewal serialize; stale expiry cannot defeat a committed renewal; expired/revoked/stale/cross-execution renewal refuses; lost reply/replay does not extend twice |
| Primary completion/recovery | Host preparation completes before one leased run container; exact Docker termination and durable execution status permit release with workspace preserved; result/access checks happen at later consumption, not as a release gate; zero maintenance/helper launches; restart reconciles the same lifecycle |
| Recovery | Manager restart at each selected external-effect cut preserves identities, unknowns and custody, with no duplicate container/provider dispatch |
| Workspace/review | Writer and reviewer cannot overlap on mutable line; review binds exact retained checkpoint; changed bytes/identity refuse |
| Context | Useful correction in a new container restores the qualified conversation and retained workspace after confirmed old-container shutdown; fresh execution/token identity, competing-use/wrong-profile refusal, failed-save visibility and credential exclusion remain proved |
| Result | Partial/missing/malformed output cannot pass; byte custody survives ordinary cleanup; dead generations cannot publish as current |
| Parallel Runs | Actual independent concurrent admissions and progress; correct capacity/principal accounting; one held Run does not falsely succeed or corrupt another |
| Review/delivery | Exact independent verdict and required test evidence, reviewed proposal handback, explicit accepted base for dependent work; no automatic mainline success |
| Observation | Read-only status leaves state unchanged; stale/unknown, received commands and measured activity remain distinguishable |

A passing subset supports only its named claim. A source audit cannot certify
all dynamic paths; a fake provider cannot certify authentication or real session
restoration; old candidate hashes do not prove current code. Pin exact candidate,
commands, environment, results and limitations in the owning Job. Keep ordinary
verification focused, with sensible per-run termination and cleanup boundaries.


### Declared verification context

**VER-1.** The selected dogfood verification-context contract is task `/3`;
previous task `/2` remains frozen with its source-profile/base semantics. New
context and command outcomes use fresh, explicitly versioned proposal/evidence
contracts rather than widening old result shapes. Both holders agree on closed
members, types and path grammar; unsupported/new semantics refuse under older
versions. Preserve source provenance and declared-base checks.

**VER-2.** The task declares verification argv, repository-relative working
directory, candidate destination, named immutable inputs and their destinations,
required paths and Python import roots. Paths are canonical, contained and
relative; absolute/escaping paths, duplicate destinations and candidate/input
overlap refuse before materialization or provider work. Python import roots
derive the same closed PYTHONPATH at both holders; no arbitrary environment map
or ambient import inheritance is admitted.

**VER-3.** Worker and independent operator each materialize a fresh private
verification view from the exact candidate and sealed declared inputs. Candidate
changes and deletions are reflected exactly. Verification cannot modify retained
candidate bytes or sealed inputs, nor add fixtures to proposal output. Governed
source-driver preparation follows ART/TOK requirements; this adds no generic
manager recursive copier or mandatory maintenance container. Preflight declared
inputs, paths, cwd and import roots before running the command.

**VER-4.** Durable context outcome is `ready` or `refused`; refusal carries one
closed cause: `missing-input`, `invalid-layout`, `materialization` or
`start-failure`. Command outcome is `not-run`, `passed`, `failed` or `timed-out`.
An exit status exists only when supplied by the child. Only `passed` or `failed`
from a command started in a ready context supplies a candidate verdict. Refused,
not-run and timed-out preserve the candidate without asserting correctness.
Durable results contain safe structural facts, never child output, credentials,
absolute host paths or arbitrary exception prose. Timeout, start failure and
partial materialization clean up owned derived views while retaining source and
candidate evidence.

**VER-5.** Acceptance proves paired worker/operator context construction, version
agreement and refusal, path/overlap and missing-input refusal, independence from
ambient imports, exact candidate mutation/deletion handling, preservation and
cleanup, and safe durable outcomes. The selected historical 102-test credential
gate must pass in both independently materialized views with no skips or context
errors; a different passing subset does not substitute for that obligation.

## 18. Delivery boundary and change discipline

V12 must deliver reliable parallel useful Runs, Docker confinement and enforced
token exclusion, durable reviewed result collection, actionable failure/recovery,
working context reuse through shutdown/restoration handoffs and an honest read-only
monitor. Known work loss, duplicate
effects, isolation failures and false success are v12 defects, not deferred merely
by naming them hardening.

Broad stress/performance campaigns, advanced scheduling and shared capacity,
distributed execution, additional engine coverage, generalized operator replacement
and a richer command-capable TUI belong to separately selected later work. Existing
interfaces should allow extension without making unproved features delivery claims.

**Owner clarification 2026-10-22 — bounded native coordination versus generalized
operator replacement.** The native v12 coordination workflow needed to prepare,
execute, inspect and independently accept useful parallel Runs is part of the
current v12 adoption target. The temporary v11-to-v12 preparation and result
collection bridge is transitional, not the target workflow. "Generalized operator
replacement" above means broader workflow, organizational and UI capabilities
beyond that bounded path; it does not defer native v12 coordination itself.
This supersedes any interpretation of that phrase that postpones the bounded
native cutover. Use an explicit supported cutover preserving one coordination
authority and existing Job/evidence; this requirement alone authorizes neither
migration nor deployment. Minor polish and broader hardening must not become
adoption gates; concrete correctness, isolation, recovery, attribution and
false-success defects needed by the selected path remain blockers. Decision:
[normative design finding](../../work/records/2026/09/finding-v12-normative-design/FINDING.md).

Live-container workspace detach/reattach is deferred from v12 as a later handoff
optimization. Preserve the independently accepted experiment and its provenance;
the mechanism was demonstrated, not disproved. Reconsider adoption only through
a separately selected change with measured benefit and complete isolation/recovery
proof. Historical retained/restored turnaround observations were separately timed,
not a matched performance comparison. V12 does not require that optimization to
deliver useful parallel Runs or working context reuse.

Translate code/spec gaps into bounded Runs with exact ownership and acceptance.
First make a useful end-to-end path true, then extend it. Do not perfect speculative
matrices while the integrated path is broken, and do not waive a concrete safety
defect to call that path working. A spec review signs the specification; it does
not sign off implementation, deployments or historical experiments.

### Named verifier profiles — approved checkpoint 520cfe384a (2026-12-05)

The approved [Python verifier design](PYTHON-VERIFIER-PROFILE.md) specifies the
provider-independent `baton-python` revision 1 contract. New profile-aware Runs
MUST freeze explicit Run selection, then template default, then project default,
including configuration identity, origin, immutable image/toolchain, environment,
source context and limits. Unknown explicit selections MUST refuse without
fallback. Historical unselected Runs retain their original contracts.

Before each coding invocation (including corrections and MANUAL implementation),
a separately identified, journalled base preflight MUST prepare and probe the
exact selected input in the actual selected verifier sandbox. It MUST resolve the
prepared project interpreter, independently validate its exact lock and metadata,
and execute a real just Bash shebang recipe on executable disk-backed scratch.
Missing tools, incompatible Python, unprepared dependencies and failed scratch or
shebang probes MUST hold coding with actionable setup diagnostics. Only positive
runtime cessation and unchanged source/profile/invocation/authority permit
consumption. Unknown dispatches MUST reconcile without speculative retries.

Candidate verification MUST repeat preparation and probes in a fresh private
sandbox against the exact retained candidate's lock and metadata before running
the admitted command. Base readiness is not candidate verification or acceptance.
Setup refusal MUST remain separate from a started test failure and MUST NOT
schedule a coding correction. Offline wheels, non-root user, closed environment,
no credentials/network/engine socket, bounded evidence and existing clocks apply.
Whole-path startup timing includes preparation, probes and settlement under OBS-0.
Deployment and live provider qualification remain separately selected operations.

## 19. Selected enforcement policy and remaining implementation parameters

Owner selection, 2026-09-26, resolves the first draft's open choices:

1. **Primary four-step lifecycle (owner 2026-09-28).** Host preparation, one leased
   run container, confirmed Docker termination, then durable execution status and
   execution-gate release. No automatic maintenance/helper launch, normalization
   receipt or repair-generation chain. Permission errors preserve files and report
   failure; they are not evidence of a running writer. This supersedes earlier
   blanket container-only mutation and mandatory post-run maintenance policies.
2. **Host enforcement and renewable permission.** The host grants, explicitly
   renews, revokes and enforces tokens using its trusted deadline authority. The
   inside-container manager can use the execution's granted token but cannot
   extend it. Renewal is permitted only while the same token/execution remains
   valid. Expiry requires Docker shutdown and proven cessation before replacement.
3. **Recovery reconciles the same lifecycle.** Recover exact preparation, lease,
   launch, Docker state and outcome records without duplicate execution. Keep a
   gate for concrete uncertain runtime/launch state, not missing repair receipts.
   Automatic reset is deferred; a future selected reset is separate work.
4. **Shutdown on every ownership handoff.** Confirm termination of the exact
   outgoing container before normal resource/role transfer, as well as on expiry
   or revocation. Preserve durable state and restore context in a new execution.
   This explicitly narrows the earlier normal-return wording, which only required
   exclusion of writable capability without selecting termination. Live-runtime
   mount handoff remains deferred; healthy same-assignment renewal remains allowed.

Numerical token durations, renewal policy bounds, stop grace periods and versioned
token/maintenance schemas are concrete implementation/profile selections to pin
before execution, not invented defaults in this consolidation. The policy must
state exactly when renewal is allowed; merely receiving heartbeats is insufficient.
Deferred organizational inheritance and advanced budget/scheduling designs are
not prerequisites invented by this document. A newly discovered product choice
still requires an explicit owner decision under section 1.

## 20. Decision provenance and supersession map

These are canonical historical sources for this v12 specification. Read the latest
owner decision when a source contains several chronological positions. Proposals
in those records are not automatically requirements.

| Source | Current rule carried here; superseded interpretation |
| --- | --- |
| [V12 owner decision history](../../work/records/2026/08/finding-v12-isolated-agent-workers/FINDING.md) | Python host, inside-worker provider code, one claimed execution, artifact-neutral control, pooled agents, stage gates, parallel Runs; older Node-host, consent-container and core Git-aware designs are superseded |
| [Assignment contract](../../work/records/2026/08/finding-v12-isolated-agent-workers/findings/finding-v12-assignment-state-machine/SPEC.md) | Full identity, monotonic generations, distinct owners and replay; transition-era v11 selectors are not the v12 design |
| [Worker-control/manifests](../../work/records/2026/08/finding-v12-isolated-agent-workers/findings/finding-v12-worker-contract/findings/finding-worker-control-api-manifests/SPEC.md) | Read-only input pair, worker completion versus custody receipt, generic payload boundary; pre-claim consent wording is superseded by the later one-runtime ruling |
| [Token-baton owner decision](../../work/records/2026/09/finding-v12-workspace-removal-outside-locks/OWNER-TOKEN-BATON-20260926.md) | Short DB transactions, exclusive resource ownership and mandatory Docker cessation on expiry; token polling, mere expiry and report-only liveness cannot supply this guarantee |
| [Consolidated design owner decisions](../../work/records/2026/09/finding-v12-normative-design/FINDING.md) | September 28 primary four-step lifecycle supersedes mandatory maintenance preparation/normalization/retention/reset gates; host preparation, one leased run container, confirmed shutdown, execution status and release; later consumer output acceptance; explicit renewal only before expiry |
| [Live-session detach and restoration evidence](../../work/records/2026/09/finding-v12-live-session-workspace-detach/FINDING.md) | Preserve independently accepted live-process detach/reattach and separate new-process restoration proofs; live-runtime handoff is deferred from v12, with no matched speed comparison or implicit production adoption |
| [Container permission boundary](../../work/records/2026/09/finding-v12-container-is-the-agent-security-boundary/FINDING.md) | Broad tools inside confinement; per-command approval inside an accepted worker is superseded |
| [Trusted identity ruling](../../work/records/2026/09/finding-v12-workspace-shared-identity/OWNER-TRUSTED-IDENTITY-20260917.md) | Deliberately configured UID/GID; automatic identity-probe lifecycle is superseded |
| [Flat dossiers](../../work/records/2026/08/finding-v12-flat-dossier-storage/FINDING.md) | Stable record set; filesystem nesting as v12 Job hierarchy is superseded |
| [Per-Run limits decision history](../../work/records/2026/09/finding-v12-per-job-budgets/FINDING.md) | Owner-selected per-invocation Run overrides and retained defaults; cumulative accounting and role pools deferred |
| [Context design](../../work/records/2026/09/finding-v12-context-reuse-design/DESIGN.md) | Protected generations, actual provider qualification and serial use; proposed field names/layouts are not universal wire requirements |
| [Required reuse](../../work/records/2026/08/finding-v12-isolated-agent-workers/OWNER-REQUIRED-REUSE-20260923.md) | Reuse required for v12, initial adoption allowed on fresh contexts; optional-reuse final-delivery reading superseded |
| [Reviewed proposal handback](../../work/records/2026/09/finding-v12-initial-claude-worker-pool/OWNER-HANDOFF-PR-JOBS-2026-09-20T11-02-49Z.md) | Human/copilot integration is an ongoing selected workflow; mandatory automatic per-Run integration/singleton integrator superseded |
| [Source/workspace boundary](../../work/records/2026/09/finding-v12-standalone-multi-job-pipeline/findings/finding-source-workspace-mounts/FINDING.md) | Exact nominated source mounted read-only, persistent private disk workspace, worker-owned format acquisition; mandatory host source-tree copy/hash superseded |
| [Project agent policy](../../AGENTS.md) | Durable decisions, exact ownership, focused deterministic checks, continuity, independent acceptance and human Git ownership |

The current [deployment guide](../python/DEPLOYMENT.md) and
[review-cycle guide](../python/REVIEW-CYCLES.md) document component behavior and
operations. They supply implementation references, not authority to weaken this
target. Align them through owned documentation changes when the relevant code
conforms; do not relabel old behavior as compliance by editing this specification.

### Codex launch evidence — owner amendment W386257 (2026-11-25)

For new selected Codex turns the worker MUST observe the framed provider stream
during the invocation and retain a small, attempt-bound launch record with the
actual invocation, status and observation. The host MUST validate that record
against the frozen producer claim, admitted selection and observed image before
handoff or recovery. Diagnostic stdout size MUST NOT gate this validation.
Incomplete, missing, mismatched, rerouted or faulted evidence MUST hold the
implementation. A launcher observing that hold MUST promptly surface its reason.
Configured-model acceptance leaves actual contributors unknown. Existing Claude
participation requirements and historical decisions retain their evidence basis.

W386542 (2026-11-27), REC-6. An owner may explicitly select the exact answered implementation attempt, completion digest and candidate head for recovery on its original line. A destroyed runtime alone is insufficient. Establish exclusive writer cessation, exact reservation, generation, base checkpoint and unchanged measured output. Preserve the destroyed runtime observation. Reuse ordinary attribution, intake, publication, checkpoint and review. Interruption and replay must converge on one checkpoint and one review without another implementation turn. Uncertain evidence leaves the reservation held.

### Same-Run failed implementation input — approved design cb715f3a

An authenticated owner Start of implementation MAY recover the unique latest
settled, sealed verification-failed producer pinned by that Start's prior episodes
on the existing Run. This selects a fresh implementation attempt, not a successful
publication or a verification-only attempt. The complete contract and focused
acceptance matrix are in [FAILED-IMPLEMENTATION-RECOVERY.md](FAILED-IMPLEMENTATION-RECOVERY.md).

Recovery MUST bind current authority, scope, approved design/continuation and owner
rulings, original producer attribution, actual failed verification, declared base,
historical checkpoint, exact failed head/tree, immutable custody and positive
settlement. The source profile MUST prove clean exact correspondence, ancestry and
durable retention of both object graphs before writable reuse. Foreign, dirty,
missing or uncertain evidence refuses; no reset or replacement import is
authorized. Owner D-n / Job 01O clarification (2026-12-09): the Git checkpoint/source
adapter accounts for exact sealed product exchange outputs and discards regenerable
ignored bytecode before same-Run retry. Unknown ignored content still refuses by
name. This narrowly selects bytecode removal during writer-excluded recovery, not
blanket ignored-output cleanup. An already pending/refused Start resumes with its
original operation identity. Filesystem and engine effects stay outside database
transactions.

The failed revision is a typed implementation input. The historical checkpoint,
design approval, verdicts, receipts and original Start/refusal remain unchanged.
Writer admission MUST consume only the binding for its exact successor; no general
validation bypass is allowed. Review, design selection and integration MUST NOT
inherit eligibility from either head. Corrected output must pass ordinary
publication, verification, attribution and independent review on its own identity.

Replay of an original pending/refused Start MUST preserve its operands and reserved
successor, adding a separate recovery binding. Stable effect identities, exclusive
custody and conditional commits MUST converge on one successor and launch across
interruption and races. Current closure, cancellation, deadline, provider and final
disposition gates apply before new effects and admission; committed replay remains
readable. Existing clocks and correction counters do not reset. Historical evidence
must survive any format change through explicit forward-only conversion, never a
runtime legacy migration. General withdrawal/closure and live rollout remain
separate work.

### Admission drain and lossless stop — approved queue ruling

**Owner ruling for 00W (2026-12).** The API assigns and durably stores the Run
ID at successful submission, whether the Scheduler is serving, draining or
stopped. A retry with the same request and operands returns the same Run ID.
Clients submit, claim or report through the API according to role; scheduling
is a consumer role. Drain gates first dispatch of newly queued Runs; already
underway Runs can finish. Resume dispatches each eligible queued Run once.
This supersedes the earlier design wherever it queued only a creation request
until resume. API authorization and existing Run pins are preserved; the
ruling grants a launcher no new privileges.

[Admission drain](ADMISSION-DRAIN.md) defines separate request acceptance,
Run submission and dispatch boundaries under that ruling. Submission completes
during drain with its original identity and frozen source; the drain epoch,
owned by the Run store, holds only the first dispatch of Runs that have never
reserved a worker, and the level-triggered scheduler dispatches each eligible
queued Run exactly once after resume. Invalid requests refuse through existing
validation; terminal refusals replay and leave the pending queue. Internal
review, correction and integration episodes of an underway Run continue while
admission is drained.

Execution stop is separate from admission drain. Safe stop requires positive
cessation and retained queue, source, journals and context; no-runtime alone is
insufficient. Resume preserves identities, clocks and uncertain-effect holds.
A different instance cannot claim readiness without validated transfer evidence.

### Private Git history on a development turn

SUPERSEDED 2026-12-17 by "Worker results are files" (FILE-1..FILE-7, SEC-7,
Job 06O): a worker's own commits are no longer preserved as commits, only
inside the opaque `.git` tarball; the candidate is Baton's per-turn commit.
The text below is history.

The candidate preserves the commits the agent made on its private line, with
their original identities, parents, authors and messages. The checked-out HEAD
at provider return is the selected tip on any branch or in detached state.
The admitted entry must be an ancestor of that tip. Branches, merges and any
number of commits are allowed. If candidate files remain dirty, the worker
adds one commit of its own on top. A clean checkout needs no worker commit.
Verification measures the turn from its entry. The cumulative proposal remains
bound to the declared base for review and integration.

Every private-line turn retains the repository refs, tags and reflog as attempt
evidence, including refused turns. Size limits and incomplete capture must be
visible. Side branches belong to the evidence and do not enlarge the selected
delta. Display commit messages as quoted agent data. Never execute them or
insert them into a worker-authored commit message.

## 21. 01L implementation decomposition and acceptance

This is the specification deliverable for existing Work `01L` (new vocabulary:
Job 01L), revalidated against main `58c2f95c089bc522f1090dce0dbf6733074dacf9`.
Independent design review and the owner's approval of these exact bytes precede
any implementation assignment. This change implements no store, scheduler, CLI
or UI behavior and selects no deployment. The short dated ruling record is
[01L decisions](JOB-RUN-DECISIONS.md).

### Revalidated gaps at the admitted base

| Current owner/file (relative to `v12/python/`) | Confirmed gap and required change |
| --- | --- |
| `src/baton_v12/authority/nomination.py`: `reserve_work_job`, `work_selection` | One `work_job_selection` row and `selection_epoch=1`; preserve first-start replay and add separate ordered replacement selections/current acting ownership. |
| `src/baton_v12/authority/prerequisites.py`, `src/baton_v12/job_manager/work_dependencies.py` | Edges already address the item; readiness must read the immutable satisfying-Run fact without changing edge identities. |
| `src/baton_v12/job_manager/fresh_attempt.py`, `creation_requests.py`, `scheduler.py` | Fresh recovery and scheduling need explicit item-bound CAS replacement and exclusion through dispatch/publication/integration; a renamed command alone cannot supply it. |
| `src/baton_v12/job_manager/job_archive.py`, `tools/job_archive_command.py` | Existing visibility is Run-addressed; add Job archive ownership, all-runs-ended eligibility and shared projection. Preserve historical flags/receipts. |
| `tools/job_observation.py`, `job_status.py`, `job_viewer.py`, `job_tui.py` | Existing Run and Work wording/read paths need one Job projection and run history in detail. Do not duplicate interpretation in the TUI. |
| `tools/stack_command.py` and delegated parsers in section 15 | Existing Work/Job/manager verbs have mixed nouns and selectors. Realign help, flags, examples and all callers without rewriting persisted requests. |

### Bounded slices and file ownership

Paths below are relative to `v12/`. A path belongs to only one active slice at
a time. “After” is a required dependency, not a suggestion to run two writers on
that file. New paths are explicitly labelled. Shared API exports, schema and
test registries are serialized with their owning slice, never concurrently edited.
Every slice retains deterministic logs, JSON accounting and exact source identity;
new test modules belong to exactly one registry and group. Focused test IDs only
under `python/TESTING.md`; slow unrelated end-to-end classes and whole-group runs
are not implementation/review gates.

| Slice and finite outcome | Exclusive file ownership | Acceptance and dependency |
| --- | --- | --- |
| S1 — durable Job/Run history and compatibility | `python/src/baton_v12/authority/{schema,nomination,store,api,session}.py`, new `python/src/baton_v12/authority/run_selection.py`; `python/src/baton_v12/job_manager/{schema,store,reading}.py`; `python/tools/{authority_conversion,job_store_conversion}.py`; `python/tests/authority/test_run_selection.py` (new), `python/tests/tools/test_job_store_conversion.py`, new `python/tests/tools/test_authority_conversion.py`; registry `python/tools/parallel_test.py` | After approved 01L. Prove old identity sets, receipt bytes/signatures and replay survive conversion; zero-run parked, one-run existing and proved linked recovery histories; reject ambiguous acting/order evidence. Read both selected and acting references and original first receipt; no dispatch added. |
| S2 — explicit replacement acceptance and lineage | `python/src/baton_v12/authority/run_selection.py` and `nomination.py` transferred after S1; `python/src/baton_v12/job_manager/{creation_requests,request_acceptance,fresh_attempt,recovery_admission}.py`, new `python/src/baton_v12/job_manager/run_replacement.py`; `python/tests/authority/test_run_selection.py` transferred; new `python/tests/job_manager/test_run_replacement.py`; registry transferred after S1 | After S1. Two real callers expecting one predecessor elect one successor; exact/conflicting replay, lost reply and restart at reservation/election/binding cuts; accept with Scheduler stopped/draining; reject closed/foreign Job and changed acceptance. Original schedule always returns original Run. Record predecessor, original review base and retained head; failed reservation cannot dispatch. |
| S3 — single acting Run, completion and recovery barriers | `python/src/baton_v12/job_manager/{scheduler,manager,submission,job_integration,successful_done,work_dependencies,owner_phase_start,publication_recovery,worker_inbox}.py`; `python/src/baton_v12/authority/{prerequisites,run_selection}.py` (latter transferred after S2); `python/tools/stage_execution.py`; new `python/tests/job_manager/test_run_replacement_dispatch.py`, existing `python/tests/tools/test_parked_work_nomination.py`; registry transferred | After S2. Exercise real owning APIs with deterministic engine/provider boundaries: old live/unknown/delayed launch and publication block successor; settle exact old generation before one launch; drain/resume; stale completion cannot satisfy item; integration-before/after-fence race retains finality. Prove inherited owner decisions/review rounds, fresh independent reviewer, separate workspace and preserved candidate provenance. DONE records satisfying Run and unblocks item edges once; unrelated Jobs progress. |
| S4 — shared Job projection | `python/src/baton_v12/authority/read_snapshot.py`; `python/src/baton_v12/job_manager/{read_snapshot,work_views,project_views,projection}.py`; `python/tools/{job_observation,job_status}.py`; `python/tests/job_manager/{test_status,test_status_snapshot}.py`, `python/tests/tools/test_offline_job_status.py` | After S3. One row per Job with 0/1/many runs; correct selected/acting/barrier, inherited decisions and satisfying Run; stopped services, absent/stale evidence, unbound historical diagnostic view, all five closed outcomes. Pure reads have no scheduling/settlement effects. Expose archive field for S7, initially visible absent an explicit Job archive act. |
| S5 — display wording in TUI/status/docs | `python/tools/{job_tui,job_viewer}.py`; `python/tests/tools/{test_job_tui,test_job_viewer}.py`; `docs/STACK.md`, `python/DEPLOYMENT.md`, `python/REVIEW-CYCLES.md`; presentation text in `python/tools/{job_observation,job_status}.py` transferred after S4 | After S4. Wide/narrow lists show stable Job IDs once, runs only in detail; closed outcomes one word; correct selection/search/filter across replacement and refresh; explain Run/attempt recovery without calling deployment an execution instance. Preserve read-only behavior and evidence wording; docs distinguish target behavior from still-undelivered slices. |
| S6 — CLI verbs and all callers | `python/tools/{stack_command,stack,job_manager,work_command,work_show,work_annotations,prerequisite_command,disposition_command,dossier_command,job_archive_command,manual_job,owner_phase_start,owner_settlement,job_thread,worker_assignment,manual_takeover,start_withdrawal,design_approval_command,recover_answered,job_integration_command,credential_recovery,review_uncertainty,stopped_settlement,job_cancellation,recovery_decision,publication_decision,attempt_logs_command,attempt_diagnostics,admission_control,start_work,request_file}.py`; `python/tests/fixtures/command-entry-points.json`; `python/tests/tools/{test_command_refusals,test_absolute_instance,test_work_command,test_job_control_command}.py`; `python/COMMAND-REFUSALS.md`, `docs/STACK.md` transferred after S5 | After S3 and S5; archive verbs land only after S7 API. Inventory every section 15 leaf, help and selector. Job actions resolve exact J and pin revision; Run actions reject J in R slot and vice versa; cross-Authority, stale selection and changed replay refuse. Existing persisted operands remain readable/replayable through owners despite removed flags. Host owner updates `recovery/*/nominate.sh`, `recovery/*/rollout.sh`, `rollout.sh` as separately supplied exact paths before CLI rollout; they are not writable authority for this worker. |
| S7 — Job archive/restore | New `python/src/baton_v12/authority/job_archive.py`; `python/src/baton_v12/authority/{schema,api,session,read_snapshot}.py` transferred after S1/S4; `python/src/baton_v12/job_manager/job_archive.py`; new `python/tests/authority/test_job_archive.py`; `python/tests/tools/test_terminal_job_archive.py`; registry transferred after S3 | After S3/S4, before S6 archive exposure. Authenticate Job-addressed operation; archive closed zero-run and all-ended multi-run Jobs; refuse open, live, uncertain, pending replacement/integration/ending cases. Exact replay/restart and close/replace/archive races. Restore leaves closure and every receipt unchanged; default/all/archived lists agree; historical per-Run flag never silently archives Job. |
| S8 — joined consumer and conversion evidence | New `python/tests/tools/test_job_runs_workflow.py`, registry transferred after S7; `python/tests/tools/test_job_tui.py` transferred after S5; `docs/STACK.md` transferred after S6 | After S5/S6/S7. Deterministic worked 00H flow through installed source dispatcher, real stores, shared reader and TUI: held e91df7bc, one pending replacement during drain, safe dispatch, independent review history, satisfying S, dependent readiness, archive and restore. Prove identity/receipt sets before and after conversion and replay. No live qualification claimed. |

Brace lists above enumerate exact files, not package-wide ownership. New test
paths are planned, not added by this design Job. A slice needing an additional
owner path must name it and serialize ownership before editing; no broad
supervisor refactor or internal Python package rename is selected. S5 and S7 may
proceed independently after S4 because their files are disjoint; S6 waits for
both and consumes their reviewed APIs. Schema/export/registry handoffs remain
serial even where other work can progress independently.

### Existing backlog and release ordering

**Sequencing decision for 00Q, 01F and 015:** retain these three existing Job
identities and sequence their remaining implementation against this approved
specification; do not absorb/delete them or create duplicate competing CLI/UI
work. Approved 01L is their specification prerequisite. Their delivered pieces
are reused, and any remaining work that overlaps S5, S6 or S7 is performed under
the existing item's identity with that slice's exclusive ownership and acceptance.
Before assigning one, read its then-current recorded scope, candidate and verdict
and record the exact slice allocation; the admitted source contains no canonical
records for these three, so this design does not invent their titles, completion
or historical acceptance. Non-overlapping remaining outcomes keep their own
acceptance. Joined S8 and public CLI rollout wait for all applicable remaining
00Q/01F/015 outcomes; independent delivery does not require an artificial serial
order among disjoint files. This is the dependency plan, not a claim that graph
edges or assignments have already been changed.

016 and 018 are already delivered per the owner. Reuse them as accepted inputs;
do not reopen or reimplement them merely for terminology. Existing identities,
review history and receipts remain. Host script updates and any deployment/data
conversion are separate owner-selected operations after joined review; this
specification is neither a live-run request nor approval to migrate.

### Design-only verification

`sh v12/python/verify-01l-design.sh` uses plain `python3 -B`, one worker, exact
existing documentation/consistency test IDs and no prepared-interpreter resolver
or frozen build. At this base the scans modules do not read DESIGN.md directly;
the gate must say so rather than claim nonexistent DESIGN coverage. It includes
existing documentation checks and registry consistency, then checks the new
specification's local decision link and completeness of the CLI inventory against
the maintained installed command inventory. These structural checks do not prove
runtime semantics or replace independent substantive design review.

Run on the final candidate only and retain the console log, JSON ledger with
collected/executed IDs, measured duration, environment and before/after source
identity. No test modules or expectations need changing for this spec patch.
Reviewers review statically with targeted reproductions for concrete concerns;
the recorded worker gate counts and is not routinely rerun.
