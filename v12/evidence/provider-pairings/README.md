# Deterministic provider pairing qualification

The qualifying test is
`tests.tools.test_design_approval.ProviderPairings.test_two_unpinned_design_code_jobs_reverse_providers_and_keep_correction`.
It is collected by the existing `test_design_approval` entry in `PARALLEL_MODULES`
and belongs to `tools-pure`; no additional module registration is needed.

Two unpinned design-code Jobs use the same disposable project/pool. Each
subscription has an implementation lane and an independent review lane. Actual
manager selection produces Claude author / Codex Pushcoin reviewer for the first
Job and Codex Pushcoin author / Claude reviewer for the second. Both traverse
design, independent design review, authenticated fixture-owner approval, code and
independent code review. The first also traverses changes-requested, manager/store
restart, correction by the same assigned worker and accepted review.

The test observes ten distinct provider calls and ten published commands. Restart
and repeated manager sweeps add no calls, commands or launches. Each call is bound
to its scheduler allocation and matched attribution; Codex's host-validated
invocation digest and argv prefix equal the observed process call. The log retains
approval receipts, independent code verdicts, allocations, safe call vectors and
attribution records. Prompt bodies and credentials are not logged.

Engine observations and provider processes are deterministic simulations. Stores,
creation, project registration, scheduling, worker protocol, Git workspaces,
approval, checkpoint, attribution and review owners are real product code. This
is no claim of live authentication, container enforcement or backend model
participation; Codex retains its configured-model/unknown-participation basis.
No live pool was changed.

## Verification

- Prepared environment: `TMPDIR=/scratch BATON_V12_VENV=/scratch/venv just setup`.
- From `v12`: `just test-one tests.tools.test_sticky_worker_assignment tests.tools.test_design_approval`.
  Collected 23, executed 23, passed 23; failures/errors/skips/unrun 0; 61.558 seconds.
- Focused registry and group-partition checks: 11 passed in 0.126 seconds
  (`registry.log`).
- `git diff --check` passed.

`test-one` does not use the parallel accounting runner. The JSON ledger explicitly
records a separate reconciliation of unittest collection against verbose test
starts and the successful unittest result. `header.json` records the command and
environment. The source snapshots agree byte-for-byte; they were taken before
these evidence files were copied into the candidate and bind the tested source
and declared consumed inputs. Evidence packaging is not a source-code change.

The original design-approval fixture refused eight tests before dispatch because
it omitted mandatory project selection (baseline: 22 tests, 8 errors, 8.252s).
This was a coverage gap, fixed by registering/selecting a real disposable project,
without bypassing admission. Fixture-development failures also exposed missing
simulated engine image observations and the difference between Claude contributor
and Codex invocation evidence. The final run reaches every requested phase with
no remaining pre-dispatch refusal or coverage gap. Existing assertions were not
removed or weakened. The shared setup was extracted to avoid inheriting and
collecting the existing design-approval tests twice.
