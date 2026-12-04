> Current continuation status: implementation candidate for independent review;
> see the final 2026-12-04 entry below. Earlier incomplete statuses and failed
> evidence remain historical. Real Docker qualification is still outstanding.

# Private verifier implementation continuation

Status: incomplete implementation. The three classified baseline repairs are
applied. Complete affected focused selections still fail, exposing unavailable
qualification prerequisites, additional confirmed baseline failures, and
unresolved implementation regressions. Owner note 32585 now selects a safe-boundary
handoff and continuation on a newer base; no further baseline repair or broad run
is selected here. This is not
a release candidate, acceptance record, or a claim that the joined path works.
The approved design remains `VERIFIER-CONTAINER.md` at
195d4219ffc1f2f0e60e9a48cdb61498363ac594, on admitted source 339a02f8.

## Partial work retained

- `worker_manager/private_verifier.py`: new closed request/result contracts,
  manager result-consumption gate, initial journalled service and pending-output
  reader. Ports and their trust requirements are explicit; production storage
  and resource composition is not complete.
- Task `/4` and proposal `/4` begin a separate pending-verification path in the
  shared Claude/Codex producer, with paired operator task recognition. Historical
  task `/2` and `/3` and historical ordinary-test result shapes are unchanged.
- Ordinary ending refuses pending output without a configured manager verifier.
  Integration begins reading a separate manager result rather than manufacturing
  producer status zero. Deployment construction does not yet install that
  verifier. Reviewer verification and failure-analysis consumption remain owed.
- `tools/private_verifier_engine.py`: unqualified draft Docker API adapter,
  including durable exec identities and engine-observed child status. It is not
  wired into deployment. Lifecycle, lost-reply, cancellation, timeout and storage
  enforcement work remains; do not use it to execute a Job.
- A provider-free image overlay and trusted preparation/idle entrypoints are
  drafts. No image was built. Their toolchain, storage, offline preparation,
  source-driver and process security claims require implementation and testing.
- `verify-private-verifier.sh` exercises the actual new `consume` function with
  a matching completed result, mismatched request and missing command status.
  It runs Python on a source file, creates no temporary executable, needs no
  network or engine socket, and is explicitly simulated intake evidence.
- Six new tests in `tests/manager/test_private_verifier.py` belong to the parallel
  registry and manager-pure group. No existing assertion/expectation was changed.

## Earlier admission finding (classified by reviewer response 32526)

On the untouched approved head, `tests.job_manager.test_job_control.controlled`
constructs `documentation/1` submissions without explicit execution limits.
`job_control.PROFILES` freezes that profile at 3600 provider seconds, whereas
`execution_limits.CURRENT_GENERATION == 2` resolves an omitted provider limit to
7200. `documents._job` calls `job_control.agreeing` and refuses those submissions
before execution. This affects numerous selected job_manager cases, including
recovery and same-Job tests needed to assess preservation.

Confirmed baseline reproduction (one test, one setup error, no pass):

```sh
# Export the untouched approved tree OUTSIDE the checkout first.
mkdir -p /scratch/verifier-approved-baseline
git archive 195d4219ffc1f2f0e60e9a48cdb61498363ac594 | tar -x -C /scratch/verifier-approved-baseline
BATON_V12_VENV=/scratch/verifier-baseline-venv TMPDIR=/scratch/verifier-tmp PYTHONPYCACHEPREFIX=/scratch/verifier-pycache just --justfile /scratch/verifier-approved-baseline/v12/justfile setup
BATON_V12_VENV=/scratch/verifier-baseline-venv TMPDIR=/scratch/verifier-tmp PYTHONPYCACHEPREFIX=/scratch/verifier-pycache just --justfile /scratch/verifier-approved-baseline/v12/justfile test-one tests.job_manager.test_accepted_offer_retirement.AcceptedOfferRetirement.test_deadline_fence_settles_through_selected_pool_and_releases_capacity
```

Observed refusal: `control profile 'documentation/1' pins provider_turn_seconds
at 3600 seconds and this Job resolves provider_turn to 7200`.
The baseline test body reported 0.108 seconds; full baseline command wall time
was approximately 0.658 seconds. Baseline source was an archive of the exact
approved commit, with its own prepared interpreter. No baseline source was edited.

Historical question, superseded by reviewer response 32526: is the intended repair to pin explicit historical limits
in affected fixtures/submitters while preserving generation-2 defaults, or does
this expose an admission compatibility defect requiring a product correction?
Do not change immutable historical profile values or waive required tests.

## Verification so far

Prepared the exact working checkout with `just setup`, using
`BATON_V12_VENV=/scratch/verifier-dev-venv`. The portable smoke passes.
Supported `just test-one tests.manager.test_private_verifier` ran six tests,
all passing (0.005 seconds reported by unittest in the first passing run).
This is focused evidence, not accounted group coverage.

Exploratory supported selections of `manager-pure`, `job_manager`, and
`tools-pure` were interrupted with SIGINT, exit 130. Their runner processes
were confirmed ended. They are NOT passing verification evidence: edits were
still in progress, selected tests failed, and no complete accounting ledger was
produced. Manager-pure collected 4639 tests; tools-pure collected 4165 tests.
The job_manager parallel phase reported 2266 tests, 23 failures and 553 errors
before interruption of the remaining selection; those are not final accounted
counts. Overall elapsed times were not measured. The inherited pycache location
also exhausted the 32 MiB `/tmp`; subsequent focused commands used
`PYTHONPYCACHEPREFIX=/scratch/verifier-pycache`. Do not infer all failures have
that cause: the baseline reproduction above uses disk-backed scratch and still
fails. Logs remain under `/scratch/verifier-evidence/`.

Affected groups remain manager-pure, job_manager, tools-pure, and manager-engine;
changed integration consumption also needs focused integration-driver tests.
Repeat appropriate selections only after completing implementation and resolving
the baseline classification. Preserve logs, ledger, source identity and header in
scratch; no generated log or ledger belongs in the candidate.

## Remaining implementation and integration obligations

Complete the sealed Git source/custody driver, configured manager resource and
runtime service composition, ordinary review handoff, reviewer/failure-analysis
consumers, and retained-recovery adapter. The current
`tools/recovery_execution.py:CommandRunner.run` host subprocess path has NOT yet
been replaced. Keep old context/producer contracts frozen; select new managed
contracts explicitly. Add deterministic owner-boundary tests for custody,
immutability, restart, changed operands, cancellation, timeouts, failed execution,
review-only reuse and exactly one review handoff. The new service's current port
scaffold and the intake smoke do not discharge these requirements.

At integration, a party with access to cf9d1f69 and 45e54e9b8 must reconcile the
later recovery changes against this admitted source. Those objects are unavailable
here and were not fetched or reconstructed. Compare at minimum:

- `tools/recovery_execution.py` command execution and deployment seam;
- `job_manager/retained_verification.py` materialize/execute/account/handoff and
  review-only reuse;
- `tools/stage_execution.py` same-Job Start, ordinary ending, historical producer
  lookup, publication/recovery and reviewer composition;
- `job_manager/review_driver.py` ordinary ending and both historical resume paths;
- integration ordinary-test evidence and accepted-checkpoint consumption.

No preservation claim against those unavailable objects is made. Existing retained
behavior and focused coverage must still be preserved in this candidate.

## Separate release-blocking Docker qualification

There is no Docker executable/socket or selected manager-side disposable engine
surface in this worker. No accounted manager-engine selection, image build, field
deployment, or nine-worker retry was attempted. Per the reviewer response, real
qualification is separate and release-blocking.

After the implementation is complete, a separately selected disposable manager
must build/select the reviewed credential-free image, provision disk-backed
nodev/nosuid executable private roots and actual selected quota support, supply
pinned offline wheels, and run the accounted `just test-group manager-engine`
selection plus the new real-path fixtures (still to be implemented). Those
fixtures must exercise ordinary producer -> immutable seal -> managed verifier ->
independent review, retained recovery through the same service, nested Git/venv/
executable/build fixtures, wrong/incomplete evidence, timeout and descendants,
restart at each external-effect cut, unknown engine state and evidence retention.
Retain exact candidate/base/tree, image digest/platform/provenance, request and
result digests, argv/cwd, effective limits, runtime/exec identities, collection
counts, logs, ledger, source identity/header, shutdown/cleanup observations and
review handoff. A provider fixture or intake smoke cannot substitute for this.


## 2026-12-04 continuation: distinct baseline admission repair

Reviewer response 32526 classified the omitted-limit/profile disagreement as a
product admission compatibility defect, not permission to pin the fixtures.
The `controlled()` fixture remains unchanged. The repair is separate from the
verifier implementation and motivated by the untouched-head reproduction above.

`job_control.admission_limits` derives new-admission requested overrides only
where the selected profile's own provider/ordinary boundary disagrees with the
current generation default. `documents` validates the resulting agreement;
`submission` persists those derived requested values with the current generation;
`templates` reports the same resolved values in creation receipts. The submitted
document is unchanged, so absent/empty members and exact replay identities remain
as submitted. Read paths do not apply this derivation to already-admitted rows.
No PROFILES or GENERATIONS entry, CURRENT_GENERATION or historical row was edited.
Explicit disagreements still refuse; profile-less admissions still resolve to
7200 provider seconds. Historical generation-1 rows replay/reopen unchanged.

The boundary-specific derivation matters: inserting an omitted 900-second
verification setting into the Job-wide overrides would also change the existing
1800 integration / 300 host defaults. DESIGN LIM-1 and the LIM-5 heavy-profile
ruling preserve those defaults. An ordinary-verification default already agreeing
with the profile therefore remains pinned through its admitted generation rather
than becoming a broader explicit override. The final heavy-profile delivery
expectation remains [7200, 900, 1800, 300]. An intermediate implementation that
inserted every member was rejected and corrected before the final focused check.

Changed test expectations: `TheHeavyNativeProfile` no longer expects an omitted
provider override to refuse; the selected profile supplies its boundary under the
reviewer's classification (and generation 2 already defaults to 7200). Explicit
3600 provider / 901 verification conflicts still refuse before admission. New
coverage checks omitted/partial settings, no-profile defaults, immutable original
submission identity, historical-row replay/reopen, and creation receipt/store
agreement. No failed-verification or recovery acceptance assertion was removed.

Integration limitation: the generation-2 ruling's application to profile-controlled
admissions was derived from retained records. Owner acceptance must confirm that
reading. This remains a proposal for independent review.

### Verification this continuation

Prepared environments: `/scratch/verifier-dev-venv` for this checkout and
`/scratch/verifier-baseline-venv` for an untouched archive of approved head
195d4219ffc1f2f0e60e9a48cdb61498363ac594. Temporary files, pycache and logs stayed
under `/scratch`, outside the checkout. No engine, image build or provider call.

Final supported focused command (unaccounted unittest selection):

```sh
BATON_V12_VENV=/scratch/verifier-dev-venv BATON_V12_STACK_TEST_ROOT=/scratch/verifier-tmp BATON_V12_DISK_ROOT=/scratch/verifier-tmp TMPDIR=/scratch/verifier-tmp PYTHONPYCACHEPREFIX=/scratch/verifier-pycache timeout --signal=INT --kill-after=30 300 just --justfile v12/justfile test-one tests.job_manager.test_job_control.TheAdmission tests.job_manager.test_job_control.TheHeavyNativeProfile tests.job_manager.test_accepted_offer_retirement.AcceptedOfferRetirement.test_deadline_fence_settles_through_selected_pool_and_releases_capacity
```

Result: 17 executed, 17 passed, zero failures/errors/skips, unittest duration
41.632 seconds. There is no separate collection ledger for `test-one`; this is
not accounted group coverage. Log: `/scratch/verifier-evidence/admission-final.log`.
`sh v12/python/verify-private-verifier.sh` also passes its simulated production
intake checks; it ran without network, socket or creating a temporary executable.
`git diff --check` passes.

Exploratory supported groups used eight workers each. Collection: job_manager
2269 parallel + 166 serial = 2435; manager-pure 4645; tools-pure 4165. All three
were interrupted with SIGINT after failures exposed the finding below; all runner
sessions returned 130 and no runner remained. They are FAILED/INCOMPLETE selections,
not passing coverage. Exact aggregate executed/passed counts are unavailable:
this runner exits on interruption before writing its final ledger. No counts have
been inferred from completed shard counts. Overall wall durations were not
measured; per-shard durations remain in the logs. Stable before/after source digest
for these exploratory runs was
724dc96280398d30c5ab54fec4bc7a9446e09d87d7eb1c2bc15b8861a55b9a87.
Those bytes precede the later template receipt consistency fix and final tests.

Logs/source identities are `/scratch/verifier-evidence/{job-manager,manager-pure,tools-pure}.log`
and `focused.source{,-after}.json`. `test-group` now forwards an optional
`BATON_V12_TEST_SUMMARY` destination to its existing runner's `--summary`, documented
in TESTING.md, so completed future focused selections can retain the required JSON
ledger. Interruption still produces no final ledger.

Additional observed failures are not claimed fixed: stale generation-2 expectations
in profile-less creation and producer-default tests; the diagnostics reader's
SOURCE_LIMIT_GENERATIONS still omits generation 2; bootstrap fixtures selected
read-only `/var/tmp` when BATON_V12_STACK_TEST_ROOT was not set in those exploratory
group invocations. The supported scratch root variables were supplied for the
final focused check and untouched-head attribution reproduction. Another manager
composition case reported child_status 1; its cause was not established. Do not
attribute all failures to the finding below or waive any required tests.

### New finding: preparation Git attribution depends on ambient identity

Observed in the tools-pure deterministic correction/restart fixture at the real
production preparation boundary. `reconciliation_task.materialize` invokes
`_derive_combined`; its `commit-tree` call (currently lines 524-528) supplies no
author/committer identity. `_vcs_or_refuse` -> `vcs` -> `run_bounded` supplies no
explicit identity either. In this credential-free environment Git refuses with
`Author identity unknown`, the preparation worker faults, and the joined fixture
never reaches its expected managed target. This is distinct from the classified
admission mismatch.

Confirmed on an untouched archive of the approved head with its own prepared
interpreter, using the supported focused test (no source changes and no injected
Git identity):

```sh
BATON_V12_VENV=/scratch/verifier-baseline-venv BATON_V12_STACK_TEST_ROOT=/scratch/verifier-tmp BATON_V12_DISK_ROOT=/scratch/verifier-tmp TMPDIR=/scratch/verifier-tmp PYTHONPYCACHEPREFIX=/scratch/verifier-pycache timeout --signal=INT --kill-after=30 300 just --justfile /scratch/verifier-approved-baseline/v12/justfile test-one tests.tools.test_correction_restart.UsefulCorrection.test_useful_correction_reaches_managed_target
```

Result: 1 executed, 0 passed, 1 failure, 48.053 seconds reported by unittest;
exit 1, not timeout. Log: `/scratch/verifier-evidence/baseline-attribution.log`.
The failure carries the production frames in the approved archive and the child
exit 1 / typed `agent` fault. This is a deterministic provider/OCI simulation,
not real Docker qualification. The archive was produced with `git archive` of
195d4219; scratch content is not a retained source replacement.

Classification requested before changing this attribution boundary: should the
production preparation source driver carry an explicit attributed identity for
its derived commit (and from which admitted binding), or is an explicit synthetic
identity a toolchain/fixture input? No global Git config, inherited author override,
fixture waiver or guessed human identity has been added to mask it. The requirement
for an empty credential-free home makes ambient author configuration an unsuitable
unstated prerequisite; changing production commit attribution is distinct from the
already-classified admission repair.

After classification: fix/prove that boundary as directed, then complete the
manager resource/storage/source-driver composition, credential-free OCI lifecycle,
ordinary/reviewer/failure consumers and retained-recovery replacement already owed
above. Add restart/cancellation/timeout and joined handoff proofs, run final affected
focused groups on stable completed bytes with full ledgers/source identity, and
rerun the portable smoke. Real Docker qualification and comparison against cf9d1f69 /
45e54e9b8 remain separate release/integration obligations. No joined-verifier success
or preservation against the missing revisions is claimed by this continuation.

## 2026-12-04 continuation: distinct baseline preparation attribution repair

Reviewer response 32551 supersedes the open attribution question above. It
classifies the missing identity as a production preparation defect and selects
per-command fixed service attribution, not a fixture or environment workaround.
`worker/reconciliation_task.py` now declares `COMMIT_NAME = "Baton reconciliation"`
and `COMMIT_EMAIL = "reconciliation@baton.invalid"` and supplies both using Git
`-c` arguments on its sole `commit-tree` call. No global or repository
configuration is written, no identity is read from the environment, and the
UsefulCorrection fixture remains unchanged. This repair is separate from the
verifier and from the admission repair classified in response 32526. Its reason
is the untouched-head reproduction above: 1 executed, 0 passed, 1 failure in
48.053 seconds, without injected identity.

The supported focused command from the preceding entry was rerun against this
checkout (use `v12/justfile` and `/scratch/verifier-dev-venv` in that command).
It executed 1 test, passed 1, with zero failures/errors/skips in 63.998 seconds
reported by unittest. Exit was zero. This is unaccounted deterministic
provider/OCI simulation through the real production preparation boundary, not
real engine coverage. Log: `/scratch/verifier-evidence/attribution.log`.
The scratch environment was freshly prepared with supported `just setup`.
`sh v12/python/verify-private-verifier.sh` also passed after the selections below;
it remains simulated production result-intake evidence only.

## 2026-12-04 required-selection baseline generation finding

The supported accounted selections `manager-pure` (4 workers), `job_manager`
(8 workers), and `tools-pure` (8 workers) were started against the unchanged
candidate containing the attribution repair. Each used the prepared development
interpreter, disk-backed scratch roots, scratch pycache, and a scratch
`BATON_V12_TEST_SUMMARY` destination. Their parallel collection reported 4645,
2271, and 4165 tests respectively. The job_manager creation shard and tools-pure
diagnostics shard failed. On confirming the baseline finding below, all three
runners were interrupted with SIGINT through their supported termination path;
all three commands returned 130. They are incomplete, NOT passing accounted
selections. No final collected/executed/passed group ledger exists; remaining
cases were not run. Overall durations were not measured. Available shard JSON
was copied to `/scratch/verifier-evidence/interrupted-shards/` before
interruption; group console logs remain beside it. Source identities measured
around these selections agree at content digest
`f5d4c11593040210c13abea4d69d90d95f3b4cdfe2d6675b8cf24341b56d5dce`.
These documentation updates follow those measurements.

A fresh untouched archive of approved head
`195d4219ffc1f2f0e60e9a48cdb61498363ac594`, with its own prepared environment,
reproduces these three required failures using supported `just test-one`:

- `tests.tools.test_attempt_diagnostics.JobFactsAndObservationTimeReachTheReport.test_owned_execution_limit_vocabulary_does_not_drift`:
  `tools/attempt_diagnostics.py:SOURCE_LIMIT_GENERATIONS` is `(0, 1)` while the
  production owner declares generations 0, 1, 2.
- `tests.tools.test_attempt_diagnostics.JobFactsAndObservationTimeReachTheReport.test_the_units_the_scope_and_the_generation_travel`:
  the production diagnostic `_envelope` consequently reports the current
  compatibility generation as unknown (`None`), rather than 2.
- `tests.job_manager.test_creation.TheGenerationAgreement.test_the_created_job_reports_the_ceilings_the_store_gives_it`:
  a creation with no profile/override resolves to 7200 under generation 2, while
  the existing assertion still expects 3600.

Exact reproducible invocation (no injected Git identity, source edits, changed
fixtures, or modified default/profile values):

```sh
BATON_V12_VENV=/scratch/verifier-baseline-venv BATON_V12_STACK_TEST_ROOT=/scratch/verifier-tmp BATON_V12_DISK_ROOT=/scratch/verifier-tmp TMPDIR=/scratch/verifier-tmp PYTHONPYCACHEPREFIX=/scratch/verifier-pycache timeout --signal=INT --kill-after=30 120 just --justfile /scratch/verifier-approved-baseline/v12/justfile test-one tests.tools.test_attempt_diagnostics.JobFactsAndObservationTimeReachTheReport.test_owned_execution_limit_vocabulary_does_not_drift tests.tools.test_attempt_diagnostics.JobFactsAndObservationTimeReachTheReport.test_the_units_the_scope_and_the_generation_travel tests.job_manager.test_creation.TheGenerationAgreement.test_the_created_job_reports_the_ceilings_the_store_gives_it
```

Result: 3 executed, 0 passed, 3 assertion failures, no errors/skips, 9.329 seconds
reported by unittest, 17.535 seconds shell wall time; exit 1, not timeout. This
is an unaccounted focused reproduction. Log:
`/scratch/verifier-evidence/generation-baseline.log`. Archive source was produced
using `git archive 195d4219ffc1f2f0e60e9a48cdb61498363ac594`; no scratch tree or
log is part of the candidate.

The diagnostic reader deliberately closes its accepted generation vocabulary
before reporting known provenance. Classify the bounded baseline correction of
that production reporting boundary and the stale default-only creation
expectation separately from the already classified admission/attribution
repairs. No diagnostic constant or failing assertion has been changed here.
The new verifier's resource/storage/source-driver and lifecycle composition,
ordinary/review/failure consumers, retained recovery, and joined proofs remain
incomplete as previously recorded. Real manager-engine qualification remains
affected but unrun and release-blocking; comparison with cf9d1f69 and 45e54e9b8
remains required at integration by a party holding those objects.

Inbox checked through sequence 32551; no newer entries or active standing
rulings were returned in this continuation. No field deployment, image build,
real Docker run, or retry of the nine-worker Job occurred.

## 2026-12-04 continuation: third distinct baseline repair (response 32576)

Applied exactly the classified two-touch-point correction. The closed diagnostic
mirror `SOURCE_LIMIT_GENERATIONS` now contains `(0, 1, 2)`. The only changed
expectation in this continuation is
`TheGenerationAgreement.test_the_created_job_reports_the_ceilings_the_store_gives_it`:
7200 replaces 3600 for a new, profile-less, override-less admission. Its
store-agreement and generation-agreement assertions remain intact. No other
creation assertion, diagnostic assertion, closed refusal mechanism, frozen
GENERATION/PROFILE value or CURRENT_GENERATION was changed. Explicit 5400
coverage and historical-generation pinning remain. The reason is the previous
untouched-head reproduction: 3 executed, 0 passed, 3 failures, 9.329 seconds
unittest / 17.535 seconds wall. This is separate from admission repair 32526 and
per-command Git attribution repair 32551. As with 32526, application of the
retained generation-2 ruling is derived from retained records; owner acceptance
must confirm that reading at integration.

Focused verification used the prepared `/scratch/verifier-dev-venv` and the
supported `just --justfile v12/justfile test-one` selection of
`tests.tools.test_attempt_diagnostics.JobFactsAndObservationTimeReachTheReport`
and `tests.job_manager.test_creation.TheGenerationAgreement`. Result: 19 executed,
19 passed, zero failures/errors/skips in 1.085 seconds unittest. `test-one` has
no separate collection ledger; these are not accounted group counts. Log:
`/scratch/verifier-evidence/generation-repair.log`. The portable smoke also
passes, exercising the production `consume` boundary with matching completion,
mismatched request and missing child exit status. This remains simulated intake
evidence, not joined verification or real-engine qualification.

### Complete focused selections and qualifications

All three selected groups used eight workers and supported `test-group`, with
2400-second outer timeouts and 30-second termination reserves. All scratch,
fixtures, pycache, prepared interpreters, logs and JSON ledgers were outside the
checkout. No test was waived or moved between registries. Source identity was
recorded before and after each selection with `tools.source_identity --declared
v12`; the common tested content digest was
`a9036f0c1cfc7ce9d06d0c0a6a9f2ce467996b330a1d1f1a3a8aa3b883f2dabd`.
The records below were appended after those selections. No source edits occurred
while the selections ran. The source HEAD for these measurements is the runtime's
retained continuation candidate, not a claim that these are untouched 195d4219
bytes. Untouched-head reproductions are identified separately below.

The reproducible group invocation is:

```sh
BATON_V12_VENV=/scratch/verifier-dev-venv BATON_V12_STACK_TEST_ROOT=/scratch/verifier-tmp BATON_V12_DISK_ROOT=/scratch/verifier-tmp TMPDIR=/scratch/verifier-tmp PYTHONPYCACHEPREFIX=/scratch/verifier-pycache BATON_V12_TEST_SUMMARY=/scratch/verifier-evidence/GROUP.summary.json timeout --signal=INT --kill-after=30 2400 just --justfile v12/justfile test-group GROUP 8
```

The log, complete ledger, source/source-after identities and environment header
are `/scratch/verifier-evidence/GROUP.{log,summary.json,source.json,source-after.json}`
and `environment-header.json`. Measured environment: Python 3.13.5,
jsonschema 4.26.0, 32 CPUs, uid/gid 1000, no distinct supplementary group,
`/tmp` is 32 MiB noexec tmpfs. Docker executable and both conventional Docker
sockets are absent. No image or built bundle was selected. Group exit codes
are failed verification, never passing coverage.

| Selection | Collected | Executed | Passed | Failed | Errors | Required skips | Wall seconds |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| manager-pure | 4645 | 4645 | 4592 | 27 | 22 | 4 | 509.255 |
| job_manager | 2437 | 2437 | 2398 | 1 | 38 | 0 | 649.109 |
| tools-pure | 4165 | 4165 | 3994 | 91 | 80 | 0 | 1381.888 |

Every selection exited 1 naturally, not by timeout or interruption. All have
zero optional skips, fixture skips/errors, duplicates and unaccounted tests.
The per-group wall durations overlap because the groups ran concurrently; they
are not a summed elapsed-time claim. All before/after source identities agree.
These complete failed ledgers supersede the earlier interrupted selections as
the current group evidence; they do not establish acceptance.

### New qualification finding: the selected pure groups are not fully runnable here

The third baseline repair passes its focused checks, but that does not establish
the required groups or the joined verifier. Two selected-group prerequisites
contradict the prior assumption that these groups are available in this worker:

- Four required `manager-pure` tests skip because the process has no second
  usable group. The worker has uid/gid 1000 and group list `[1000, 1000]`.
  There is no owner-approved OPTIONAL_SKIPS entry for these ids. The required
  tests are `test_maintenance.TheDoubleRunsTheProgramAsTheDeclaredIdentity.test_a_member_group_is_adopted_through_sg_and_really_takes_effect`
  and `test_workspaces.TheConfiguredWorkspaceGroupRecord` methods
  `test_a_rewritten_result_no_longer_agrees_with_its_signature`,
  `test_the_projection_cannot_rewrite_the_journalled_group`, and
  `test_the_projection_cannot_unlock_reconfiguration` (all under
  `tests.manager`). Do not invent group adoption, provision host identities,
  or count these skips as successful qualification.
- Required `tools-pure` recovery tests invoke the real engine port. In
  `tests/tools/test_dogfood_operator.py:4592`, the retry receives
  `dogfood_operator._for_retry`; that production factory builds
  `EnginePort(_engine_run)` at `tools/dogfood_operator.py:5113`.
  `retry_handoff -> _ended_however -> authorize_cleanup -> OciAdapter.destroy
  -> _removed -> _engine_run` attempts Docker teardown and fails with
  `FileNotFoundError: docker`. No daemon was reached, and this is not real
  engine coverage. The fixture simulates the original run but does not inject
  that engine into the public retry. Classification is needed before changing
  which boundary this required recovery acceptance exercises or claiming it
  was qualified in this no-engine worker. No registry move or skip waiver has
  been made.

Reproduced separately on an untouched archive of approved head
`195d4219ffc1f2f0e60e9a48cdb61498363ac594`, made with `git archive` into
`/scratch/verifier-approved-baseline`, with its own prepared
`/scratch/verifier-baseline-venv`. Use the focused command above with that
archive's `v12/justfile`, `test-one`, and these exact selections:

- `tests.tools.test_dogfood_operator.ThePublicRetryRunsFromRealDurableState.test_the_documented_retry_recovers_a_handoff_the_command_failed`:
  1 executed, 0 passed, 1 error, no skips; 2.396 seconds unittest / 5.921
  seconds wall. Log `pure-docker-baseline.log`.
- The maintenance method and the complete workspace class named above:
  12 executed, 8 passed, 4 skipped, no failures/errors; 1.199 seconds unittest /
  1.996 seconds wall. Log `group-prerequisite-baseline.log`. Plain unittest
  returns zero for this selection, but the accounted group correctly FAILS
  these unregistered required skips. There is no separate test-one collection
  ledger and no passing required-coverage claim.

Additional baseline reproductions (not permission to waive or silently change
expectations) are retained beside those logs:

- Four `tests.manager.test_claude_agent` expectations equate a new Job's
  generation-2 default with the context-free `PROVIDER_SECONDS` fallback:
  `ThePositiveTurnWritesTheDeclaredProposal.test_a_job_that_configured_nothing_is_not_an_operator_choice`,
  `ThePositiveTurnWritesTheDeclaredProposal.test_the_origin_words_are_the_execution_limit_owners_own`,
  `ThePreparedLineTurnCommitsAndDeclaresItsObjects.test_the_line_result_separates_a_job_default_from_no_job_at_all`,
  and `TheReviewTurnAuthorsAVerdictItDidNotDecide.test_the_review_log_separates_a_job_default_from_no_job_at_all`.
  Untouched-head result: 4 executed, 0 passed, 4 failures, 0.225 seconds unittest /
  2.463 seconds wall (`producer-generation-baseline.log`). DESIGN LIM-1
  explicitly keeps the no-Job fallback at 3600 and new Job defaults at 7200.
  Those four assertions and their fixtures have not been changed; the proposed
  bounded repair is to compare Job-backed observations with the generation
  owner while separately retaining the historical/no-Job comparison at 3600.
- Five manager assertions reproduced on the untouched head: the two
  `test_exchange.InvocationTiming.test_real_publisher_*` cases, the
  `test_exchange.TheFileExchangeLaunchIsWrapped.test_a_payload_that_is_not_a_document_or_is_from_elsewhere_refuses`
  case, `test_frozen.TheSchemaTravelsWithTheDistribution.test_the_tracked_build_copy_is_not_a_fourth_contract`,
  and `test_failed_start_destroy.TheDeliveriesUseTheirExistingOrderedTeardown.test_no_second_teardown_owner_is_introduced`.
  5 executed, 0 passed, 5 failures, 2.535 seconds unittest / 3.813 seconds wall
  (`manager-baseline-findings.log`). Observed faults respectively concern
  unbound invocation reporting, refusal wording, an absent build/lib copy, and
  a static assertion about the former direct teardown implementation. No
  source/build artifact or expected behavior was changed to mask them.
- Recovery acceptance also fails before reaching its behavior on the untouched
  head: `tests.tools.test_fresh_retry_line_recovery.TheEndingReleasesTheLineItHeld.test_an_unable_ending_leaves_no_checkpoint_and_an_idle_line`
  reaches a queued Job with no deployment binding; and
  `tests.job_manager.test_publication_recovery_execution.TheConnectedRecoveryFromARealPooledProducer.test_production_preflight_needs_no_publication_credentials`
  reaches creation authentication without `publication-instance/instance.json`.
  Combined result: 2 executed, 0 passed, 1 failure and 1 error, 6.594 seconds
  unittest / 8.296 seconds wall (`recovery-baseline-findings.log`). These are
  directly relevant to the required preservation/recovery proofs. They are not
  evidence that those behaviors work. Their gates and assertions stay intact.

The rest of the group failures are NOT declared baseline findings merely because
some failures reproduce there. In particular, eight job_manager review-driver
errors reach the inherited new `private_verifier.require_candidate` call from
historical mocked ending seams with no frozen-result row. They are outstanding
implementation/test-seam regressions to resolve while preserving legacy behavior,
not one of the untouched-head baseline reproductions. Candidate mutations,
unknown-version checks, static inventories and other failing families still need
individual attribution. No changed expectation beyond the single classified
creation default is included in this continuation.

### Continuation and release boundaries

Resolve the qualification finding through the configured reviewer: determine
which pure-group engine crossings require deterministic fixture repair and which
proofs require a separate qualified environment, retaining all required tests;
classify the bounded baseline repair set without weakening historical/default,
recovery, reporting, or shutdown behavior. No host identity provisioning or
Docker exposure is requested inside this verifier.

Then finish the still-incomplete manager resource/storage/source-driver
composition, credential-free OCI lifecycle, ordinary/reviewer/failure consumers,
shared retained-recovery adapter and joined restart/cancellation/timeout/handoff
proofs. Correct the historical ending regression and individually attribute all
remaining required failures. Repeat supported affected focused verification on
completed stable bytes with full accounting and the portable smoke. There is no
claim of joined verifier completion, candidate acceptance, or release readiness.

The separate manager-engine qualification remains release-blocking. No field
deployment, image build, actual Docker execution, provider call, or nine-worker
retry was performed. Reconciliation against unavailable cf9d1f69 and 45e54e9b8
remains an integration-time obligation with the surfaces listed earlier; those
objects were neither fetched nor reconstructed. The generation-2 interpretations
remain explicit owner-acceptance limitations. Scratch logs/ledgers are not part
of the candidate; the retained commands and summaries describe how to reproduce
them after this worker is discarded.

Inbox checked through sequence 32576; no newer entries or active standing rulings were returned. All test runner processes completed before this handoff.


## Owner-requested safe-boundary handoff (sequence 32585)

After every selected test runner had completed and the final smoke passed, the
inbox delivered owner note `main.note:verifier-current-base-handoff-bddeab12`:
"Owner requests a handoff at the next safe boundary. Preserve current edits in
the ordinary proposal and concise handoff, list what remains unverified, then
finish this turn. Stop unrelated baseline repairs and broad runs. The planned
continuation uses a base containing cf9d1f69 and 45e54e9b8."

This supersedes this continuation's proposed classification/repair sequence.
No `handoff/request.json` was written. The findings above remain evidence, not
newly selected repair work. No additional tests or implementation were started
after this note. The ordinary proposal preserves all inherited partial verifier
edits plus this continuation's two classified generation corrections and this
record. No complete joined-verifier or release claim is made.

Concise handoff:

- Changed this continuation: diagnostic generation mirror `(0, 1, 2)`;
  profile-less creation expectation `7200`; implementation/evidence record.
  No frozen profile/generation, legacy fallback, or other expectation changed.
- Verification: 19 focused tests passed in 1.085s; portable production intake
  smoke passed; diff whitespace check passed. Complete accounted groups all
  FAILED: manager-pure 4645/4645/4592 collected/executed/passed, 27 failures,
  22 errors, 4 required skips (509.255s wall); job_manager 2437/2437/2398,
  1 failure, 38 errors (649.109s); tools-pure 4165/4165/3994, 91 failures,
  80 errors (1381.888s). No unaccounted cases. Source identities are stable;
  all logs/ledgers are in scratch. Counts are not acceptance.
- Unfinished/unverified: manager resource/storage/source-driver composition,
  credential-free OCI lifecycle, ordinary/reviewer/failure consumers, shared
  retained-recovery adapter, and joined restart/cancellation/timeout/handoff
  proofs. The eight historical-ending errors at the new verifier gate remain
  unresolved; other required failures need individual attribution. The
  portable smoke does not prove the joined path.
- Separate release qualification: real Docker path, image/toolchain/storage
  enforcement, and required environment-dependent coverage. No real Docker
  run, image build, deployment, live provider call, or nine-worker retry occurred.
- Integration: the owner now plans a base containing cf9d1f69 and 45e54e9b8.
  Reconcile the recovery surfaces listed earlier against that base; this tree
  has not verified those unavailable objects. Keep the sealed candidate and
  historical producer/checkpoint identities unchanged. The retained-record
  generation-2 interpretation still requires owner acceptance at integration.

Final inbox cursor: 32585, fetched through an empty page. No active standing
rulings were returned. No test runners remain active. Generated checkout
bytecode was moved to `/scratch/verifier-checkout-bytecode`; no logs, ledgers,
comparison tree or generated bytecode remain in the proposal's v12 tree.

## 2026-12-04 native continuation on 45e54e9b

Applied the complete carried diff from
`45e54e9b863226e7030307e1412c6b0ea07fa9d9` to
`9ce8ca2dd8231b6699157c5fca159376170a80fb` before further edits. The admitted
HEAD is 45e54e9b; both cf9d1f69 and 45e54e9b are confirmed ancestors. The
predecessor bddeab12, sealed attempt 6 d80bc9cd, prior failed verification and
custody history above remain historical evidence, not successful qualification.
The earlier unavailable-object limitation is superseded for source inspection
in this continuation; joined recovery compatibility is not yet proved.

Corrected one service recovery defect: an observation with unknown cessation
must not become a terminal cached result. The service now preserves uncertain
observations separately, keeps the resource held, and reconciles the original
launch. Confirmed results have a distinct immutable journal entry. Historical
result records are retained; confirmed historical results remain readable.
Restart after result commit but before resource settlement replays the result
and completes settlement without another command.

Added eight deterministic cases in `tests/manager/test_private_verifier.py`,
using the real ControlStore journal and explicitly simulated engine, resource
and custody ports. Together with the six inherited intake tests they prove
matching pass, mismatch, failed result retention, changed replay operands,
lost launch reply, uncertain cessation, cancellation fencing and interrupted
settlement. This is service-boundary coverage, not joined producer/source-driver,
native review dispatch or Docker coverage. No existing assertion was weakened.
The affected test group for this addition is `manager-pure`; the complete
feature still affects the groups listed above. The supported prepared
`just test-one tests.manager.test_private_verifier` selection passes all 14
tests with zero failures/errors/skips (0.572 seconds unittest on its first
passing run). This unaccounted selection has no separate collection ledger.
The required `sh v12/python/verify-private-verifier.sh` smoke and diff whitespace
check pass. Logs and source identity are outside the change under
`/scratch/verifier-evidence/`. No broad baseline reruns were selected.

### Finding for classification: failure identity at the new recovery boundary

The approved verifier design requires a producer to seal a completed candidate
with verification pending, followed by a separately attributable manager result.
The new `Service.verify_candidate` currently only records the producer binding
after passing `review_handoff`; a nonzero result refuses out of the ordinary
ending before publication, checkpoint/release and normal failure routing.

The recovery contracts in the newer admitted base describe a different typed
failure. `job_manager/failure_analysis.py:_retained` requires frozen disposition
`unable`; `_declared` requires the producer's own `verification-failed` ending
and matching nonzero `baton.git-ordinary-tests/1` observation. Retained recovery
revalidates that classification. The later same-Job input owner additionally
requires the revoked original writer and settled producer and validates an
`unable` completion envelope through `implementation_recovery.protocol_residue`
and `review_driver._unable_proposal_head`. A managed nonzero result alongside a
completed pending producer satisfies none of those producer-failure contracts.

Classification requested before changing recovery eligibility: should a new,
separately versioned manager-failure binding make the unchanged pending producer
eligible for both retained verification recovery and owner-selected same-Job
implementation recovery, or is the latter excluded for this new failure basis?
The recommended direction is the former, retaining both original producer and
verifier identities and all existing owner-Start, custody, attribution and
settlement gates. Do not relabel the producer's immutable result as `unable`,
manufacture an ordinary-test status, or silently weaken historical validators.
This asks about the admitted recovery semantics, not approval for individual
tests or implementation commands.

Pending that classification, the ordinary failure bridge, production
resource/storage/source-driver composition, retained adapter and joined
producer-to-review proofs remain incomplete. Real Docker qualification remains
outstanding in an authorized disposable engine environment outside provider
containers. No engine socket or credentials were exposed, no image was built,
and no field deployment, live provider call or nine-worker retry was performed.

## 2026-12-04 resumed classification 32629 (work in progress)

The reviewer classified the separate manager-failure basis as retained-verification
recovery only. Same-Job implementation recovery remains excluded. The historical
`failure_analysis.classified_failure`, `_retained` and `_declared` validators and
`implementation_recovery.prepare` remain unchanged.

This continuation adds a signed `baton.managed-verifier-failure/1` association:
its original completed/pending producer, its manager request/result, and original
attribution remain distinct. Ordinary ending and both resume cuts read that
association, publish nothing, freeze no review checkpoint, and use the separate
`review-line.release-managed-failure/1` release. The historical release still
refuses completed producers. The stage settlement carries a separate failed
outcome; projection keeps dependent review/integration gates closed. Retained
analysis/admission use an explicit new classifier and analysis-input version.
No producer ordinary-test observation or producer exit status is synthesized.

`ManagedCommandRunner` adapts retained execution to the same service, refuses host
fallback for the new failure basis, compares owner-selected candidate/argv/context,
and resumes the journalled execution after interruption. It preserves the existing
retained accounting and review-only reuse owners. StageDeployment accepts an
explicit service injection. A new host resource adapter composes existing token
reservation and return with an exclusive OS lock and exact Docker cessation
observations. Storage/source-driver composition and real engine qualification
remain unfinished; these changes do not yet establish deployment readiness.

Focused simulated evidence so far (not final stable-byte group accounting):
16 initial tests: 15 passed, 1 error exposed the completed-writer release guard.
After the separate release path and missing import correction, the focused failure
case passed. A selection of 368 existing/new service, ordinary-ending, retained
analysis, retained admission and retained execution tests passed in 153.273 seconds
with zero failures/errors/skips. Four new managed-retained adapter cases passed in
3.512 seconds (pass/handoff/replay, failure, mismatch, lost launch reply).
These use real control/Job journals and custody with deterministic engine ports;
they do not qualify Docker. The larger run overlapped later source edits and is
exploratory evidence only. Logs are outside the candidate under
`/scratch/verifier-evidence/`; a final stable selection remains owed.


## 2026-12-04 classified bridge completed for independent review

This entry supersedes the **implementation-incomplete** statements in the resumed
32629 entry, not the retained failure/custody history or the separate Docker
qualification. The admitted private HEAD is
`efc05048dd38a766df6c5670534999d66601e900`; it already includes the full
`45e54e9b863226e7030307e1412c6b0ea07fa9d9` to
`9ce8ca2dd8231b6699157c5fca159376170a80fb` carried change and the predecessor's
service recovery correction. This continuation preserves those changes. It does
not replace or relabel manual predecessor bddeab12 or sealed attempt 6 d80bc9cd.

### Delivered behavior and composition

- The completed producer's pending result remains immutable. The manager binds
  one sealed source, request, runtime/token generation, retained command evidence
  and result. Pass permits the ordinary publication/checkpoint path and delivers
  `managed-verification.json` to the independent review input. It contains
  producer attribution and manager verification, explicitly distinguished from
  the reviewer's own investigation and verdict.
- A completed nonzero manager command records the separate versioned failure
  binding and finishes the ordinary ending without publication, checkpoint,
  review handoff or acceptance. The separate writer release preserves the
  original completed producer. Resumed endings and projection read that outcome.
- The new failure classifier is retained-recovery-only. Owner selection,
  original candidate/result, historical checkpoint, custody, attribution and
  settlement checks remain. The manager request is also checked against the
  failure's Job/stage. **Same-Job implementation recovery remains excluded for
  this new basis**; its historical classifier and unable-envelope rules are not
  widened. No producer test status or ordinary-test observation is fabricated.
- `ManagedCommandRunner` handles the explicit recovery context `/2` through the
  same service and sealed native layout, a fresh verifier identity, exact owner
  decision/argv/context/image and bounded command. It binds the original producer
  artifact identity and retains the original failure. Historical context `/1`
  retains its existing semantics; selecting `/2` cannot fall back to a host
  subprocess. Unsupported or unavailable sealed native layouts refuse.
- The host Git source driver validates custody, materializes the complete tree
  through the existing source driver, retains deletion and executable-mode
  semantics, validates immutable inputs, and refuses source drift or partial
  preparation. Source preparation has an enforced quota and finite admitted
  deadline. Replay of completed preparation reads its existing seal.
- The concrete storage/resource/engine composition checks private disk mounts,
  nonoverlapping roots, enforced quotas, non-root isolation, bounded streams,
  exact Docker child observations and token settlement. It fences cancellation,
  stops uncertain execs and never redispatches a command after an unresolved
  exec intent. A stop request alone does not prove cessation. Cleanup is reported
  as pending; this candidate does not claim deletion of retained evidence.
- Accounting is selected by admission. The closed environment directs the
  supported test runner's JSON summary to `/evidence/accounting.json`; the
  complete bounded artifact is copied to manager custody and included in the
  evidence digest. Required missing, invalid or incomplete accounting prevents
  success. A zero container exit is never substituted for command evidence.

The optional stage-deployment member is:

```json
{"private_verifier": {"factory": "trusted_host_module:factory", "configuration": {}}}
```

This is an explicit trusted **host deployment** factory, like the existing stage
factory, never a module selected by a producer. It receives `configuration` and
`deployment` and returns exactly `service` (a `private_verifier.Service`) and
`retained_request_for` (the admission callable). Stage composition supplies the
same service to ordinary ending and the managed retained seam. The provided
`tools.private_verifier_storage.compose` builds that service from the deployment's
canonical private source/evidence/lock roots, non-root uid/gid, engine API,
`admission_for`, `admitted`, and physical provisioner capabilities.

The provisioner must create an empty quota-enforced source root (`prepare_source`),
return idempotent execution roots (`roots`), and report actual enforced quota
(`quota_bytes`); an available-space estimate is refused. Admission supplies exact
task bytes, immutable input maps, accepted Git objects/seal root and the request's
pinned image/profile/toolchain/limits. The retained request builder receives the
owner-selected admission, candidate, context and command ceiling. These are
explicit deployment capabilities, not guessed paths or an installation performed
by this worker. A real provisioner/toolchain/engine configuration must still be
qualified outside provider containers.

### Verification and changed test expectations

Affected logical groups: `manager-pure`, `job_manager`, `tools-pure` and the
integration consumers already covered by the retained baseline evidence. New
`tests.tools.test_private_verifier_host` is registered once in the parallel
registry (`tools-pure`). Other added cases extend existing registered modules.

The host-composition tests use real Git trees/bundles, control journals, storage
and token owners with simulated Docker/quota/mount capabilities. Producer
assignment and custody lookup are supplied fixture bindings there; the ordinary
ending cases separately exercise real custody and producer binding. The retained
cases exercise actual classification, owner commands, admission, account and
handoff with deterministic engine ports. The new completed/pending failure basis
and the historical producer-failed basis both traverse those owners. No model
verdict or live-engine result is claimed.

The stable initial focused selection ran **505 tests in 238.549 seconds**:
496 passed, 8 errors and 1 failure. All eight errors were the carried isolated
ending fixture's canned freeze/intake receipts reaching a gate that requires a
real frozen row. That order-only fixture now mocks the verifier gate alongside
its existing freeze/intake mocks. The production gate is unchanged and the real
custody cases still exercise it. The remaining assertion called newly supported
context `/2` an unknown version; it now uses `/99`, preserving unknown-version
refusal rather than accepting an invalid `/2` context.

After those corrections and the joined new-failure retained cases, the final
supported `test-one` selection ran **89 tests in 22.220 seconds, all passed,
zero failures/errors/skips**. It covers service intake/replay, all concrete host
adapter cases, ordinary real-custody endings and resume, the corrected order-only
fixtures, both retained failure bases, context validation and deployment document
validation. `test-one` is plain unittest: it has no separate collection ledger,
so these numbers are not a claim of accounted group coverage.

Evidence outside the change:

- `/scratch/verifier-evidence/final-focused.log` and
  `final.source{,-after}.json`: the 505-test selection, stable digest
  `a2b06a6fad5a5d7521486eca17363b573ce373f4e979e6d04bf6c6902704af05`.
- `/scratch/verifier-evidence/corrected-focused.log` and
  `corrected.source{,-after}.json`: the final 89-test selection, stable digest
  `44d24a64acd78ffcfe174e11176f6df4aea250b32ef4afedc2f2ea949beb4922`.
- `/scratch/verifier-evidence/environment-header.json`: prepared Python,
  validator, scratch and selection facts. All tests used the prepared
  `/scratch/verifier-dev-venv`, disk scratch `/scratch/verifier-tmp`, and external
  pycache. This documentation entry was appended after the stable selections.
- The extra `manager-pure` selection collected 4661 tests, then was explicitly
  interrupted with SIGINT (exit 130) to avoid repeating the previously retained
  broad baseline. It produced **no complete accounting ledger**. Its log is
  `/scratch/verifier-evidence/manager-pure.log`; executed/passed totals are not
  claimed. It is incomplete verification, not a passing run. Earlier completed
  baseline ledgers and their known failures above remain the baseline evidence.

`sh v12/python/verify-private-verifier.sh` passes (the portable production-intake
smoke: matching pass, mismatched request and missing child exit). `git diff
--check` passes. No full suite or broad baseline repair was selected in this
continuation. No genuine failure coverage was removed or required skip waived.

### Remaining release qualification

**Real Docker qualification remains outstanding and release-blocking.** Independent
review must assess this candidate with that limitation. Use an explicitly
selected disposable engine environment outside provider containers, a reviewed
pinned image and actual quota/mount enforcement; qualify nested Git/venv/executable
fixtures, read-only/no-network isolation, deadlines/cancellation/cessation and
restart against the real engine API. The deterministic evidence above cannot
establish those physical properties. No credentials or engine sockets were
exposed to worker/verifier containers, no image was built, and no field deployment,
live model run or nine-worker retry was performed. No acceptance or integration
is asserted by this implementation handoff.

Inbox checked through sequence 32629 with no newer entries; no active standing
owner rulings were returned. The 32629 retained-only classification governs this
candidate. There is no outstanding clarification request from this continuation.
