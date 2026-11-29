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


## Ended-attempt repair — 2026-11-29

Conclusion: implementation complete for independent review, with filesystem edits
left uncommitted. Source base: `949a4b0d1aab177b26040e58b7be9b574237be46`.
This section is the current repair account; the preceding section describes the
retained earlier feature and its historical evidence locations.

The installed generic Start entry point now routes an ended reservation through
its original worker composition and the shared custody/lifecycle owners. Exact
runtime absence, returned launch token, completed launch submission, custody
writer exclusion and foreign writable-mount exclusion precede retained cleanup
and the exact scheduler release. A `recovery-required` allocation refuses before
settlement. This does not change provider admission, credentials, attribution,
context, cancellation or Job-control policy.

The review regression simulates Job `fdc759f8-07a0-4609-84b7-c60bc13bfb22`:
answered exchange, removed runtime, returned token, reserved allocation and no
verdict. It now starts a new reviewer on the same Job/Work and candidate, without
another implementation. Its real review-report consumption produces the new
verdict. Optional instruction/evidence delivery, immutable old outcome, artifact
bytes, distinct requests and exact replay are checked. A simulated crash after
custody commit and before allocation release resumes without a second release.
Implementation uses the same settlement, retains its Git head through the
existing recovered-checkpoint owner, and dispatches and completes a fresh attempt.
Separate cases prove uncertain writer inventory and a held allocation refuse,
and a different Job's reserved allocation remains byte-for-byte unchanged.
The expiry fixture now keeps its clock at the advanced time; moving it backwards
would correctly fail the unchanged Job timing guard.

Final supported command, from `v12/`, with `TMPDIR=/scratch` and
`BATON_V12_VENV=/scratch/venv` (prepared by `just setup`):

```sh
just test-one tests.tools.test_owner_phase_start tests.tools.test_provider_selection.CodexToClaude.test_cancellation_of_frozen_authentication_failure
```

The required module contributes 23 tests; the existing cancellation regression
adds one. **24 collected, 24 executed, 24 passed; zero failures, errors, skips,
uncollected or unaccounted IDs.** Unittest duration: 427.210 seconds; measured
command duration: 427.459 seconds. The selected timeout was 900 seconds with a
30-second termination allowance. No timeout occurred. All fixtures are disposable;
engine and provider I/O are simulations. No full suite, live model, Docker daemon,
installation, deployment or field Job execution was selected.

Retained [log](evidence/owner-phase-restart/focused.log),
[ledger](evidence/owner-phase-restart/focused.summary.json),
[collection/header](evidence/owner-phase-restart/focused.header.json),
[source before](evidence/owner-phase-restart/focused.source.json) and
[source after](evidence/owner-phase-restart/focused.source-after.json) identify
this verification. Source identities match. The auxiliary ledger compares
independently collected IDs with verbose unittest output; `test-one` itself does
not provide the group runner's registry accounting. Python's full-ID output was
normalized when generating that ledger. Evidence files and this report were
added after verification; the tested implementation and test bytes are unchanged.
Affected owners span `manager-pure`, `job_manager` and `tools-pure`; the selected
connected tests belong to `tools-pure`. No new test module or registry is needed.

Development verification is not additional acceptance coverage. Initial diagnosis
reproduced the prior writer-safety refusal (20 tests, one error, 412.231 seconds;
the source was being edited during that exploratory process). Subsequent focused
failures exposed the advanced fixture clock, missing composition forwarding,
incorrect result-root key and an unstarted review episode lookup. The retained
`restart-focused.log` records the last lookup failure (44.590 seconds).
`restart-expanded.log` passed three cases in 87.440 seconds;
`restart-hardened.log` passed three in 70.914 seconds; `unrelated.log` passed one
in 21.566 seconds. `interim-interrupted.log` is an intentionally interrupted run
before the final sealed-output/read-only correction and durable-record checks;
it is not a passed run. Earlier failed focused commands measured 25.304, 25.193
and 43.115 seconds. Setup and the interrupted command's elapsed durations were
not captured; no total runtime bound is inferred from them.

### Pending cancellation candidate

The supplied `pending-cancellation.patch` is the unaccepted `24ea41c0` to
`40f20ca51df5876b6fa6def453ca24e5c93ef5cf` delta. It extends cancellation retirement
of a frozen `unable` implementation to preserve a retained proposal, adding
proposal-envelope/bundle correspondence and destroyed-runtime writer proofs.
This repair does not import it or alter those cancellation paths. Start is a
new owner-selected attempt, whereas cancellation ends work without publication
or another attempt. Both rely on retained custody and writer exclusion; neither
may infer success or provider eligibility from reservation release. The pending
patch passes `git apply --check` against this candidate, but a combined semantic
run was not performed. Its separate review/acceptance remains necessary.

### Separate gap: provider-wide owner quarantine

No durable provider-wide quarantine independent of attempt reservations was found
in the current admission/capacity owners. This repair preserves existing
`recovery-required` reservations and provider admission gates; it does not claim
that those supply a provider-wide owner hold. A durable quarantine with explicit
owner release and admission enforcement is separate work outside this repair.

Unresolved writer evidence remains an explicit refusal with reservation intact.
An unreadable or dirty retained implementation line also remains a consumption
blocker; this repair neither resets it nor discards its evidence. Independent
review should assess the exact candidate and the supported-entrypoint cases above.
