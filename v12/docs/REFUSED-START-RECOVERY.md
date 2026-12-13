# Owner withdrawal of an unadmitted Start

Status: approved for implementation at checkpoint
`3873622740c0b2384cef86953294eef40c0100dc` (delivered execution contract, 2026-12-02).
This design does not authorize a field operation. Source inspected: `5a6823ec78ceb72e69187a48fca15d1151624b8d`.

## Outcome and boundaries

Provide an authenticated owner action to permanently withdraw one exact
unadmitted `start-phase` intent, account for its preparation effects, and then
allow the existing commented closure and archive operations to apply normally.
Withdrawal is not successful execution, a cancelled attempt, accepted delivery,
integration, or permission to resume implementation. It creates no episode,
provider invocation, claim, runtime or new budget.

The motivating case is Job `a7325332-a830-4323-8011-9526a50ae80b`, diagnosis-only
Start `a73-compare-12-v1`. The task reports that intent was recorded, checkpoint
validation refused before admission, the fix landed at `24d36314`, and no
execution is in flight. These are supplied incident facts, not live observations
made by this worker. That commit is unavailable in this private checkout, so
this design does not claim to inspect its diff. The obsolete diagnosis must not
be launched to unblock closure. Workers must not access or mutate the live a73
instance. Reproduce its relevant state in disposable deterministic fixtures.

Work `W310327340743765754387196442634885142622` separately enables failed
implementation resumption. This action neither depends on executing that recovery
nor implements it. It also does not withdraw parked-Work nominations, submitted
Job creation, research MANUAL phase selections, or already admitted Starts.
Here “manual” means an ordinary implementation/review Job under explicit manual
takeover; retain the separate research MANUAL lifecycle unchanged.

## Existing boundary and observed gap

The following references are relative to `v12/`:

| Owner and symbol | Current behavior relevant to recovery |
| --- | --- |
| `python/tools/owner_phase_start.py::_start` | Uses installed owner authentication, admission serialization and instance execution ownership. Records Start intent before custody preparation, gate discharge, frozen assignment operand, Authority routing and Job admission. Exact pending replay resumes these effects. |
| `python/src/baton_v12/job_manager/owner_phase_start.py::request`, `admit`, `pending` | Intent reserves the new selection; admission atomically advances episodes. Pending currently means intent without admission. There is no retirement outcome. |
| `python/src/baton_v12/worker_manager/owner_phase_start.py::prepare` | May upgrade verdict cardinality, freeze a recovered checkpoint, validate current bytes, clear integration eligibility and change line readiness. These effects are not one transaction with Start admission. |
| Same module, `discharge_review_gate` | May route a stopped rejected review and discharge its exact quiescence gate before final Authority Start routing. |
| `python/src/baton_v12/authority/core.py::start_phase` | Can end the exact old assignment and change route before the new Job episode exists. Its operation receipt is replayable. |
| `python/src/baton_v12/job_manager/owner_phase_start.py::enqueue` | Refused queued requests can acquire retry identities; old refusals remain recorded. Retirement must prevent these retries from reviving the Start. |
| `python/src/baton_v12/job_manager/job_integration.py::_recheck_current` | A pending Start or changed current episode blocks a final owner decision. |
| `python/src/baton_v12/job_manager/owner_closure.py::close` | Requires manual takeover, authenticated close capability, nonblank comment, all historical runtime cleanup settled, allocations released and current phase identity rechecked. |
| `python/src/baton_v12/job_manager/job_archive.py::change` | Archive requires a closed or retired Job; archive/restore change visibility, not execution history. |

Deleting an intent, treating every refusal as withdrawal, ignoring all pending
Starts in closure, or replaying the now-fixed diagnosis are not solutions.
An absent admission receipt alone cannot prove there were no custody/routing
effects. Preserve the checkpoint refusal even if current validation would pass.

This proposal follows DESIGN DB-1 through DB-7, TOK-4/7/8, REC-1 through REC-6,
the owner-directed Start rules, SCH-2m and ordinary manual takeover/closure,
and OBS-1 archive rules. Owner approval should pin the new withdrawal rule in
DESIGN before dependent implementation; this proposal is not that approval.

## Owner interface and durable contract

Proposed installed interface (syntax to implement, not an available command):

```text
manager withdraw-start --instance INSTANCE --job UUID
  --start-operation ORIGINAL_CALLER_OPERATION --operation RECOVERY_OPERATION
  --reason NONBLANK_REASON
```

The installed selector supplies Authority/store identity and authenticated owner;
no caller-supplied actor grants authority. Require the same scoped `start-phase`
capability as Start and an existing explicit ordinary manual takeover. Closure
still independently requires `close` capability. Resolve the exact Start by Job
UUID and original caller operation, not latest phase/name, display name, a
prospective attempt ID, or a guessed substring. Readback must expose the canonical
Start operation identity and intent digest. Preserve the existing digest mapping
from `(job_id, original caller operation)` to the Start journal key.

Require a bounded nonblank reason (1–1000 characters after checking nonblank;
preserve supplied text exactly). Bind recovery identity to the authenticated
actor, Authority, Job, Work, canonical Start operation and immutable intent digest,
reason, and versioned withdrawal contract. The target phase and prospective
attempt come from that intent, not mutable defaults. Reject unknown targets,
wrong Job/Authority, changed operands and unsupported contracts before effects.

Persist two additive Job Store records under stable operation identities:

* **Withdrawal intent:** exact operands, timestamp and original phase/episode
  identities. Committing this record permanently fences admission of the named
  Start. There is no automatic rollback or expiry of the fence.
* **Withdrawal receipt:** exact original intent and recovery references, owner,
  reason, original timestamp, settled effect inventory and `state: withdrawn`.
  It means reconciliation finished without admitting this Start. It does not
  assert the original checkpoint was valid or that the Job succeeded.

An incomplete intent reports `withdrawal-pending`, with the precise unresolved
owner operation and reason. It remains a closure/integration/scheduling blocker.
Only a completed receipt removes this Start from the effective pending list.
Original Start intent, refusal answers, input text, instructions, candidate and
evidence references, prior attempts and all old receipts remain immutable.

Exact authenticated recovery replay returns the original completed receipt,
including timestamp, after restart, closure or archive, without rereading mutable
candidate files or repeating effects. A different reason/actor/target under the
same recovery identity refuses. A second identity targeting an already withdrawing
or withdrawn Start refuses and identifies the existing recovery; it does not
create competing reconciliations. Exact retry of the winning incomplete recovery
continues its original reconciliation with unchanged operands.

Exact replay of an admitted Start retains its existing receipt. Exact retry of a
withdrawn Start returns a typed terminal refusal naming the withdrawal receipt;
while withdrawal is incomplete it reports the permanent fence and pending recovery.
Neither path resumes preparation. Changed Start operands still refuse as a replay
conflict. Preserve every queued answer; append a retirement answer for outstanding
requests without changing old refusals. Enqueue, queued request consumption and
direct Start must check retirement before producing a new retry or effect.

## Serialization and recovery algorithm

Use the existing installed stopped/serving-owner composition. A stopped command
acquires the existing admission lock and sole instance execution guard. While
serving, the client journals a request only; the serving manager authenticates
and performs it between sweeps through the same owning APIs. A client timeout
means pending, not withdrawal success. Do not stop the service or introduce a
second manager. No store transaction encloses another store call or external I/O.

1. Authenticate, validate replay operands and resolve the immutable target.
   Reconcile already committed recovery first. For a new withdrawal, require
   manual takeover and an unadmitted Start on the same ordinary Job/Work.
2. In one short Job Store transaction, compare the original intent, current
   episodes, allocations and Start admission outcome; reserve withdrawal if and
   only if admission has not committed and no other recovery owns this target.
   Admission and withdrawal must both check this mutually exclusive decision in
   their own commit transaction. A process-local precheck is insufficient.
3. Keep the pending-Start scheduling/closure gate while reconciliation runs.
   Under instance ownership, inventory exact Job, Control and Authority facts
   through owning APIs, outside Job Store transactions. Resolve committed
   preparation/routing receipts by operation identity, including replies lost
   before the caller recorded them. Do not resume the Start pipeline to discover
   whether it would now succeed.
4. Account for the effects using the table below. Retain safe completed effects;
   settle only withdrawal bookkeeping through its owning API with stable substep
   IDs. Do not perform candidate repair, restore eligibility, acquire a writer,
   reroute Work, or discharge an unrelated gate. Unknown effects hold recovery.
5. Commit the final receipt only after rechecking the withdrawal owner, original
   intent, unchanged episode identity and absence of Start admission/allocation.
   Bind the effect observations and owning receipts/generations. Clear only this
   effective pending Start. The same Job remains manually controlled and open.
6. Owner invokes ordinary `close-job` with a delivery comment, then `archive-work` on its Job once the Job has a terminal outcome.
   Neither operation is bundled into withdrawal or automatically performed by it.

Every Start cross-owner step and pending replay must run under the same instance
ownership and check its still-active intent before acting. Once withdrawal owns
the decision, a stale caller cannot prepare, route, admit or dispatch. Admission
and withdrawal racing through separate real Job Store connections have exactly
one winner: admission first means withdrawal refuses, even if execution has not
yet launched; withdrawal first means admission refuses. Already admitted work
uses its existing ending paths, never this action. Client queue order is not
proof of which operation won.

The instance guard excludes concurrent cross-store effects; the Job Store fence
survives process death and excludes stale admission. Restart resumes incomplete
withdrawal before considering that target for effects. Each owner observation is
version/identity checked; changed generation or uncertain outstanding external I/O
leaves a hold. The design relies on no distributed atomic transaction. If an
entrypoint cannot participate in the shared ownership/fence, it must refuse;
merely checking once before an external effect is insufficient.

## Partial-effect disposition

Inventory must cover all attempts of the Job and the exact Work assignment, not
just the prospective attempt in the intent. Historical valid failed outcomes are
preserved. Unknown launch, token, writer, allocation or cleanup state is a hold,
not evidence of absence. Use existing runtime/custody owners to establish facts.

| Observed cut | Required withdrawal behavior |
| --- | --- |
| Intent only; checkpoint check refused | Retain refusal and intent. If no effects or unresolved execution exist, complete withdrawal without rerunning checkpoint validation. Invalid candidate bytes alone do not prevent abandonment. |
| Verdict schema upgrade completed | Retain upgrade and every verdict. Withdrawal never downgrades schema. Interrupted transactional upgrade is read through the supported store owner. |
| Recovered checkpoint freeze began or completed before `prepare` receipt | Inspect the freeze's own durable operation and writer/line state. Retain a committed exact checkpoint and its evidence. Incomplete freeze, an active writer or ambiguous publication remains held; do not guess that no preparation receipt means no effect. |
| Preparation committed, including line readiness and deletion of integration eligibility | Retain exact resulting state and checkpoint; record it in withdrawal. Do not restore old eligibility or rewrite old checkpoint/verdict bytes. No new execution is authorized by the line's readiness alone. |
| Review-gate routing/discharge partially or fully committed | Resolve the exact `:route-held` and existing cleanup/discharge receipts. Completed gate discharge remains true; do not recreate the old gate. A remaining unrelated or unresolved physical-safety gate stays held. No blanket gate clearing. |
| Frozen assignment operand or Authority `start_phase` committed | Preserve routing and old-assignment ending as history. Verify the current assignment/route/generation still corresponds to those effects. Do not resurrect the old assignment or reverse routing. A new/foreign claim or drift holds recovery. |
| Start admission committed, even with no engine launch | Refuse withdrawal. Preserve the fresh current episodes and use ordinary admitted-work ending/closure rules. |
| Runtime/launch, token, writer or unreleased/recovery-required allocation discovered | Hold, identify the exact fact and its existing settlement owner. Withdrawal grants no stop, cleanup or release authority and cannot call absence of admission proof of cessation. |

For older pending intents lacking new per-step inventory, reconstruct only facts
supported by original owners' durable records. A missing before-image cannot
justify rollback; this design deliberately retains safe forward effects. Missing
or conflicting evidence holds with an actionable reason. Add public read APIs
where owners currently lack this inventory; do not ship an operator SQL recipe.
No universal migration, deletion or workspace normalization is selected.

Manual takeover fences automatic dispatch after withdrawal. A later deliberate
fresh Start is a separate action subject to all ordinary eligibility checks; it
cannot revive the withdrawn operation. Episode-derived prospective attempt IDs
may be reused by a later fresh selection because withdrawal creates no episode.
Therefore the fence and custody correlation must bind the Start operation and
intent digest, not tombstone every future use of that prospective attempt ID.
A stale withdrawn caller must fail even if its proposed episode number matches a
later valid selection. Exercise this case explicitly before accepting code.

## Closure, archive and visible history

Retain `owner_closure.close` guards and `job_integration._recheck_current` semantics:
all still-pending Starts, incomplete withdrawals, active allocations, admitted
attempts without runtime evidence, and unsettled cleanup prevent closure.
Completed withdrawal affects only membership in the effective pending set;
it supplies no runtime settlement, success or review verdict. A new Start racing
closure must still invalidate closure's observation or be refused by closure's
committed fence. Withdrawal must not turn old integration acceptance back on.

Expose pending, withdrawing and withdrawn selections through the shared read
model with reason, actor/time, original refusal and recovery identity. Keep
admitted selections distinct. Status/monitor/detail must never retry or settle
withdrawal as a read side effect. Preserve failure headline priority and display
MANUAL and CLOSED beside historical phase facts. Closure's delivery comment is
a separate owner statement, not an execution result or integration proof.

For a73, after approval and implementation, an authorized operator's sequence is:
read the exact Start and its evidence; withdraw `a73-compare-12-v1`; read back the
completed receipt and absence of unresolved effects; invoke existing `close-job`
with a nonblank delivery comment; archive if desired. A suitable comment conveys:
“Diagnosis no longer needed; fix reported landed at 24d36314. Unadmitted Start
a73-compare-12-v1 withdrawn. Original refusal and execution history retained.”
The actual operator must verify that delivery statement. No worker executes this
sequence on the field instance. Archive and restore preserve that comment, every
attempt and refusal, and the withdrawal receipt; archive is never a bypass for
unfinished recovery. Closing alone does not mark successful DONE or satisfy a
successful-Work prerequisite.

## Implementation slice after approval

One bounded milestone: implement the additive owner withdrawal contract, shared
Start fences, partial-effect inventory, installed command/serving queue, read
projection and focused deterministic acceptance through closure/archive.

Expected production ownership is in `python/src/baton_v12/job_manager/` (Start,
withdrawal journal, gates/projection), `python/src/baton_v12/worker_manager/`
(custody inventory), Authority read APIs if needed, and `python/tools/`
(installed owner command, serving request handling and shared presentation).
Keep current closure/archive decision owners; avoid unrelated supervisor or
schema refactoring. Update user-facing command documentation and DESIGN only
under the approved contract. Use additive records compatible with existing
Start intents and immutable receipts; no rewriting old journal signatures.

Tests may change only under `python/tests/`; any new module also needs exactly
one execution registry and one logical group entry per `python/TESTING.md`.
Prefer extending the existing registered fixture modules. Relevant logical
groups are `tools-pure`, `job_manager`, `manager-pure`, and `authority` if its
owner API changes. `tools-packaged` is needed if packaged installation wiring
changes or the selected installed-entry proof requires a built bundle.

## Deterministic acceptance matrix

Use real disposable Job/Control/Authority stores and installed owner selection,
with deterministic provider/engine adapters at their ordinary boundaries. Create
historical runtime and custody facts through those owners, not fabricated SQL
receipts. Simulated engine evidence is not live a73 evidence. Seed no credentials
or field store copies. Assert zero extra provider/engine starts in recovery.

| Case | Required evidence |
| --- | --- |
| a73-shaped baseline | Build an ordinary manually taken-over failed Job; record the named diagnosis intent then induce checkpoint validation refusal through the actual boundary. Closure refuses before recovery. Historical attempts and refusal are retained. |
| Basic installed withdrawal | Invoke proposed command with installed owner selector. One completed receipt, no fresh episode/allocation/claim/launch; only that pending intent retires. Then existing commented closure succeeds, archive hides default listing, direct detail/history remain readable, restore restores visibility. |
| Partial effects | Cut after intent; within freeze; after freeze before preparation receipt; after preparation; after route-held; after gate discharge; after frozen assignment; after Authority route before Job admission. Restart and exact recovery converge or explicitly hold according to the table, preserving every effect and old receipt. |
| True concurrency | Two independent clients/connections race Start admission against withdrawal with barriers at commit. Test both winners. Two identical withdrawal callers converge on one receipt; conflicting target/operands refuse. Race stale scheduling and closure too. |
| Restart and lost reply | Crash after withdrawal intent, each reconciliation observation/subreceipt, final receipt commit before response, and queue answer. Reopen stores/new manager; identical request returns one result, no effects repeat, incomplete recovery still blocks closure. |
| Start replay retirement | Replay direct Start and all outstanding/refused queued retry identities after withdrawal, including changed input files and changed operands. Preserve old answers; no new retry loop, preparation, routing, episode or diagnosis. Later distinct Start cannot be harmed by a prospective attempt-ID collision. |
| Safety negatives | Unknown/mismatched token, launch uncertainty, active writer/review attachment, unreleased or recovery-required allocation, cleanup owed, stale assignment/line, foreign instance/Job, admitted Start, missing intent, unsupported contract, missing capability and unauthenticated user all refuse or hold without clearing guards. |
| Scope and history | Other Jobs progress; other pending Starts remain blockers. Original failed phases, limits, deadlines, candidate bytes, checkpoints, verdicts, integration decisions and research MANUAL semantics remain unchanged. No eligibility restoration from withdrawal. |
| Replay after final disposition | Original withdrawal and closure receipts replay byte-identically after restart, archive and restore; changed reason/comment refuses. Old Start stays retired. Reads are application-read-only. |

Reuse `tests.tools.test_owner_phase_start`, `tests.tools.test_owner_commented_closure`,
`tests.tools.test_manual_takeover` and `tests.tools.test_terminal_job_archive`.
In particular retain the existing test that pending Start blocks old acceptance
and exact Start replay normally resumes after restart: withdrawal adds an explicit
alternative, not automatic retirement of all failed requests.

After approval use the prepared interpreter and supported focused recipes, for
example from `v12/`:

```text
just test-one tests.tools.test_owner_phase_start tests.tools.test_owner_commented_closure
just test-one tests.tools.test_manual_takeover tests.tools.test_terminal_job_archive
just test-group tools-pure
```

Select additional affected groups only when implementation touches their owners.
Keep fixture/build scratch outside the checkout in the delivered private scratch
area. Retain actual commands, measured duration, collected/executed/passed counts,
failures/skips/unrun cases, log, JSON ledger and source identities together in
`v12/` evidence outputs. `test-one` is unaccounted focused feedback; do not call
its count an accounted coverage proof. Installed-interface proof must use the
product command/selector and serving consumer, not a direct call to the new
internal function; a package-bound proof also uses the built disposable install.
No full suite, live provider, Docker field run or deployment is selected here.

## Evidence for this design delivery

This phase changes this document only. Source inspection establishes the ordering
and missing retirement path above; it is not dynamic verification of the proposed
action. No code tests were run and no implementation behavior is claimed. The
required nonempty regular-file check and whitespace diff check are the applicable
design artifact checks. The next gate is independent design review, then explicit
owner approval of the exact design and implementation scope before code work.
