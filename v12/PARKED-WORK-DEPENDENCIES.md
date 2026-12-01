# Dependencies between captured Works

Status: revised design proposal, 2026-12-01; requires independent design review
and explicit owner approval before implementation. Source inspected:
`bac982c3f858a197d4ac8e36c789c0eaafda9d36`.

This candidate changes only this document. No implementation or runtime test
result is claimed. The four-phase workflow remains design, independent design
review, implementation after the existing native owner approval gate, and
independent code review.

## 1. Owner decisions and supersession

Owner Start, main-thread sequence 253, explicitly supersedes the earlier proposal:
**B requires A is a scheduling order constraint. B cannot start until A is DONE
under the existing canonical Job semantics. Every remaining prerequisite must be
DONE.** Nomination remains an independent owner selection. A nominated B waits
without worker allocation and becomes eligible automatically when this condition
holds. An unselected parked B stays parked.

Owner ruling, sequence 258 (`main.ruling:50cf27eeeb77eb7e018f17cd44be12407d40ccd85d72c698a11eae71fd16cc07`), additionally permits the owner to remove B's dependency on A
while B is parked or nominated and waiting. Re-evaluate only the remaining edges.
Removing an edge neither changes A nor marks A DONE. Retain removal history and
prevent duplicate admission when removal races completion.

Owner ruling, sequence 263 (`main.ruling:f34835f63e7740be6687452903c9cc49acbdf6d192d8e20f6a747b7af97e49af`), clarifies that only **successful DONE** satisfies an edge: normal workflow DONE or explicit owner marking of DONE. Failure, cancellation, archive and manual closure with a comment alone do not qualify. Owner marking must preserve original execution history. Edge removal affects neither A nor its other dependents.

These decisions replace the earlier document's per-edge outcome kinds,
owner-published outcomes, artifact/input bindings, separate eligibility approval,
source-revision selection, and blanket prohibition on removal after nomination.
None of those mechanisms is part of this design. Existing source selection and
input contracts continue to apply independently; an ordering edge does not assert
that B's source includes A's result or change B's inputs.

Scope is durable ordering between independently captured native Works, including
edges created before either has a Job, and all execution of the selected dependent
Job. Existing intra-Job stage dependencies remain intact. Priority and FIFO are
separate Work. No automatic nomination, integration, deployment, live run or
worker-originated graph mutation is selected.

## 2. Canonical DONE and qualifying outcomes

Use the underlying durable fact, never a parsed CLI/TUI headline, stage completion,
Work status, or a boolean supplied by a worker. At this source revision ordinary
Job DONE is backed by the committed integration receipt returned by
`job_manager/job_integration.py:receipt_of`. Its `_committed` reader requires the
matching Job, committed operation and `job.integration-recorded` kind.
`projection.py:_integration_of` publishes that fact; the presentation in
`tools/job_observation.py:_job_headline` maps it to DONE. This fact survives a
stopped serving process. Dependency evaluation belongs in the Job manager using
the receipt owner's API, not in `tools/job_observation.py`.

Sequence 263 also selects explicit owner marking. This is a source gap, not
existing functionality: `tools/job_manager.py:main` routes `record-integration`,
`finish-phase` and `close-job`, but no general mark-DONE command.
`owner_closure.py:close` records `owner.close-job` after manual takeover and
runtime settlement; its comment is not successful DONE.
`manual_decision.py:finish` decides a held phase, not the Job outcome. The current
normal ordinary workflow still requires the integration disposition for DONE;
phase completion alone does not become automatic DONE under this proposal.

Propose a narrowly scoped authenticated `mark-done` operation on the selected Job,
recording an immutable explicit successful owner disposition. It is a canonical
Job outcome, not an edge-specific override or publication. A shared typed
successful-DONE reader accepts either the existing integration receipt or this
new owner disposition. Scheduler and status use that reader; the UI distinguishes
`DONE — owner marked successful` from `DONE — integration recorded` and retains
all failed, cancelled, unrun and closed phase history beside it. Never fabricate
an integration receipt, accepted review, successful attempt or source change.

The owner request retains operation UUID, exact Authority/Work/Job identities,
explicit successful outcome, reason, authenticated actor and timestamp. Exact
replay returns its original receipt; changed intent refuses. Require settled
execution and no pending Start/admission, using existing runtime evidence and
local compare-and-commit fencing as in `owner_closure.py`, before the disposition
can become final. Unknown runtime/cleanup remains held. Marking DONE must fence
future execution on that Job, not revive it. Preserve previous failure,
cancellation, closure, archive and integration-decline records as history; none
of them supplies this explicit success decision by itself. Serialize marking
against Start and final integration dispositions; if integration already supplies
DONE return that existing outcome without creating a conflicting second success.
The owner marking may explicitly supersede a prior unsuccessful disposition for
scheduling while retaining that disposition and the reason for the new decision.
A concurrent integration decline either precedes that explicit marking or refuses
after final DONE; it cannot erase success. These transition rules need independent
design review with the rest of the candidate.

Recommend marking only a selected, fully admitted Job in this increment, including
a MANUAL Job; never implicitly create a Job for parked A. Expose an actionable
refusal for an unselected Work. This endpoint boundary is a concrete proposal for
the owner design approval gate, not an assertion that it exists today. Once marked,
all dependents of A observe the same successful DONE. Removing B→A affects only B.

Resolve A through Authority's durable first-Job selection, then verify the exact
Authority/Work/Job association against the admitted Job binding. Unknown or
unavailable association/evidence is an unsatisfied prerequisite, not DONE. No Job
on A means wait for nomination and completion of A; it does not nominate A.

| Prerequisite observation | Satisfies the ordering edge? |
| --- | --- |
| Committed canonical integration receipt for A's selected Job | Yes: the existing durable DONE fact, including supported Git and opaque adapter receipts. No dependency-specific approval follows it. |
| Explicit authenticated successful owner DONE disposition (proposed missing operation) | Yes, through the shared canonical successful-DONE reader; retain all original execution history. |
| Accepted independent review, including accepted design or accepted code | No, without canonical DONE. Design approval is also not DONE. |
| All phases completed, producer success, or physical code present in a repository | No, without canonical DONE. Dependencies do not invent integration evidence. |
| MANUAL Job explicitly closed, including all phases successful | No: existing MANUAL closure is CLOSED, not DONE. Failed and never-selected phases remain visible. |
| Ordinary Job placed under manual control and closed | Closure alone does not qualify; only an actual canonical DONE fact can qualify. |
| Integration declined | No: NOT INTEGRATED is a different final disposition. |
| Cancellation, failure, budget expiry, or generic terminal Work closure | No. These facts alone cannot satisfy an edge. |
| Missing Job, missing receipt, unavailable store, or unresolved binding | No; retain a specific reason and retry observation without reserving capacity. |

The rule follows canonical DONE rather than adding success tests or a new outcome
vocabulary. A historical failure followed by a supported recovery and canonical
DONE, or by explicit successful owner marking, qualifies; failure alone never does. Existing integration and decline receipts remain mutually exclusive and
replayable in `job_integration.py`; owner marking is separately attributed, never
a forged integration receipt.

Examples: B requires A and C, and only A is DONE: B waits for C. Accepted review
of C alone leaves B waiting. Recording C's canonical integration makes nominated
B eligible. If C is cancelled, the owner may instead remove B→C while B waits;
A must still be DONE. Removing the final blocking edge makes nominated B eligible
without another Start, but leaves parked B parked. A report-only MANUAL Job that
closes without DONE does not satisfy an edge; the owner may explicitly mark successful DONE through the proposed operation,
with history retained, or remove only the unwanted ordering constraint. Closure
alone must never be relabelled DONE.

There is no outstanding owner choice about outcome kinds: sequences 253 and 263 settle
that question. The graph mutation boundaries and implementation design below
remain proposals for the required design review and owner approval.

## 3. Source trace and concrete gaps

Paths below are relative to `v12/python/`. This is source inspection, not runtime
verification.

| Boundary | Current source and required extension |
| --- | --- |
| Membership and capture | `authority/capture.py:capture_work` creates open parked native Work and objective revision, without a Job. `authority/catalog.py:work_project`, `select_project` resolve project/team/source membership; `catalog.py:_owner` authenticates owner operations. Membership, labels and containment do not order execution. Add a distinct Authority-owned edge graph. |
| Nomination | `authority/nomination.py:reserve_work_job` selects one permanent Job winner in a replay transaction. `_eligible` requires open, unclaimed, ungated parked Work; `activate_work_job` queues it. Dependencies must not populate the existing singular Work gate or prevent nomination. Serialize edge additions with first selection. |
| Creation and activation | `job_manager/creation.py:_owned` retains reservation, binding, activation and submission; `require_nomination_admission` checks durable binding/activation identity. Preserve the cross-store replay protocol. Successfully nominated but dependency-blocked is distinct from incomplete nomination. |
| Existing stage graph | `job_manager/documents.py:_dependency`, `_resolvable`, `_acyclic` validate stage references in one submission. They do not support captured Works before Jobs or independent submissions. Keep their contracts; Work edges are separate. |
| Projection | `job_manager/projection.py:gates_of`, `owed_acts` derive stage eligibility, including a narrow native clarification-response exception. AND the new Job-entry condition with existing gates; that response exception cannot satisfy Work DONE. |
| Worker allocation | `job_manager/scheduler.py:PooledManagerOperations.admit` calls `_allocation(create=True)` before `worker.admit`. `reserve` persists allocation and role choice. Check dependency readiness before this call and in the reservation transaction; a late Authority claim refusal is too late. |
| Durable outcome | `job_manager/job_integration.py:record`, `receipt_of`, `decline` own mutually exclusive integration dispositions. `accepted_candidate` requires completed phases and exact accepted importable review. Read its committed receipt; add the sequence-263 owner-success disposition and shared DONE reader, with no publication operation. |
| Manual lifecycle | `job_manager/manual.py:close_job`, `manual_decision.py:finish` distinguish Job closure from phase disposition; `tools/job_observation.py:_job_headline` shows CLOSED separately from receipt-backed DONE. Do not promote closure to DONE. `owner_closure.py:close` retains ordinary closure separately; explicit successful owner marking is missing and must be added. |
| Owner commands | `tools/start_work.py:main` selects captured Work and preserves its objective. `tools/work_command.py` supplies retained-request and authenticated Work command patterns; `tools/work_show.py` reads capture/selection. Extend those supported surfaces with edge operations. |
| Shared reads | `job_manager/work_views.py:join`, `backlog`, `view` join Authority and Job data and label incomplete admission. Linked Jobs leave backlog. `tools/job_tui.py:view_of` and `tools/job_viewer.py` consume shared reads. Show dependencies on both parked Work and nominated Job, including offline/stale observations. |
| Design approval | `job_manager/design_approval.py` owns exact design/verdict approval and durable continuation. Reuse it for this Work; no second approval scheme. |

Normative anchors are DESIGN ID-1 (explicit ordering), SCH-4 (constrained stage and
admission recheck), SCH-2m (MANUAL closure), SCH-2n (design approval), and REV-9
(canonical integration/DONE). This edge constrains Job entry, including planning.
SCH-5's requirement for an accepted consuming base when a Job requires integrated
inputs remains a separate input obligation. It must not be used to reintroduce
input selection as part of this ordering feature. After approval, update DESIGN
with the owner-selected Work-ordering rule, explicit successful owner marking
and removal behavior before code;
this design-only correction does not change DESIGN or runtime code.

## 4. Durable graph and owner operations

Recommend same-Authority, same-project captured native Work endpoints with valid
project/team bindings. Captures need not be siblings and may occur independently.
Names are display only; use full identities. Unknown, foreign, cross-project or
uncaptured endpoints refuse. A prerequisite may already be nominated or DONE.

Authority owns additive versioned edge records: edge identity, Authority/project,
dependent Work, prerequisite Work, creation operation/actor/time, and removal
operation/actor/time. Keep one active edge per ordered pair, durable history and
a per-dependent monotonically increasing graph revision. There are no per-edge
outcome types. The constrained boundary is uniformly Job entry.

Proposed operations are add prerequisite, remove prerequisite, and read
prerequisites/dependents. Authenticate using installed owner authority before
replay. The client retains an OS-random operation UUID and canonical operands
before dispatch. Same UUID/same operands returns the original complete receipt,
also after restart/removal/nomination; changed operands refuse without effects.
A new request for an already active pair is a no-op referencing its existing edge.
Removal targets an exact edge identity and preserves its history. Repeated removal
of that identity returns its removed disposition; it cannot remove a later re-add.
An unknown edge refuses. Re-add while parked creates a new edge identity.

Additions require the dependent to be open, parked and unselected. Addition and
`reserve_work_job` serialize in Authority's transaction: either nomination includes
the edge or the late addition refuses. After selection only removals are allowed,
while the dependent is waiting to begin execution. This preserves the owner's
explicit removal power without adding new prerequisites to running work.

For B→A reject B=A and any active path A→…→B. Traverse the active graph, including
selected Works, inside the same Authority transaction as insertion. Return the
cycle path. Concurrent opposite edges must yield at most one success. Any exposed
batch checks the union atomically. Removed edges remain history and are excluded
from traversal. No ordering is inferred from project membership or directories.

For a parked dependent, removal and nomination serialize at Authority: removal
before nomination is included; nomination winning first routes removal through
the nominated path below, rather than incorrectly refusing a now-waiting Work.
For nominated B, removal must be serialized with first allocation. Use a durable
Job-store mutation intent containing request and edge identity, reserved only
while no first allocation has committed. Reservation/admission checks this intent
in the same Job-store transaction. Then call Authority removal outside that
transaction, import its receipt/revision and clear the intent. If allocation wins
first, removal refuses as execution already admitted. If removal wins first,
allocation waits for its replayable completion. A capacity-waiting B with no
allocation remains eligible for removal. This is internal race coordination,
not a separate owner eligibility approval. Interrupted nomination is reconciled
on its original identity before completing a nominated removal; no replacement
Job is created. Missing state fails closed with a recoverable operation reason.

## 5. Nomination, evaluation and admission

Keep the existing nomination reservation→binding→activation→submission sequence.
Retain the selected graph revision in its versioned binding without rewriting old
receipt bytes. Work becomes queued as today; the Job reports prerequisite wait.
Later removal revisions are durable updates, not edits to the original receipt.

A level-triggered manager pass resolves each selected dependent's current edges
through Authority and the prerequisite Jobs through their durable selections.
Read canonical successful DONE facts (integration or explicit owner marking)
from their owning Job stores outside write
transactions. Persist a dependency observation in B's Job store: graph revision,
edge/Work/Job identities, exact DONE operation references, unsatisfied reasons and
observation time. The observation is derived evidence, not another outcome or
approval. Persist both blocked and ready observations for restart/status.

All remaining edges must have a matching DONE fact. An empty active set passes.
No dependency code chooses workers or changes source revisions. Graph additions
are barred after selection; removals only relax the condition; canonical successful DONE
dispositions are durable final facts. Thus a matching ready observation cannot become
unsafe merely because a removal or another completion occurs. Stale blocked
observations can delay progress only until the next scan. Reconcile pending
removal intents before using a cached ready observation.

Both projection and execution admission enforce the condition. In particular,
`reserve` must atomically check the nominated binding, a valid ready observation,
no pending removal mutation and ordinary cancellation/deadline fences before any
allocation or sticky role assignment is written. Direct pooled admission, generic
submission, owner phase Start and recovery must not bypass the same condition.
Dependency-bearing nominations with missing coverage fail closed. Existing Jobs
that predate the feature retain their existing no-edge semantics through explicit
compatibility handling, not by treating arbitrary missing new records as ready.

Admission then uses existing stage/episode/attempt and operation identities.
Concurrent evaluations do not mint new attempts. At most one initial allocation,
offer, claim and launch effect occurs for each initial episode; independent
review and legitimate correction remain subsequent ordinary episodes. Once B has
begun, existing intra-Job, design approval, review and recovery gates continue.
No execution is revived by a late DONE or removal after cancellation or expiry.

Waiting does not reserve workers, role bindings, principal capacity, offers or
runtime resources. Continue scanning other eligible Jobs, without changing their
priority or FIFO rules. Preserve existing Job budget origins and limits: no new
pause, extension or clock reset for dependency waits. Capture alone creates no
Job budget. Reads and completion notifications never nominate parked Works.

## 6. Restart and race requirements

| Cut or race | Required recovery/result |
| --- | --- |
| Edge mutation committed, reply lost | Replay exact original receipt; no duplicate edge/removal. |
| Opposite additions or longer cycle race | Serialize graph validation and insertion; no cyclic committed graph. |
| Addition/removal versus nomination | One serial graph revision and permanent Job identity; late removal remains possible on the waiting nominated path. |
| Selection/activation/submission interrupted | Existing creation recovery resumes the same selected Job; no allocation before complete admission and dependency coverage. |
| Removal intent committed, Authority not yet changed | Admission remains blocked by intent; resume exact removal. |
| Authority removal committed, Job import interrupted | Replay removal receipt, import current revision, clear intent; preserve removed edge history. |
| A DONE or edge removal notification lost | Next scan reads durable facts. B progresses if nominated; parked B stays parked. |
| Removal races A DONE and repeated scheduler ticks | Both relax the same condition; one initial admission through existing unique episode/operation identities. |
| Removal races first allocation | Job-store intent and allocation conditional writes choose one order; never mutate a running dependent's graph by stale preflight. |
| Ready observation committed before reserve, then restart | Recover same ready state and original initial episode; no new Job/attempt due merely to restart. |
| Reserve/offer/launch reply lost | Existing allocation and runtime recovery recover the exact effect; dependency readiness cannot authorize redispatch. |
| Missing or unavailable prerequisite store | Retain last evidence with stale/unavailable label; do not infer DONE from absence. Continue unrelated Jobs. |
| Cancellation or deadline races readiness | Ordinary admission fences and settlement prevail; never revive B or reset limits. |

No cross-store transaction or external I/O under a DB transaction is required.
Receipt references and durable mutation intents provide replay boundaries.
Notifications are hints; persisted state and repeated scans decide eligibility.

## 7. CLI, monitor and TUI

Illustrative proposed owner commands (not currently runnable syntax):

```text
work prerequisite add --instance I --work B --requires A --request R
work prerequisite remove --instance I --edge E --request R
work prerequisites --instance I --work B
manager mark-done --instance I --job J --request R
```

R identifies the retained operation UUID and operands. Removal of a nominated
edge uses the installed manager path to coordinate its Job-store fence. Keep
existing `manager start-work` as the nomination action. The proposed `mark-done` records canonical Job success for all dependents; it is
not a satisfy-edge override. There is no outcome publication, input-binding
command or new TUI mutation.

Use shared typed reads in CLI JSON/text, monitor list/detail and TUI. Include full
Work/Job identities plus display names, active and removed edges, graph revision,
per-prerequisite DONE evidence or unmet reason, observation time and availability.
Examples: `PARKED — waiting for A to be DONE`; `PARKED — prerequisites complete;
not nominated`; `BLOCKED — A has no nominated Job`; `BLOCKED — A not DONE
(accepted review; integration not recorded)`; `BLOCKED — A cancelled`.
Nominated B stays visible through its linked Job after leaving backlog. Distinguish
incomplete nomination, prerequisite wait, pending removal and capacity wait.
A removed edge is history, not an unmet prerequisite. An empty active set says no
prerequisites. Unknown/stale coverage must not look like an empty set. Offline
reads retain the last durable reason and explicitly label observation age;
opening status never schedules work or changes stores.

## 8. Deterministic implementation acceptance

These are future required proofs, not executed tests. Exercise real disposable
Authority, Job and Control owners with deterministic provider/engine adapters at
the normal boundary. Use real owner operations for integration, selection and
removal; do not fabricate authority receipts or reviewer verdicts. Retain effect
counters across reopen. No live model or full suite is selected.

| Case | Required assertions |
| --- | --- |
| Pre-Job edges | Independently capture A and B, add B→A and reopen. Exact graph/replay persists with zero Jobs, allocations, offers, claims and launches. |
| Blocked nomination | Nominate B before A. One selected Job, successful admission, named unmet reason across repeated ticks and restart; zero B worker allocation, role binding or provider effects. |
| DONE semantics | Accepted design/code review, completed phases, manual closure, cancellation, failure and declined integration do not qualify. The exact canonical integration receipt or authenticated successful owner marking does. Test supported legacy and opaque receipt forms without parsing display text. |
| Explicit owner DONE | Prove the new owner operation authenticates, preserves failed/cancelled/closed/unrun history, settles runtime and fences execution, replays exactly, refuses changed operands and races safely with Start/integration/decline. All dependents observe the same success. Closure comments and archive alone do not qualify. Unselected Work marking refuses without nomination. |
| All prerequisites | A DONE, C not DONE keeps B blocked. C DONE releases nominated B under normal gates. Wrong Work/Job association and unavailable evidence remain blocked. |
| Parked preservation | A DONE and removal of B's last edge, before/after restart, leave unselected B parked with no Job. Status reads cause no mutation. |
| Removal | Remove one of several edges while parked and while nominated/waiting. Remaining prerequisites still gate. Removing the last blocker admits a nominated B automatically. A remains unchanged, including failure/cancellation; history persists. |
| Removal/completion races | Race removal against A DONE, repeated ticks, first allocation and restart at each removal journal cut. One initial admission/launch; exact replay, no stuck mutation intent, and explicit refusal after allocation wins. |
| Useful unrelated work | With B blocked and one free implementation worker, unrelated nominated C actually executes and reaches independent review; B's allocation/effect counts remain zero. |
| Graph validation/replay | Self-edge, transitive and concurrent cycles, invalid endpoints and unauthenticated requests refuse; duplicate requests and changed operands obey receipt rules. Re-add/removal identities cannot accidentally remove a new edge. |
| Nomination races | Add/remove against selection, competing nominations and interrupted activation converge on one identity and applicable graph revision without losing removals. |
| Alternate admission/recovery | Generic submission, phase Start, direct pooled admit and recovery cannot allocate blocked B. Restart at ready/reserve/offer/launch cuts preserves original effects, not a duplicate provider invocation. |
| Cancellation/budget | Controlled-clock expiry while blocked allocates nothing. Later completion/removal cannot revive cancelled or expired execution. |
| Presentation/compatibility | Shared CLI/TUI/monitor reasons, duplicate names, offline/missing snapshots, linked Job visibility and removal history; reads are inert. Existing no-edge Jobs and original replay receipts retain behavior. |

Affected logical groups for later code are `authority`, `job_manager` and
`tools-pure`; add `manager-pure` only if a Worker Manager boundary changes. Follow
`python/TESTING.md` using the prepared interpreter and focused `just test-one` /
`just test-group GROUP` from `v12/`. Prefer extending existing registered modules
within `v12/python/tests`; new modules require exactly one execution registry and
one group. Retain log, JSON ledger, source identity/header, measured duration and
collected/executed/passed/failure/skip/unrun counts together. Required skips fail.
No test source or expectations are changed in this phase.

## 9. Review and approval handoff

Independent design review must check DONE provenance, the exact Work/Job join,
pre-Job durability, addition/cycle serialization, nominated removal and its
cross-store replay, zero-allocation enforcement, parked preservation, and the
acceptance matrix. The owner's successful-DONE and removal rulings are settled inputs,
not choices for the reviewer to replace with outcome types or input mechanisms.

Review and owner approval should explicitly assess the remaining bounded design
choices: same-project captured endpoints, additions only before nomination,
removal until first allocation, the proposed removal/admission journal fence,
and the new explicit successful owner marking on selected Jobs, including its
settlement, finality and historical-disposition rules.
No separate eligibility approval is proposed. The only design approval is this
Work's existing native gate, binding the exact accepted design candidate and
verdict to scope `v12`, test scope `v12/python/tests`, verification and active
rulings through `design_approval.py`.

After that approval, one bounded code milestone implements the graph/commands,
nomination and removal replay, explicit owner successful DONE and its shared
reader, DONE-based scheduler gate, shared status and the
deterministic proofs above, with the corresponding normative DESIGN amendment.
The four-phase template then submits the exact code candidate for independent
code review. This phase returns the revised document for independent design
review and the owner design approval gate; it does not implement code or claim
that approval has occurred.
