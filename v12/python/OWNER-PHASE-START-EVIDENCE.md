# Owner Start implementation and review scope

Review the complete feature against product base
`c01db50bf1d66b21edaa0a2f780c9f0a6b45301d`, including the retained implementation
from original Job `c0e2872e-28ed-4abe-9288-25a4b35e729a` and this rerun correction.
The selected implementation base is `870794a7c6c015484b0d2a8761ecef90edca3689`.
The owner reports 11 focused tests passing at that base; that is historical host
evidence, not an independently repeated result for this candidate. Independent
native review is still required; this document is an implementation account.

The operator entry point is [OWNER-PHASE-START.md](OWNER-PHASE-START.md).
DESIGN's “Owner-directed Start phase” section pins the overriding-outcome ruling.
The correction allows immutable verdicts from successive attempts of the exact
same checkpoint, fences old verdict consumption at custody preparation, and
compares the current Job episodes inside the final owner-disposition transaction.
Start and final disposition contend in the existing Job journal. The current
verdict, integration eligibility and historical verdict are separate reads.
A negative review's exact runtime gate is discharged through the existing cleanup
owner after routing under the fence. No writer-cessation check is relaxed.

The CLI can queue a durable request for the sole serving manager, which performs
it between sweeps under its existing guard. Concurrent delivery and restart use
the original operation and receipt. The manager retains failed requests and
answers them without terminating service. Identical redelivery can retry a failed
request; changed operands cannot reuse its identity. Schema 19 stays readable;
Start atomically removes only the obsolete per-checkpoint verdict uniqueness
constraint when upgrading to schema 20. Old rows and operation receipts are copied
unchanged, and foreign-key consistency is checked before commit.

`tests.tools.test_owner_phase_start` remains registered once in `tools-pure`.
It exercises real CLI, installed-instance selectors, Authority and durable stores,
manager serving/dispatch, Git checkpoints, worker adapter, required verification,
review and owner integration decisions. Engine and provider responses are
**deterministic simulations at their normal boundaries**. No live field Job,
provider, engine, deployment or protected repository was operated on. The fixture
runtime manifest does not constitute a packaged-distribution build.

Added cases cover acceptance -> rejection -> acceptance on one exact checkpoint,
pending and unresolved re-review gates, historical verdict readability, conflicting
phases/writers, stale owner-decision races, immutable committed integration and
decline receipts, interrupted admission/replay, concurrent CLI delivery to a
serving manager, and a populated schema-19 upgrade. The ordinary fixture explicitly
selects implementation/review with owner integration; the inherited managed
integration phase would correctly acquire a conflicting claim after acceptance.
The original failed project-binding recovery case and the one-line instance
custody correction at 870794a7 are preserved. Required acceptance is not waived.

Affected logical groups: `tools-pure`, `job_manager`, `manager-pure` (the retained
feature also changes `authority`). Final focused commands use the prepared
interpreter and supported `just test-one`; no full-suite checkpoint is selected.
Raw logs, independently collected IDs, per-test accounting, interpreter/header
and before/after source identity are outside the candidate at:
`/run/baton/attempt-logs/native/start-rerun/`.
`required.log` and its ledger describe the final requested Start module run;
`regressions.log` and its ledger describe the focused final regression selection.
Files named `*development*` or `debug*` are interim runs, including failures from
corrected fixture shape, exact gate projection and participant-session wiring;
they are not final acceptance evidence. Counts and incomplete or baseline tests
must be read from their own ledger. No full-suite or live-coverage claim is made.
