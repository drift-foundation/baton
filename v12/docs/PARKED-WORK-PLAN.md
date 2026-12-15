# Native parked Works — implementation proposal

2026-11-29. Source base: `519db52337bae3b46a9a274b896d249af4474b86`.
Planning Work: `d9ea0096-W40034579913574590445485874085544130010`.
This is a single-file candidate for independent review and owner selection, not
implemented behavior or permission to launch, migrate or deploy anything.

## 1. Outcome and accepted boundaries

Capture an objective as durable, project-bound Work without creating a Job.
Show it in the read-only backlog. Later, the authenticated host CLI selects its
full Work ID and supplies an executable ordinary template request. Nomination
creates one Job **on that original Work and project**. Idle workers, a manager
restart, labels, viewing the backlog and ordinary notes never nominate Work.

Once nominated, automatic Jobs follow their admitted implementation/review
workflow. MANUAL is a separate phase-progression policy for a Job that already
exists; it is not the representation of a parked objective. The first delivery
here nominates an ordinary automatic Job. Existing MANUAL behavior remains
unchanged; generalizing nomination to MANUAL templates is not needed to deliver
capture-now/start-later. Likewise, the existing owner-directed **Start phase**
action reruns a phase of an existing Job; it is not this Work nomination action.

Apply [DESIGN](DESIGN.md) ID-1–ID-7, DB-1–DB-7, SCH-1/SCH-1a, SCH-2m,
SCH-2a, REC-3, HOST-8, LIM-5 and OBS-1/OBS-2. Filing Work does not launch a Job;
execution ending does not accept an objective or automatically close its Work.
Ordinary labels suffice; no release model, scheduling-by-label or `key=value`
tags. No v11 bridge or backlog copy, automatic integration, migration, live run,
product code, schema or test change belongs to this planning Job.

[PROJECT-JOB-ADMISSION](PROJECT-JOB-ADMISSION.md) describes the current selected
project admission. [PROJECT-OWNERSHIP-PLAN](https://github.com/drift-foundation/baton/blob/574d87cd508fe067b29c4c9df8683ac83e0a73fc/v12/PROJECT-OWNERSHIP-PLAN.md) sections
3–7 supply the proposed joined interface. Its older source inventory and proposed
ordinary-actor creation grants are superseded for ordinary admission by the
implemented slice B and DESIGN's 2026-11-29 ruling. Use the installed authenticated
owner account and owner-approved host copilot submission; neither team membership
nor a participant supplied in a request grants creation. Catalog stewardship
remains Slawomir's. Do not reopen these settled choices as owner questions.

## 2. Current source trace and required changes

All paths in this table are relative to `v12/`. Symbols are the review locators.

| Boundary | Current source fact | Required extension |
| --- | --- | --- |
| Work storage and identity | `python/src/baton_v12/authority/schema.py` defines `work`, `work_creation`, `work_label`; `authority/identity.py:check_work_id` accepts the authority-prefix/positive-decimal Work spelling. `authority/core.py:Core.create_work` persists an open unclaimed Work, phase, route, scope, creation provenance and labels atomically. It defaults to queued but accepts parked. | A supported host capture operation must mint a parked Work and persist name, objective and project without a Job. Raw bootstrap `create_work` is not an authenticated capture CLI. |
| Parked exclusion | `authority/core.py:UNCLAIMABLE_PHASES`, `Core.claim` refuse parked and blocked Work. `Core.project_work` projects it; `Core.works_with_labels` reads the label predicate. `Core.start_phase` changes route and handles a prior assignment, but does not unpark an unclaimed Work. | Add an explicit nomination state machine; neither a generic route change nor calling `start_phase` is an adequate start-Work implementation. |
| Catalog and project binding | `authority/catalog.py:register_team`, `register_project`, `rename_project`, `select_project`, `create_project_work`, `work_project`; `authority/api.py:Authority` exposes their public API. `create_project_work` atomically selects a project and creates Work, rejects adopting existing Work, and returns `baton.v12.project-job-binding/1`. `schema.py:work_project` requires a unique non-null `job_id`. | Capture cannot reuse this Job-dependent relation unchanged. Separate a Work's initial project association from the later Job-selection receipt; preserve existing direct-create receipts. |
| Host permission | `python/tools/project_catalog.py:_authenticate` uses `tools/manual_job.py:_owner_actor` and owner-controlled installed configuration. `tools/creation_ports.py:ProjectAdmission.validate/bind` recheck project/source compatibility and configured producer routing. | Reuse authentication for capture and nomination, including queued admission. Never accept an actor, arbitrary scope or source path as authority in a request. |
| Client and serving queue | `tools/job_manager.py:_create`, `_creation_request`, `_performed`, `_created`, `_answer_requests`; `tools/creation_ports.py:retain_request`; `job_manager/creation_requests.py:record`, `pending`, `settle`, `attempt_status`. UUID/operands are retained before dispatch, queue identity precedes effects, direct and serving paths share admission. | Add a versioned start-existing-Work request to this same ownership/queue path. A queued nomination is intent, not accepted Job creation or permission to run. |
| Ordinary admission | `job_manager/creation.py:create_template_job`, `_asked`, `_recorded`, `_reserved`, `_acquired`, `_owned`, `_completed`, `_record_project_binding`. Request replay precedes deployment derivation; reservation precedes Authority/deployment effects; the project receipt is journalled before `submission.submit`. | Branch explicitly by direct versus existing-Work intent; reuse resolution, servability, reservation, deployment and submission owners. Add the per-Work winner and recoverable activation described below. |
| Direct Work derivation | `creation.py:generated_work_id` derives the Work from Authority/Job identity. `tools/creation_ports.py:DeploymentDerivation.derived` uses it; `NewJobBinding.create_binding` publishes the selected Work binding. `creation.py:job_work_of` returns a Work only when it matches the generated identity, following retry lineage. | Existing-Work mode must never call this generator to replace the selection. A typed, validated binding must make the original Work available to derivation and lineage reads. |
| Execution delivery | `tools/stage_execution.py:_created_works`, `_on_created_work`, `_works_served` currently recognize generated Works; `_served_deployment`, `_disagreements`, `servable_workers` validate delivery. `tools/single_worker.py:job_task_reader` exposes `reader.created_work` using `job_work_of`. | Extend all these seams to validated nominated bindings. Changing only the CLI or reservation row would leave a different/installed Work in worker manifests. Do not allow an arbitrary Work override. |
| Scheduling and runtime | `job_manager/submission.py:submit` owns durable submissions/stages. `job_manager/scheduler.py:reserve`, `reconcile_allocations`, `PooledManagerOperations` own capacity; `tools/stage_execution.py:_job_eligibility` excludes incompatible workers before reserve. `worker_manager/offers.py:issue_offer`, `submit_claim`, `settle_claim`, `recover_on_restart`; `worker_manager/attempts.py:request_runtime_start`, `reconcile_runtime` own claim/attempt/launch recovery. | Add nomination admission gating at the scheduler boundary; preserve normal claims, tokens, launch journals and reconciliation. Nomination itself issues no offer or launch. |
| Work CLI and labels | `tools/work_command.py:_list`, `VERBS`, `main` provide list/labels/label-work/unlabel-work, not capture or nomination. `authority/labels.py:canonical_label`, `canonical_label_set` own the plain-label grammar. | Add host capture/detail and phase/project filters without duplicating label grammar. Repeated label filters stay ALL-OF; `--without-label` stays exclusion. |
| Monitor | `job_manager/reading.py:read_status` opens stores read-only; `projection.py:materialized/status` produces Jobs, not unstarted Works. `tools/job_status.py:read`, `tools/job_viewer.py:Snapshot`, `read_snapshot`, `_shaped`, `render_list/detail`; `tools/job_observation.py:job_view` share observation semantics. `tools/job_tui.py:view_of`, `settle`, `_list_blocks`, `source_from` consume published snapshots, key selection by Job ID and already display `display_name` when available. | Publish a separate typed Work backlog collection in the shared snapshot. The TUI must not query Authority independently or pretend a Work with no Job is an empty Job. Preserve existing name/status behavior. |

## 3. Proposed durable data and authority

These are proposed API/storage shapes, not existing contracts. Use supported
Authority and JobStore APIs; no CLI/TUI SQL or cross-store transactions.

**Capture identity.** Client generates an OS-random UUIDv4 capture operation and
retains it with all operands before sending. Derive a valid Work ID deterministically
from that UUID and the full Authority UUID (the existing `generated_work_id`
hash-to-positive-decimal technique can be factored into a distinct capture
namespace). It is independent of any future Job UUID. Authority checks the full
namespace, reserves the Work key atomically and refuses any collision; the short
prefix is display syntax, never sufficient namespace validation. Exact capture
replay returns the entire original receipt. A name may duplicate another name.

**Atomic capture.** Proposed `Authority.capture_parked_work` validates the owner,
registered project and permitted installed source, native contract and configured
route, then writes Work (`status=open`, `phase=parked`, no handler/live claim/gate),
creation provenance, labels, immutable project association and objective together.
No Job, submission, worker allocation, workspace or deadline is created. Required
inputs: project UUID, nonblank display name and nonblank objective. Scope,
acceptance, template and verification may be supplied later at nomination. Capture
need not find an idle worker or launch a provider. Route/scope are trusted instance
selections; neither project membership nor route text is a grant.

**Bounded additive storage proposal.** Add an Authority-owned `parked_work_intent`
relation keyed by Work ID: capture operation/digest, display name, objective,
revision (initially 1), project UUID, team UUID, installed source, catalog revision,
association receipt, authenticated actor and capture time. Keep labels in
`work_label`. The association has its own versioned Work-project receipt with no
fictional Job ID. Extend `Authority.work_project` to return the validated
association for this relation or the existing `work_project` relation. These
sources must be disjoint per Work; both present is an integrity refusal, not a
precedence rule. Authority owns one logical association through one API. Keep old
`work_project` rows and `project-job-binding/1` receipts byte-for-byte unchanged;
no historical backfill or table rebuild is implied. New direct creation continues
to mint its Work and use its present association path.

Add an Authority-owned `work_job_selection` relation with unique
`(work_id, selection_epoch)` and unique Job UUID. For this first-start feature,
epoch 1 is available only to an open, unclaimed, ungated, captured parked Work
without a previous nomination. Store full authority/Work identity, project
association identity, expected objective revision, Job UUID, start operation,
canonical intent digest, actor/decision, state and original receipts. States:
reserved, activated, and explicitly held/retired when applicable. The initial
selection is never deleted or replaced to make a retry work. An authenticated
operation journal supplies exact receipts and conflicts, not process memory.

The Job store's creation reservation retains mode `start-work`, Work reference,
selection epoch, project UUID, association reference, objective revision/digest,
original operands, resolved template and immutable deployment/input selection.
Journal the Authority reservation, project-Job binding and activation receipts.
Use a versioned project-Job receipt for nomination: same identity/provenance facts
as direct admission plus reference to the earlier Work association and selection.
Do not overwrite the capture association with a Job creation receipt. Status
reads the retained Job snapshot offline through an extended `project_binding_of`.

Owner decision 2026-12-04 supersedes optional/default nomination source pins.
Nomination requires an exact caller-supplied Git commit verified against the
registered project source before reservation. Parked Work stays revision-free;
the receipt, task and checkout bind one identical commit. Exact retries retain it,
changed commit intent refuses, and subsequent nominations may use different
commits without instance restart or reconfiguration. See DESIGN's nomination rule.

The nomination binds a specific executable interpretation of the captured
objective: keep the original text and all supplied scope/acceptance visible in the
receipt. Do not silently replace the objective with another task. First delivery
has immutable capture text; correcting metadata/objective via a revision API is
an explicit owner choice below. Ordinary label changes remain independent and
neither change project nor nominate Work; start does not relabel existing Work.

Owner decision 2026-12-15 (Job 015) makes that choice: title and objective of a
parked, unnominated Job are revisable through append-only Authority revisions;
nomination binds the current revision and every earlier text stays readable.
DESIGN's "Parked Job nomination" section holds the rule; this plan's
immutable-capture wording above and in choice 1 below is superseded by it.

## 4. CLI, selection and permission

Proposed syntax only; none of these additions is claimed available today
(`work capture` was never installed; the other three are the 01L S6 spellings): <!-- historical -->

```text
baton-v12-stack work capture --instance I --project P --name "Objective" \
  --statement "Capture this outcome" --label backlog --request-file capture.json  # historical
baton-v12-stack job list --instance I --phase parked --project P  # historical
baton-v12-stack job status W --instance I
baton-v12-stack job schedule W --instance I --request-file start.json \
  --source-commit FULL-GIT-COMMIT --task "Implementation name" --work-scope PATH --acceptance "Observable outcome" \
  [existing template, test-scope, verification, worker and permitted limit operands]  # historical
```

`I` is an explicit installed instance selector; examples are not deployment
instructions. Capture prints full Work ID, project/team, phase, revision and
receipt. Nomination prints original Work/project, Job UUID, selection ID,
resolved template, automatic mode and recorded/pending/accepted/refused state.
A pending wait timeout does not cancel. Reuse the current wait/return-after-record
behavior; stopped and serving managers admit through the same operation.

Before dispatch, resolve W read-only and retain the full Authority UUID, W,
project UUID, association reference, expected revision, Job UUID, start-operation
identity and all executable operands in the request file. Derive the operation
identity from that retained UUID or retain it separately, never mint one per retry.
Reusing a request file with different inputs refuses locally and at the owning
store. Lost files do not justify generating a new request: `job status J` must expose
the original nomination identity and supported receipt retrieval.

There is no project override on start-work. If an asserted project option is
provided for automation it can only check equality. The catalog validates the
Work's stored project against the selected installed worker source. Current
project display names may differ after rename; historical receipt names remain
unchanged. No inference from directory, team, labels or a unique catalog entry.
Legacy unbound Work is readable but cannot use this path; any initial association
for it needs separately selected owner policy. No implicit adoption/migration.

Capture and start-work use the installed owner OS gate; the manager reauthenticates
before new effects. Worker sessions and inbox prose expose neither operation.
Authorized ordinary label operations remain as today and are not nomination
permissions. Reading follows existing installed-store access, with no new grant
from visibility. Completed exact replay discloses an existing receipt under read
access; it does not grant new mutation authority. New effects after a pending
reservation require current permission, source compatibility and eligibility.

## 5. Nomination transaction and recovery protocol

Extend `create_template_job`'s owner composition; do not make a second admission
engine. Version request parsing/digests explicitly, keeping direct and old completed
replays unchanged. A new `start-work` request cannot be interpreted as direct-create.
The derivation receives the **validated existing Work** and composes task/manifests
on it; it must not derive a replacement from Job UUID.

Ordered operations under the existing exclusive instance ownership and per-UUID
invocation lock (`tools/fresh_attempt_ports.py:InstanceOwnership`):

1. Retain client intent; authenticate and record it in `creation_requests` before
   any creation effect. Completed same-intent replay returns first. Resolve and
   pin the selected template/input/configuration once for new admission; resume
   persisted resolution on interruption rather than accepting changed defaults.
2. Reserve the Job UUID in the Job store, before any Authority mutation. Include
   mode, selected Work/project and all operands in the digest. No runnable Job
   exists. Validate required scope, acceptance, role contracts and limits through
   ordinary owners; fail before reservation where validation is effect-free.
3. Call proposed `Authority.reserve_work_job`. In one Authority transaction check
   full namespace, original project association/revision, native contract,
   `open + parked + handler null + no live assignment + no gate`, route eligibility
   and current authenticated permission; elect the unique epoch-1 Job winner.
   Write selection and its project-Job binding receipt. **Leave Work parked.**
   Two different Job UUIDs cannot both reserve this selection, even across
   processes. A loser reports the winning Job/operation and has no binding,
   submission, claim or runtime effects; its refused request record is retained.
4. Persist that receipt in the Job store; publish the inert deployment binding,
   validate task/manifest Work and project/source agreement and all role
   servability. Binding publication alone authorizes no scheduling. Recover
   published binding by its original identity and bytes, not file existence.
5. Obtain an idempotent Authority activation receipt for the exact selection.
   Recheck reservation/revision/project, owner permission, open/unclaimed state
   and gates in that transaction. Transition parked to queued, retain selection
   ownership, and record route/activation. This is neither a claim nor launch.
   All ordinary Authority operations that could bypass or invalidate a pending
   selection must refuse or explicitly fence it; `start_phase` must not serve as
   an unpark shortcut. Claims remain governed by ordinary route/principal rules.
6. Journal activation, then submit the one resolved ordinary Job using the
   existing submission identity. The scheduler must require matching retained
   nomination admission facts for start-work Jobs before **any reserve/offer**;
   an incomplete reservation or deployment binding is not a scheduler input.
   Revalidate current Authority eligibility at normal offer/claim boundaries.
   The instance guard excludes interleaved manager dispatch during admission.
   Unrelated claims or gates observed after activation hold admission rather than
   being overwritten. Authority owns authorization; JobStore owns runnable stages.
7. Commit the complete creation receipt and settle the queue. Resume ordinary
   automatic scheduling. Claims mint the normal assignment generation; existing
   token, attempt, launch and command identities own execution. Completion replay
   is not a request to schedule a second attempt.

The queued-but-not-submitted interval in step 5 must be observable as
**Nominated — admission incomplete**, not runnable backlog or a lost Work. This
ordering uses the existing inert-binding-before-submission design without needing
a transaction across stores. No component scans queued Authority Works to invent
Jobs. Guard the supported generic submission/phase-start surfaces against attaching
an unrelated Job to a reserved captured Work: require the selection's Job binding
(or an explicitly supported later lineage) at manager admission and execution
composition. A generic claim cannot create a Job or bypass runtime admission.

All filesystem/deployment/other-store/engine calls occur after the caller's DB
transaction exits. Rechecking permission and expected versions is an owning
transaction, not a stale CLI preflight. A revoked owner, changed source, gate,
closed Work or uncertain conflicting runtime leaves a named held state; it never
steals an existing claim, clears a resource hold or substitutes another project.

| Crash/lost-reply boundary | Recovery and absence of duplicate effects |
| --- | --- |
| Before capture commit / after commit before reply | No Work, or one parked Work with a replayable complete capture receipt. Retained operation/UUID distinguishes them; retry cannot mint another. |
| After queue/Job reservation, before Authority selection | Same request resumes under instance ownership. Work is still parked; no submission or launch. An unrelated UUID cannot evade a retained intent collision. |
| Authority reserved, manager receipt missing | Read/replay that exact Authority operation. Recover same Work/project/Job/selection; no new Work or epoch. Parked exclusion still prevents claims. |
| Deployment binding published, activation missing | Reconcile the same inert binding and reservation. No Job stages exist; do not launch from binding presence. |
| Activation committed, reply/journal/submission absent | Replay activation before checking the now-queued phase as a fresh start. Preserve the queued/incomplete selection and resume the original Job only. A competing UUID loses. Lost permission prevents new effects and exposes a hold. |
| Submission committed, creation receipt/queue answer missing | Reconcile `submission.submit` under the original identity, complete the original receipt, settle queue. Scheduler admission requires recorded selection/activation. No second submission or Job. |
| Receipt returned or lost, then restart or concurrent retry | Return the full original receipt, including historical project/team and Work binding. No derivation, reactivation or new scheduling effect. |
| Claim/launch/command issued, reply lost | Recover the same offer/assignment/attempt and persisted start operation with `offers`/`attempts` owners. Inspect the correlated runtime; never retry an uncertain provider turn as a fresh one. Unknown runtime retains exclusion. A manager restart is not proof of cessation. |

Reject changed name, Work, project, mode, statement, template, scopes, acceptance,
limits, source selection or expected revision under the same UUID before further
effects, including pending/refused requests. Reject a second UUID for the consumed
selection even if the first Job ended. Different UUIDs do not grant an implicit
rerun. Existing legitimate correction/phase Start/recovery paths keep their own
identity and lineage rules; this is not a global one-Job-ever-per-Work constraint.
A future new nomination epoch or withdrawal must have an explicit audited policy,
fence delayed requests and account for prior effects; it is not timeout cleanup.

LIM-5 Job time starts at durable accepted Job creation, not capture, first backlog
view or restart. Retain the existing accepted-creation timestamp/origin through
partial receipt recovery. Stage clocks begin at execution admission as today.
There are no parked Job budgets to pause or reset.

## 6. Shared read model and read-only TUI

Extend the shared versioned snapshot with `works`, separate from `jobs`, and a
Work-read availability/freshness envelope. Each row carries full authority/Work
identity, display name, objective/revision, actual phase/status, project/team IDs
and labels, association provenance, nomination state and linked Job ID if present.
Read Authority through a supported read-only snapshot API. Join nomination facts
with JobStore reads after releasing each store's read transaction. Cross-store
versions may differ: expose **admission incomplete / join pending** and their
observation times instead of asserting a global atomic snapshot. Missing Authority
or old producer schema means backlog unavailable, never an empty backlog.

The existing publisher produces this collection; CLI text/JSON, monitor and TUI
consume the same shared Work interpretation. Add a simple **Backlog** view beside
Jobs, defaulting to parked and admission-incomplete Works. Optional all-Works
filter keeps linked/nominated items inspectable. Rows show **Work name | Project |
Team | State**, with ordinary labels and an ID disambiguator/detail. Details show
objective, full IDs, association, nomination receipt/Job link and reason for any
hold. No attempt/progress bar is invented for a Work with no Job. Existing Jobs
retain their actual `job_view` headline, MANUAL mode and phase facts.

Key Work selection by `(authority_uuid, work_id)`, Job selection by Job ID; never
by display name, row index or a reused widget key. Refresh/reordering and duplicate
names must preserve selection. On nomination a selected parked row may leave the
parked filter: show a clear transition/link to the Job or move selection explicitly,
not a phantom missing Job. Filters use stable project IDs and existing label
predicates; they grant no visibility. Legacy unbound records display Unassigned;
a failed association lookup is unavailable/integrity error, not Unassigned.

The TUI offers navigation, filters, details and refresh only: no Start, capture,
acknowledgment, claim, renewal, reconcile or repair. Preserve 15-second stale
snapshot semantics, distinct observation/activity ages and disconnected banners.
When services stop, durable CLI reads still show backlog; a stopped publisher's
TUI snapshot remains visibly stale. Do not add a second TUI polling authority.

## 7. Required two-Work proof and focused acceptance

Use disposable real Authority/Job/Control stores and installed fake/replay
provider/engine boundaries. P is one registered project (full UUID), T its team,
R its allowed installed source; other projects may share T/R without being P.
A is the full Authority UUID. W1/W2 and J2 below abbreviate persisted full IDs.

1. Authenticated capture creates `(A,W1,P,T,R)` and `(A,W2,P,T,R)`, both parked,
   with duplicate display names permitted and different capture operations.
   Observe two Work records/associations and **zero Jobs, submissions, offers,
   claims, allocations, runtime starts and provider dispatches** for these Works.
2. Stop/reopen manager and stores with empty process memory and idle eligible
   workers. Tick scheduling several times and read CLI/TUI. Both remain parked
   and visible, with unchanged IDs/project/receipts and all execution counts zero.
3. Select **W2 by full Work ID only**. Retain request S2 with J2 and P inherited
   from W2; activate the automatic implementation/review template. W1 remains
   parked. One Authority selection and one Job binding name `(A,W2,P,J2)`;
   no third Work is created. Every delivery manifest, assignment and attempt
   names W2; none names `generated_work_id(A,J2)` unless coincidentally identical
   (choose fixtures where they differ so a wrong implementation fails).
4. Lose the reply, retry S2, restart at each table boundary, and race two exact
   S2 callers plus a different-UUID request for W2. All successful exact replies
   equal the complete original receipt. The other UUID is refused with J2's
   identity. Repeat with altered P/Work/task/mode under J2: zero new effects.
5. Hold the deterministic implementation running while restarting the manager
   and replaying nominations. Observe exactly **one J2, one submission, one
   implementation allocation/claim/attempt, one actual runtime creation/start and
   one provider invocation** on W2. W1 still has zero of each and stays parked.
   Resume by observing that same runtime, not dispatching it again.
6. Separately let the fake implementation end and the independent reviewer run
   through the real workflow. Review is a legitimate second phase launch, not a
   duplicate implementation. Count launches by Job/stage/episode and assert one
   implementation plus the selected review, with no extra launches from retries.
   This distinction prevents a misleading “one launch total” claim for a
   two-phase automatic Job. Retain original Work/project through review and result;
   completion alone never claims integration or closes the objective.

Count effects at their owning boundaries, not calls to a mocked creator or
returned receipt lengths. Inspect durable API records for Work creation,
association, selection, submission, stage allocation, claims and attempts; use a
persistent deterministic engine/provider event sink to count actual container
create/start and provider-dispatch effects across process restart. A repeated
idempotent read/RPC is not a second effect. Assert negative counts for W1 and
losing/conflicting requests as well as positive counts for J2. Restart harnesses
must reuse that sink and retained stores, never reset their counters at the cut.
No fake may manufacture an Authority receipt, accepted verdict or cessation proof
for the real owner under test. Label engine/provider evidence as simulated.

Additional focused checks:

- Concurrent capture replay; changed capture operands; malformed/foreign Work or
  project UUID; unknown project, source mismatch, unauthorized caller/worker
  message, revoked permission during unfinished admission. Every refusal preserves
  original records and has no prohibited effects.
- Reservation-versus-close/gate/claim races, stale objective revision, replay after
  project rename, corrupt/missing binding, delayed activation and retired request
  fencing. Unknown prior runtime blocks conflicting dispatch; no duplicate on lost
  launch reply or after confirmed settlement.
- Explicit nominated binding through derivation, servability, `job_work_of`,
  `job_task_reader`, review and supported retry lineage; legacy/generated direct
  creation and historical complete replay remain unchanged.
- Read-only application state/schema unchanged by CLI/monitor/TUI; backlog visible
  with no Jobs; duplicate names, project/label predicates, unavailable Authority,
  incomplete joins, old snapshot version, stale/disconnected data, narrow terminals
  and selected-row transition to a linked Job. No reads schedule work.

Future implementation declares logical groups `authority`, `job_manager`,
`tools-pure`; add focused `manager-pure` coverage only if runtime/offer contracts
change. Follow [python/TESTING.md](../python/TESTING.md) with its prepared interpreter
and `just --justfile v12/justfile test-one <exact-id>` while developing, then the
selected `test-group GROUP` acceptance. Relevant existing modules include
`tests.authority.test_project_catalog`, `tests.authority.test_operations`,
`tests.job_manager.test_creation`, `tests.tools.test_creation_ports`,
`tests.tools.test_creation_while_serving`, `tests.tools.test_stage_execution`,
`tests.tools.test_job_observation`, `tests.tools.test_job_tui`. Add new tests to
exactly one execution registry and group; retain log, collected/executed counts,
ledger and source identity. No full suite, live provider or engine deployment is
selected here. This planning candidate changes/runs no product test.

## 8. Ordered implementation slices and owner decisions

| Order | Bounded deliverable and proposed file ownership | Focused exit condition |
| --- | --- | --- |
| 0 | Owner approves this behavior and required DESIGN delta, including capture/nomination permissions and lifecycle. Independent review checks source claims and cross-store feasibility. | Explicit policy for pending and completed nomination; no implementation inferred from this plan. |
| 1 | Authority capture/association/selection APIs and additive schema, `authority/{api,core,catalog,schema}.py` (or a narrowly factored module), Authority tests. | Atomic parked capture and project association, immutable replay, unique selection winner and activation; no Job/claim effects. |
| 2 | Versioned existing-Work admission and binding, `job_manager/{creation,creation_requests,documents}.py`, necessary schema/submission/scheduler guards; `tools/{creation_ports,fresh_attempt_ports,stage_execution,single_worker}.py`. Serialize overlap with project admission and phase Start work. | Preserve W/P in every composed input; reservation→activation→submission crashes converge; generic alternate admission cannot bypass a selection. Generated direct path unchanged. |
| 3 | Host CLI in `tools/work_command.py`, `tools/job_manager.py` and stack routing/parser owner as needed, retained request plumbing and user docs. | Capture/list/show/start-work through stopped and serving instances; owner authentication and exact retries; two idle parked Works remain inert. |
| 4 | Shared Authority backlog read and snapshot extension in `job_manager/{reading,projection,documents}.py`, publisher composition, `tools/{job_status,job_observation,job_viewer,job_tui}.py`; read-only tests. Coordinate with project filters/names work. | Backlog present without Jobs, truthful project/team/phase, stable selection, offline/unavailable/stale behavior, zero mutation. |
| 5 | Joined deterministic acceptance and independent exact-candidate review. | Two-Work trace, concurrent distinct/exact starts, all crash cuts, actual effect counts, original Work/project through automatic review; source/path ownership and compatibility evidence complete. |

Do not implement slices concurrently on overlapping files. Authority/read-model
contracts may be reviewed independently once fixed; integration follows these
dependencies. Tests and implementation listed above are future scope, not edits
authorized by this Job. Migration/deployment require their own selection.

Remaining owner choices, with recommendations (not blockers to reviewing this
plan):

1. **Approve initial lifecycle:** capture is immutable objective revision 1;
   first nomination consumes epoch 1, with no automatic repark, re-nominate or
   Work closure. Recommend this bounded policy. If editable objective metadata,
   withdrawal or another independent deliverable on the same Work is needed now,
   select its explicit revision/fencing/acceptance semantics before dependent work.
2. **Unfinished admission disposition:** recommend resumable same-intent admission
   with visible holds and no automatic reservation expiry. Select whether an
   authenticated explicit retire/withdraw operation is required in the first
   implementation; it must permanently fence delayed requests and preserve all
   partial effects before permitting any future selection.
3. **Legacy unbound parked Work:** recommend refusing nomination initially, with
   honest read-only visibility. Supporting an initial project association later
   needs an owner-selected operation; no guessed project or live migration.
4. **UX naming:** recommend `work capture` and `job schedule J`, with a <!-- historical -->
   Backlog tab and distinct existing phase Start command. Names/labels never
   become selectors. Approve syntax and whether phase-mode expansion is desired
   later; automatic nomination and existing MANUAL semantics are already distinct.

Independent reviewer must recheck actual source at this base, especially the
Job-dependent project schema, generated-Work-only execution checks, admission
ownership and runtime recovery seams. Verify exactly this one regular file is the
candidate, no product/schema/tests/configuration changed, and no invented dynamic
proof or owner acceptance. Owner review selects feature implementation separately.
Leave this file uncommitted for the adapter.

## Follow-up scheduling ruling (2026-11-30)

When nominated Jobs compete for the same available worker, dispatch the
highest-priority eligible Job first. At equal priority, use FIFO in the order
the Jobs became ready for that worker. A Job enters that order once its phase
prerequisites are satisfied, even if the worker is still busy. Parked Work
remains outside the dispatch queue until nominated. Jobs with separate
available workers may proceed concurrently.

Acceptance example: hold the coder busy, make A ready, then make B ready at
the same priority. Restart the manager and release the coder. A must get the
first reservation and B the next. If A was parked earlier but became ready
after B because of a dependency, B must get the first reservation.
