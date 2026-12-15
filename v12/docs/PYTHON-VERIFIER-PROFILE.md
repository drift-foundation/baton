# Named Python verification profile

Status: design approved at checkpoint 520cfe384a298f0e7153db62fd9ee9d8280ce723, 2026-12-05.
The implementation adds the versioned interfaces described below; field deployment
and real Docker mount qualification require their explicitly provisioned inputs.
The original design milestone deferred implementation behind MANUAL recovery.
The current owner task selects implementation after approval. It selects no field
deployment and changes no historical Job evidence.

## Objective and boundaries

A Job must select its verification environment independently of its coding
provider. Deliver `baton-python` first: Python meeting the selected project's
requirement, Git, pinned `just`, executable disk-backed scratch, and a prepared
venv matching the exact source lockfile, with `BATON_V12_VENV` explicitly set.
Before every new coding invocation, exercise the selected base in the actual
verification sandbox under its effective user, mounts and environment. Resolve
the project interpreter and execute a minimal just shebang recipe. Refuse coding
dispatch with an actionable verifier setup diagnostic if either fails.

After coding, verify the exact retained candidate in a fresh private view and
revalidate or prepare its environment against its own lockfile. A successful base
preflight is neither a candidate test result nor independent acceptance. Codex and
Claude selections must both use the same profile semantics. Additional languages,
databases, general workflow configuration and automatic mainline integration are
outside this proposal. Engine-dependent suites still need separately selected
capabilities; this profile does not supply a Docker socket to candidate code.

[DESIGN.md](DESIGN.md) remains normative, especially DB-1–7, TOK-1–12,
HOST-1–6, ART-2–9, SCH-1/1a, RUN-1/2, LIM and VER-1–5. Before implementing,
record owner approval and add the approved named-profile and pre-dispatch gate
requirements to DESIGN. Do not silently widen its frozen verification contracts.
The proposed preflight is an explicitly selected verification execution, not a
maintenance/permission-repair container or an added producer-completion gate.
The ordinary producer retains its one-container lifecycle and releases execution
ownership after confirmed cessation independently of verifier acceptance.

## Current entry points and gaps

Inspected source base: `88eaa23742b74fef86155e33fb339f6911681421`.
Paths below are relative to `v12/`; symbols name current ownership seams, not an
exclusive future edit list.

| Entry point | Present behavior and required extension |
| --- | --- |
| `python/src/baton_v12/job_manager/templates.py`: `resolve`, `submission_for_admission` | Resolves frozen templates and runtime role profiles; admission checks resolved bytes. Add a distinct verifier selection and its origin to a new supported request/resolution version, preserving exact replay. Role `profile_name` is not the verifier selector. |
| `python/tools/stage_execution.py`: deployment composition, serving `dispatch`/`launch` paths | Composes configured `private_verifier` through `deployment_ports`. Join the base-preflight gate to the shared coding-dispatch admission path, including corrections and MANUAL selected implementation; no CLI-only check. |
| `python/src/baton_v12/job_manager/review_driver.py`: managed verifier consumption; `worker_manager/private_verifier.py`: `require_candidate`, `Service.verify_candidate` | Manager-owned verification gates candidate consumption. Preserve this post-producer boundary and independent review; introduce a separately typed base-preflight operation, not a fake producer candidate/result. |
| `python/src/baton_v12/worker_manager/private_verifier.py`: `request`, `Service.advance`, `consume` | Closed request already binds source, image, profile digest, lock/environment digests, command and limits. Existing purposes are ordinary, independent-review and retained-recovery, not base-preflight. New semantics require a new version or separate closed companion contract. |
| `python/tools/private_verifier_storage.py`: `compose`, `deployment_ports`; `private_verifier_source.py`: `GitSource` | Source and custody ports create exact views; trusted deployment factory supplies service/admission. Extend these owners for profile resolution and selected-base inputs; do not move Git/source interpretation into generic manager code. |
| `python/tools/private_verifier_engine.py`: `Engine.launch`, `_exec`, `observe` | Separate provider-free Docker execution with explicit non-root UID/GID, closed mounts, no network, bounded preparation/command, journaled dispatch and confirmed stop. `observe` already sets `BATON_V12_VENV=/scratch/venv` and offline pip variables. Add measured readiness probes and typed setup outcomes here, shared by base and candidate paths. |
| `worker/Dockerfile.verifier`, `worker/verifier_prepare.py` | Immutable base is expected to supply Python, venv/pip, Git, build tools and pinned just. Preparation measures candidate lock, loads image-owned environment helper, binds candidate metadata, and prepares `/scratch/venv`. It currently does not establish a named project/Job selection or a pre-coding just shebang gate. |
| `python/tools/environment.py`: `observe`, `setup`, `interpreter` | Detects absent, foreign, broken, incompatible, incomplete and stale environments; hashes `requirements.lock`, reads `requires-python`, refuses ambient fallback. Reuse these semantics. A marker alone is not an independent installed-package integrity proof. |
| `python/src/baton_v12/verification_context.py`; `python/src/baton_v12/job_manager/retained_verification.py`; `python/tools/recovery_execution.py` | Declared views/import roots and retained recovery are existing consumers. Preserve source/layout validation and historical recovery operands. Do not silently apply new defaults to old retained Jobs. |
| `python/justfile`, `justfile`, `python/TESTING.md` | Supported focused tests resolve the prepared interpreter. `test-one` uses a shell line; other recipes use shebang scripts. Passing `test-one` alone therefore cannot prove executable scratch. |

Provider Dockerfiles remain responsible for provider runtimes. A tool happening
to exist in a Codex or Claude image is not evidence that the selected verifier
has it. Likewise, successful host `just setup` says nothing about the verifier's
UID, filesystem flags or installed venv.

## Selection and frozen provenance

Introduce one closed deployment-owned registry of verification profile revisions.
The first public name is `baton-python`, initially revision 1. The registry maps
that name/revision to an immutable profile digest and installed image/toolchain
capabilities, never to a caller-supplied module, arbitrary environment or image tag.

Resolution precedence is explicit Job selection, then the selected Job-template's
configured default, then the selected project's configured default. If none is
present, refuse new profile-aware coding Jobs with `profile-missing`. An unknown
or unavailable explicit selection refuses; it must not fall back to a default.
This precedence is proposed for approval, not a claim about today's schemas.

Expose a `verification_profile` selection in new ordinary creation/template
operands and supported direct/queued CLI creation. An operator selects a name
and, optionally, installed revision; omitting revision resolves once. Display the
resolved name, revision, digest and origin (`job`, `template-default`, or
`project-default`) in creation readback and read-only Job detail. Do not overload
provider selection, execution-limit control profiles or source profiles.

Admission retains original operands, resolution, project/template identity and
configuration revision before effects. Exact replay returns that selection even
if defaults later move. Re-derivation before admission detects configuration drift;
a partially admitted request resumes its frozen snapshot. Corrections, restarts,
review and explicit retained verification keep the admitted profile. Changing a
profile for an existing Job requires an explicit supported owner selection with
new provenance; this increment supplies no automatic retroactive change.
Historical Jobs retain their current contracts and receipts, with an explicit
legacy/unselected readback where necessary. Unsupported new versions refuse.

The resolved profile binds image digest/platform, trusted entrypoint/helper
versions and provenance, Python requirement policy, lock/metadata paths, offline
wheel input identity, permitted command/context policy, UID/GID and mount policy,
closed environment, resource limits and preflight revision. Runtime mounts and
source fingerprints are bound in the particular execution request. Both coding
providers resolve the same verifier; provider changes never change this binding.

## `baton-python` environment contract

The initial profile is for this Baton repository layout, not arbitrary Python
project discovery: metadata at `v12/python/pyproject.toml`, hash-locked dependencies
at `v12/python/requirements.lock`, resolver at `python3 -m tools.environment
interpreter` with cwd `<view>/<candidate_destination>/v12/python`. Require Python
at least 3.13 and satisfying the selected metadata; reject unsupported requirement
syntax rather than guessing. Preserve declared command cwd and import roots for
the actual test command; they need not equal the resolver cwd.

Supply the reviewed provider-free verifier image, including Python/venv/pip,
Git, just and Bash (repository shebang recipes use `/usr/bin/env bash`). Pin the
actual toolchain/image and offline wheels through deployment artifacts; dependency
wheels and populated environments do not belong in the checkout or proposal.
The sandbox has no provider credentials, provider home, authority store, canonical
writable source, sibling workspace or engine socket, and no network.

Use private disk-backed `/work`, `/scratch` and `/home/verifier` roots with the
configured non-root UID/GID, read-only sealed `/input`, and separately retained
bounded evidence. `/scratch` must be writable and executable; writable tmpfs is
insufficient. Keep fixture scratch outside all Git repositories, including alias
and enclosing-repository checks. Mount validation and probes run outside DB
transactions under the existing resource owner. Do not remount, chmod foreign
roots or fall back to `/tmp` to bypass a failed requirement.

The fixed environment includes `BATON_V12_VENV=/scratch/venv`,
`TMPDIR=/scratch/tmp`, `BATON_V12_DISK_ROOT=/scratch/tmp`,
`BATON_V12_STACK_TEST_ROOT=/scratch/tmp`, private XDG cache/state and pycache,
fixed HOME/PATH/LANG, `PIP_NO_INDEX=1` and the selected immutable wheel directory.
Set just's supported temporary-script directory explicitly to `/scratch/tmp`
(e.g. `JUST_TEMPDIR`, qualified against the pinned just version); retain its
effective value. Candidate `.env`, inherited Python/Git variables and user site
packages must not override these values. Derive PYTHONPATH only from admitted
import roots; use a clean interpreter environment for setup/probes.

Prepare with the image-owned environment helper, rebinding only its validated
metadata and lock paths to the exact materialized source, as `verifier_prepare.py`
already does. Do not execute candidate setup hooks with host privilege. Run
hash-enforced installation offline under the verifier user with bounded resources.
Missing wheels or incompatible platform fail actionably; no network relaxation.

An absent owned destination is prepared before readiness is evaluated. Incomplete
owned preparation may resume under its exact operation. A stale lock requires a
fresh private environment; do not retain extra old packages by layering a new lock
on an old venv. Foreign, moved or broken environments are preserved and refused;
select a fresh owned destination through the preparation owner. Never delete an
unclassified root. The installed dependency inventory, import smoke and `pip check`
join the lock marker and executable interpreter probe as readiness evidence.

For this increment use fresh private environments for separate verification
executions, not a shared writable venv cache. Offline immutable wheel reuse is
sufficient. Do not relocate a populated venv: its marker and scripts bind its path.
Preparation and probe durations count in the existing admitted stage/Job clocks
and bounded verification preparation allowance. Measure the whole startup path
against DESIGN OBS-0's 60-second requirement; report a gap if not met, rather
than excluding setup time. No timeout extension or hidden retry is implied.

## Base preflight and coding dispatch

1. Resolve and freeze the profile through ordinary admission. After current phase
   selection, dependency/authority checks and exclusive ownership, the source
   driver binds the exact selected coding input: initial accepted base, or the
   exact approved correction/recovery checkpoint. It seals a separate private
   verification input including the declared inputs and context. No scan of a
   provider's concurrently writable workspace is allowed.
2. Journal one preflight operation tied to Job, phase, prospective coding
   invocation, source seal/base/tree, profile/toolchain and sandbox-policy digests.
   Give this operation its own verifier execution identity and resource token;
   it is not a provider attempt or a synthetic candidate acceptance receipt.
3. Launch the actual selected verifier sandbox using the same engine, UID/GID,
   mounts, environment, image and preparation implementation as final verification.
   Validate disk backing and path exclusion, create owned probe directories, and
   prepare the exact base environment. A host-side availability check or a probe
   in the coding container cannot satisfy this step.
4. Under that sandbox user resolve `git`, `just`, Bash and Python, observe their
   versions, and invoke the project interpreter resolver from its project cwd
   with explicit BATON_V12_VENV. Execute the returned interpreter for a minimal
   version/import smoke. Require it to resolve to the intended prepared venv.
   Because the project resolver is source code, its success alone is insufficient:
   the trusted helper independently checks the metadata, lock and venv identity.
5. Write an image-defined minimal justfile in owned scratch and invoke pinned
   just with that file and scratch working directory. The recipe must be a real
   `#!/usr/bin/env bash` shebang recipe that executes the resolved venv Python and
   produces a fixed success token. Verify execution and token, not just parsing
   or `just --version`. Do not run it as `bash <script>`, which bypasses noexec.
   Check the actual temporary-script path uses the configured executable root.
6. Retain bounded probe evidence and engine-observed exits, stop and positively
   settle the exact verifier container. Publish ready only with all required
   checks and cessation confirmed. Unknown engine state holds ownership and
   coding dispatch; a zero helper exit alone is insufficient.
7. Immediately before coding dispatch compare the preflight binding to the
   current selected source, profile, sandbox policy and invocation, and recheck
   cancellation, deadlines, phase selection and authorization. A mismatch refuses
   stale readiness. All coding-dispatch paths must consume this gate, including
   continuation/correction and provider reselection. Design/research-only turns
   do not acquire a coding gate merely because they use a provider.

The preflight container ends before coding starts; final candidate verification
uses a new private sandbox with the same frozen policy and repeats the actual
checks. This avoids leaving a mutable verifier alive across an unbounded coding
turn. A receipt is not a promise that a future mount or environment stays valid.
Exact completed replay reads the original evidence; uncertain create/start/exec
never dispatches again speculatively. Reconcile or expose a held operation through
existing lifecycle owners. Setup repair requires a supported new operation after
settlement; status reads cannot prepare environments or schedule retries.

## Candidate verification and failure classification

After producer cessation and exact candidate custody, the source driver measures
the candidate lock and Python metadata. Bind those digests alongside candidate
head/tree/seal, declared inputs, profile and effective environment in the candidate
verification request. A changed lock invalidates base-environment evidence even
if source paths are identical. Prepare the new lock in the fresh sandbox; missing
artifacts refuse setup while preserving the candidate and original producer facts.
A changed Python requirement is checked against the selected toolchain, never
silently solved by switching images. Deleted or malformed lock/metadata refuses.

Repeat interpreter and shebang probes before the admitted verification command.
An unchanged lock still requires checks of the actual fresh environment. Only then
run the exact admitted command with its selected cwd/import roots and timeout.
Use existing accounting and result consumption. Review receives the exact candidate
and candidate-bound verification evidence; base preflight cannot substitute.
Independent review and retained-recovery consumers use the same selected profile
without inventing success or changing historical failed results. The separate
MANUAL external-evidence path retains its explicit owner-supplied provenance and
is not converted into an adapter-observed pass by this feature.

Add a closed versioned setup diagnostic alongside existing result semantics.
Do not insert free-form exception text into frozen durable result shapes. A setup
refusal has context refused, command not-run and no candidate test exit status;
preparation/probe exits are separate observations. A genuine started test failure
keeps the current managed-verification-failed behavior. Setup failure must not
trigger an automatic coding correction/analyst turn as though tests found a defect.

| Safe cause | Action presented to operator |
| --- | --- |
| `profile-missing`, `profile-unavailable` | Select an installed verification profile or configure the project/template default before new admission. Show selection origin and required revision. |
| `tool-unavailable`, `python-incompatible` | Provision the required immutable toolchain revision; name the missing tool or required/observed Python versions. |
| `venv-absent`, `venv-incomplete`, `venv-stale` | State that bounded preparation failed or was not available; supply the exact lock digest and preparation evidence locator. Resume supported owned preparation after settlement, not ambient Python. |
| `venv-foreign`, `venv-broken` | Preserve that environment; provision a fresh private environment through the verifier preparation owner. |
| `lock-invalid`, `wheels-unavailable`, `dependency-invalid` | Identify the lock/input digest and failed preparation step; provision hash-matching offline artifacts or correct candidate metadata through ordinary review. |
| `scratch-not-disk`, `scratch-unwritable`, `scratch-noexec` | Provision disk-backed writable executable scratch for the recorded verifier UID/GID; re-run the preflight under a new settled operation. |
| `interpreter-probe-failed`, `shebang-probe-failed` | Show the failed probe and bounded sanitized evidence; repair the selected environment. Do not diagnose every permission error as noexec without evidence. |
| `setup-timed-out`, `runtime-uncertain` | Show elapsed/bounded timing and exact unsettled runtime/operation; use supported reconciliation and preserve the dispatch hold. |

The visible headline is “Verifier setup error: <safe cause>”, with Job/phase,
profile/revision, base or candidate fingerprint, failed step, expected versus
observed structural fact, and supported next action. Say whether coding or test
command started. Retain stdout/stderr only as bounded protected evidence; public
records carry safe enums, digests and locators, no credentials, arbitrary child
prose or absolute host paths. Container-internal paths may explain the failing
setting. Unknown cause stays unknown with evidence rather than a guessed diagnosis.

## Focused verification plan after approval

Declare affected logical groups `job_manager`, `manager-pure` and `tools-pure`;
add `verifier-qualification` only for the separately selected real sandbox qualification.
Follow [python/TESTING.md](../python/TESTING.md). No test changes or suite runs are
part of this design deliverable. Proposed tests stay in `python/tests`; register
any new module exactly once in one execution registry and logical group during
implementation. Registry changes are implementation support, not permission to
remove existing required coverage.

| Boundary | Required positive and negative evidence |
| --- | --- |
| Selection/admission | Job override, template default, project default, absent/unknown revision refusal; identical verifier under Codex and Claude; changed default after admission does not change replay; direct and queued admission agree. |
| Dispatch | Real owning dispatch composition with deterministic fake providers: missing/unpreparable venv, stale unrepaired venv, noexec scratch, missing just/Git, wrong Python and failed shebang all produce zero coding invocations and actionable diagnostics. A successfully prepared absent/stale environment opens the gate once. |
| Ready base | Execute project interpreter resolution and actual minimal shebang recipe as the effective verifier user. Passing tests must assert both probes happened before the fake coding provider was invoked. |
| Candidate lock | Unchanged lock revalidates; changed lock prepares exact new dependencies, removes no retained data and uses no old venv; unavailable wheels, lock deletion, metadata change or inconsistent digest refuses before test command. Candidate bytes remain unchanged. |
| Safety/replay | Cancellation/deadline between probe and dispatch; source/profile/mount drift; wrong-attempt receipt; concurrent dispatch; lost create/exec replies and restart. Prove no duplicate provider invocation, no speculative verifier retry and no release on unknown cessation. External I/O probes verify no DB transaction surrounds preparation/engine work. |
| Results | Setup refusal differs from failed test, timeout and acceptance. No correction on setup error. Base receipt cannot satisfy candidate result intake. Review and retained recovery preserve exact candidate and attribution. |
| Both provider choices | Use normal provider boundary fakes with actual shared selection, dispatch, source, verifier and result owners for Codex and Claude. Same pass/fail matrix and same profile digest; do not infer live model coverage. |
| Actual mounts | Once selected for implementation qualification, real disposable Docker verifier runs prove executable disk scratch succeeds and a deliberately noexec disk mount fails the just shebang probe under the non-root UID/GID. Also exercise wrong ownership and tmpfs refusal. No model calls are needed to answer these kernel/toolchain questions. |

Start with focused modules near `tests.tools.test_environment`,
`tests.tools.test_private_verifier_host`, `tests.manager.test_private_verifier`,
`tests.manager.test_verification_context`, `tests.manager.test_verification_views`
and `tests.job_manager.test_templates`, plus the affected dispatch/admission tests.
Use `just test-one <exact-module>` and then affected `just test-group <group>`
from `v12/` on the prepared interpreter. Select the engine cases separately; do
not run the full suite or live models merely because this is a verifier change.
Retain log, JSON accounting ledger, source identities, environment header,
collected/executed/passed counts, all failures/skips/unrun cases and measured
preparation/probe/test/settlement durations together. A simulated noexec error
checks classification; only the actual mount test proves kernel enforcement.

Retained Jobs `02b6b44a` and `cfa0f3fb` are required regression examples. Neither
identifier appears in this source checkout's `v12` or `work/records` material;
this proposal does not claim to have inspected their runtime evidence or assign
a particular failure to either. Before implementing their fixtures, retrieve each
through supported retained-Job reads and pin full UUID, provider selection,
source/base/candidate, command/cwd, image/user/mount/environment, observed failure
and evidence digest. Preserve the historical records and use sanitized replay
fixtures, not a restart of either live Job. Reproduce each actual setup failure
on the old behavior, then prove the new gate reports it before coding dispatch
and that corrected setup proceeds for both provider selections. If retention is
unavailable, report that precise evidence gap; synthetic cases remain synthetic
and do not count as replaying those Jobs.

## Delivery sequence and review gate

This document is the first bounded milestone. Independent design review should
assess completeness, selection precedence, frozen-version compatibility, lifecycle
ownership, actionable diagnostics and the test matrix. Owner approval must pin
these choices and update DESIGN before dependent implementation. Existing MANUAL
recovery work retains priority; this proposal neither advances nor repairs it.

After approval and the sequencing gate, implement selection/provenance and the
shared sandbox preflight, then join coding dispatch and candidate revalidation,
then run the focused matrix and obtain independent review of exact bytes. The
finished implementation must demonstrate both provider choices, missing/stale
venv and noexec cases, candidate lock changes, and retained regression examples.
Deployment/image preparation is a subsequent explicitly selected operation. No
additional language/database profile is added without demonstrated demand.


## Implemented interfaces and qualification inputs

Profile-aware template requests/resolutions use `/2`; ordinary project creation
uses `baton.v12.project-job-request/2` and start-work uses `/2`. Existing `/1`
operands and results replay unchanged. `job create --verification-profile
baton-python [--verification-profile-revision 1]` selects explicitly;
`--verification-profile-default` selects template/project precedence without an
explicit override. The same request enters direct and queued creation. Status
and Work detail report the frozen selection or `legacy-unselected`.

The deployment's existing `private_verifier.configuration.profiles` supplies a
closed `baton.verification-profiles/1` registry; multiple projects can supply
`private_verifier.configuration.profiles_by_project` keyed by selected project
UUID instead. A mismatched project registry refuses. See
`job_manager/verification_profiles.py` for exact members. It binds its project,
configuration revision, installed profile revisions and defaults. Sandbox/context
policy digests are those of that module's closed policy documents; request
`environment_digest` binds its fixed environment and `limits.decision_digest`
must equal the profile's admitted limits decision. Wheel identity is the digest
of a canonical JSON object mapping each immutable wheel filename to its
`sha256:` content digest. Image preparation must supply Bash and the exact
`just_version`, along with Python/venv and the locked offline wheels.

The trusted deployment factory still supplies the ordinary `Service` and retained
request capability. Its source admission capability additionally implements
`preflight(stage, job, profile)`, returning the exact separately typed
`baton.verifier-base-preflight/1` request, sealed `task_bytes`, `sealed`, `pinned`,
`seal_root` and immutable `objects`. This capability must bind the current
approved coding checkpoint and authorize the same prospective invocation on each
call, including cancellation/deadline checks. It must not read a provider's
writable checkout. `GitSource.prepare_base` materializes and seals that input;
`StageExecution.dispatch` consumes its settled readiness and revalidates admission
before coding. `Service.authorize_coding` also checks the current admission and
original stage/Job deadlines after verifier settlement. A replay timing record
reports replay time and does not claim to observe the original whole startup.
Profile-aware candidate requests use `baton.private-verifier-request/2`.
The producer task/output must already use the managed verification contract;
a selected profile never converts legacy producer evidence into managed success.

The new image-owned `verifier_probe.py` is copied by `Dockerfile.verifier`.
Preparation checks the effective scratch mount, an actual just-generated shebang,
exact dependency inventory and `pip check`, the source resolver, the independent
prepared interpreter identity and a second shebang using that interpreter.
Source lock and metadata digests are measured afresh for each candidate. Stale,
foreign or broken destinations are preserved and require a fresh private runtime;
an incomplete environment resumes only against its original lock. No shared
writable venv cache or automatic remount is introduced.

`Storage.setup_diagnostic` reads the separate closed
`baton.verifier-setup-diagnostic/1` record. Its safe cause and engine-observed
preparation exit are separate from candidate test status. Setup errors hold the
original result, report that tests did not start and request repair under a new
settled operation. They do not create managed test-failure/correction results.

Real mount qualification is the separately selected module
`tests.tools.test_python_verifier_engine`, registered once in the selected-only
`verifier-qualification` group, which `test-all` and the release gate exclude.
It requires an already built immutable `BATON_PROFILE_VERIFIER_IMAGE`, explicit
`BATON_PROFILE_DOCKER_SOCKET`, executable disk scratch via `BATON_V12_DISK_ROOT`,
a provisioned writable noexec disk root via `BATON_PROFILE_NOEXEC_ROOT`, and a
non-root caller. It creates only disposable labelled containers, builds no image,
changes no mount flags and calls no model. Missing prerequisites fail rather than
skip. Run `just test-group verifier-qualification` only when these
capabilities are selected. Local helper timing and deterministic Docker API
fixtures do not qualify the real Docker image, mounts or whole startup path.

The retained historical Job facts supplied by clarification sequence 33243 live
in `python/tests/tools/python_profile_retained_jobs.json`. Their commands, exits,
identities and digests are preserved. Effective user/mount/environment and failure
causes remain unobserved. Tests combining these commands with setup faults are
explicitly synthetic, as the clarification requires; they do not reconstruct a
historical cause from an exit code.
