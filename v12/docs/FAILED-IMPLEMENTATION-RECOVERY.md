# Same-Job recovery of a verification-failed implementation

Status: proposed design for independent review and owner approval, 2026-12-03.
This delivery changes documentation only. It does not approve this design, change
DESIGN, repair a live instance or claim that recovery is implemented. Implementation
must follow the approved revision and any owner amendments. The next milestone is
one same-Job implementation attempt starting from an exactly retained failed producer.

## Problem and evidence boundary

The supplied a73 report describes a second attempt moving the private checkout
from `d845b105` to `17cf0d1d`, failing verification and releasing its worker. A
pending owner Start then refuses current-checkpoint validation. The supplied
nine-worker shape has reviewed design `48abfea2` and failed code `0874dee2`.
These abbreviated identities describe fixture shapes, not verified local objects
or live-instance observations. Tests must generate real full commit identities;
operator recovery must resolve full identities through retained producer evidence.

The required distinction is between the last published/reviewed checkpoint and
later, unverified implementation bytes. Restoring the old checkpoint loses useful
work. Pointing its verdict at the new head falsely transfers review. Neither is
an acceptable recovery.

Source inspection establishes these relevant current paths (all paths below are
relative to `v12/python/`):

| Owner and symbol | Existing behavior and consequence |
| --- | --- |
| `tools/owner_phase_start.py::_start` | Replays the operation/intent before new selection, holds instance ownership, settles prior reservations, then prepares custody and routes Authority before admitting episodes. |
| `src/baton_v12/job_manager/owner_phase_start.py::request`, `pending`, `admit` | Journals intent before cross-store effects; unresolved intent blocks another Start; admission creates new implementation/review episodes without copying old results. |
| `src/baton_v12/worker_manager/owner_phase_start.py::prepare` | A writing-line recovery can freeze an unreleased writer. Otherwise it validates the current checkpoint against the checkout. It has no distinct retained-failed-input path for a released producer whose HEAD advanced beyond that checkpoint. |
| `src/baton_v12/worker_manager/review_cycles.py::grant_writer` | A correction writer also validates the current checkpoint against current checkout bytes. Fixing only Start preflight would leave this second refusal. |
| `src/baton_v12/worker_manager/review_cycles.py::release_writer` | Releases an unable/cancelled producer without publishing a checkpoint or changing the current checkpoint; returns the line to `correction-ready` when a prior checkpoint exists. This preserves history but does not establish the advanced head as an eligible correction input. |
| `src/baton_v12/job_manager/failure_analysis.py::_declared` | Requires owned `verification-failed` facts, attempted verification, nonzero status and consistent candidate/test evidence; unknown or provider failure is not this trigger. Reuse the evidence owners, not a prose classification. |
| `src/baton_v12/job_manager/design_approval.py` | Owns approved design, continuation, epoch and ruling bindings. Recovery must preserve these and retain the code role. |
| `src/baton_v12/job_manager/job_integration.py::_phase_identity` | Pending Starts exclude integration and, through closure's identity read, ordinary closure. A refusal answer does not itself resolve an intent. |

This is a source-derived explanation consistent with the reported incident, not a
completed dynamic reproduction. No test or live recovery is claimed by this draft.

## Owner control map

Status is multi-axis: projected phase state, design approval, runtime, allocation,
manual control, pending operations and final dispositions. A headline alone is
insufficient. The following covers `documents.STAGE_STATES` and the additional
owner-visible gates. All actions require authenticated installed-owner authority.
`start-phase --request-id` is ordinary owner Start; the older MANUAL research
container command without that option is a different contract.

| Current state or overlay | Existing owner path and limits |
| --- | --- |
| `blocked`, `queued` | `take-manual-control` fences future automatic admissions. Resolve the actual prerequisite through its supported owner path. Start requires reconciled episodes and all ordinary gates; it is not a dependency override. Close after takeover only when no execution or pending intent remains. |
| `offered`, `claimed`, `starting`, `waiting` | Takeover reports admissions already in flight and lets those exact attempts finish. Inspect runtime/launch facts; Start cannot replace uncertain or active execution. Cancellation is a separate selected action, followed by positive settlement; cancelled Jobs cannot be restarted by Start. |
| `running`, `reviewing`, `integrating` | Takeover does not kill writers. Wait for the current execution or explicitly cancel it. New directed work requires writer cessation and eligible Start. Integration already admitted or completed must be accounted for, never raced by a replacement. |
| `answering` | Reconcile ending and cleanup. For an exited/absent exact runtime with an outstanding reservation, use `settle-attempt`; preserve sealed evidence and return the token before release. Missing report does not manufacture a verdict. Then Start the eligible phase. |
| `changes-requested` | Automatic correction may proceed under existing policy. To direct it, take manual control, allow in-flight work to settle, then Start implementation with instructions. Preserve the rejected verdict and review the new bytes afresh. |
| `completed`, unintegrated | May Start an eligible implementation or independent review again; old outcome becomes history. Integration needs the current accepted candidate. Alternatively take manual control and close with a comment, or use the applicable final integration disposition. |
| `exceptional` / FAILED | Diagnose actual fault, attempt and retained output. Settle any stopped reservation first. Existing Start covers eligible ended/missing-report or publication cases; the failed producer after an older checkpoint is the gap selected here. Provider, attribution and custody holds remain holds. |
| Awaiting clarification/finding, or an answered handoff | `thread answer` binds request, phase and checkpoint and resumes the native continuation when eligible. A note is discussion only. Start is not a substitute for answering an unresolved obligation or approving scope. |
| Awaiting design approval | Write the approval document with `run approval R` and approve exactly it with `run approve R --document FILE` (the exact reviewed design/current epoch). Manual control does not grant code approval. Recovery of failed code retains the approved design and its implementation assignment. |
| Pending/refused Start | Retry identical operation and operands. A queued request, refusal answer, durable intent and committed Start are distinct. A pending intent excludes other Starts, integration and closure. The recovery below resolves the selected failure on that same intent. No supported general Start withdrawal was found. |
| Stopped runtime / unsettled allocation | `settle-attempt --phase … --attempt … --request-id …` owns settlement of that exact execution. Unknown cessation, unsettled create/start, conflicting mounts or `recovery-required` allocations refuse and retain the hold. Worker release alone is insufficient. |
| Expired, cancelled, fenced, provider-ineligible | Read the concrete gate; settlement can finish runtime obligations but cannot remove eligibility holds or extend clocks. Start refuses. Reasoned closure requires takeover and settled execution, and still cannot bypass a pending Start. |
| MANUAL ordinary Job | Later attempts require deliberate Start; already admitted attempts may finish. Directed coder work is `start-phase --phase implementation --request-id … --body …`, with optional bounded evidence. There is no implicit scheduling from thread notes. |
| MANUAL research container | `add-phase`, `start-phase`, `finish-phase` and `close-job` retain their existing research-only semantics. It is not an ordinary coding Job conversion. Closure preserves never-selected phases as unrun. |
| Owner CLOSED | Read evidence, archive/restore visibility as supported; Start cannot reopen it. Closure records reason separately from failure/success and is not acceptance. |
| Integrated/DONE or declined integration | Final disposition is immutable. Start cannot undo it. Archive/restore changes visibility only. New work requires a separately authorized Job. |

`take-manual-control` is a scheduling fence, not a stop, settlement, approval or
closure. `close-job --request-id … --comment …` requires prior takeover and settled
execution. A pending intent with no possible eligible retry currently has no
complete owner escape path; this is a real remaining control gap, not permission
to delete journal rows or pretend closure is available from every state.

## Proposed recovery contract

Use the existing owner `start-phase --phase implementation --request-id ID` action.
No automatic retry and no new Job is selected. With no explicit candidate, resolve
only the unique latest failed implementation in the intent's pinned `prior`
episodes. Never scan for whichever Git head happens to work. An existing candidate
and correction operand keeps its existing meaning and must match the same owned
producer; this design adds no permissive alternate candidate document shape.

For a previously refused intent, retain the exact original owner, operands, body,
prior episodes and reserved successor attempt. Add a separately journalled recovery
binding under that Start operation. Do not edit its old intent or refusal answer.
A retry without a body remains valid: the new binding records the explicit reason
`resume-verification-failed-producer`, original failure evidence and selected heads;
any original owner instruction remains unchanged. A new deliberate selection should
also carry a concise human explanation in `--body`.

The recovery binding must contain:

- Authority, Job, Work, stage, line/resource identity, Start operation and exact
  successor attempt; original producer attempt, assignment generation and writer.
- Original declared base; historical checkpoint ID, head and tree; retained failed
  head, tree and content/transport evidence digest; immutable retention locator.
- Failure declaration, actual verification command/context/status references,
  original producer attribution and its evidence basis, and settlement evidence.
- Approved design/continuation identity when applicable; reason and authenticated
  selecting owner. It is labelled implementation input, with no verification pass,
  review verdict or integration eligibility.

Required custody before any new writer:

1. Establish the original attempt's positive cessation, settled launch and cleanup,
   returned token and released reservation through their owners. Exclude active
   attachments, later/conflicting writers, custody writers and writable mounts.
   Preserve the original termination observation. Do not require new helper
   containers or output validation merely to release already-ended execution.
2. Resolve the retained original through attempt-owned evidence. Require a known
   verification failure whose candidate, command/context, result and attribution
   agree. Resolve the full head/tree and base; validate line object identity and
   the producer's based checkpoint. Require the historical checkpoint objects and
   failed producer objects to be present and readable.
3. Through the Git profile, prove the clean current checkout/index/tree equals that
   exact retained failed head, including absence of untracked/ignored output that
   could affect the new worker under the profile. Validate ancestry and scope.
   An unrelated commit descending from the same base is still foreign. A matching
   short hash, path, Git author or current HEAD alone is not custody evidence.
4. Preserve both heads and necessary object graphs under the source owner's durable
   retention before writable reuse. Bind retention to the recovery receipt; verify
   resolvability across restart. Merely leaving an unreachable commit in a mutable
   checkout, writing a digest, or hoping garbage collection never runs is insufficient.
   No reset, force checkout or imported replacement bytes are selected.
   Owner D-n / Work 01O clarification (2026-12-09) selects removal of ignored
   regular `__pycache__/*.pyc` files inside the Git checkpoint adapter during
   writer-excluded recovery. Exact sealed exchange paths remain digest-checked
   and preserved; their directory prefixes do not exempt unsealed files.
   Unknown ignored paths refuse by name before any bytecode removal. Interrupted
   removal and an existing refused Start replay under the original operation ID.
   This supersedes the earlier blanket exclusion of cleanup only for these
   regenerable files; tracked content, unknown output and retained evidence stay
   protected.
5. Under the existing exclusive instance/resource ownership, measure outside DB
   transactions, then conditionally commit the typed recovery input and invalidate
   current integration eligibility. Recheck line, writer generation, historical
   checkpoint and pending operation inside the owner's transaction. Refuse drift.

Keep `current_checkpoint_id` as historical publication provenance until ordinary
publication creates a new checkpoint. Introduce a separate typed recovery-input
binding consumed by writer admission; do not freeze failed bytes as a review-ready
checkpoint to satisfy an existing validator. The new writer is based on the
historical checkpoint plus the exact recovered input. Its admission validates the
recovered head through that binding, while normal correction admission keeps its
current-checkpoint validation. No general skip-validation option is allowed.

Every consumer must distinguish historical checkpoint from current eligibility:
review attachment, integration, design selection, status and writer admission.
While recovery is pending, admitted or producing an unverified result, neither the
old accepted design nor any old code verdict authorizes review/integration of the
failed bytes. A direct Start of review must refuse this input. The corrected
producer must pass ordinary publication, verification and attribution gates before
its exact new checkpoint reaches independent review. Only that new verdict can
make the new candidate eligible for owner integration. Original failure, design
approval and all historical verdicts remain attributable and unchanged.

For design-code Jobs, retain the already approved design and code assignment; do
not rerun design, reset its approval epoch or reuse its design verdict as code
review. Revalidate the applicable approval/continuation and current owner rulings
through their owner. If a material scope/design change is required, hold for the
normal approval process. Recovery does not infer new authority from old approval.

## Intent, restart and race protocol

Keep the existing sequence of owner intent, custody preparation, Authority route
and episode admission. Each additional recovery effect needs a stable derived
operation ID and exact replay. No filesystem or engine I/O occurs in a DB
transaction. The instance guard serializes composed work, and conditional owner
transactions fence stale snapshots; no cross-store transaction is invented.

| Interruption or race | Required outcome |
| --- | --- |
| Request queued; caller loses reply | Repeating the same operation/operands returns pending or the same final receipt. No second selection. |
| Existing intent refused on checkpoint validation | Retry resolves only its pinned failed producer, writes the separate recovery binding once, then resumes the original operation. Prior refusal remains history. |
| Retention/preparation completes before response | Reconcile the same retained objects and receipt; never select a different HEAD or repeat a destructive effect. Unknown partial custody stays held. |
| Custody commits before Authority routing | Intent still fences scheduling/integration. Replay completes exact routing, then admission. |
| Authority route commits before Job admission | Use the persisted assignment expectation and Authority operation result; never capture the newly changed generation as a new request. |
| Admission commits before response/dispatch | Return original receipt. One new implementation episode/attempt can launch; one downstream review episode is queued, not a second implementation execution. |
| Two equal retries | Same receipt, binding and attempt, with one actual writer/launch. |
| Different Start IDs, changed operands, changed head or another producer | Conflict/refusal without a second writer or reinterpretation of the first intent. |
| Start versus ordinary sweep, publication/verification successor, review or integration | At most one admission wins. Pending Start and custody exclusion prevent stale acceptance or another recovery successor. Already admitted incompatible work makes Start refuse. |
| Closure/cancellation/deadline wins before admission | No new launch. Preserve pending recovery and precise refusal; recovery does not clear the control gate. Completed Start replay still reports its original receipt. |

Recheck closure, cancellation, deadline and final integration disposition before
new preparation effects and again at admission, including the intent-replay path.
Retain original Job/stage clocks, automatic correction counters, provider identity
requirements and worker continuity. A runtime replacement is a new attempt, never
reattachment to the failed producer.

## Implementation boundaries and related work

The bounded patch belongs in Start composition, development-line custody and
writer admission, with failure evidence read through its existing owner and
eligibility/status readers updated where they consume the new binding. Likely
paths are the Start modules above, `review_cycles.py`, their closed schemas and
source profile, and affected review/dispatch readers. Exact schema additions must
be versioned with old-store read/replay compatibility; old records must not acquire
new eligibility by default. Keep the patch out of generic orchestration refactors.

Related work remains distinct:

- General pending-Start withdrawal/supersession and reasoned closure when exact
  retry can never succeed. It needs an owner-authenticated, journalled disposition
  that accounts for partial custody/Authority effects and never revives scheduling
  accidentally. This draft identifies the gap; it does not silently invent that CLI.
- REC-8 verification/review-only successors and REC-9 provider-free publication
  successors. They preserve the producer without another coding turn; this design
  explicitly selects new implementation on the original Job. Their approvals must
  not race into a conflicting successor.
- Standalone settlement, provider-wide quarantine/release, missing or dirty output,
  arbitrary exceptional endings and unavailable retention. They are not repaired
  by relaxing failed-producer identity. Existing safe paths remain available;
  unresolved evidence receives a precise held/refused result.
- Carry to a newer upstream base is separate owner-selected work. This recovery
  retains the original base and accepted task. No live repair, deployment, budget
  extension, automatic integration or protected-main mutation is included.

After owner approval, reflect any approved normative extension in DESIGN before
dependent implementation. In particular record the distinction between recovered
implementation input and published review checkpoint; existing ART-4/7/8/9,
REV-1/2/3, SCH-2n and owner Start requirements remain binding.

## Operator procedure

These commands use the installed absolute stack executable and instance selector
from the deployment, represented below by `$stack` and `$instance`. Use the real
Job UUID and declared phase. Never use abbreviated incident labels as operands.

```sh
stack=/absolute/instance/distro/baton-v12-stack
instance=/absolute/instance/instance.json
```

`$job` is the failed Run (its full UUID) and `$work` the Job (J) that owns it.

1. Read `"$stack" status --instance "$instance" --json` and the Job main thread
   with `"$stack" run thread read "$job" --instance "$instance"`. Record
   current episodes, heads, failed verification, allocation/token/runtime facts,
   pending Start operation and original operands. Confirm the approved runtime
   contains this recovery implementation; the current code does not yet do so.
2. If automatic continuation must be fenced, run:

   ```sh
   "$stack" job take-manual-control "$work" --run "$job" --instance "$instance" --request-id "$takeover"
   ```

   Read the receipt's in-flight attempts. Let them settle. For an exact stopped
   attempt still holding a reservation, use:

   ```sh
   "$stack" run settle-attempt "$job" --instance "$instance" --phase implementation --attempt "$failed_attempt" --request-id "$settlement"
   ```

   Read back positive settlement; do not turn uncertainty into a stop claim.
3. If Start is pending, repeat its original command exactly, including any body,
   candidate and evidence references. Do not substitute a new operation ID. With
   no pending Start, deliberately select:

   ```sh
   "$stack" run start-phase "$job" --instance "$instance" --phase implementation --request-id "$start" --body 'Resume the exact retained verification-failed producer; preserve the reviewed checkpoint and failure evidence, correct the failure and verify.'
   ```

4. Read the receipt/status: same Job and Work, original failed producer and both
   full heads, explicit recovery reason, one fresh implementation attempt, pending
   independent review and no integration eligibility. Retry exact operands after
   a lost response. Under manual control, explicitly select the later review when
   eligible; automatic mode follows ordinary native review scheduling.
5. On foreign/ambiguous bytes, dirty output, missing attribution, expired authority
   or unsafe writers, preserve evidence and report the named refusal. Do not reset
   the line, edit stores or copy a verdict. For deliberate abandonment with no
   unresolved intent and settled execution, take manual control and use
   `close-job --instance "$instance" --job "$job" --request-id "$closure" --comment '…'`.
   If a pending intent blocks closure, report the general withdrawal gap above.

## Focused verification and delivery evidence

Planned affected groups: `tools-pure` for real owner CLI composition,
`manager-pure` for line custody/writer admission, and `job_manager` for intent,
eligibility and approved-design interactions. No test files or expectations change
in this design milestone. Follow [TESTING.md](../python/TESTING.md) with the prepared
interpreter and supported `just test-one`/`just test-group` recipes. Use disposable
independent repositories and deterministic provider/engine simulations at their
normal boundaries; no live models or Docker runs are selected here.

Extend `tests.tools.test_owner_phase_start` and focused owner modules without
importing another module's TestCase into discovery. Prove these outcomes through
`tools.stack_command.main(['manager', ...])`, actual stores, scheduler, worker
adapter, Git and verification, not a mocked successful custody return:

- **a73 shape:** publish/review checkpoint A, Start a second producer that commits B,
  really fails the declared verifier, settles/releases, then retain the old-code
  Start intent/refusal. Upgrade/reopen stores and repeat the exact owner CLI request.
  The new worker starts at B, not A. Both retained heads and historical verdict
  survive subsequent correction to C and restart.
- **Nine-worker shape:** retain accepted design D and owner approval, fail code at
  F, recover code on the same Job. Assert D's approval/verdict is unchanged, the
  worker receives code scope and approved design, and F has no inherited review.
  Pool fixture assertions must check exact principal/worker attribution; nine
  available workers alone is not proof of nine concurrent executions.
- **Eligibility:** direct review Start, review attachment and integration attempts
  before corrected verification refuse; stale accepted checkpoint/design verdict
  cannot pass. Corrected C must acquire its own independent verdict. Recovery
  that fails again stays failed with both original and new evidence visible.
- **Custody negatives:** foreign Job/Work/attempt/line, wrong generation/base/head,
  substituted roots, missing objects, dirty/untracked bytes, conflicting candidate
  and verifier metadata, missing/invalid attribution, later writer, active review,
  uncertain runtime, unreturned token and conflicting mounts all refuse before
  new writer admission. Assert no new launch and no false acceptance, not merely
  a nonzero CLI result.
- **Replay and restart:** lose replies after intent, custody retention/preparation,
  Authority route, admission and launch. Reopen owners between steps. Equal retries
  converge on one successor implementation attempt and one actual launch. Changed
  operands refuse; committed replay remains readable after later state changes.
- **Races:** synchronized equal/different Start callers; scheduler admission;
  publication and verification recovery successors; review/integration; closure
  and cancellation; drift between measurement and commit. Assert the winning
  owner operation, losing refusal, exact head retention and absence of duplicate
  writers/effects. Include the expired pending-intent path.
- **Compatibility:** ordinary first implementation, normal reviewed correction,
  re-review, missing-report restart, MANUAL research, manual takeover, closure and
  supported old-store upgrade/replay retain their existing contracts.

Implementation evidence must retain the selected command, measured duration,
collected/executed/passed/failure/skip/unrun accounting, log, ledger and source
identity/header together. Keep large transient data outside the candidate; retain
concise evidence references and failure reasons in the delivery. Distinguish
source inspection, simulated behavioral proof and unperformed live validation.

Design delivery validation: check the required document is nonempty and review
its diff/links. Runtime acceptance above remains future work after independent
design review and owner approval; existence of this document proves none of it.
