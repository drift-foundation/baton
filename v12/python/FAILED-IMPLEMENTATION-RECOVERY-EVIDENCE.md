# Same-Job implementation recovery — partial implementation checkpoint

2026-12-03. Native implementation of approved design
`cb715f3ad506c7ce3174452f953fecca7c523b03`. **Incomplete; reviewer finding
pending.** No live provider, Docker, deployment, protected repository mutation,
withdrawal or closure extension was performed.

## Retained implementation

DESIGN was updated before implementation. The new versioned
`review-line.implementation-input/1` journal record preserves the original Start
intent and historical checkpoint rather than publishing failed bytes. Start and
writer admission validate exact sealed producer evidence, attribution, released
allocation, runtime/token/cleanup, line identity, original base, transport,
approved code scope and retained Git refs. Review and integration are excluded
until a new publication. Receipts expose both heads and the implementation-only
reason. No database format/table change or new runtime migration was added.

Source-owned refs retain the failed graph separately from the historical
checkpoint. The only ignored files permitted are exact protocol outputs measured
against their original completion manifest and sealed custody; their digests are
rechecked at admission. Arbitrary ignored or untracked files are not admitted.

Changed fixture expectations explicitly bind the historical one-hour profile's
provider limit instead of inheriting the newer two-hour default. This affects
`tests/tools/test_native_handoffs.py`, the second-Job fixture in
`tests/tools/test_owner_phase_start.py`, and
`tests/job_manager/test_retained_failure_analysis.py`. Product control limits and
failure expectations were not weakened.

## Verification

Affected logical groups: `tools-pure`, `manager-pure`, `job_manager`. Tests use
simulated provider/engine boundaries with real stores, worker adapter, Git and
verification subprocesses. No claim of nine concurrent executions: the design
fixture has nine distinct configured principals and checks the actual allocated
implementation/review principals.

From `v12/`, with `TMPDIR=/scratch`, `BATON_V12_VENV=/scratch/venv`,
`PYTHONPYCACHEPREFIX=/scratch/pycache`, umask 022:

```
just setup
just test-one tests.tools.test_owner_phase_start
```

Result: **41 collected, 41 executed, 41 passed; zero failures, errors, skips or
unrun IDs; 73.785 seconds**. Collection used the prepared interpreter's unittest
loader; started IDs came from the supported recipe's verbose log, matched exactly
against collection, and all passed. This is a separately retained ledger for
`test-one`, not a claim that this recipe supplies the group runner's accounting.

External evidence, intentionally outside the product diff:

- `/scratch/owner-start-final.log`
- `/scratch/recovery-header.json`
- `/scratch/recovery-ledger.json`
- `/scratch/recovery-source.json`
- `/scratch/recovery-source-after.json`

Before/after source identities matched; content digest
`0c816fd52e879ce9c5db3f0f302b0e024131e451f424410ec9d7b089060e77c8`.
This checkpoint document and the handoff request were written after that run;
no tested code changed afterward.

The 41-test module covers the a73-shaped refused-Start replay, both heads through
correction and independent review, the nine-worker design/code case, several
foreign/dirty/token custody negatives, interruption after retention/preparation/
routing/admission, equal/different concurrent callers, failure again, expiry and
cancellation before retention, and existing Start/settlement compatibility.
It does **not** complete the approved design's entire matrix.

A broader focused invocation selected:

```
just test-one tests.manager.test_checkpoint_profiles tests.manager.test_review_cycles tests.job_manager.test_retained_recovery_admission tests.tools.test_native_handoffs tests.tools.test_design_approval
```

It ran 307 tests in 76.767 seconds and failed with 73 errors at the historical
fixture/control-default mismatch; log `/scratch/recovery-related.log`. After
making the fixture's one-hour selection explicit, the follow-up selected
`tests.tools.test_owner_phase_start.OwnerPhaseStart.test_failed_input_equal_and_different_contenders_never_duplicate_admission`
and `tests.job_manager.test_retained_recovery_admission`: 75 tests ran in 8.642
seconds, with 40 failure events and 3 errors. Log
`/scratch/recovery-followup.log`. These are failed development runs, not accounted
acceptance evidence; multiple subtest failure events need not denote distinct
failed test IDs.

## Finding requiring classification

`job_manager/retained_recovery.py::_composed` deliberately omits execution limits
because its comment assumes defaults equal the frozen 3,600-second
`stage1-verification-review/1` control. `execution_limits.py` now selects default
generation 2 with a 7,200-second provider turn. Consequently real successor
composition fails in `documents.owned_submission` / `job_control.agreeing` before
successor admission. Examples include
`TheOwnerReadsTheItemAndTheApprovalAdmitsOneSuccessor.test_one_approval_admits_one_durable_review_only_successor`
and the `EveryCutBetweenTheOwnersResumes` tests (use the module command above to
reproduce the exact current IDs and trace).

This is separate from fixture defaults: even after explicitly selecting 3,600
seconds on the failed original Job, `_composed` builds a new successor with no
limits and the current default still refuses it. The same-Job recovery tests
pass, but proving the selected race against an actually admitted REC-8 successor
requires resolving this product defect. The approved design explicitly keeps
verification/review-only successors separate. Changing the composed submission
also needs a deliberate account of already pending historical submissions and
immutable journal signatures; a blanket new default is not a replay fix.

No workaround or product limit change was made. The request in
`handoff/request.json` asks the reviewer to classify this as a bounded prerequisite
in this implementation or separately owned work.

## Resume

After classification, resolve the competing-successor prerequisite without
rewriting old evidence, finish the remaining custody/race/format-preservation
matrix, recheck current-authority/scope drift through admission, review the full
diff, and run focused acceptance with fresh collection/log/ledger/source identity.
Keep the general withdrawal/closure and live rollout work separate. Last inbox
cursor checked: 0; no new entries or standing rulings were returned.
