# Owner attempt control

Owner ruling 2026-12-07, superseding the narrow 00K capture title ("design
episode settlement"): for **any selected Baton attempt in any declared phase
and on any provider**, the owner can take MANUAL control and stop or kill the
runtime, even mid-write. The pinned normative text is in
[DESIGN.md](../docs/DESIGN.md), section "Standalone owner settlement — owner
selection 2026-11-30". This document is the operator entry point.

## What the ruling guarantees

- **Stop does not depend on successful cleanup.** The owner may stop or kill
  the container directly through the engine while a provider turn is in
  flight. Nothing is fabricated for the interruption: a turn that never
  answered stays unanswered, retained evidence stays retained, and the
  outstanding cleanup obligation remains visible under owner control until
  settlement discharges it.
- **Already exited or removed runtimes proceed to settlement.** A quiescent
  (stopped) runtime is retired by `settle-attempt` itself; a destroyed runtime
  whose cleanup an abandonment (`settlement-remove`) already settled is not
  "revisited" — settlement binds the same committed terminal facts and
  releases the exact reservation.
- **The Job is not cancelled.** The original attempt identity, its episode,
  every other phase's history and the Job rows are preserved. Automatic
  continuation is fenced by `take-manual-control`; no successor attempt is
  minted implicitly.
- **Design roles settle through their actual allocation and worker.** A
  `design` stage runs on a design-role worker reserved in the implementation
  allocation lane, and a `design-review` stage on a review-role worker in the
  review lane. Settlement routes the stage kind through the scheduler's
  stage-lane table and holds the kind to the submitted stage's own declared
  kind; it never compares the kind raw against the lane. The 00K field shape —
  design episode 1 on `design-claude`, runtime destroyed, allocation stuck
  `reserved`, `settle-attempt` refusing "Start settlement differs from the
  exact allocation" and `settlement-preview` refusing the design worker's
  configured launch role — is the defect this corrects.
- **Foreign attempts refuse by name.** A settlement naming an attempt that
  does not belong to the selected Job and phase, or whose allocation does not
  match the exact stage and episode, refuses before any act. No other
  attempt is ever stopped, settled or released.
- **Exact retries are safe.** Repeating the same operands returns the
  committed receipt with no second engine effect; interrupted operations
  resume from their durable intent.
- **A stale `running` record is reconciled through the exact container.** An
  owner `docker stop`, `kill` or `rm` performed while the manager is down
  leaves the durable record saying `running`. `settle-attempt` asks the engine
  what the exact recorded container is now and reconciles the record itself —
  observation only, stopping nothing. A container the engine still reports
  running refuses (settlement is not a way to stop work); an engine that
  cannot describe the exact container holds with an actionable reason naming
  it and keeps the reservation. Once the engine answers, the same exact
  settlement operation retries and completes.
- **After settlement the owner retries or dismisses, in every served phase.**
  An implementation retry works on a dirty private line: the interrupted
  writer's tracked and untracked partial edits are retained as the line's own
  commit (author `Baton owner Start`, subject `Baton interruption: attempt …
  was stopped mid-write; …`) and the retry freezes that exact head — partial
  work is preserved, never discarded, and nothing restarts automatically. A
  design-review retry accepts a reviewer that ended before launch or one that
  launched and settled. The later same-Job retry ruling also serves `design`:
  it resumes the retained draft against its original brief, until owner approval.

## Operator flows

All commands use the installing owner's OS account and the canonical installed
selector; they work while the manager serves (requests queue to it) and
directly when it is stopped.

**Live runtime (mid-write).** Fence continuation first, then stop or kill the
exact container through the engine:

```sh
baton-v12-stack manager take-manual-control --instance I --job JOB --operation TAKE_ID
docker stop <runtime-id>     # or docker kill; the owner's own engine act
```

`settle-attempt` on a still-running runtime refuses with the failing check and
keeps the reservation; it is not a way to stop work.

**Stopped, killed or removed while the manager was down.** The record still
says `running`; run the same `settle-attempt` anyway. It checks the exact
container through the engine, reconciles the stale record and settles. If the
engine cannot answer, it holds with a reason naming the exact container and
keeps the reservation — bring the engine back and retry the identical
operation.

**Exited (stopped) runtime.** Settlement retires it and releases the exact
reservation:

```sh
baton-v12-stack manager settle-attempt --instance I --job JOB \
    --phase design --attempt ATTEMPT --operation SETTLE_ID
```

`--phase` is the declared template phase name, stage ID or an unambiguous kind — `implementation`,
`review`, `design` and `design-review` are all served, resolved through the
attempt's recorded allocation to the worker that actually ran it.

**Removed runtime.** A runtime that `settlement-remove` already destroyed (its
cleanup is terminal `retained`) proceeds straight to the same `settle-attempt`,
which binds the committed ending instead of refusing that an ending "is not
revisited".

**Engine lost the runtime (`uncertain`, allocation `recovery-required`).**
Settlement and Start refuse; settlement names the recovery. With the manager
stopped and the engine answering again:

```sh
baton-v12-stack manager settlement-preview --instance I --job JOB --attempt ATTEMPT
baton-v12-stack manager settlement-remove --instance I --job JOB --attempt ATTEMPT \
    --digest DIGEST --reason "engine lost the runtime"
```

The preview shows exactly what would be removed and why, and its digest; the
removal requires that digest and refuses a stale one. Then `settle-attempt` and
`start-phase` (or `cancel-job`) as for any ended attempt. A still-running or
unobservable container refuses by name.

**After settlement.** The owner can retry the Job with a deliberate
`manager start-phase` where that Start contract serves the phase
(implementation, review, design-review, design), or dismiss it: `take-manual-control`
followed by `close-job` with the owner's own comment (for 00K, a superseded
design). A dismissed phase's released worker is ordinary capacity — the next
eligible Job's matching stage claims it through ordinary scheduling.

- *Implementation*, including a line left dirty mid-write: the retry retains
  the partial edits as the line's own interruption commit and continues from
  that exact head. Nothing is reset or discarded.
- *Review*: ordinary retained-candidate retry (for example after a missing
  review report).
- *Design-review*: the retry re-reviews the same retained design, whether the
  failed reviewer ended before launch or was interrupted after it and settled.
- *Design*: resume the original brief and retained draft. An approved design
  stays final; a deliberate objective or base change uses derived Work.

## Verification

From the repository root:

```sh
sh v12/python/verify-owner-attempt-control.sh
```

Portable offline check on the ambient Python: real owner CLI, installed
selectors, Authority, Job/Control stores, Git checkpoints and dispatch, with
deterministic engine/provider simulations at their normal boundaries. It runs
the `tests.tools.test_owner_attempt_control.DesignSettlement` regression
(design and design-review settlement; live, exited and absent/removed runtime
cases; foreign-attempt refusal; idempotent settlement; superseded closure and
a second Job claiming `design-claude`), the
`tests.tools.test_owner_attempt_control.OwnerInterruption` ruling shapes
(stale `running` records reconciled through the exact container — exited,
removed and ambiguous/held; design-review retry after a settled launch
completing with a fresh reviewer; design retry with preserved attempt history), the
implementation retry on a dirty private line, the ordinary review retry, and
the accepted implementation and review standalone-settlement cases. It refuses
if any required case stops being collected.

Accounted result for the 2026-12-07 owner-interruption extension
(Python 3.13.5, jsonschema 4.19.2):

```
collected 12, executed 12, passed 12, optional skipped 0, required skipped 0,
failed 0, errors 0, fixture skips 0, fixture errors 0, duplicates 0, unaccounted 0
[accounting] 12 collected: 12 passed, 0 optional skips, 0 failures, 0 errors, 0 unaccounted -> OK
```

Measured duration ≈ 12 seconds. The module is registered in the parallel
execution registry and belongs to the `tools-pure` logical group; the change
also touches `manager-pure`'s owner-settlement surface (`worker_manager.intake`,
`worker_manager.owner_phase_start`, `checkpoint_profiles`) and the composed
deployment (`tools/stage_execution.py`, `tools/single_worker.py`,
`tools/owner_phase_start.py`).
