# Owner-controlled carry to a newer base

Status: design proposal for independent review, 2026-12-08. Implementation is
not selected by this document. Independent design review must precede the owner's
implementation decision. Requirements come from [DESIGN](DESIGN.md), CARRY-1
through CARRY-9, especially the 2026-12-06 amendment to CARRY-3 and CARRY-8.
The archived `work/records/2026/12/finding-v12-work-carry-over/` is historical
provenance, not an input or dependency of this proposal or its verification.

Reconciliation: this revision ports the retained design checkpoint
`c5d81fe04a54e78639a288c0adeee0042b3ede7a` (declared base
`5f2468fe655f4270622ec08c02b67040bcf4a5fc`) onto the current pinned base
`7d3653093ab44d5d7cfa9359bacfdd0e4f016e18`, which added the 00W admission-drain
ruling, HOST-4a resource caps and the one-turn response repair rule. The
checkpoint additionally retains a prototype Git carry source profile, its test
module, a parallel-registry entry and a drafted DESIGN amendment that records
an implementation selection. Those retained bytes are feasibility evidence
only and are not carried into this delivery: the captured objective is
design-only, and implementation requires a subsequent owner decision. Whether
to select implementation after this review is an unresolved owner decision;
this document does not resolve it and review must flag it explicitly. CARRY-1,
CARRY-2, CARRY-3, CARRY-4, CARRY-7 and CARRY-9 are approved normative
requirements in DESIGN; CARRY-5, CARRY-6 and the CARRY-8 mechanics are
resolved through this design review.

Takeover must be provable at successor admission while the Scheduler is stopped and no worker is assigned.

Correction, 2026-12-08: this revision reconciles the whole design with the
independent design review of candidate `50ddf118` and the owner's correction
ruling. The takeover barrier is proved at successor admission with no worker
reserved (review finding D1, resolved per the sentence above); the Authority
dismissal mechanics — schema step, durable carry link, non-satisfying
DISMISSED outcome, exact assignment check, closure fencing and owner recovery
when dismissal cannot apply — are specified in section 7 (finding D2);
dependent and contained-child semantics are stated in section 7 (finding D3);
the erroneous shallow-checkout ancestry claim is corrected in sections 2 and 4
(finding D4). Successor dispatch does not wait for dismissal: once takeover is
durable, dispatch proceeds when scheduling permits, and dismissal follows
independently and safely replays.

## 1. Requirements and proposed resolutions

| Requirement | Design disposition |
| --- | --- |
| CARRY-1 | Preserve the predecessor's immutable base, private line and history; sections 2–4. |
| CARRY-2 | Only authenticated owner selection creates a distinct successor Work and Job at an exact upstream commit; sections 2 and 3. |
| CARRY-3 | Accept a frozen checkpoint, or the amended settled attempt's recoverable unsealed commit, with exact provenance; section 4. |
| CARRY-4 | Start at the selected base; first successor commit records the port; review the whole resulting delta; section 5. |
| CARRY-5 | Proposed resolution: content-bound immutable bundle delivery through source/custody owners, never patches in task text; sections 3 and 4. |
| CARRY-6 | Proposed resolution: clean deterministic port or worker conflict resolution, preserving the original input and requiring new verification; section 5. |
| CARRY-7 | Reuse only exactly certified bytes with a recorded justification; doc-only design qualifies for reuse, without waiving final delta review; section 6. |
| CARRY-8 | Apply the 2026-12-06 ruling: durable takeover before DISMISSED; proposed cross-owner mechanics in sections 7–9. |
| CARRY-9 | Stable owner operation, complete binding, one successor and disposition under replay; sections 3, 7 and 8. |

DESIGN currently supplies no separate normative paragraphs for CARRY-5 and
CARRY-6. The resolutions above are proposals for those design slots, not recovered
quotations from the archive. CARRY-8's dismissal ordering is already decided;
its mechanics still need independent design review. After review, the owner
decides implementation and any normative additions are reflected in DESIGN first.

## 2. Scope and owner surface

Carry changes Job inputs and therefore creates a new Job and a new stable Work
ID. It never edits the old line's declared base. The existing same-base fresh
retry (REC-7), same-Job Start, sealed failed implementation recovery and
publication/verification-only recovery retain their own contracts. Carry neither
relabels one of those operations nor relaxes their gates. Same-Job phase retry
is separate work under finding 00Z and is not designed here. A worker may request
carry through its existing clarification/finding response; that is no selection.

Proposed public operation: `manager carry-work`, with read-only
`manager carry-status`. These names are NOT installed commands in this delivery.
The mutation takes an owner operation UUID, exact predecessor Job/Work/line,
input selector, full upstream commit, successor name, bounded task/scope/test
contract and finite limits. The client durably retains the UUID and original
operands before dispatch. The manager authenticates the installed owner; an actor
string in input is never sufficient. The owner selects a base in the registered
project source, using its frozen source identity; HEAD, tags, worker checkout
defaults and abbreviations are not pins. Require a different commit that descends
from the old base for this newer-base operation; otherwise refuse as an unsupported
selection and identify same-base retry as a separate option. The descent check is
made by a trusted source owner with full history: a shallow or promisor checkout
can neither prove nor refute ancestry, and its negative answer is an unknown,
never evidence of non-descent. (The 2026-12-08 review corrected exactly such an
erroneous non-ancestry claim produced in a shallow worker checkout.)

Use ordinary versioned templates, project/team ownership and capable role
profiles. No operator-authored launch packet, patch serialization, helper model,
live engine run or automatic integration is part of carry. New Job clocks and
limits are explicitly admitted, with resource caps validated at admission under
HOST-4a rather than inherited from predecessor pins; original clocks, outcomes
and charges remain.
The successor has fresh provider context and normal worker selection. Context
reuse across Works is not implied by source provenance.

While serving, the client records intent and the single serving manager performs
effects. While stopped, the same composed operation runs under instance ownership.
A timeout reports pending, never cancellation or permission to choose another ID.
Status works with services stopped and never advances the operation.

## 3. Identity and receipts

Use a versioned closed carry intent and append-only stage receipts. The following
are semantic fields, not permission to widen existing wire schemas in place.
Reject unknown versions, conflicting identities and unsupported source profiles.

| Binding | Required content and owning evidence |
| --- | --- |
| Selection | Operation UUID, authenticated actor, authority/instance, project/team, request digest, reason and resolved successor contract digest. |
| Predecessor | Full Work and Job, line/resource identity and generation, source identity, phase, producing attempt and assignment generation, immutable declared base. |
| Input | Tagged `checkpoint` with exact checkpoint ID, or `settled-unsealed` with checkpoint ID explicitly null and separate historical checkpoint reference if one exists; exact full head and tree in both cases. |
| Custody | Original producer binding, settlement/exclusion references, retained bundle locator, SHA-256 and byte length, Git object format, source base/head/tree, delta manifest digest and retention receipt. |
| Successor | Frozen submission request identity whose Job ID the API assigns and durably stores at successful submission (00W ruling; same request and operands return the same Job ID), distinct Authority-minted Work ID, exact selected upstream commit and tree, frozen template, task, scope/test scope, verification, profiles and finite limits. |
| Port | Algorithm/version, initial classification (`clean`, `conflicted`, `already-present` or `unsupported`), conflict paths and evidence digest, later exact first port head/tree and producer attempt. |
| Reuse | Each approval/verdict ID and certified material manifest, byte comparison evidence, justification, applicable ruling/epoch bindings, reused or fresh-required outcome. An empty list means no reuse. |
| Takeover | Successor admission receipt, input-binding receipt and the custody owner's intended-worker-account access verification digests, admitted worker profile identity, exact base, carried base/head/tree and carry-input digest, prerequisite observations and original selection digest. Recorded before any worker reservation; provable with the Scheduler stopped and no worker assigned. |
| Disposition | DISMISSED predecessor (terminal, non-satisfying), carry fence identity, exact fenced predecessor assignment identity or its recorded absence, successor link in both directions, Authority relation receipt, takeover digest, owner and reason. Never DONE or integrated. |

The owner operands fix selectors and requested reuse. Measured bundle/delta and
port results are pinned exactly once as derived stage receipts under that intent;
they do not mutate its signature. A later conflict resolution appends a new port
receipt, never changes the takeover or original receipt. Complete replay returns
the byte-identical original completion receipt; status may separately report later
successor progress. Pending replay returns the same reserved identities and current
stage. Conflicting operands under the UUID refuse before effects. Distinct operation
IDs compete for one predecessor carry reservation; at most one can progress.

## 4. Retention and immutable delivery

First reserve the carry and fence further predecessor dispatch, Starts, correction,
integration and competing recovery through the respective owners. An already
admitted attempt is not stopped by this fence. If any attempt is unsettled, retain
an actionable hold identifying Job, phase, attempt, runtime/token and unresolved
fact. Use the supported owner `manager settle-attempt --instance INSTANCE --job JOB
--phase PHASE --attempt ATTEMPT --operation SETTLEMENT_UUID` when its stopped-attempt
preconditions hold. Deployment supplies the executable and instance. Settlement
is a separate owner operation, not an implicit carry effect. Unknown create/start
or runtime state requires reconciliation; a stop request or worker exit alone is
insufficient. Settlement proves cessation, not source validity or acceptance.

For a checkpoint, resolve its immutable retained bytes and original producer
through custody, validate base/head/tree, and require no running predecessor
attempt or conflicting writer. For a settled-unsealed input (the **00T shape**),
resolve the exact original attempt's retained private repository through its owner,
with positive settlement and exclusive observation. Prove the selected commit and
tree, base ancestry and association with that attempt's line/writer generation.
A Git author, arbitrary path, guessed HEAD, copied bundle or matching hash alone
cannot establish producer provenance. Record the trusted consumer's observation
and source locator. When no historical manifest exists, the new carry retention
receipt supplies custody for future consumption, explicitly NOT a backdated seal,
successful proposal or verdict for the old attempt. Missing producer association
holds for exact provenance evidence; do not synthesize it from task prose.

Dirty tracked or untracked content is preserved but is not included by selecting
a commit. Hold if it makes the selected input ambiguous; report excluded residue
and require an explicit owner commit-only selection when exact provenance remains
provable. Never reset/clean the predecessor or silently include uncommitted work.
Missing objects, unreadable storage, active writable aliases, unsupported Git
object formats/types or uncertain exclusion hold at the precise consuming step.

The Git source driver, outside database transactions and under reserved custody,
creates a self-contained bundle containing the selected base/head and their
necessary reachable objects. Do not rely on alternates, shallow/promisor fetches,
remote refs or garbage collection luck. Verify import and object connectivity in
an isolated disposable repository, including the asserted head tree and base
ancestry. Retain the actual immutable bundle, manifest and safe evidence before
allowing any writable reuse. No source checkout ref/index mutation is needed.

Define the delta digest over a canonical sorted manifest of changed paths from
old base to selected head: raw Git path encoding, before/after object IDs, object
types/modes and content digests, with explicit absent entries. Treat rename as
delete/add so heuristic rename detection cannot change identity. Bind the manifest
format/version. Binary bytes, executable bits, symlinks and submodules are accounted
for exactly; unsupported port types refuse instead of flattening them. Transport
digest and semantic delta digest are distinct. No external submodule/LFS contents
are implied by objects: required external payloads must be separately retained
declared inputs or the operation holds.

Delivery composes an immutable source input containing the retained bundle,
provenance manifest and selected safe evidence. It exposes these read-only through
the normal input contract, with canonical paths and digest/size/type checks.
The private successor repository starts at the exact selected upstream commit;
the worker imports the carried objects into private refs and validates them.
Task text names this input and its purpose; it never encodes the patch. Do not
mount predecessor workspace, writable Git metadata, credentials or provider context.

"Availability of the exact carried input to its worker" is proved at successor
admission, before the first worker reservation, while the Scheduler is stopped
and no worker is assigned. All of the following hold, verified by the
preparation/custody owner without a runtime:

- the immutable bundle and manifest are retained under custody;
- they are bound into the admitted Job's input contract at canonical paths;
- the admitted worker profile's execution identity — the intended worker
  account — can read the exact retained bytes, verified as that account's
  access, not as a host pathname, input configuration, Job creation receipt
  or a privileged reader's success;
- the digests match and the required commits are verified: the declared old
  base, the carried head and its exact tree are present and connected in an
  isolated import of those bytes.

The committed takeover receipt binds this evidence durably for restart. No
separate probe container, worker reservation or provider dispatch is required
or permitted for the proof. A verification failure leaves the predecessor open.
Normal worker preparation still validates the private import before its
provider starts; once takeover is committed, custody retains the input for
subsequent successor attempts, and a later preparation or delivery failure
holds the successor only — under CARRY-1 the predecessor's line, custody and
checkpoints remain regardless, so dismissal loses nothing, and a dismissed
predecessor is never resurrected or re-dismissed to service such a failure.

## 5. Clean and conflicted ports

The Git driver evaluates the complete old-base-to-head delta against the selected
new base in disposable storage using a pinned three-way port algorithm. It does
not rebase or cherry-pick in the predecessor or protected main repository. Keep
the original bundle regardless of outcome. The preflight result is a proposal
for consumption, not a review or permission to write outside the successor scope.
The proposed algorithm is a three-tree merge with the explicitly selected old
base as merge base, the new base as ours and the carried head as theirs; disable
rename heuristics and user hooks/filters/configuration. Pin the Git implementation
and algorithm options in the source-profile version. Do not let an automatically
chosen merge base omit part of the carried delta. Implementation qualification
must compare text, binary, mode and type outcomes under that exact profile.

For a clean port, deliver the deterministic resulting tree and manifest alongside
the original input; the first successor commit has the selected base as its sole
parent and that port tree. For conflicts, deliver the exact three inputs (old
base, carried head, new base) and conflict inventory. Admit a worker expressly
authorized to resolve the port within the carried scope; its first commit has
the selected base as sole parent and contains the resolved carried change, with
conflict decisions recorded. Do not demand a conflict-free port before takeover:
that would prevent the owner-selected worker conflict resolution in CARRY-8.
No unresolved index entries or marker placeholders qualify as the first commit.
Any derived clean-port tree is itself retained in a separate content-bound Git
transport with a manifest linking it to the original bundle and port receipt;
the original bundle digest never changes. The successor validates both transports.
Conflict inventories are similarly immutable evidence, not edits to the input.

The first commit's provenance record binds original Work/Job/attempt/base/head/tree,
bundle/delta digests, selected base, port algorithm/outcome and resolved paths.
Git trailers may aid reading but trusted receipts bind actual commits and trees.
Later corrections are descendant commits; the line base remains the selected
upstream commit. Final candidate review covers **all** differences from that base,
including port choices and later work, with fresh candidate verification.

If upstream already contains the complete delta, record `already-present` and
make an explicit empty provenance commit as the first successor commit; do not
claim new changes or successful delivery without the selected verification/review.
An unsupported binary/type/mode conflict remains a typed hold until the worker
can resolve it within the selected scope and supported profile. A conflict requiring
new product decisions or paths outside scope yields a normal finding/clarification;
neither clean preflight nor carry selection expands authority.

## 6. Review and approval reuse

Unreviewed input stays unreviewed, including a checkpoint without an accepted
verdict and every settled-unsealed input. Preserve negative verdicts, verification
failures, incomplete attribution and unknowns as history. An unsealed input is
usable implementation material, never direct review/integration eligibility.
Carry preserves the strength of original producer attribution; the successor's
new producer cannot retroactively attest the old model. Missing required original
attribution prevents claims that require it; record uncertainty and use ordinary
publication/attribution gates for the new candidate.

Compare exactly what each approval certified: path/content/mode manifest, scope,
verification contract, accepted verdict and applicable owner ruling snapshot.
Record a justification and comparison evidence for each reuse. A byte-identical
doc-only design qualifies under CARRY-7 even on a different base; preserve its
verdict and owner approval as source evidence and bind the same approved material
to the successor's scoped continuation. Do not rerun design solely because a
commit ID changed. This does not make new code reviewed. Changed design material,
scope, verification or superseded bound rulings requires the corresponding fresh
approval under SCH-2n. Unchanged text cannot override a newer owner ruling.

A code verdict may be cited/reused only for the byte-identical material it actually
certified. Clean application alone proves no such identity or contextual fitness.
Even with justified reuse, a new independent verdict must cover the full successor
delta and selected base, with new verification evidence; old code acceptance
cannot make the successor integration-eligible. Changed/conflict-resolved bytes
require fresh review. Reviewer independence excludes original and successor
producers as required by the selected contract. Owner implementation approval
remains required for this design; this document grants none.

## 7. Takeover, dismissal and dependencies

The operation progresses through these semantic states:
`selected -> retained -> successor-reserved -> admitted -> input-available ->
takeover-recorded -> predecessor-dismissed -> complete`. Holds annotate the
current stage; they are never a successful transition. Reservation/creation is
inert until ordinary gates and the carry input contract permit admission.

1. Persist the owner intent, predecessor exclusion fence and reserved successor
   identity before source or cross-store effects. Read current versions and
   authorization through owners; recheck conditional versions before commitment.
2. Retain input and port classification under custody. Establish the distinct
   Work through idempotent Authority APIs and submit the successor Job with the
   frozen request identity; under the 00W ruling the API assigns and durably
   stores the Job ID at successful submission and a retry returns the same Job
   ID. [Admission drain](ADMISSION-DRAIN.md) already classifies a carry
   successor as a fresh Job permit as a submission receipt, with first dispatch
   held. The never-allocated Job stays gated before its first dispatch until
   its matching carry binding is published. Record provenance links as pending.
3. Install the successor's dependency gates and admitted input contract. Ordinary
   admission must pin the selected base, eligible worker and exact carried input.
   Recheck owner authority, input/custody, predecessor fence, prerequisites and
   successor limits. Prepare and validate delivery as in section 4.
4. Commit a durable takeover receipt only when the successor admission and the
   custody owner's intended-worker-account access evidence of section 4 agree
   with the intent — provable with the Scheduler stopped and no worker reserved
   or assigned. This is the barrier for dismissal and for successor dispatch;
   worker reservation, provider execution and a completed port are neither
   required nor permitted before it. Until then the predecessor stays open,
   visibly carry-held, with its full original history and retained input.
5. Authority atomically records the predecessor's DISMISSED disposition and both
   directions of the Work carry relation, preconditioned on the carry fence
   identity and the takeover digest — not on a store version snapshot that an
   unrelated Authority write could invalidate. Job state mirrors that immutable
   Authority receipt through replay. A failed mirror is pending reconciliation,
   not an excuse to dismiss again. Record final completion only after all
   receipts are durable. Never mark old execution successful.

### Authority dismissal mechanics

Today's Authority terminal outcomes are exactly `satisfying`, `non-satisfying`,
`rejected` and `cancelled` (`INTAKE_OUTCOMES`), its `close` refuses an already
closed Work and requires the exact identity of any live assignment, and no
Work-to-Work carry relation exists. Carry therefore requires one Authority
schema step, 9 to 10, under DEP-3's explicit forward contract and the standing
fresh-schema rule used for the 00W step to 9: the older store is refused
read-only, nothing is silently repaired or reinterpreted, and the allocation of
the number follows the same approver-ruling discipline the schema records.
Schema 10 adds:

- **DISMISSED outcome.** A new terminal Work outcome `dismissed`, recordable
  only through the carry disposition operation that supplies the matching carry
  fence identity and takeover digest; owner-operand `close` cannot select it.
  It is **non-satisfying**: it produces no DONE receipt, satisfies no
  dependency or ordering gate, and is never integration-eligible.
- **Durable carry link.** A `work_carry` relation keyed by the predecessor
  Work (one carry per predecessor) with a unique successor Work (one
  predecessor per successor), readable in both directions, binding the carry
  operation UUID, takeover digest and append-only stage
  (`reserved -> takeover -> dismissed`, or `abandoned` before takeover). The
  relation is provenance, not a success dependency.
- **Carry fence.** The live `work_carry` row, created at carry reservation, is
  the Authority-side predecessor fence. While it is live, Authority refuses
  every competing terminalization of the predecessor — `close` with any
  outcome, cancellation, withdrawal and assignment changes including new
  claims — except the dismissal bound to that fence; each refusal names the
  fencing carry operation. Abandonment before takeover retires the fence
  explicitly; nothing else releases it.
- **Exact assignment check.** Carry reservation captures the predecessor's
  live assignment identity, or records its absence, into the fence. A live
  assignment must end through its ordinary settlement path before retention
  (section 4 already requires no running predecessor attempt); the fence
  excludes new assignments thereafter. Dismissal then satisfies `close`'s
  exact-assignment rule deterministically: it supplies the recorded absence,
  or the exact fenced identity for `close`'s assignment-ending form.

### Dispatch is not gated on dismissal

Once the takeover receipt is durable, the successor's carry binding is
published and its first worker reservation proceeds when scheduling permits,
under the unchanged 00W first-dispatch boundary: `scheduler.reserve` holds the
first reservation of a never-underway Job only while an admission-drain epoch
is open. Carry adds no post-reservation control, no runner preparation
acknowledgment protocol and no parallel dispatch gate, and it never bypasses an
open drain epoch. Before takeover, the never-allocated successor stays held at
that same boundary by its unpublished carry binding, as a retryable typed hold.
Dismissal follows takeover independently and safely replays; the predecessor
carry fence — not a successor dispatch gate — is what prevents two active
lines, and a worker is never reserved merely to wait on disposition.

### Owner recovery when dismissal cannot apply

If the bound dismissal cannot be recorded — its replay refuses — the operation
enters a typed `dismissal-held` state naming the exact refusing precondition.
Takeover, the fence, retained input and successor progress are all unaffected;
nothing is stranded. The two reachable causes and their owner actions:

- **Open contained children** (below): each child reaches its own terminal
  state through its ordinary owner path, or its own carry; dismissal then
  replays unchanged.
- **Predecessor already terminal outside the fence** — possible only for a
  terminalization that preceded the fence or an authorized instance recovery,
  since the fence excludes competing closure: the owner records an explicit
  carry-reconciliation receipt that binds the carry link and takeover digest
  to the existing terminal outcome. A closed Work is never reopened and never
  given a second terminal outcome; the reconciliation receipt, not a forced
  re-close, completes the operation.

Unknown or novel refusals hold with bound expected/observed evidence for owner
escalation. `abandon-carry` remains refused after takeover; the hold above is
the supported path.

All I/O, Git and other-owner calls occur outside store transactions. Durable
reservations plus conditional version checks fence gaps; the predecessor's
terminalization alone is preconditioned on the carry fence identity and
takeover digest as above. A carry reservation excludes conflicting predecessor
effects across stores under the existing instance guard; it does not hold a
database transaction during copying or worker preparation.

Preserve prerequisite meaning. Snapshot predecessor requirements at selection and
install equivalent still-applicable edges/gates on the successor before nomination;
do not silently treat carry as satisfying them. Inputs that require integrated
results must also be proved present in the selected base (SCH-5), even if an owner
DONE receipt satisfies the ordering gate. Carrying forward the 2026-12-07 review
classification as part of this proposal: the closed carry intent contains an
explicit owner-selected `required_integrated_inputs` list; an empty list
explicitly selects none, and missing fields, unknown versions or conflicting
selections refuse. Ordering edges remain ordering-only and never supply or imply
this list. Each entry binds exact retained material identity, and a trusted
source-owner observation must prove that material present in the exact selected
base commit and tree before admission and again at allocation; a path or an
untrusted matching hash is not that proof, and a prerequisite DONE receipt
satisfies only the ordering gate, never this one. Drift after selection holds
under the frozen intent; it never selects a newer base or material implicitly.
Recheck at allocation. Unmet/unknown
requirements leave successor blocked and predecessor open; do not reserve a worker
merely to wait. Detect self/transitive cycles before graph effects.

Dependents pointing at the predecessor remain blocked: DISMISSED is not DONE.
Existing dependency gates need no new behavior for a terminal non-DONE
prerequisite — evaluation reads successful DONE receipts, so a DISMISSED
prerequisite reads "not DONE" and the dependent **holds** at its ordinary
prerequisite gate; it is not refused, failed or cancelled. Do not silently
redirect their edges or mark prerequisites fulfilled. Expose exact
dependent IDs and the linked successor. The owner must use supported edge removal/
addition within their lifecycle restrictions, or select replacement dependent Work
where editing is no longer allowed. Carry's relation is provenance, not a success
dependency. No successor→predecessor DONE edge is introduced by carry itself.

The predecessor's own unsatisfied prerequisites stay attached and unsatisfied:
carry neither satisfies, detaches nor rewires them, and they never block
dismissal — a terminal disposition requires no prerequisite satisfaction. Its
open contained children also stay attached, and they **do** hold dismissal: a
parent cannot close with an open contained child, DISMISSED is a closure, so
dismissal waits in the typed `dismissal-held` state until each child reaches
its own terminal state through its ordinary owner path or its own carry.
Children are never silently closed, cancelled or reparented by carry. Takeover,
the carry fence and successor dispatch are unaffected by that hold.

## 8. Replay, interruptions and controls

| Cut or race | Required recovery |
| --- | --- |
| Intent committed, reply lost | Same UUID resumes the same frozen operands and reserved successor; other UUIDs conflict. |
| Unsettled predecessor | No retention/admission/dismissal. Show settlement/reconciliation prerequisite and exact attempt. Same intent can resume after settlement. |
| Bundle partially written | Incomplete staging is not input. Reconcile under the same custody operation; retain valid committed bytes, finish or hold partial staging without changing selection. |
| Retention committed, successor absent | Reuse that exact bundle and identities, then resume creation. No recapture of mutable HEAD. |
| Authority Work created, Job absent | Reconcile its inert binding and replay the frozen submission; under 00W the same request returns the same durable Job ID. No second Work and no dispatch. |
| Job admitted, delivery fails | Keep predecessor open; show missing/digest/access/import check and exact input. Retain successor reservation and repair only through authorized custody/preparation. |
| Input available, takeover reply lost | Reuse committed admission, binding and access-verification evidence, recheck uncommitted gates and record one takeover. No worker was reserved before takeover, so there is no runtime to reconcile. |
| Takeover committed, dismissal absent | Replay the exact Authority disposition under the fence identity and takeover digest. Preserve input and exclude conflicting predecessor effects. No new successor; successor dispatch is already permitted and unaffected. |
| Dismissal refuses on replay | Enter typed `dismissal-held` naming the exact precondition: settle open contained children, or record the owner carry-reconciliation receipt for a pre-fence terminal predecessor. Never re-close, reopen or force a second terminal outcome. |
| Dismissal committed, Job mirror/reply lost | Replay both links and original disposition; finish the same mirror/completion receipt. |
| Owner Start, integration, closure or other recovery races selection | Conditional predecessor fence has one winner. Loser refuses naming the winner, without rewriting prior outcomes. |
| Cancellation/expiry before takeover | Fence new effects, settle any admitted successor, keep predecessor open and show the unresolved carry. Never use an expired gate to finish fresh admission. |
| Cancellation/expiry after takeover | Preserve takeover and finish owed disposition bookkeeping. No new launch; successor cancellation/failure remains visible; do not resurrect or re-dismiss predecessor. |
| Exact completed replay after cancellation/archive | Return original receipt without eligibility changes or any new effect. |
| Bundle/source/approval drift before commitment | Hold with bound expected/observed evidence. Do not repin to latest; changed selection requires explicit new intent after safe retirement. |

Provide an owner-authenticated `abandon-carry` disposition for an uncompleted
intent before takeover. It first fences further admission/dispatch, accounts for
all reserved Work/Job, preparation and runtime effects, settles admitted attempts,
and retires the exact successor from execution. Preserve retained input and both
Works as history; only then release the predecessor carry fence. Releasing that
fence does not reopen an unrelated closed/cancelled Job or waive existing gates.
Unknown effects keep abandonment held. After takeover, abandonment refuses;
successor recovery/closure uses its ordinary owner paths. This proposed escape
path is part of CARRY-8 review, preventing an unserviceable intent from stranding
the predecessor forever. It is not rollback or deletion of history.

## 9. Read model and implementation boundary

Read-only status exposes operation, both Works/Jobs, selected base, input kind,
original producer and head/tree, retention/delivery, port state, reuse decisions,
current stage, prerequisite IDs, next supported action and evidence freshness.
Before takeover: `Carry held` or `Carry pending`, predecessor still open. After
takeover with incomplete disposition: `Takeover recorded; dismissal pending`,
with successor dispatch already permitted. When dismissal cannot apply:
`Dismissal held — owner action required`, naming the exact precondition and
each open contained child or the pre-fence terminal outcome. After completion:
`DISMISSED — carried to WORK`, with successor backlink.
Do not render the old failed phase as completed or the new unreviewed code as
accepted. A held conflict is actionable, not a silent launch/retry loop.

Source inspection identifies these existing boundaries, not implementation proof:

| Path relative to v12/python | Relevance |
| --- | --- |
| `tools/owner_settlement.py::settle` | Authenticated direct/queued settlement; prerequisite to reuse, not carry implementation. |
| `src/baton_v12/worker_manager/implementation_recovery.py::prepare` | Same-Job recovery consumes sealed failed output and current historical checkpoint; cannot be reused as-is for unsealed/new-base input. |
| `src/baton_v12/worker_manager/owner_phase_start.py::prepare` | Existing line/Start preparation must retain same-base semantics. |
| `src/baton_v12/job_manager/submission.py::submit` | Ordinary submission identity and admission; the 00W ruling fixes the Job ID at submission; extend through a typed carry binding rather than task-text conventions. |
| `src/baton_v12/authority/nomination.py` | Work/Job nomination ownership; compose separate successor Work and prerequisite activation. |
| `src/baton_v12/source_profiles/checkout.py` | Git semantics belong in the source driver, not generic manager control. |

After design acceptance, one bounded implementation milestone is the joined
owner operation from retained input through exact worker delivery and dismissal,
with clean and conflicted fixtures and independently reviewed output. Ownership
must cover the Authority schema step with its outcome, relation and fence, Job
intent/admission, custody/source delivery, the admission-time verification of
the intended worker account's access and shared status together; no runner
acknowledgment protocol is part of this milestone.
No broad supervisor rewrite, deployment,
live Jobs/stores, dossier maintenance or protected-main mutation is selected.
If new stored formats are required, follow DEP-3's explicit forward conversion;
no open-time upgrade or reinterpretation of old receipts. Version role capabilities
and fail preflight for unmatched worker/host delivery support.

## 10. Design-stage verification

Run from any directory:

```sh
sh /path/to/checkout/v12/python/verify-work-carry-design.sh
```

This is a document/contract audit using worker Python standard library, not a
production test suite or the prepared project test runner. It checks requirement
coverage, local references and the consistency of disposable illustrative traces
below. It checks dismissal ordering in those traces and distinguishes unreviewed
inputs. It performs no Git mutations, store access, engine/provider calls or live
operations. No test modules/registries/expectations change; affected logical test
groups in this design delivery: none. The command prints a JSON accounting ledger
with input hashes, interpreter, duration and every audit outcome, suitable for
retaining beside its log and source identity. Static checks cannot judge design
adequacy; independent substantive design review remains required.

These symbolic examples are disposable design fixtures, not receipts or evidence
that a Baton operation has run. Names like old/new are placeholders, never live
Work selectors. Stage tokens are `selected`, `retained`, `reserved`, `admitted`,
`available`, `takeover`, `dismissed`, `complete`, in that order; `available`
means the admitted input binding plus the custody owner's intended-worker-account
access verification of section 4, provable with the Scheduler stopped and no
worker assigned; `takeover` and `dismissed` mean the durable records described
above. Event tokens may interleave: `held` annotates a hold at the current stage
(a trailing `held` names a `next` action; a mid-trace `held` is later resumed);
`drain-open`/`drain-resumed` bound an 00W admission-drain epoch; `dispatched` is
the successor's single first worker reservation, permitted only after `takeover`,
held while a drain epoch is open, and independent of `dismissed`.

```json carry-design-examples
[
  {"id":"checkpoint-clean","kind":"checkpoint","port":"clean","review":"unreviewed","trace":["selected","retained","reserved","admitted","available","takeover","dismissed","complete"]},
  {"id":"00T-unsealed-clean","kind":"settled-unsealed","port":"clean","review":"unreviewed","trace":["selected","retained","reserved","admitted","available","takeover","dismissed","complete"]},
  {"id":"00T-unsealed-conflict","kind":"settled-unsealed","port":"conflicted","review":"unreviewed","trace":["selected","retained","reserved","admitted","available","takeover","dismissed","complete"]},
  {"id":"upstream-already-present","kind":"checkpoint","port":"already-present","review":"unreviewed","trace":["selected","retained","reserved","admitted","available","takeover","dismissed","complete"]},
  {"id":"unsettled-attempt","kind":"unsettled","port":"unknown","review":"unreviewed","trace":["selected","held"],"next":"owner settlement of exact attempt, or reconcile uncertain runtime"},
  {"id":"delivery-failure","kind":"checkpoint","port":"clean","review":"unreviewed","trace":["selected","retained","reserved","admitted","held"],"next":"repair exact input delivery under custody and replay same intent"},
  {"id":"prerequisite-blocked","kind":"checkpoint","port":"clean","review":"unreviewed","trace":["selected","retained","reserved","held"],"next":"satisfy named prerequisite and exact selected-base input gate"},
  {"id":"interrupted-dismissal","kind":"settled-unsealed","port":"conflicted","review":"unreviewed","trace":["selected","retained","reserved","admitted","available","takeover","held"],"next":"replay exact Authority dismissal under fence identity and takeover digest"},
  {"id":"00W-drain-interrupted-dismissal","kind":"checkpoint","port":"clean","review":"unreviewed","trace":["selected","retained","reserved","drain-open","admitted","available","takeover","held","drain-resumed","dispatched","dismissed","complete"]},
  {"id":"dismissal-held-open-child","kind":"checkpoint","port":"clean","review":"unreviewed","trace":["selected","retained","reserved","admitted","available","takeover","dispatched","held"],"next":"owner settles each open contained child; dismissal then replays unchanged"},
  {"id":"completed-replay","kind":"checkpoint","port":"clean","review":"unreviewed","trace":["selected","retained","reserved","admitted","available","takeover","dismissed","complete","complete"]}
]
```

## 11. Proposed behavioral regressions (not executed here)

Implementation must turn this matrix into focused tests at real owning APIs with
disposable Git repositories/stores, deterministic engine/provider boundaries and
no live instances. These are **proposed behavioral regressions**, not claims made
by the design audit. Register any new module in exactly one execution registry
and group under [TESTING](../python/TESTING.md). Expected groups: `authority`,
`job_manager`, `manager-pure` and `tools-pure`; use prepared `just test-one` or
selected `just test-group GROUP`, with logs, source identity and JSON accounting.
No broad suite or live engine selection is implied.

| Case | Required implementation-level observation |
| --- | --- |
| Frozen checkpoint | Real bundle round-trip binds original Work/Job/attempt/base/head/tree; new base/first commit/delta exact; old line unchanged. |
| 00T shape | Settled producer with recoverable commit and NO proposal seal succeeds as unreviewed input; absent checkpoint is not replaced by an invented one. |
| Unsettled/unknown | Reservation remains held with exact settlement action; no successor admission or dismissal; settlement later enables same intent. |
| Source integrity | Foreign attempt, missing object, substituted root, drift, unsafe alias, inaccessible bundle and unsupported payload hold without cleanup/reset. |
| Admission takeover barrier | Delete/change/invalidate input or revoke the intended worker account's read access after Job creation: no takeover, with Scheduler stopped and no worker ever reserved; after takeover, worker preparation still validates original objects and base in its own private repo and a failure holds only the successor. |
| Authority dismissal mechanics | Schema 9 store refused read-only; `dismissed` recordable only with matching fence identity and takeover digest, non-satisfying, never via owner-operand close; carry link readable both directions; fenced predecessor refuses competing close/cancel/assignment change naming the carry; exact fenced-assignment check at dismissal. |
| Dispatch independence | With takeover durable and dismissal interrupted, the successor's single first reservation proceeds on drain resume; an open drain epoch holds it; no reservation exists before takeover. |
| Dismissal held | Open contained children hold dismissal until each is terminal; pre-fence terminal predecessor completes through the owner carry-reconciliation receipt without a second terminal outcome. |
| Clean/conflicted/already-present | Deterministic tree for clean, bounded worker conflict resolution, empty provenance commit for already-present; all require final full-delta review. |
| Approval reuse | Exact doc-only design reused with justification; changed certified bytes/ruling/scope refuses reuse; old code verdict never admits integration of new delta. |
| Replay and cuts | Crash at every row in section 8, including each cross-store commit; one stable successor, byte-identical completed receipt, both links and one DISMISSED. |
| Concurrency | Equal/different IDs, Start/closure/integration/cancellation compete through actual owner fences; no duplicate writers or provider dispatch. |
| Prerequisites | Unsatisfied, missing and changed gates block allocation; DISMISSED does not satisfy DONE; incoming edges preserved and cycles refused. |
| Abandonment | Before/after reservation and admission, unknown effects and race with takeover; only settled pre-takeover retirement releases carry fence. |
| Observation and compatibility | Stopped-service reads do not mutate; failures/history visible; old retry, Start and receipts unchanged; unsupported versions fail closed. |
| Isolation and DB boundaries | I/O probes show Git/filesystem/other stores outside transactions; immutable input, no writable predecessor access, disjoint Jobs progress. |

Independent review must assess the CARRY-5/6 resolutions, the admission
takeover barrier, the Authority dismissal mechanics and schema step,
cross-owner fencing, CARRY-7 reuse meaning, dependency, child and dependent
preservation, the integrated-inputs gate and abandonment before the owner
selects implementation.
The implementation selection recorded in the retained checkpoint's drafted
DESIGN amendment is not carried by this delivery and remains an unresolved
owner decision to flag. Passing the audit above does not approve any of those
choices.
