# Private verification containers

Status: proposed design for independent review and authenticated owner approval.
This document does not approve implementation, deployment, image builds or a
field rerun. The selected `baton.v12.job-template.design-code/1` continuation
must bind the accepted design revision and independent verdict under DESIGN
SCH-2n before code work begins. DESIGN remains normative.

## Outcome and field case

Required verification runs in a manager-owned, credential-free Docker execution
with a usable development environment. Both ordinary implementation-to-review
and owner-selected retained verification use the same launch/result boundary.
The verifier consumes sealed bytes; its writable checkout, home, temporary files,
build products and logs never become the proposal. Passing verification supplies
evidence to independent substantive review, not acceptance or integration.

The supplied field case is nine-worker implementation
`878d640f881b0d019a785a2ae406c1a3752297c1` from Job
`b8b60795-f83a-4852-8cf6-320b395d23f4`. The assignment reports that its sealed
candidate passed the original 36 focused tests and six concurrency controls in
an independent Docker toolchain. Those are supplied historical observations,
not tests run while writing this design. Their exact command, toolchain digest,
ledger and candidate-tree binding must be recovered through the evidence owner
before reuse. A commit ID alone is neither retained bytes nor that binding.
Field attempt 4 remains failed; a later successful verifier cannot rewrite it.
This source checkout contains no matching field record, so this design does not
claim to have inspected its private custody or determined its failure cause.

## Current boundaries and concrete gaps

| Current code | Observation and required change |
| --- | --- |
| `worker/claude_agent.py`, `ClaudeAgent._verify` and `_verified_context` | Execute required verification as a provider-container subprocess. A separate HOME does not exclude the provider credential mount. Replace scheduled authoritative verification on the new path with a candidate handoff before verification. Shared Codex behavior must follow the same contract. |
| `worker/verifier-layout-marker.json`; `python/src/baton_v12/worker_manager/source_boundary.py`; `worker_manager/oci.py` | Existing provider verifier layout declares private `tmpfs`, `noexec` roots. Keep that old contract frozen; introduce an explicit separate verifier capability/profile, not a global weakening of provider mounts. |
| `worker_manager/sealing.py`, `sealed_result`; `worker_manager/custody.py` | Own generic retained output identity. Add a verification-input consumption/sealing operation that can retain a valid candidate without requiring a passing verifier. Do not turn this into a new execution-release condition. |
| `python/tools/recovery_execution.py`, `CommandRunner.run` | Runs the approved retained command with host `subprocess.run`. Replace execution for the selected new profile with the managed OCI port; an empty environment alone is not host isolation. |
| `job_manager/retained_verification.py`, `materialize`, `execute`, `hand_off`, `advance_verification` | Already separates materialization, intent, result and review handoff, and holds uncertain execution. Preserve these decision owners while adding durable runtime reconciliation. |
| `python/tools/stage_execution.py`; `python/tools/authoring_baseline.py` | Compose native stages and consume producer/custody evidence. Consume a manager-bound verifier result separately from the producer claim. Never synthesize producer verification status zero. |
| `verification_context.py`; `python/tools/environment.py` | Own declared layout rules and exact-checkout prepared interpreter validation. Reuse those rules with explicit version agreement and isolated destinations. |

These observations identify implementation seams, not an exhaustive path audit.
The implementation review must trace all selected consumers, including ordinary
failure analysis and reviewer verification, so no old status-zero assumption
silently bypasses the new evidence or blocks a legitimate pre-verification seal.

## Owners and ordinary sequence

1. Admission freezes the source/base, task/context digest, approved verification
   argv and relative cwd, named immutable inputs, required paths/import roots,
   verifier image digest/platform, profile/adapter versions and resolved limits.
   Resolve image and capability through trusted deployment configuration, never
   from a worker-proposed Docker command. Unsupported combinations refuse before
   launch. Existing admitted contracts retain their meaning.
2. The producer prepares its proposal and completion envelope, with verification
   explicitly pending under a new versioned contract. It may report development
   checks as producer evidence, but they cannot satisfy the managed verification
   gate. The runner publishes the envelope last and ends. It cannot launch Docker
   or submit arbitrary mounts. Provider attribution remains separately required.
3. The Host Worker Manager confirms termination of the exact producer container,
   durably records execution status and preserves its output. It releases the
   execution gate under ART-7 without waiting for output validation or sealing.
   Preserved output is excluded from writable reuse during consumption; release
   of the execution gate is not permission to overwrite it.
4. **The Host Worker Manager's custody/sealing component seals verification input
   before any managed verification command runs.** Under an exclusive consumption
   reservation it validates the original attempt's output/envelope and attribution.
   The selected source/artifact driver validates base, head, complete candidate
   tree and transport, including deletions and file modes, and resolves declared
   immutable inputs. The generic manager remains Git-neutral. Custody records an
   immutable, measured manifest and retained content reference independently of
   verification outcome. Hashing mutable producer output or mounting it read-only
   while another writer exists is not sealing. All I/O is outside transactions.
5. The Job manager reserves a verification execution and journals its sealed-input
   reference and complete execution operands. The OCI launcher prepares private
   disk storage, binds one lease/launch operation and launches one separate
   provider-free verifier container. No implementation runtime remains attached.
   This is a selected verification execution, not a maintenance helper or a
   prerequisite for producer execution completion.
6. A trusted verifier entrypoint materializes a fresh working view through the
   source driver, validates the declared context, prepares/checks the interpreter,
   and runs the exact approved argv once. It reports structural command facts;
   the manager observes container termination and binds the result to the journal.
   Candidate/test code cannot mint manager observations or a review verdict.
7. Result intake validates the complete binding and retained evidence. Only a
   ready context with a completed passing command, valid custody and settled
   runtime admits the ordinary independent review handoff. Review receives the
   sealed original candidate, requirements, producer attribution and verifier
   evidence in its own execution/context. Required independent investigation and
   tests remain owed; reuse of a mechanical result does not waive them. Review
   corrections produce a new candidate seal and new verification identity.

The design selects no automatic integration and no broad supervisor refactor.
Provider-local ad hoc checks remain development observations. The authoritative
scheduled verifier and its recovery must never fall back to running in that
provider container or directly on the host.

## Immutable request and result binding

Introduce closed, versioned verification request/result contracts together at
both holders. Do not extend old task `/2`, task `/3` outcome shapes or historical
producer result schemas in place. Unknown versions and members refuse. The new
request references the existing declared context semantics (DESIGN VER-1–5).
The canonical request digest covers at least:

- Authority, Work, Job, stage, producer attempt/generation, line/checkpoint and
  task/input identity; verifier attempt, stable operation ID and purpose
  (ordinary, independent review, or owner-selected retained recovery).
- Custody seal and source-driver identity; declared base, candidate head and
  candidate tree/content manifest digest; immutable input digests and layout.
  Git object IDs and generic content digests remain distinct typed fields.
- Final OCI image digest, platform, entrypoint/adapter/profile digests, toolchain
  provenance, Python requirement and lock digest, prepared-environment identity.
- Exact argv array, relative cwd, context digest/import roots and closed
  environment policy. No implicit shell: an explicit `sh -ec` is permitted only
  when it is part of the approved argv. No argv rewriting to make a run pass.
- Effective command and preparation ceilings, stage/Job deadlines and clock
  origins, lease policy, shutdown reserve, CPU/memory/PID/storage/output limits,
  network policy and any recovery decision/profile digest.

The manager's immutable result binds that request digest and the exact runtime
ID/launch operation/token generation to context outcome, command-start fact,
observed exit status or signal (nullable), timeout/cancellation/interruption,
start/end observations, measured durations, cessation and cleanup state. It also
binds evidence artifact digests, collection counts when present, and the sealed
input identity checked at consumption. Never derive an exit code from timeout or
container removal. The engine's container exit and the runner's child exit are
separate observations. Missing command evidence is unknown, even if the container
exited zero. A child-written result file alone cannot supply trusted success.

Retain VER-4's context and command meanings. Cancellation/interruption and runtime
uncertainty are separate execution facts in the new envelope, not invented legacy
command outcomes. Timed-out, refused, not-run, interrupted or uncertain execution
cannot pass. A nonzero completed child command is failed. A zero child command
with unresolved descendants/runtime, invalid bindings or missing required test
accounting cannot pass intake. Runtime settlement and candidate acceptance remain
separate axes.

## Container filesystem and toolchain

Proposed container-visible layout (host paths are private owner locators):

| Path | Capability and purpose |
| --- | --- |
| `/input` | Read-only manager request, sealed candidate transport and declared immutable inputs. No writable alias or shared Git metadata. |
| `/work/view` | Fresh private writable verification view materialized from the seal; source files may be changed by tests without changing the candidate. |
| `/work/build` | Writable build products, separate from candidate transport and evidence. |
| `/scratch/tmp` | Private **disk-backed executable** temporary storage, outside every Git repository. |
| `/home/verifier` | Empty private writable home; no provider state or restored provider context. |
| `/scratch/cache`, `/scratch/pycache`, `/scratch/venv` | Private caches and exact-checkout prepared Python environment. |
| `/evidence` | Bounded verifier evidence output, retained separately from proposal content. |

Use non-root configured UID/GID, read-only image filesystem, dropped capabilities,
no privilege escalation, private process namespace and no network by default.
Writable roots are provisioned before launch under manager ownership on real
storage, with `nodev,nosuid` and execution allowed where the development toolchain
requires it. Verify actual mount/filesystem properties and containment; changing
TMPDIR alone does not make tmpfs disk-backed or defeat an enclosing `noexec` mount.
Reject symlink escapes, overlapping roots, shared Git metadata and substitutions.
Do not advertise a free-space check as an enforced disk quota. Admission records
actual enforcement support and refuses a profile requiring unavailable quotas.

Set a closed environment: HOME, TMPDIR, XDG cache/state destinations, pycache,
PATH from the pinned toolchain, locale and the declared Python imports. Set
`BATON_V12_DISK_ROOT` and `BATON_V12_STACK_TEST_ROOT` to `/scratch/tmp` and
`BATON_V12_VENV` to `/scratch/venv` for the selected Baton toolchain. No inherited
provider variables, credentials, engine sockets, host configuration, authority
stores, sibling workspaces or outer provider layout documents/markers are mounted
or baked into the verifier image. Its entrypoint must not run provider bootstrap
or interpret the outer `/run/baton-verifier` marker as its own environment.

The image supplies Python >= 3.13 with venv/pip bootstrap, pinned just, Git and
required build tools. Prepare dependencies from the exact view's
`v12/python/requirements.lock`, using pinned offline wheels/toolchain inputs;
run the supported setup/validation machinery with the explicit external venv.
Record lock, Python and preparation identity, then resolve the prepared interpreter
through `tools.environment`. Refuse missing dependencies or a mismatched checkout;
never use an ambient interpreter or install from the network as an unrecorded
fallback. Preparation has its own finite admitted ceiling and remains within
unchanged stage/Job deadlines. Generated packages stay in writable derived space.

A nested fixture means a real subprocess/test creating its own disposable Git
repository, venv, executable scripts and build files under `/scratch/tmp`, then
using the ordinary development helpers there. It does not mean Docker-in-Docker.
Tests requiring an engine remain a separately selected engine boundary; no host
Docker socket is exposed to make them pass, and missing required engine coverage
must be reported as unrun/failing rather than skipped successfully.

## Restart, replay and endings

Use the existing runtime/resource owners and short reserve–I/O–settle operations.
Persist each intent before its external effect, with canonical operands and a
stable operation identity. Expose held conditions through ordinary read APIs.

| Interruption boundary | Required reconciliation |
| --- | --- |
| Producer stopped, seal incomplete | Preserve original output. Resume only the same consumption reservation, revalidate identity/exclusion and finish or refuse sealing. Launch no verifier from partial custody. |
| Seal committed, launch not dispatched | Revalidate permission/deadlines and finish the same reserved execution. A cancelled/expired reservation cannot launch. |
| Docker create/start reply lost | Reconcile the journal's exact engine operation/runtime through the adapter. Unknown or potentially late creation holds; never create a replacement from an empty process-local map. |
| Container running, manager restarted | Reattach observation/enforcement to that exact runtime if permission remains valid; otherwise stop it. Restart does not reset any clock or rerun argv. |
| Command may have run, result missing | Recover bounded evidence and engine observations. If command completion cannot be proved, retain interrupted/unknown status and require supported disposition. No automatic command retry. |
| Result committed, handoff reply lost | Return the identical result and idempotently finish one review checkpoint/handoff. Do not rerun verification or create a duplicate review. |
| Cleanup interrupted | Resume deletion of the same owned derived roots/runtime only after cessation and evidence retention; preserve the result and report cleanup owed. |

Cancellation durably fences future dispatch before sending stop. Timeout uses the
minimum of the applicable admitted command, stage, Job and permission deadlines;
preparation cannot extend them. The runner terminates local descendants, while
the manager stops and positively confirms the exact container through Docker.
A stop request, killed client or expired lease is not cessation. Unknown engine
state keeps the resource hold and supported reconciliation active. Apply the
selected bounded shutdown policy (including DESIGN LIM-5's separately reported
120-second shutdown attempt where applicable); do not claim a hard bound during
engine/service failure.

Retain partial logs and structural facts on every ending. Capture streams with
bounded spooling, explicit truncation and safe artifact references; never inject
raw child output or exception prose into canonical result records. Evidence is
untrusted and may itself contain sensitive source data even without credentials.
Promote required evidence to durable manager custody before deleting scratch.
Cleanup names only this execution's derived view, home, scratch, build roots and
stopped runtime. It never deletes the sealed candidate, original failure, review
history, provider home or unrelated Job data. Cleanup failure remains visible;
it cannot erase a valid result or release uncertain runtime ownership.

## Retained verification recovery

Use DESIGN REC-8 and the existing retained recovery admission. The authenticated
owner selects the exact original failure/candidate and corrected verifier context,
image, argv, finite profile and linked verification/review scope. Design approval
for this feature is not that field recovery decision. Admission validates retained
bytes through their owning custody API and original writer cessation/exclusion.
The verifier uses the same seal and OCI execution service as ordinary verification,
with fresh attempt/runtime identity and separate approved limits. Never redispatch
implementation or reinterpret the original producer's evidence as a new success.

For the field case, resolve the original Job/attempt and retained candidate head
above, then measure the tree and recover the original 36-test and six-control
selection. Missing evidence is a hold, not permission to guess commands or choose
a smaller set. Preserve the independent historical toolchain report alongside the
new native result. Label each result by the exact path actually exercised.

A passing recovery hands the unchanged sealed candidate and attributable result
to independent substantive review automatically. A renewed failed verification
produces the single new analysis/owner item prescribed by REC-8; another run needs
a new decision. Expiry after passing verification preserves that evidence for an
explicit review-only continuation, without rerunning a still-valid verifier.
Publication recovery under REC-9 remains distinct: this design does not revoke
its prohibition on repeating already-valid producer verification.

## Implementation and acceptance after approval

One bounded milestone is the joined ordinary handoff, shared managed verifier,
retained-recovery adapter and result consumption, followed by independent review.
No field deployment or historical outcome repair is implied. Expected affected
logical groups are `manager-pure`, `job_manager`, `tools-pure`, and a separately
selected `manager-engine` qualification. Final module ownership/registration must
be recorded with the implementation; test changes stay in `v12/python/tests`
except the necessary execution registry owner under `v12/python/tools`.

Follow `python/TESTING.md`: use prepared `just test-one` for focused cases and
`just test-group GROUP` for accounted selections, no ambient interpreter or full
suite by default. Retain collected/executed/passed counts, failures, errors,
required/optional skips, unrun cases, durations, log, JSON ledger and source
identity together outside the proposal. Focused unaccounted runs must be labelled
as such and cannot substitute for an accounted acceptance claim.

Required acceptance at real affected boundaries:

1. Deterministic provider delivery through the normal native producer adapter,
   completion, Docker cessation, custody seal, manager admission, OCI verifier,
   result intake and review dispatch. Do not substitute a manual `docker run`
   for this path. Record Job/stage/attempt, launch ID, seal/tree, image, argv,
   context and limits. Prove sealing precedes the first managed command even on
   nonzero verification and rejected producer output never launches one.
2. In the real verifier image, a nested fixture creates and executes files on
   disk outside Git, creates a private repository/venv and performs a build.
   Prove writable home/build/cache and exact-checkout prepared interpreter.
   Assert credentials, provider markers, host socket and sibling storage absent.
   Retain mount observations and commands; do not infer isolation from HOME.
3. Failed child command, missing executable, preparation failure, timeout with
   a surviving child, cancellation and manager interruption at create/start,
   command completion, result commit and handoff. Verify no duplicate effects,
   positive cessation or honest held uncertainty, partial evidence and cleanup.
4. Wrong candidate/input/image/argv/limits, changed operands on replay, malicious
   path/alias, unknown contract version and stale generation all refuse. Mutating
   the working view cannot alter the seal, proposal or another verifier's roots.
5. Retained recovery uses the identical service through its native admission and
   original custody, with no provider call. Verify one review handoff after pass,
   bounded failure disposition, review-only reuse and unchanged failed attempt.
6. After explicit field recovery selection, replay the retained nine-worker
   candidate's original 36 focused tests and six concurrency controls through
   this native path. Report the actual identity chain and limitations. Historical
   independent Docker success is useful baseline evidence, not this joined proof.

Design-phase evidence: source inspection only, plus the required nonempty-document
check. No Docker execution, field recovery, test expectation change or product
implementation is claimed by this document. Its next consumer is independent
design review, followed by owner approval through the selected template.
