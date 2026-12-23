# Phase control and external decisions

The index reserves one character before the status: `M` means manual phase
control. A blank means automatic control or a Work without a Job. This is
independent of execution: an owner-started phase doing work reads `M PROGRESS`.
The index help explains the indicator. Parked Work remains `PARKED`.

`tools/job_observation.py:decision_actions` is the single external-action
classifier used by the index, Job detail and CLI. It consumes the shared
canonical status read. No store state, action verb or scheduling rule is added.
An outstanding request inside the configured review route is not an external
owner decision. Only a recorded escalation to the owner qualifies.

The detail lists pending actions and commands. Angle-bracket operands are
explicit substitutions, not executable shell syntax: use the installed instance,
choose the decision (approval command shown; replace `--approve` with `--deny` or
`--hold` as appropriate), and supply the inspected/approved evidence and a stable new
operation identity. Repeated argv/stage flags must contain every word in order.
Do not omit inspection or replay an old decision ID with changed operands.
Human inspection of an uncertain target has no generic mutation command: the
status command exposes the recorded next action and target/publication/attempt;
it does not authorize another CAS or claim to settle that uncertainty.

## Intervention inventory

The deciding location for **all** rows is
`tools/job_observation.py:decision_actions`; final status precedence is
`tools/job_observation.py:_job_headline`. The source column gives the canonical
read owner. Diagnostic text is displayed but never matched to classify a hold.

| Canonical condition | External action? | Source / action |
| --- | --- | --- |
| Closed `manual-control` gate, with no other closed gate, phase queued/blocked/awaiting-answer/answered and no pending Start | Yes | `projection.gates_of`; `run start-phase R --phase <phase>` |
| Open MANUAL Job, unselected queued/blocked phase, all dependencies open, budget unexpired | Yes | `manual_status._stage`; named phase `run start-phase R` |
| 00Z implementation waiting after reviewer reply, next owner Start required; review also manually held behind implementation | Yes, implementation only | Same gate rule; no Start is proposed for the dependent review |
| `owner_questions`: open, `kind=escalation`, nonempty destination | Yes | `main_thread.outstanding` reads only `native.hold` escalation records, retaining destination and checkpoint; `run thread answer R` names request, full phase and held checkpoint |
| Job 054: current `correction_hold` (allowance exhausted on a changes-requested verdict, or an implementation after changes-requested resubmitted the rejected commit/tree) | Yes | `correction_hold.current` via `projection._correction_hold`; `run start-phase R --phase implementation` (one more round), `run thread ruling R` (revise direction), `job cancel J` |
| Design proposal present, continuation not launched, receipt missing or epoch mismatched | Yes | `projection.status` / `design_approval.continuation`; `run approve R --document FILE` (the document `run approval R` wrote) |
| Work 030: current implementation/design attempt `exceptional` with a recorded preparation failure and no failed start (refused before its runtime started), no pending Start and no Job cancellation | Yes | `attempt_diagnostics` (`attempts.attempt_preparation_failure_of`); `preparation_refusal` names the recorded category/code/message; `run start-phase R --phase <phase> --body <answer>` (the same line retries from its last frozen checkpoint) or `job cancel J --reason <reason>` (the next manager pass settles the never-started attempt and discharges its gate) |
| Job 05B: queued phase whose `admission_impossible` read field is `DECISION` (frozen profile, independence, nominated provider, required provider diversity or answer destination empties the candidate set; the bound worker left the pool or was retired; every candidate is closed or retired; Job 02Y: the bound worker, or every candidate, is locked), no Job cancellation | Yes | `scheduler.admission_impossible` via `projection.status`; the recorded `fixes` with J/R substituted: `job cancel J` and a corrected new Job (`job create ... --review-profile <other provider> --schedule`, or `--provider-diversity preferred`), `pool add-worker`, `pool reopen-worker`, `pool unlock W` / `pool unlock --account A`, `run reassign-worker R` or `run withdraw-start R` as the filter allows |
| Positive stopped evidence on current attempt, with neither matching settlement nor recorded removal | Yes | `_attempts` / `_stop_word`; `run settle-attempt R` |
| Current integration target `blocked`, bound to exact integration attempt | Yes | `stage_execution.Integration.observe` reads `integration.queue.target_of`; `projection._stage_status` carries `integration_hold`. Includes managed publication effect unknown, custody/integrity and other target blocks. Recorded `detail.next_action` is the human instruction, never a text classifier. Inspect via status; no automatic retry |
| Failure owner item delivered, no recovery decision yet; latest recovery decision `held` | Yes | `projection._decision_records`, `failure_analysis.owner_item_of`, `main_thread._records` for the recovery decision kind in journal commit order; `recovery-item`, then `recovery-decide` |
| Latest publication owner decision `held` | Yes | `projection._decision_records`, `main_thread._records` for the publication decision kind in journal commit order; `publication-inspect`, then `publication-decide` |
| Model attribution missing/conflicting/invalid/faulted/incomplete/rerouted/unqualified-build | Yes, current nonterminal admitted attempt | `_owner_hold`, canonical `runtime.model_attribution_hold`; inspect and `settle-attempt` |
| Context label missing/mismatch; launched image refused/missing/invalid/mismatch | Yes, same condition | Same `_owner_hold` closed vocabulary; `settle-attempt` |
| DONE, owner closure, closed MANUAL Job, integrated receipt, declined integration | No new decision headline | Terminal outcomes win; classifier suppresses pending actions for these final dispositions |
| Recorded exceptional failure (not an integration target hold) | No DECISION headline | `_job_headline.failed`; FAILED stays visible even if recovery actions are listed in detail |
| Running/admitted phase that can progress independently of pending external actions | No DECISION headline | `_job_headline` moving predicate; PROGRESS/ADMITTED wins over waiting review/approval |
| Reviewer-addressed finding/clarification request, implementation awaiting-answer, review queued | No | No escalation hold; QUEUED/waiting route status, never inferred from open request alone |
| Owner answer recorded, continuation not delivered | No | `main_thread.outstanding`: answer-recorded; ANSWER RECORDED unless other independent pending action or progress takes priority |
| Continuation already delivered; historical escalation | No | `main_thread.outstanding` excludes continued holds |
| Matching current design approval, not yet launched | No | DESIGN APPROVED; automatic continuation owed |
| Design continuation launched | No | No approval action |
| Owner Start pending with serving manager | No | `owner_start_pending` / `owner-start-pending` gate; automatic processing owed |
| Manual phase with another closed dependency; selected MANUAL phase; expired MANUAL budget | No Start action | Only a phase held solely on manual selection qualifies; budget retains BUDGET EXHAUSTED |
| Work prerequisite gate, including unknown dependency, failed prerequisite or unopened stage dependency | No | `work_dependencies`, `projection.gates_of`; BLOCKED remains visible |
| Recovery/publication execution gate awaiting validated handoff | No by itself | `retained_recovery.execution_gate`, `publication_execution.execution_gate`; automatic custody/verification work, not an owner decision record |
| Recovery analysis owed/intended/dispatched/reported, no delivered owner item | No | `failure_analysis`; still inside the route |
| Recovery/publication approved or denied; earlier held decision superseded | No | Latest record per failure/attempt from the existing journal |
| Ordinary integration pending/unstarted/answered/completed; generic held observation without a canonical target block | No by itself | Integration observation is not evidence of an external decision; route/progress/block remains |
| Review report missing/empty/malformed/unable/attachment-missing/unclassified | No by itself | `held_review`; BLOCKED, unless separate external-action evidence exists |
| Unknown/unrecognized attribution hold; no current admitted attempt; terminal phase attribution history | No | `_owner_hold` closed vocabulary and current phase/attempt checks |
| Stop requested/pending/awaiting-offer-lapse/ordered/order-failed/ending-in-progress/held-unknown; cancelled before start | No settlement action | `_stop_word`; no positive stopped proof |
| Stopped attempt already settled or removed; old attempt stop | No settlement action | Matching current attempt and settlement/removal checks |
| Ordinary queued/offered/claimed/starting/waiting/running/reviewing/integrating/answering/changes-requested/completed/exceptional/awaiting-answer/answered/blocked | No solely from stage state | State alone never proves external intervention |
| Deferral text, diagnostics, free-text errors, unavailable/unknown evidence, archive flag, manual-control flag alone | No | Never matched for a decision; unknown stays unknown, archive affects visibility only |
| Cancellation in progress/completed | No solely from cancellation | Existing cancellation status and failure precedence retained; positive unsettled stop can independently require owner settlement |

Integration target holds use the existing exceptional scheduling fence. The display
distinguishes this from terminal failure using the bound block record. Earlier
start/preparation/refused-act or settled managed-failure evidence suppresses that
read field, so a real failure keeps FAILED. Scheduling states remain unchanged.

08W (D55): FAILED is only for a recorded failure, and its reason is always
shown (failing any other, each failed phase's own recorded reason). A current
attempt whose stage reads exceptional while its agent's exit is observed, its
exchange neither faulted nor lost, and no failure evidence is recorded (the
implementation -> review handoff window) reads UNKNOWN: "no failure is
recorded: this attempt's ending is not recorded yet". A correction HOLD is
DECISION with its three exits, the commands the hold record publishes.

Optional read fields follow the existing additive /9-/10 status convention
(`documents.py`, adjacent review-verdict/removal fields). The integration
observation accepts an optional display-only `target_hold`; runtime/state owners
never branch on that member. Older exports lacking enriched facts cannot invent
a missing owner command or escalation.

## Verification

`sh v12/python/verify-decision-status.sh` uses installed worker Python and
accounted deterministic fixtures, including canonical store reads, TUI index and
detail, CLI text, 00Z, 00W, reviewer wait, action operands, terminal outcomes and
alignment. It needs no live instance, provider, engine or network. Set
`BATON_DECISION_STATUS_SUMMARY` to retain the JSON ledger. Scratch goes to
`/scratch` when available. Prepared group coverage is `job_manager` and
`tools-pure`; existing test modules retain their registry memberships.

## Capacity waits and answered MANUAL requests (2026-12-11)

[WAIT-STATES.md](WAIT-STATES.md) documents WAITING, the capacity-only display
state, without changing scheduler QUEUED semantics. A current MANUAL yielded
request with a matching reviewer answer also publishes `owner_start_required`:
the previous attempt's permission is not permission for another invocation.
Pending Start and continued/escalated requests are excluded. The shared action
classifier consumes this fact alongside the existing gates. Both index surfaces
show Owner Start or a short outstanding deferral reason; detail retains the act,
message and command. Diagnostic messages still never classify external actions.
