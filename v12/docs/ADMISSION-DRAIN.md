# Owner admission drain, worker closure and retirement safety

Status: approved queue ruling for 00W, applied to the carried implementation
candidate for independent review. This revision carries the reviewed candidate
delta (5f2468fe655f4270622ec08c02b67040bcf4a5fc ->
fc74a9308a03f9068e1139246f3acf6eb591c2da, retaining reviewed candidate
7d811b7e544806f349a30caf66304d89d6d87c92) onto the nominated main base
b60a13cf6b3ae82506eb2ac9a049c9124f198a86 and corrects its independent-review
findings to the owner ruling below. This document and DESIGN preserve that
ruling; neither authorizes field rollout.

## Outcome and boundaries

The delivered owner ruling supersedes both the recovered draft's
refusal/retirement of requests during drain and the earlier carried design
wherever it queued only a creation request until resume: **the API assigns and
durably stores the Job ID at successful submission, whether the Scheduler is
serving, draining or stopped**. A retry with the same request and operands
returns the same Job ID. Clients submit, claim or report through the API
according to role; scheduling is a consumer role. Submission is durable intake
plus Job creation; attempt dispatch is a separate boundary the drain owns.

- Drain gates **first dispatch of newly queued Jobs**, never valid submission,
  Job identity assignment or Work creation. A Job that has already dispatched
  an attempt is underway and may complete later phases, corrections and
  required internal Work of that same Job during drain.
- Resume dispatches each eligible queued Job exactly once: the level-triggered
  scheduler picks every eligible queued Job up after the drain epoch closes,
  and existing allocation and launch-journal uniqueness prevent a second first
  dispatch. Resume neither launches ineligible work nor bypasses dependency,
  deadline, authorization or review gates.
- Requests, original operands, assigned Job identities, sticky worker bindings,
  private homes, protected context generations and receipts survive restart.
  A Job submitted while drained or stopped is observable immediately and reads
  QUEUED with zero attempts until its first dispatch.
- Existing API authorization and existing Job pins are preserved. The ruling
  does not grant a launcher new privileges, and no owner privilege is added to
  the execution account.
- Per-worker closure excludes first assignments while permitting bound work.
  Closure and drain are independent. Retirement requires cessation and no
  outstanding binding, or explicit owner reassignment; it deletes no storage.
- Instance safe-to-stop and ready-to-switch are separate evidence-based answers.
  A drained queue may be nonempty when safe to stop; losing that queue is never
  an acceptable switch. Same-instance restart preserves qualified context reuse.

No cancellation, deadline extension, live operation, storage reset/deletion,
provider/image change, cross-instance migration implementation or automatic
integration is selected. Existing clocks remain unchanged: a queued Job whose
first dispatch is held starts no execution clock; an already started
Job/selection clock continues during drain. Queue eligibility reports expired
or uncertain limits honestly. Historical receipts are not rewritten.

## Existing boundary and observed gap

The following references are relative to `v12/`:

| Owner and symbol | Current behavior this design builds on |
| --- | --- |
| `python/src/baton_v12/authority/capture.py::capture_work` | Owner capture of parked Work, wholly inside one Authority transaction with stable operation replay. |
| `python/src/baton_v12/authority/nomination.py::reserve_work_job`, `activate_work_job` | Permanent first-start winner election for a captured Work, then activation that queues the exact Work. Both are replayable Authority operations. |
| `python/src/baton_v12/authority/api.py::create_project_work` | Ordinary creation's Authority intake: the new Job's own Work and its immutable project binding. |
| `python/src/baton_v12/job_manager/creation.py::create_template_job` | Direct and queued ordinary creation, including `start-work` nomination requests; records the request, reserves Job identity, performs the Authority binding, retains the admission receipt. |
| `python/src/baton_v12/job_manager/creation_requests.py::record`, `pending`, `settle` | Durable creation requests while serving; exact refused requests may be requeued with a new request-attempt counter. UUID and intent remain bound; prior answers remain readable. Drain must not produce a refusal or increment that counter. |
| `python/src/baton_v12/job_manager/submission.py::submit` | Runnable submission of already created Jobs; downstream of intake. |
| `python/src/baton_v12/job_manager/scheduler.py::reserve` | Per-stage worker reservation in one Job-store transaction, with existing write-side fences (`job_control.refuse_closed`, `require_nomination_admission`, dependency and takeover gates). First assignment selects per SCH-3a; an existing `role_assignments` binding is served only by its exact worker, with the standing refusal "bound worker unavailable; wait or explicitly reassign this Job role". |
| `python/src/baton_v12/job_manager/scheduler.py::bind_role`, `role_assignment`, `reassign` | Sticky Job-role bindings (`role_assignments`, `assignment_history`) and the existing authenticated owner reassignment with safe-settlement and eligibility checks. |
| `python/src/baton_v12/job_manager/scheduler.py::activate_pool`, `pool_workers` | Immutable pool generations (SCH-6); worker IDs are stable identity across generations. |
| Shared read-only Job state API (W321608 revision) | Status, monitor and TUI read durable state through one API, with all instance services stopped. |

Observed gap: there is no durable instance-wide pause of first dispatch of
queued Jobs; nothing closes
one worker to new assignments while its bound Jobs progress; nothing
distinguishes a worker that is merely idle from one that is safe to retire; and
no owner surface reports the drain, the outstanding Jobs and the per-worker
retirement safety together. This design follows DESIGN DB-1 through DB-7,
TOK-1/TOK-12, SCH-1/SCH-2/SCH-3a/SCH-6, REC-1 through REC-10, CTX-1 through
CTX-5, SEC and OBS rules; conflicts are reported, not resolved by weakening the
specification.

## The drain boundary

Gate **first dispatch of newly queued Jobs**, not submission, Job creation or
Work/request identity. The Job store owns the instance-scoped drain epoch: the
gate is enforced inside the scheduler's existing committing reservation
transaction, in the same journal, so a drain receipt and a first-dispatch
reservation serialize without any cross-store atomic transaction. Authority
owns durable admission permits as submission receipts; a permit commits with
its Work creation or nomination election **whether or not a drain is open**,
because admission is the API's role and scheduling is a consumer role. Capture
remains Authority-owned. No foreign-store I/O inside a transaction is assumed.

A Job is *underway* once any stage of it holds a committed worker reservation
(allocation). The gate holds the first reservation of a Job with no prior
allocation while a drain epoch is open; every later phase, correction episode
and review of an underway Job reserves and dispatches normally. The hold is a
retryable typed observation (`held-drain`), never a terminal refusal and never
a consumed identity; the level-triggered sweep re-evaluates it and dispatches
the Job exactly once after resume.

| Surface | During drain | Boundary |
| --- | --- | --- |
| Parked `capture_work` | Accept and persist Work, operation and original receipt | Capturing or satisfying dependencies never launches anything. |
| Ordinary direct/queued creation, including document submissions | Complete: persist the request with client UUID and canonical operands, assign and durably store the Job ID, commit the Authority permit with `create_project_work`, record the admission receipt and runnable submission | The created Job reads QUEUED with zero attempts; its first dispatch is held by the open epoch. Document and member replay identities survive. |
| Nomination of captured Work | Complete: `reserve_work_job` winner election and permit commit atomically; `activate_work_job` finishes that same winner | Competing nominations retain distinct request identities; only one wins and others receive an explicit conflict, never silently disappear. The activated Job's first dispatch is held. |
| REC-7 fresh attempt on an already failed Job | Complete under existing recovery/cessation/authorization gates | The fresh Job is newly queued: its first dispatch is held. Attempt, claim and token identities are fresh. |
| REC-7 new Job, carry successor, or independent new deliverable | Complete, even when reusing an old Work | Fresh Job permit as a submission receipt; same Work ID alone changes nothing. First dispatch held. |
| REC-9 retained-publication successor needed to finish an admitted deliverable | Complete only as validated continuation of that admitted lineage | Durable continuation permit binds root admission, predecessor, exact retained input and owner disposition; one successor per recovery operation. Missing relation holds; it cannot be caller-asserted. |
| Internal phase/review/correction of an underway Job | Dispatches normally | Same-Job episodes are not first dispatches. A separately submitted internal Job (for example a MANUAL phase execution or an independent integration Job) is newly queued and its own first dispatch is held. |
| Owner Start, clarification, manual direction, settlement, cancellation, closure, archive, messages and reads | Existing semantics | No drain bypass of existing scope, manual selection, approval, independence, custody or deadline rules. |

A reservation committed before the drain epoch counts as underway even if its
offer, launch or conclusion is incomplete; drain cannot revoke it. Admitted
lineage is journalled, not inferred from display state, Work ancestry, a prior
failure or a caller-provided boolean. Missing legacy lineage is reconciled from
original admission receipts; uncertainty holds new effects. Drain cannot erase
existing execution rights or grant new ones.

## Owner interface and durable contract

New Job-store-owned control operations beside the execution stop fence,
authenticated as installed owner authority exactly as catalog stewardship and
capture are (never a caller-supplied actor name):

- `drain_admissions(owner, *, operation_id, instance_id, reason)`: opens
  admission drain epoch N (monotonic, starting at 1) with durable receipt
  `baton.v12.admission-drain/1` binding epoch, operation, actor, nonblank
  reason and time. At most one drain is open. Exact replay returns the
  original receipt; a different drain operation while one is open refuses
  naming the open epoch; changed operands under the same operation refuse.
- `resume_admissions(owner, *, operation_id, instance_id, epoch)`: closes
  exactly the named open epoch with durable receipt
  `baton.v12.admission-resume/1`. Exact replay
  returns the original receipt, including after the epoch is closed. Naming a
  closed or unknown epoch with a new operation refuses stating the recorded
  state; resume with no open drain refuses without effects.
- `drain_state()`: read-only current state and complete epoch
  history, exposed through the shared read model.

Owner command families (see [exact operands](ADMISSION-DRAIN-OPERATIONS.md)):
`manager drain-admissions --reason <text>`, `manager resume-admissions`,
`manager drain-status`, `manager close-worker <worker-id> --reason <text>`,
`manager reopen-worker <worker-id>`, `manager retire-worker <worker-id>`.
The drain and resume operations are valid both while the instance manager
serves and while it is stopped. Because enforcement is transactional in the
owning store, the serving manager needs no notification, restart or
re-acknowledgment: "drain acknowledged" means the drain receipt committed, and
every later gated decision observes it.

## Ordering for racing submissions and idempotent retries

All direct and queued submission paths first use the same durable request
acceptance operation. Temporary lack of capacity or an unavailable dependency
is a pending eligibility hold, not grounds to discard otherwise valid intent. The client retains a cryptographically generated UUIDv4
and original operands before first dispatch. The request binds instance,
Authority, project, source commit, workflow, scope and canonical intent digest.
Changed operands under the same identity refuse before effects. Exact retries
return the same assigned Job ID with the immutable acceptance receipt, plus a
separately labelled current status and the original admission receipt. They do
not increment
attempt counters, rederive inputs or create another request. A lost response is
resolved by querying/retrying this identity, never by inventing another UUID.
Capture uses its existing Authority operation identity equivalently.

Request states: `accepted` -> `admitting` -> `admitted`; eligibility holds
(for example a serving manager owning the instance guard, or an unavailable
dependency) remain pending with typed reasons until the owning performer
completes the same creation. Drain holds no request and no Job creation; it
holds only first dispatch, observable on the created Job. A genuinely invalid
request refuses through existing validation; drain is never an invalidity.
An explicit cancellation/withdrawal is terminal and fences delayed performers.
Acceptance means durable retention, not guaranteed future execution. Immutable
acceptance and admission receipts coexist with evolving status/history.

Submission sequence (serving, draining or stopped alike):

1. Validate request syntax/authority and durably accept original operands in
   Job store, whether called directly or through the serving manager. The
   accepted request binds the assigned Job identity. Persist
   source pins; queued requests must not float to a later source revision.
2. Prepare a stable admission operation and any resolution/reservation. No
   runtime or worker offer is permitted yet. Preserve any frozen resolution
   across recovery; never silently re-resolve a reserved request against a new
   pool. Unresolved requests may select the current compatible pool at first
   dispatch.
3. Outside the Job-store transaction, call Authority with the same request and
   operation identity. Authority looks up committed replay first, then
   atomically commits the permit with its Work creation or nomination
   election. The permit is a submission receipt; no drain state is consulted.
   A crash before the local record is harmless re-evaluation.
4. Once a permit exists, complete the same Job reservation, binding and original
   admission receipt and submit with stable operation IDs. The Job is now
   durably QUEUED with zero attempts. Reconcile incomplete
   states before issuing effects. Pending permit consumption is visible, never
   treated as a second admission opportunity. Existing per-attempt launch
   journals and exclusive ownership prevent duplicate launch after lost replies.
5. The scheduler, as a consumer, reserves and dispatches eligible queued Jobs.
   Its committing reservation transaction re-reads the drain epoch and holds
   the first reservation of any not-yet-underway Job while an epoch is open.

| Interleaving (applies equally to direct and queued) | Durable result and next action |
| --- | --- |
| Submission before, during or after drain | One request, one permit, one Job with the same assigned ID; the Job reads QUEUED with zero attempts until first dispatch. |
| First-dispatch reservation commits before drain | The Job is underway; drain cannot revoke the reservation, and its offer/launch/later phases complete normally. |
| Drain commits before the first-dispatch reservation transaction | No reservation; the Job stays QUEUED with a typed held-drain observation. A stale pre-drain read cannot dispatch it: the gate re-reads the epoch inside the reservation transaction. |
| Lost submission reply, restart, retry during drain | Original acceptance receipt, same Job ID and current status; no duplicate request, Job or counter increment. |
| Lost permit/creation reply or crash between stores | Replay the stable permit, then finish its one receipt/submission; never infer no admission from a missing local receipt. |
| Resume commits, then crash before the next sweep | Durable closed epoch; the level-triggered scheduler dispatches each eligible queued Job exactly once, in its ordinary eligibility order. Blocked Jobs do not starve independent eligible ones. |
| Concurrent retries/manager resume, or a second drain | Unique request, permit and allocation keys admit and dispatch at most once; the second drain holds every not-yet-underway Job again. |

A reservation committed before drain counts among outstanding underway work
even if its final launch receipt is incomplete. A queued Job without a
reservation counts among pending dispatches and must be recoverable across
stop. No terminal
"drain refusal" is written. Historical real refusals retain their bytes and
existing replay behavior; the new feature does not reinterpret history. The
recovered draft's fresh-UUID-after-drain rule and the earlier carried design's
held-until-resume creation requests are both explicitly superseded.

## Restart retention

Reopen the same instance stores under exclusive ownership. Reconcile outstanding
admission intents and runtime journals before conflicting dispatch. Neither
startup nor reconciliation clears drain/closure/stop fences or discards pending
requests or queued Jobs: a Job submitted while stopped or drained reads QUEUED
with zero attempts after restart, and an exact submission retry returns the
same Job ID. Explicit owner resume closes the selected drain epoch; one durable
level-triggered sweep remains sufficient if the wake notification or resume
reply is lost, and dispatches each eligible queued Job exactly once.
Underway Jobs retain normal eligibility except an explicit stop fence.
No receipt, input, clock origin, worker, home or sticky role binding is replaced.

Same-instance context reuse is behavioral, not just a preserved session ID:
retain the accepted context generation and corresponding workspace/checkpoint,
producer, principal, provider/model/profile, continuation and custody bindings.
After positive old-runtime cessation and settlement, the next eligible attempt
gets a fresh execution/token identity and restores that exact qualified state
through the provider adapter. One mutable context use at a time (CTX-2–CTX-5).
Missing, incompatible or incomplete save produces an explicit recovery hold;
fresh-context recovery requires its own selection and must never be labelled reuse.

Moving to another instance is not a same-instance restart. Copying a home, using
an identical worker name or a session string supplies neither custody nor
compatibility nor permission. Cross-instance transfer is not implemented by this
proposal: ready-to-switch-to-another-instance remains false for retained queued
requests or bound contexts without a separately approved transfer protocol and
validated target receipts. Keep the original instance and its durable queue until
that transfer is proven; do not tell clients to resubmit with new UUIDs.

## Worker closure: closed to new assignments, open to bound work

A separately selected, per-worker control fact owned by the Job store beside
the scheduler state it conditions:

- `close_worker(owner, *, operation_id, worker_id, reason)` and
  `reopen_worker(owner, *, operation_id, worker_id)`: durable replayable
  receipts with the same replay, conflict and authentication rules as drain
  and resume. At most one open closure per worker; worker identity is the
  stable pool `worker_id`, surviving pool generations and restart.
- Enforcement is inside `scheduler.reserve`'s existing reservation
  transaction: a closed worker is removed from the candidate set of the
  first-assignment branch (no existing `role_assignments` binding) in every
  lane. The sticky branch is untouched: a Job role already bound to the closed
  worker keeps reserving that exact worker for its remaining phases, episodes
  and corrections — existing bound Jobs progress while the worker stays closed
  to new assignments.
- `scheduler.reassign` refuses a closed or retired target worker; reassignment
  away from a closed worker remains available to the owner.
- Closure has no runtime effect and preserves the worker's identity, home and
  retained context. Closing or reopening a worker never pauses or resumes the
  admission drain, and draining or resuming admissions never closes or reopens
  a worker. The two controls compose: a maintenance drain plus selected
  closures is the pool-shrinking preparation.

## Retirement and the three safety answers

Per-worker answers use current evidence from the scheduling and runtime owners:

| Answer | Required evidence |
| --- | --- |
| ACTIVE or UNKNOWN | Reserved/recovery-required allocation, unsettled offer, launch/create/start/stop uncertainty or live runtime. Unknown is not idle. |
| IDLE | No allocation, pending reservation/offer, unsettled resource use or live/uncertain runtime attributable to this worker. Missing coverage means unknown. |
| Safe to reboot | IDLE plus durable home/context/checkpoint and confirmed cessation; new dispatch is fenced for the reboot interval. An idle observation alone is not permission to reboot. Outstanding sticky Jobs may remain. |
| Safe to retire | Safe to reboot, closed, and no outstanding Job-role binding or recoverable use. A failed Job with an eligible correction or owner continuation is outstanding, regardless of its headline. |

`retire_worker` under the instance guard and scheduler transaction checks closure,
allocations and bindings against reconciled runtime evidence and versions.
Outstanding bindings refuse with Job/role IDs and an explicit owner choice:
**wait** (retain worker, closure, binding and context; finish later), or **reassign**
each role through existing authenticated SCH-3a operations after safe settlement.
Reassignment preserves history and applies eligibility/independence and context
compatibility; it is not permission to move or reuse a private conversation.
Retirement permanently fences future assignments and deletes no homes or evidence.

**Pool-generation invariant:** `activate_pool` must compare the proposed roster
with all outstanding bindings and allocations, including closed workers and
historical generations, in its committing Job-store transaction. Reject omission
or incompatible identity/role/profile replacement of any such worker before any
generation write. Closure is not an exemption. Wait retains a compatible roster
entry able to serve bound work while closure excludes new assignments. Reassign
requires completed, explicit owner decisions and safely settled old uses before
pool shrink. Never silently drop, remap or strand a bound worker; include exact
blocking Job/role/attempt IDs. Recheck after concurrent bind/reassign/retire;
immutable old allocations and principal identity remain authoritative. A retired
worker in a proposed roster also refuses. Exact control replay has no new effects.

## Instance safe-to-stop and ready-to-switch

Drain alone is not a stop fence: admitted Jobs may still dispatch later phases.
Report each answer separately with observation time, instance identity, drain
and stop epochs, store revisions, blockers and evidence freshness. Unknown or
unavailable owner evidence means **unknown/not ready**, never yes.

A proposed authenticated `manager prepare-stop` records a durable, replayable
quiesce intent under exclusive instance ownership. The intent binds operation ID,
instance, authenticated owner, nonblank reason and monotonic stop epoch. Exact
replay returns its original receipt; conflicting operands or a new resume of a
stale/unknown epoch refuse. These controls have their own history and never
rewrite drain receipts. It keeps accepting valid
requests, but fences all new stage reservations, internal continuations and
unstarted dispatch, including admitted Jobs. It does not cancel running attempts.
Scheduler reservation and dispatch both check the fence; a reservation racing
it is either held unstarted or accounted as potentially launched. Existing
create/start calls must be reconciled positively before safety can be reported.
Pending Authority permits can finish recording receipts without launching, or
remain durably identified and recoverable. Reads do not create this fence.

**Safe-to-stop = yes** only with the stop fence active and acknowledged by every
execution dispatcher, no live or uncertain runtime, no outstanding external
create/start or host preparation writer, and all effect/reservation journals
settled or durably held as provably unstarted. Pending reservations with unknown
effects block. Accepted queue entries and unstarted admitted phases may remain:
original identity/operands/receipts, pending operation IDs, selected resolutions,
contexts and checkpoints must be durably retained and restart-recoverable.
Missing storage or an incomplete context save blocks a claim of lossless stop.
The actual stop operation revalidates these facts under exclusive ownership;
a stale read-only yes is not a reusable shutdown authorization. No cross-store
transaction: the dispatch fence prevents new effects while each owner reconciles
and reports bound facts; inconsistent/missing revisions cause a held answer.

**Ready-to-switch = yes** requires safe-to-stop plus an explicit target and a
validated retention/compatibility plan. For a binary/pool switch on the **same
instance**, retain the original authoritative stores, full queue, journals, source
pins and private context storage; validate schema support/conversion, roster
bindings and adapter/context compatibility before activation. A queued request
whose frozen resolution is incompatible holds visibly; do not drop or reinterpret
it. An unvalidated target, incomplete conversion or lost queue blocks readiness.
Receipt history and IDs survive; no reset or empty replacement database qualifies.
For a move to **another instance**, the stronger transfer requirements above
apply; this proposal supplies no ready claim or transfer implementation.

Restart retains both drain and stop fence. Proposed `manager resume-execution`
explicitly releases the named stop epoch after reconciliation and compatibility
checks; it does not close an admission drain. `resume-admissions` releases only
the first-dispatch hold on queued Jobs; with stop still active, submission
continues to assign Job IDs but no attempt dispatches. Full
resume selects both controls explicitly. Lost replies replay their receipts;
restart never infers either selection. Once both gates allow work, the durable
queue and pending phase journals resume each eligible operation exactly once,
subject to existing deadlines and owner selections. Keep owner pending decisions
visible even when all runtime activity is stopped.

## Outstanding work and owner decisions report

`manager drain-status` (and the corresponding status/monitor/TUI rows) reads
through the shared read-only API, with services running or stopped, and
mutates nothing:

- Drain and stop state: epochs, actor, reason, since and resume history; instance
  safe-to-stop and target-specific ready-to-switch answers with evidence/blockers.
- Outstanding Jobs: every non-terminal Job with its headline, phase position
  and pending owner decisions (the existing owner-item computation: approvals,
  open questions, verification-failure decisions, MANUAL selections), including
  queued Jobs whose first dispatch the open epoch holds, plus
  accepted requests not yet performed, their stable IDs and original acceptance
  receipts, admission intents/reservations, held reasons and pending owner choices.
- Per worker: lane and provider, closed/retired state with reasons, live
  allocation, outstanding bindings (Job, role), and the classification
  ACTIVE / IDLE / SAFE TO REBOOT / SAFE TO RETIRE. Insufficient evidence is
  reported as unknown, never as a safety claim.

## Storage and compatibility

All storage is additive. The Authority gains the admission permits (lineage
receipts) in its replay journal; the Job store gains durable accepted
request/hold state, the admission-drain epochs, stop fences, worker closure and retirement control rows and receipts under its journal, with the
schema-format bump and one-time forward-only converter the DEP-3 policy
requires. Existing rows, receipts, replay signatures and historical
admissions keep identical bytes and meaning; an absent drain row means not
drained, an absent closure means open, and no historical Job, Work, binding or
request is reinterpreted. Development targets fresh current-schema instances
plus the converter from the immediately preceding format.

## Selected implementation slice

The selected bounded milestone covers: shared direct/queued request
acceptance and replay, the Authority admission permits and continuation checks
(`python/src/baton_v12/authority/drain.py` and `api.py` methods, committing
irrespective of drain state), the Job-store drain-epoch controls, the
closure/retirement journal and
classification reads (`python/src/baton_v12/job_manager/admission_drain.py`),
the `scheduler.reserve` first-dispatch drain gate and the
`scheduler.reserve`/dispatch/`reassign`/`activate_pool` fences,
instance stop/switch evidence composition and restart/context restoration, the installed owner
commands and drain-status presentation (`python/tools/`), the shared read-model
additions, and the focused deterministic acceptance below. Keep current
cancellation, settlement, closure and archive decision owners; no unrelated
supervisor or schema refactoring.

Tests change only under `python/tests/`: one new module
`tests/job_manager/test_admission_drain.py` carrying the named classes below,
registered in exactly one execution registry in `tools/parallel_test.py`
(parallel; it owns no engine or shared resource) per `python/TESTING.md`.
Affected logical groups: `job_manager`, `authority`, `tools-pure`, `integration`,
`manager-pure` and `scans`. Test results belong to the exact candidate evidence;
this specification does not assert that a group passed.

## Deterministic acceptance matrix

Use real disposable Authority, Job and runtime stores through owning APIs, with
fake/replay engine and provider adapters at the normal boundaries. No fabricated
receipts, live calls, field stores or private conversation exports. Tests must
exercise actual acceptance, scheduling, dispatch, reconciliation and restoration,
not a parallel model of this design. Every method below is required in
`tests.job_manager.test_admission_drain`; other methods in those classes run too.

| Class | Required methods and behavioral assertions |
| --- | --- |
| `OwnerInterface` | `test_control_replay`: authenticated drain/resume, changed operands, second drain, stale epoch, loss/restart and next epoch; independent stop/resume controls. |
| `RequestAcceptance` | `test_all_intake_surfaces`: capture, direct, queued, nomination, document members, MANUAL creation and new-Job recovery complete during drain through normal client APIs: the assigned Job ID is durably stored and immediately readable as QUEUED with zero attempts, an exact retry returns the same Job ID, and zero first dispatches occur; invalid/conflicting intent refuses. `test_continuation_boundary`: episodes of an underway Job (review, correction) dispatch during drain; a newly queued Job holds its first dispatch; ordinary guards still apply. |
| `ConcurrentSubmission` | `test_drain_race`: two processes/barriers test both drain/first-dispatch-reservation orders; a reservation committed first stays underway, a drain committed first holds the first dispatch, and a stale pre-drain read cannot dispatch. `test_lost_reply`: lose acceptance, permit and final receipt replies; concurrent exact retries yield one request, one Job ID, at most one permit/Work and one launch. |
| `RestartRetention` | `test_pending_recovery`: restart between every cross-store step, including while the Scheduler is stopped and drained; the same Job ID, QUEUED zero-attempt state, queue, operands and receipts are retained, and the submission retry replays the same identity. `test_resume_once`: restart after resume before the sweep, repeat resume, concurrent retry, second drain and blocked dependency; the eligible queued Job receives exactly one first dispatch, a held Job remains visible. |
| `JobBetweenPhases` | `test_internal_work`: underway Job between phases completes review/correction and selected internal integration Work during drain with genuine owner-generated receipts; stop fence separately holds later dispatch. |
| `WorkerClosure` | `test_bound_progress`: all lanes exclude closed workers for first assignment but serve sticky roles; reassign-to-closed refuses and controls remain independent. `test_pool_omission`: new pool cannot omit/replace closed bound worker; wait preserves it, explicit safely settled reassignment permits shrink; race rechecks bindings. |
| `RetirementSafety` | `test_safety_and_owner_choice`: idle-but-bound, live and uncertain use, unsafe retire refusal, wait/reassign choices, terminal disposition, durable retirement replay and reservation fence; storage/history remain. |
| `InstanceSafety` | `test_stop_races`: no-runtime is insufficient with pending launch or unknown reservation; two-process stop/dispatch race, uncertainty, later phase, held unstarted reservation, durable queue and context. `test_switch_retention`: same-instance compatible switch retains pending requests and original IDs; incompatible/missing stores, pool or context blocks; another-instance copy never reports readiness without transfer evidence. |
| `ContextReuse` | `test_same_instance_resume`: produce a provider-context marker through the adapter, finish/save and confirm old-runtime cessation; drain/stop, reopen all owners, resume, then execute a correction on the same worker restoring the exact context generation and workspace. Provider must observe the prior marker and continuation, with a fresh attempt/token and one mutable use. Missing/incompatible context holds without silent fresh session. This is simulated reuse evidence; live provider qualification remains separate. |

## Gate script contract: verify-admission-drain.sh

The committed gate stage is explicitly `implementation`. The default command
`sh v12/python/verify-admission-drain.sh` runs the artifact and implementation
checks below. `--design` checks only the nonempty regular design artifact, named
sections and exact required acceptance identifiers, and reports **design only;
implementation behavior not verified**. Stage selection never depends on import
success or module presence.

`--implementation` selects the implementation stage explicitly and is the required
implementation-verification invocation irrespective of the default. It always
runs the artifact check, imports the required production modules, then collects
and executes the named classes/methods. Import exceptions, renamed/missing modules,
missing classes or methods, zero tests, duplicate/foreign test IDs, skips, fixture
errors, unstarted tests or any failed outcome MUST fail. There is no fallback to
design mode. A production module rename must update this reviewed gate contract
and imports in the same change; it cannot turn an implementation run green by
making detection fail. No test-free implementation pass is possible.

Portable gate: worker Python and installed dependencies, repository code only,
no daemon/network/provider or prepared environment. The portable command is
selected by this task; it does not replace prepared-interpreter `just test-one`
and accounted `just test-group` runs required by TESTING.md for implementation.
Set `BATON_ADMISSION_DRAIN_SUMMARY` to retain its JSON ledger; retain log, before/
after source digests, interpreter, base identity, modes and measured durations.
Design checks are artifact checks, never reported as collected product tests.
Independent review assesses semantics; keyword presence cannot establish them.

## Implementation evidence boundary

The implementation gate exercises deterministic product paths, including terminal
refusal without permit consumption, historical replay, the actual serving loop,
and ordinary review/correction/internal integration during drain. Its result is
candidate verification, not independent acceptance or live qualification. Retain
accounted group results and compare failures against the nominated base; report
unrun checks explicitly. Field installation remains separately selected.

Implementation clarification: store-dependent document validation precedes the
permit transaction and is rechecked by the atomic writer. Terminal invalidity is
replayable and excluded from pending intake. The serving loop wakes on changed
intake state and dispatches held queued Jobs on its periodic sweep after resume.
Historical committed admissions replay their original signatures without minting
new permits or replacing original request identities.
