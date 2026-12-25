# Testing v12

This is the durable guide to running, selecting and accounting the v12 Python
test suite. Following it is required for anyone doing v12 test work (see the
repository `AGENTS.md`, "V12 test execution policy"). It describes what the
runner and the `justfile` actually do today; limitations are named as such.
Transient Work ids, current failure counts and run history live in the owning
Work dossier, not here.

## 1. Where to run

Run the supported test commands from `v12/`. They are visible in `just --list`:

```sh
cd /path/to/baton/v12
just test-group authority
# or, from the repository root:
just --justfile v12/justfile test-group authority
```

The version-level recipes forward to the existing runner, preserving selection,
arguments, accounting and exit status. Existing focused commands from
`v12/python/` remain supported. In `v12/`, `just test` runs the complete
supported suite; bare `just` lists commands. Legacy prototype test recipes
are no longer exposed by the version-level justfile.

## 2. Prepared environment and prerequisites

All three test entries run on the PREPARED interpreter, never the ambient one.
Prepare it once from `v12/` with `just setup` (see `v12/justfile`); the
recipes resolve it through `python3 -m tools.environment interpreter` and
refuse when it is missing. The prepared environment installs the exact
hash-locked `requirements.lock`, so the validator the tests exercise is the one
the distribution pins (an ambient `jsonschema` of another version is exactly
the kind of silent drift this avoids).

Prerequisites by what you run:

| need | for | how it is checked |
|---|---|---|
| Python ≥ 3.13 | everything | the prepared environment refuses otherwise |
| `just`, `git` | tools groups | tests that drive them resolve them on `PATH` |
| Docker daemon reachable by this user | `manager-engine` group, supervised group | engine fixtures ask the daemon; a required engine gate FAILS when it cannot run, it does not skip |
| a built bundle (`just build` from `v12/`) | `tools-packaged` group | `test-all` builds one unless `BATON_V12_STACK_DISTRO` names one, and sets `BATON_V12_STACK_PACKAGING_REQUIRED=1` so absence fails |
| `BATON_W32577_IMAGE_DIGEST=sha256:…` the reviewed, preloaded reference-worker image | supervised group, `test-all` | refused when unset |
| `BATON_V12_INITIAL_ACCESS_ENGINE=1`, `BATON_V12_PRIVATE_LINE_IMAGE=sha256:…`, `BATON_V12_WORKSPACE_GROUP=<gid>` | the four initial-access engine cases (`tests.manager.test_private_line_access_engine`) | the cases skip when the first is unset and assert the other two; they are REQUIRED coverage, so a skip there fails an accounted run |
| real (non-tmpfs) storage | workspace fixtures | `BATON_V12_DISK_ROOT` names it; otherwise `$TMPDIR`, then `/var/tmp` are tried; enclosing Git repositories refuse |

Limitation: `test-all` does not set the initial-access variables for you. Until
the operator-prepared image and workspace group exist, an accounted full run
reports those four cases as required skips and fails; that is the intended
truthful outcome, not a harness bug.

## 3. The three entries

Argument order is positional as shown; `JOBS` always comes last and may be
omitted (every available CPU) or lowered, never raised above the host's count.

```sh
# one or more exact unittest ids (package.module[.Class[.method]])
just test-one tests.manager.test_launch
just test-one tests.manager.test_launch.TheContextLaunchIsClosed.test_owner_launch_and_worker_reader_agree

# one logical group, with exact accounting
just test-group manager-pure
just test-group manager-pure 8          # lower the worker count to 8
just test-group manager-pure 8 /absolute/evidence/manager-pure.summary.json

# THE full supported run (normally an integration/nightly checkpoint): every
# REQUIRED group; selected-only groups run only through `test-group`
just test
# Optional log path (a relative one is resolved where you typed the command) and worker limit:
just test /abs/path/evidence/test-all.log 16
# Explicit log-oriented entry, using the same runner:
BATON_W32577_IMAGE_DIGEST=sha256:… just test-all /abs/path/evidence/test-all.log
BATON_W32577_IMAGE_DIGEST=sha256:… just test-all /abs/path/evidence/test-all.log 16
```

The optional third `test-group` operand writes the runner's exact JSON ledger;
retain it with the redirected log and before/after source identity. Omitting it
preserves the existing console-only behavior.

`test-one` is plain `unittest -v` on the prepared interpreter: no accounting,
no registry check, useful while editing one module. `test-group` and `test-all`
go through `tools/parallel_test.py` with `--account`.

For a focused group's JSON ledger, set `BATON_V12_TEST_SUMMARY` to an external
scratch path before `just test-group`. Retain its console log and source identity
alongside that ledger; this optional destination does not change selection.

With no LOG argument, version-level `just test` creates a unique log directory
under disk-backed, ignored `work/scratch/test-all/`. It retains the full log,
ledger and provenance there. Promote required acceptance evidence to the owning
dossier before relying on it for handoff; ignored scratch is not a backup.
All full-suite prerequisites above still apply, including selected image inputs.
The command does not install a nightly schedule.

Inside the internal `python/` justfile, the older `test` recipe is reference serial
`unittest discover` (no accounting, no partition; it is NOT the gate), and
`just parallel-test` is the unaccounted parallel runner.

## 4. Logical groups versus execution shards

Groups are what you SELECT and declare; shards are how the runner EXECUTES.

Discover group names without running tests:

```sh
just list-test-groups
```

The ten groups form an exact partition of the test modules, encoded once in
`tools/parallel_test.py` (`GROUP_MODULES`, `GROUP_PACKAGES`, `GROUPS`) and
checked mechanically before every run. Nine are REQUIRED; one is SELECTED-ONLY
(`SELECTED_ONLY_GROUPS`): it stays registered, partitioned and accounted, but
only `just test-group NAME` runs it. `test-all`, and therefore the release gate
(which `tools/release.py` derives from `GROUPS` minus that set), excludes it:

| group | contents |
|---|---|
| `authority` | `tests/authority` |
| `job_manager` | `tests/job_manager` |
| `integration` | `tests/integration` |
| `manager-pure` | `tests/manager` except the three carved groups below |
| `manager-engine` | the serial Docker engine gates (builds images, starts containers) |
| `scans` | the whole-universe inventories: boundary_inventory, dependencies, contracts_inventory, text_sweep, source_boundary |
| `tools-pure` | `tests/tools` except `tools-packaged`, the two dogfood engine gates (which are in `manager-engine`) and `verifier-qualification` |
| `tools-packaged` | test_packaging, test_packaged_creation, test_packaged_conversion, test_packaged_worker_images, test_packaged_release_commands, test_release_onboarding: examine a BUILT bundle |
| `supervised` | test_runtime_deadline_engine, run only through its reviewed supervisor |
| `verifier-qualification` | SELECTED-ONLY (owner ruling 2026-12-15): `tests.tools.test_python_verifier_engine`, the real Docker scratch qualification of an operator-built verifier image; needs `BATON_PROFILE_VERIFIER_IMAGE`, `BATON_PROFILE_DOCKER_SOCKET` and a noexec `BATON_PROFILE_NOEXEC_ROOT`, and fails rather than skips without them |

Execution registries are separate and also complete: every module is in exactly
one of PARALLEL_MODULES, SERIAL_MODULES or SUPERVISED_MODULES. A module in no
registry, in two, or in no group refuses the whole run before any test starts.

Shards: a parallel module is split one shard per concrete `TestCase` class
(the two inventory classes and the per-test-isolated
`AnOrdinaryManagedIntegration` and `OneManagedPreparationCompletes` flow classes
are split one method per shard, `METHOD_SPLIT`); every
shard is a fresh interpreter. A serial module is one shard, run alone after the
parallel phase, in registry order. The supervised module is run by its
supervisor script as one step. Shard results are presented in sorted order, so
stdout does not depend on completion order.

## 5. Parallel, serial, packaged and supervised behaviour

- Parallel modules must own nothing shared: no daemon, no image build, no
  fixed port, no shared name. Class fixtures stay within their class shard.
- Serial modules own the Docker daemon, built images and suite-global names;
  they run one at a time and never beside the parallel phase. If the parallel
  phase fails, the serial phase does not run unless `--keep-going` is passed
  (`test-all` and `test-group` pass it, so the accounting is complete).
- Packaged cases examine the bundle at `build/out/distro` or
  `BATON_V12_STACK_DISTRO`. With `BATON_V12_STACK_PACKAGING_REQUIRED=1` an
  absent bundle fails instead of skipping; `test-all` sets it.
- The supervised module is never selected as an ordinary shard. `test-all`
  (and `test-group supervised`) run its reviewed supervisor with the prepared
  interpreter; the supervisor owns the body and the container cleanup, and the
  module's ids count as executed only when the supervisor exits 0 and its body
  ran every one of them to OK. The run directory is kept beside the log.
- Isolation: a shard's stderr goes to its own file; children run in their own
  session so an interrupt reaps what they started; the result root is
  disposable and removed at the end.

## 6. Adding tests and keeping coverage complete

A new test module must be added to exactly one execution registry in
`tools/parallel_test.py` (parallel unless it owns an engine or a shared
resource) and will then fall into its group by package, unless you also carve
it into `GROUP_MODULES`. The runner refuses an unregistered module; the
regressions in `tests/tools/test_parallel_runner.py` check the real tree.

Do not bind another module's `TestCase` classes in your module's namespace
(`from tests.x.test_y import SomeCase`): `unittest` would collect them twice
and the collector refuses the binding module by name. Import the module and
reach the class as an attribute.

Fixtures that need real storage use `tests/manager/disk_roots.py`, which never
puts a workspace on a tmpfs. Clean up what you create; a case interrupted
mid-run leaves its root behind under the first disk-backed candidate.

Test collection, source-identity preflight and execution must work without
development dossiers, scratch directories or earlier run outputs. Keep fixed
reference inputs in `tests/fixtures/` and generate disposable setup data inside
the test workspace. A test of dossier behavior may create a synthetic
`work/records/` tree there. Historical paths may appear in citations.

A proof that reads PROVIDER OUTPUT (a transcript, a rollout, a CLI's event
stream) is tested against CAPTURED REAL output, not only hand-made records
(owner ruling 2026-12-24: a validator built from hand-made fixtures
refused every real transcript). The captured files live in `tests/fixtures/`,
sanitized by a maintained tool beside them that keeps types, member names,
structure and session links and replaces every other value
(`tests/fixtures/transcripts/sanitize.py` for the resume transcripts). Refresh
them whenever a release's worker CLI build changes; a refusal after a refresh
is a provider format change to review, not a fixture to hand-edit.

Declare any maintained input consumed from outside `v12/` in `CONSUMED_INPUTS`
in `tools/parallel_test.py`, with its consumers (section 9). A declaration
cannot turn a semi-transient file into a supported dependency.

## 7. Required versus optional skips

Every test is REQUIRED unless its exact id (or, for a class-level skip, the
fixture event id `setUpClass (pkg.module.Class)`) is listed in
`OPTIONAL_SKIPS` in `tools/parallel_test.py` with the owner's reason. An
accounted run prints every skip: `[optional skip]` for the registry's entries
and `[REQUIRED SKIP]` / `[FIXTURE SKIP]` for everything else, and the latter
fail the run. Do not add entries to `OPTIONAL_SKIPS` without an owner ruling
recorded in the owning Work.

## 8. Accounting: what "passed" means

`--account` (always on in `test-group` and `test-all`) proves the run against
the ids the tree declares:

1. Collection in child interpreters produces the expected set E over the
   selected registries (parallel, serial and supervised alike).
2. Every shard reports the ids that actually STARTED (recorded by the test
   result as each test begins), plus its failures, errors, skips, expected
   failures and unexpected successes. A class whose `setUpClass` skips or
   errors starts none of its tests; those appear as `[FIXTURE SKIP]` /
   `[FIXTURE ERROR]` and their tests as `[UNACCOUNTED]`.
3. `passed` is DERIVED: started ids minus every id with another outcome.
4. The run is OK only when
   `passed + optional skipped = collected` with zero failures, errors,
   fixture skips, fixture errors, duplicates, unaccounted or uncollected ids.

The last two lines of an accounted run are the counts and the verdict:

```
collected N, executed X, passed P, optional skipped K, required skipped R, failed F, errors E, fixture skips S, fixture errors G, duplicates D, unaccounted U
[accounting] N collected: P passed, K optional skips, F failures, E errors, U unaccounted -> OK|FAILED
```

Non-zero exit: 1 for any failing condition above or a failed phase, 2 for a
refusal (registry, group or collection problem; nothing ran), 128+signal when
interrupted.

Limitation: subtests report under their test's id; a test with one failing
subtest counts as one failed id.

## 9. Retained evidence and source identity

`test-all` writes the log you name (refusing a path under `/tmp`), a JSON
ledger beside it (`<log without .log>.summary.json`: every id by outcome, the
per-group counts and the phase summaries), the supervised run directory in the
same folder, and two source-identity documents.

The source identity is CONTENT-BOUND (`tools/source_identity.py`) and has two
parts, both rolled into one `content-digest` with `HEAD`:

- The SCOPE `v12/`: the SHA-256 of the bytes of every modified, added,
  deleted, renamed or untracked file under it. Two candidates with identical
  `git status` text and different bytes have different digests. Gitignored
  paths (so `v12/python/build/` and other generated outputs) are excluded.
- The DECLARED CONSUMED INPUTS (`--declared`: `CONSUMED_INPUTS` in
  `tools/parallel_test.py` plus each supervised module's supervisor): the
  explicit inputs the run executes, imports or reads. Every non-ignored file of each declared
  path is hashed WHETHER OR NOT git considers it changed, because `HEAD` binds
  only the committed version and an edited or untracked input would otherwise
  change what the run tested without changing its identity. A declared input
  that is absent in the checkout, or wholly gitignored, REFUSES the identity
  (exit 2) and so refuses the run before any test starts; after the run the
  same refusal fails it.

Everything else outside `v12/` — the Work records where a run's own evidence
lands, build outputs, `__pycache__` beside an input — is outside the identity
by construction. The per-file lists (`changed` and `consumed`, each file with
its digest and whether git tracks it) are in `<log>.source.json`; the identity
is taken again after the run into `<log>.source-after.json`, and a run whose
tested bytes changed under it reports `SOURCE DRIFT` and fails, because it no
longer identifies one candidate.

The log header also records the interpreter and validator versions, the Docker
server version, uid, CPU count, user-namespace capability, whether `/tmp` is
tmpfs, and the selected image and bundle. Keep the log, the ledger, the two
source documents and the header together; a passed count without its collected
count and content-bound source identity is not evidence.

Every fixture resolves THE CHECKOUT UNDER TEST from its own location
(`Path(__file__).resolve().parents[n]`), never from a developer's home or an
absolute path; the consumed record helpers do the same. So the declared inputs
are exactly what a relocated checkout needs: a copy holding only `v12/` and
the declared paths runs the fixture modules with no access to any other tree
(verified by running them from such a copy under `strace`; the owning Work's
evidence holds the recipe). A test that reads a file outside `v12/` through a
path that is not declared fails honestly in such a copy; declare it (section
6) rather than reaching for a known location. External resources a retained
record once used (a live instance directory, a credential registry) are not
repository inputs and are not assumed to exist.

Limitations: the identity covers files git can see under `v12/` and the
declared inputs; a dependency installed in the prepared environment is
identified by the lock the environment was installed from (`just setup`
records it), not by this digest, and the environment itself lives in the XDG
state directory, outside the checkout. The declaration is checked against
record paths spelled in test code (section 6) and against relocation only when
someone runs the copy check; a test that reaches a record through a computed
path needs declaring by hand.

### Retaining native worker evidence outside the source proposal

Native workers put full logs, JSON ledgers and source identities in
`/baton/out/attachments/` and list each file in `response.json`. The manager
seals those bytes under their SHA-256 digests, independently of the source
proposal's ordinary 1 MiB limit. Attachment bounds still apply (1 MiB per file,
4 MiB total); split larger logs into named parts without omitting content.
The checkpoint's immutable writer and frozen result bind the evidence to the
candidate. Review delivery includes the candidate identity and attachment
manifest. Accepted-verdict and integration reads revalidate retained bytes,
including after restart; historical verdict records are not rewritten.

New or changed files under Baton's generated-evidence root `v12/python/evidence/`
are refused on publication. Move them into response attachments and remove them
from the candidate delta. Unchanged historical archives and deletions are
permitted. `tools/landlock_sweep.py` follows this: in a worker its document
defaults to `/baton/out/attachments/landlock-sweep.json`, and a host record
under `v12/python/evidence/` needs an explicit `--output`. Any other directory named `evidence` (a project's `src/evidence/`,
fixtures below `tests/`) is ordinary source. This path rule does not classify
arbitrary file contents or authorize hiding logs under other names.
`review_response.read_digest(control, checkpoint_id, digest)` retrieves only
bytes bound to that checkpoint. Missing, changed or foreign evidence refuses:
restore the exact digest at the recorded custody locator from backup, or select
a fresh implementation and independent review. Never edit a retained manifest
to make changed evidence appear valid.

The focused native gate is `sh v12/python/verify-00G.sh` from the repository
root. It uses plain `python3 -B`, two workers and individual test IDs, without
a prepared venv or distribution build. Set `BATON_00G_SUMMARY` to an external
JSON path to retain its accounting and before/after source identity; retain the
console log beside it. It covers content-addressed attachment custody,
accepted review after restart, refusal/recovery, the 205157-byte archive-only
regression, maintained fixtures, and the unchanged ordinary proposal ceiling.

## 10. When a full run needs a selected checkpoint

Routine work verifies with `test-one` and `test-group` on the groups it
declares. A full `test-all` is an integration checkpoint: it is run when the
owning Work explicitly selects one, its log is retained in that Work's
evidence, and a retry after a fix is a NEW selected checkpoint, not an
automatic rerun. Declare the affected groups in the handoff and run only those.

**A release needs a full `test-all`** (owner ruling 2026-12-15, Job 04A).
`just release <version>` runs `just test-all` on the clean `main` commit in a
disposable clone (or reuses green evidence already recorded for that exact
tree) and certifies only when every group in `GROUPS` is green, the ledger is
OK, no skip falls outside `OPTIONAL_SKIPS` (the required engine cases
included), and the log's source-identity header names that commit with zero
changed files and an unchanged content digest. The five-group integration
batch is not release evidence. See `v12/docs/RELEASING.md`, "Installation and releases".

### Disk syncs are disabled for test runs

Owner ruling 2026-12-10 (Work 020). `just test-one`, `test-group` and
`test-all` run under `eatmydata` when it is installed, so `fsync` and
`fdatasync` are no-ops for the run's own processes. Profiling showed about half
of a slow test's wall time was SQLite and file syncs, and 16 parallel shards
queued on the shared disk: `tools-pure` took about 55 minutes with syncs and 6
minutes without, all 4557 tests passing. No test depends on surviving a power
loss, and deployed Baton keeps full syncs. Set `BATON_V12_TEST_SYNC=1` to run
with real syncs; without `eatmydata` the recipes run exactly as before.

### Slow end-to-end classes stay out of implement/review loops

Owner ruling 2026-12-10. Implementers and reviewers never run a whole logical
group (`just test-group ...`), and never run the classes below unless the Work
changes their own test files or the code they exist to cover. Select the
individual test ids for the touched behaviour instead; wide group runs happen
only at host integration, compared against main's baseline.

| Class | In-group seconds (2026-12-10) |
| --- | --- |
| `tests.tools.test_execution_limits.TheComposedHostVerificationUsesTheJobsCeiling` | 2472 |
| `tests.tools.test_owner_phase_start.OwnerPhaseStart` | 1956 |
| `tests.tools.test_nine_worker.Comparison` | 1814 |
| `tests.tools.test_scheduler_trace.TheComposedOwnersSupplyAuthorizedTransitions` | 1608 |
| `tests.tools.test_provider_selection.SelectedCase` | 1165 |
| `tests.tools.test_dependency_observation_growth.ServingSweepsDoNotGrowObservations` | 1058 |
| `tests.tools.test_stage_execution.TwoBoundJobsTraverseServingAndCorrection` | composed by several of the above |

Most of this time is waiting and contention, not CPU: the first class takes
229 s alone and about 11 times longer inside a 16-shard group. Work 020 owns
finding and removing that waiting; remove a class from this table when its
cost is fixed.


## Git fixture isolation

Before importing test modules, `tests.git_isolation.preflight` rejects temporary
and explicit disk/stack roots beneath any Git repository (including gitfiles,
symlink aliases and bare layouts), inherited Git repository redirection, source
exports that discover an enclosing checkout, and linked/shared source metadata.
The disk-root helper rechecks each selected path and never falls back to the
checkout. Explicit unsafe roots fail; they are not silently replaced.

Use disk-backed fixture roots outside every repository. A disposable source copy
inside a checkout needs its own independent `.git` directory; a linked worktree
is not independent. An export outside every checkout may have no repository.
Each fixture that mutates Git must create/verify its own repository before the
mutation and must not override these boundaries with a source-checkout cwd or
Git environment. Preflight is a guard against accidental discovery, not a
sandbox against deliberately redirected subprocesses or concurrent path changes.
When a fixture changes root settings after import, call `require_fixture_root`
before allocating or invoking Git. Read-only HEAD/index checks cannot establish
that refs, objects, packs, configuration or FETCH_HEAD were unchanged.


### MANUAL direction offline smoke

`sh v12/python/verify-manual-direction.sh` from the repository root is a selected
portable smoke of the production input-to-review validator and exact dependency
binding. It uses the worker's Python, requires no prepared host venv, Docker or
network, and never executes a temporary file. It is not a substitute for the
focused prepared-interpreter tests of owner admission and custody. Those tests
belong to `job_manager` and `tools-pure`. The `test-one` recipe uses a normal shell
line so no executable temporary shebang file is needed in restricted workers.


### Operation document depth smoke

`sh v12/python/verify-document-depth.sh` uses the worker interpreter and production
validators, canonicalizer, Job/control stores and retained-candidate review Start.
It checks root-zero depths 8, 9 and 16, refusal at 17, historical canonical vectors,
and separate-process replay without another admission. The Start fixture uses a
deterministic nine-worker pool and simulated engine/provider boundaries; it makes
no live calls. Git and the worker's installed Python dependencies are required.
Focused prepared-interpreter coverage belongs to `authority`, `manager-pure`,
`job_manager` and `tools-pure`; the smoke does not replace that coverage.

### Response preflight offline smoke

`sh v12/python/verify-response-preflight.sh` exercises the production response
collector and phase validators, including deterministic in-turn corrections
and one post-turn repair on the same attempt. Selected Claude and Codex fixtures
exercise the progress-only/missing-response case through real worker and settlement
paths, successful repair, BLOCKED repeat failure, attribution, phase contracts,
replay exclusion and original deadlines. Set `BATON_RESPONSE_PREFLIGHT_SUMMARY`
to retain its exact JSON accounting ledger. It needs no network, engine or
executable temporary files. See [RESPONSE-PREFLIGHT.md](RESPONSE-PREFLIGHT.md)
for the delivered command, limits and separate image rollout verification.
Focused coverage belongs to `manager-pure` and `tools-pure`.

### Large TUI snapshot smoke

`sh v12/python/verify-large-tui-snapshot.sh` exercises a deterministic snapshot
above 4 MiB through the production `baton-v12-stack tui` dispatcher in a private
pseudo-terminal, including tail-Job detail and refresh. It also checks complete
Job/Work retention, filters, full-identity selection, explicit finite limits and
failed-refresh preservation/recovery. No engine, provider or live instance is
used. The portable default uses the worker interpreter and source dispatcher;
set `BATON_LARGE_TUI_COMMAND` to an absolute built `baton-v12-stack` executable
to exercise the same checks against the frozen installed-layout command.
The script uses `/scratch` when available to avoid small worker tmpfs limits.
Prepared-interpreter coverage is `tests.tools.test_job_tui.LargeSnapshots` in the
existing `tools-pure` group and execution registry; the smoke does not replace it.

### Stable compact Work ID smoke

`sh v12/python/verify-stable-work-id.sh` exercises the compact operator-facing
Work ID end to end with real Authority/Job/Control stores and the installed
creation fixtures: assignment at capture and at every other Work creation,
collision extension that never renames an existing Work, exact-match compact
resolution across `job status J`, labels, threads, discussion, tags, prerequisites
and `start-work`, Work-attached threads/discussion/tags surviving nomination on
the same Work row, and the TUI index/detail and plain viewer putting the ID
first on wide and 60-column terminals, including under the archive filter and
against a snapshot an earlier producer published. No engine, provider, network
or prepared venv is used; `/scratch` backs the disposable stores when writable.
Prepared-interpreter coverage is `tests.authority.test_work_display` in
`authority` and `tests.tools.test_stable_work_id` in `tools-pure`; the smoke
runs exactly those modules.

### Historical prelaunch owner completion smoke

`sh v12/python/verify-prelaunch-done.sh` exercises the installed owner command
against a first design-review preparation failure, with real stores and
deterministic engine/provider fixtures. It checks preserved failure and review
history, future launch exclusion, exact replay, and refusal for missing evidence,
start uncertainty, live execution, cleanup holds and unrelated unsettled episodes.
It also reproduces implementation episodes 2 and 3 expiring before claim: exact
offer/episode/allocation proof, preserved history and replay, and refusal of
missing, contradictory, claimed, outstanding or unsafe-cleanup evidence. A
verified exception alone does not mark the Job DONE. It further reproduces the
accepted half of that shape: episodes 2 and 3 accepted during admission whose
frozen claim identities the Authority retired at the settlement deadline
(episode ending `settlement-expired`, revision 3; allocation release_reason
`settlement-expired`; no runtime), followed by a later retained correction
attempt, successful owner DONE, exact replay and archive, and refusal of
committed/indeterminate claims, inconsistent or missing retirement proof,
outstanding releases and pending cleanup; `expired` and `settlement-expired`
are never equated. The script refuses when the settlement-expiry cases are not
collected. Set
`BATON_PRELAUNCH_DONE_SUMMARY` to retain its collected/executed JSON ledger.
It requires Python dependencies and Git, but no daemon or live provider. Focused
prepared-interpreter coverage is `tests.tools.test_owner_phase_start.PrelaunchDone`
and the existing owner completion/dependency tests in `tools-pure`.

### TUI Work search smoke

`sh v12/python/verify-tui-work-search.sh` drives deterministic exported snapshots
through the production TUI session and curses dispatcher. It covers filtered
Work name/canonical ID searches, repeated highlights, offscreen next/previous
navigation, refresh identity, no hits and clearing. Fixtures use private temporary
roots and never write worker response files. No live services are used. Prepared
coverage is `tests.tools.test_job_tui` in `tools-pure`.

In the index, `/` opens search and Enter commits it. While a nonempty search is
active, `n`/`p` navigate matching Works in display order with wraparound; Esc clears
search while retaining filters. `/` edits the query (Backspace erases characters;
Enter on an empty query also clears). `L` edits space-separated label filters,
for example `+focus` or `+focus -waiting`; an empty label expression clears only
that filter. Project and archive filters remain independent. Search is literal
and case-insensitive, uses Work names and Work IDs, and never matches Job UUIDs.

### Exact nomination commit smoke

`sh v12/python/verify-nomination-commit.sh` exercises installed owner admission,
real stores and Git repositories, immutable task delivery and worker checkouts.
Engine and provider boundaries are deterministic fixtures; no live calls are made.
It covers missing/invalid/unavailable pins, request conflicts, exact and interrupted
replay, and successive nominations with different commits on one instance.
It uses the worker interpreter and installed dependencies; prepared-interpreter
focused coverage belongs to `tools-pure` and `job_manager`. Fixture response/output
paths remain in private fixture roots, separate from the worker's `/baton/out`.
Set `BATON_NOMINATION_SUMMARY` to retain its JSON accounting ledger beside the log
and source identity. The smoke fails on required skips or never-started tests.

### Verifier diagnostics smoke

`sh v12/python/verify-diagnostics-nomination.sh` runs deterministic private-verifier
custody and Job-detail regressions using installed Python dependencies and Git.
It requires no host venv, Docker daemon, provider, network or deployed instance.
It exercises setup refusal, an actual failing unittest command at a simulated
engine boundary, recorded timeout, missing/changed/truncated evidence, attribution,
and shared phase failure wording. Stream locators remain usable after simulated
container cleanup. It uses owned disk scratch under `/scratch` when available;
`BATON_DIAGNOSTICS_SCRATCH` may select another private disk-backed parent.
`BATON_DIAGNOSTICS_SUMMARY` retains the exact JSON accounting ledger.
`BATON_DIAGNOSTICS_EXAMPLES` may name an existing directory for the two rendered
fixture details. These are simulated examples, never live qualification.
Prepared-interpreter focused coverage belongs to `tools-pure` and `job_manager`;
new cases extend existing registered modules.

### Project filter name smoke

`sh v12/python/verify-project-filter-name.sh` uses worker Python and installed
dependencies without a host venv, network or live services. Deterministic snapshots
drive the real TUI session and frame header through project cycling, duplicate
names, an empty project, catalog rename, All projects, Unassigned and unavailable
names. Selection and membership remain keyed by UUID; binding diagnostics remain
visible. Prepared coverage is `tests.tools.test_job_tui.ProjectFilters` in
`tools-pure`, in the existing execution registry.

### Concise index status smoke

`sh v12/python/verify-concise-index-status.sh` exercises deterministic TUI snapshots
at narrow and wide widths. Parked Work index labels show only PARKED, while details retain prerequisite,
nomination and hold explanations. Closed Jobs retain their read-model labels and
reasons, including failure history, owner-marked DONE and integration outcomes.
It also checks unchanged observations, identity, search, selection and filters,
and preserves review holds, integration outcomes, owner questions and MANUAL
and ARCHIVED markers on other rows.
No live instance, provider or engine is used. The portable smoke uses the worker
interpreter; prepared-interpreter coverage belongs to the existing `tools-pure`
group in `tests.tools.test_job_tui`. Set `BATON_CONCISE_INDEX_SUMMARY` to retain
the exact JSON accounting ledger with the log and source identity.

### Three-character Work index smoke

`sh v12/python/verify-three-char-work-index.sh` runs the deterministic legacy
upgrade, alias/replay/restart, nomination/archive, publisher and TUI checks.
It accounts the existing `tests.authority.test_work_display`,
`tests.tools.test_stable_work_id` and `tests.tools.test_job_tui` modules; no new
registry entry is needed. Groups: `authority` and `tools-pure`. See
[THREE-CHAR-WORK-INDEX.md](THREE-CHAR-WORK-INDEX.md) for the explicit existing-store
upgrade command, compatibility behavior, fixture boundaries and evidence outputs.
This supersedes the older stable-ID smoke's variable-length collision behavior:
new references are fixed at three characters; old longer aliases remain usable.


### Same-Job retry smoke

`sh v12/python/verify-same-job-retry.sh` exercises the owner retry ruling —
one replacement attempt for the same phase of the same Job — through the
installed `run start-phase R` entry point with disposable stores, real Git
repositories and deterministic engine/provider fixtures. It covers the 008
shape (a retained implementation commit one commit past its entry checkpoint,
a mid-write interruption, and a reviewer pinned to its original candidate),
the design draft resuming against the original brief, retries held with the
specific outstanding settlement named, and restart/replay converging on one
replacement with Job identity, approvals and history retained. It also
re-runs the stopped-settlement owners and the owner-Start module, keeping
settlement compatible with the accepted 00V work. It accounts
`tests.tools.test_same_job_retry`, `tests.manager.test_stopped_settlement`,
`tests.tools.test_stopped_settlement_joined` and
`tests.tools.test_owner_phase_start`; groups: `tools-pure` and `manager-pure`.
Set `BATON_SAME_JOB_RETRY_SUMMARY` to retain the exact JSON accounting ledger.
The smoke does not replace the prepared-interpreter group runs.

### Uppercase Job status smoke

`sh v12/python/verify-uppercase-job-status.sh` runs deterministic TUI tests,
including both screens, PROGRESS, DESIGN APPROVED, AWAITING DESIGN APPROVAL,
MANUAL/ARCHIVED compound headlines, preserved titles and explanations, filters
and decision navigation. Index assertions retain concise single-row statuses;
detail assertions retain the fuller MANUAL/ARCHIVED wording. Formatting is presentation-only: the shared observation,
stored states and label identities retain their original values. It requires
worker Python and installed dependencies, but no engine, provider or network.
The existing `tests.tools.test_job_tui` registry belongs to `tools-pure`.
Set `BATON_UPPERCASE_STATUS_SUMMARY` to retain the accounting ledger.

### Worker resource caps smoke

`sh v12/python/verify-worker-resource-caps.sh` checks CPU/RAM resolution through
real admission, launch preparation and Docker argument construction at a
simulated engine boundary. It covers profile ceilings, phase/template settings,
invalid values, generation 0–2 historical retries, new defaults and restart.
No live daemon/provider is selected. `BATON_RESOURCE_CAPS_SUMMARY` retains the
accounted ledger and before/after source identity beside it. The log identifies
the interpreter, validator and measured duration. Groups: `job_manager`,
`manager-pure`, `tools-pure`; the new module `tests.tools.test_worker_resource_caps`
has one parallel registry entry. See [WORKER-RESOURCE-CAPS.md](WORKER-RESOURCE-CAPS.md)
for configuration, compatibility and installed-pool rollout.

### Work carry design audit

`sh v12/python/verify-work-carry-design.sh` is a static audit of
[`WORK-CARRY.md`](../docs/WORK-CARRY.md), using the worker's Python standard library.
It checks requirement coverage, document references and illustrative transition
traces, and prints a JSON ledger with input hashes and measured duration. Its
counts are design checks, not production behavioral tests. It uses no stores,
Git mutations, engine or provider. No test group or execution registry is changed.
The design lists proposed implementation regressions separately; those will use
the prepared interpreter and focused recipes above. Independent design review
and owner selection must precede implementation.

### Pre-manifest fault regression

`sh v12/python/verify-pre-manifest-fault.sh` runs the focused deterministic worker,
manager settlement, diagnostics and Job/TUI detail regression (manager-pure and tools-pure) on the delivered
bytes. No engine or live provider is used. It uses worker Python and installed
dependencies; prepared-interpreter coverage belongs to the existing `manager-pure`
and `tools-pure` registries. Set `BATON_PRE_MANIFEST_FAULT_SUMMARY` to retain the
accounted ledger and before/after source identity. See
[PRE-MANIFEST-FAULT.md](PRE-MANIFEST-FAULT.md) for the bindings, redaction contract,
historical compatibility and selected fixture boundaries.

The same-Job retry gate also covers a newly named template role mapped to its
existing execution contract, both without a draft and with partial tracked and
untracked output. It drives owner settlement and Start, reopens the stores after
an interrupted admission, and delivers the replacement to the worker. The test
registers its template and result descriptor as fixture data; production code
contains no branch for that phase name. This proof covers development contracts;
it does not establish research or integration retry support.

### Claude foreground verification smoke

`sh v12/python/verify-claude-foreground.sh` exercises the Dockerfile-installed
worker entry and real adapter using a scripted Claude process. It checks the
effective `CLAUDE_CODE_DISABLE_BACKGROUND_TASKS=1` environment on initial and
response-repair turns, concurrent verification joined before control returns,
and verification completion before response publication and worker handoff. A
negative control detects early return without the flag. This models CLI switch
semantics; it is not live Claude or Docker qualification. Existing invocation
deadlines and foreground parallel execution are preserved. The focused groups
are `manager-pure` and `tools-pure`; tests extend existing registered modules.
`BATON_CLAUDE_FOREGROUND_SUMMARY` retains the ledger and source identities.

This changes the worker adapter policy. Rollout uses `upgrade-runtime
--worker-images` with the selected rebuilt worker images; a host-only runtime
upgrade does not install the changed adapter. No field deployment is performed
by this check. Repair-marker isolation is a separate issue.

### Codex credential refresh offline smoke

`sh v12/python/verify-codex-credential-refresh.sh` is the selected portable
worker-interpreter check for current subscription delivery on a retained Codex
home. It uses disposable stores and deterministic engine/provider fixtures,
including rotation between attempts, distinct implementation/review subscription
values, masking and preservation of conversation/workspace state. It reads no
ambient credential and requires no live provider, engine or network. Set
`BATON_CODEX_CREDENTIAL_REFRESH_SUMMARY` to retain its accounting ledger.
Prepared-interpreter comparison coverage belongs to `manager-pure` and
`tools-pure`; run each with an explicit worker count of two. Live subscription
refresh remains an owner check after rollout.


### Held unable retirement

`sh v12/python/verify-held-unable-retirement.sh` exercises the D-l implementation
7200-second deadline / empty stdout / retained commit shape and the review 401 /
missing response / owner settlement / fresh review shape. Providers and engine
observations are deterministic simulations; custody, stores, Git, owner Start,
retirement and review are real product paths. The gate also covers the existing
retained-proposal safety and restart cases and status priority. Its new module is
registered once in `tools-pure`. Affected groups: `tools-pure`, `manager-pure` and
`job_manager`; use two workers and run base and candidate sequentially. Set
`BATON_HELD_UNABLE_SUMMARY` to retain the ledger and before/after source identities.
No live provider, engine or field mutation is selected.

### Shallow retained-proposal retry smoke

`sh v12/python/verify-shallow-retry.sh` exercises a failed implementation with
commits beyond its base through owner `run start-phase R`, on shallow and
full-history lines. The replacement starts at the retained failed head and
continues through ordinary verification and review. Real Git adapter cases use
a depth-one clone with absent pre-base history and reproduce Git's exit-zero
shallow-ref rejection; the check must refuse the missing `refs/heads/base` before
unbundling. Wrong base, wrong bundle head, missing post-base prerequisites,
incomplete transport and invalid entry ancestry remain refusals. Retained-proposal
cancellation also runs on shallow and full-history lines.

The smoke uses ambient worker Python and installed dependencies, with disposable
stores/repositories and deterministic engine/provider fixtures. It needs no venv,
network, daemon or live instance. Set `BATON_SHALLOW_RETRY_SUMMARY` to retain the
exact accounting ledger. Prepared-interpreter coverage belongs to the existing
`manager-pure` and `tools-pure` groups; run the selected base/candidate comparisons
sequentially with `just test-group GROUP 2 SUMMARY`.


### Ignored output on failed-implementation retry

`sh v12/python/verify-recovery-ignored-output.sh` uses ambient worker Python,
Git and installed dependencies, with two workers and no prepared venv, live
provider, daemon or field changes. Real stores and owner `run start-phase R`
resume a verification-failed retained head with 154 ignored paths (bytecode and
sealed exchange files). It also checks named unknown-output refusals, exact
pending-Start replay across restart, safe bytecode removal/replay and unchanged
shallow-line and retained-proposal cancellation behavior. Engine and provider
boundaries are deterministic simulations. Set `BATON_RECOVERY_IGNORED_SUMMARY`
to retain the ledger with before/after source identity; retain its log alongside.
Prepared focused coverage extends `tests.manager.test_checkpoint_profiles` and
`tests.tools.test_same_job_retry` in `manager-pure` and `tools-pure`. The selected
comparison runs those modules via `just test-one`, at most two modules concurrently,
with base and candidate runs sequential. No registry or group changes are needed.

### Decision status smoke

`sh v12/python/verify-decision-status.sh` checks the shared external-decision
classifier, manual-control column, canonical action operands and route-vs-owner
boundary with deterministic fixtures. No live services or field stores are used.
`BATON_DECISION_STATUS_SUMMARY` retains its accounting ledger. Prepared coverage
belongs to `job_manager` and `tools-pure`. See [DECISION-STATUS.md](DECISION-STATUS.md)
for the complete positive/negative hold inventory and command substitutions.

### TUI background refresh

`sh v12/python/verify-tui-refresh.sh` selects exact test IDs for blocked reading,
background display preparation, single-flight refresh, navigation and quit,
identity-preserving adoption, initial loading and last-good failure retention.
It uses worker Python and installed dependencies with deterministic sources and
a simulated curses screen; no live instance, engine or provider is used.
Set `BATON_TUI_REFRESH_SUMMARY` to retain its JSON ledger, measured duration and
before/after source identities, and keep the console log alongside it. Coverage
extends the existing `tests.tools.test_job_tui` module in `tools-pure`; prepared
checks use `just test-one` with individual IDs from that module. No registry or
group changes are needed. The initial-display expectation now requires a loading
line instead of a zero-Job list before the first reading completes.


### Retained continuation delivery

`sh v12/python/verify-continuation-delivery.sh` exercises the D-s same-Job
continuation: two retained commits after an empty provider response, owner Start,
a clean verification-only turn, cumulative bundle delivery and ordinary independent
review. It also checks a continuation at base, history with an empty base delta,
replacement of stale transport, clean-exit status wording, and the D-n/D-m retry
and cancellation guards. Git, stores, verification and review paths are real;
provider and engine boundaries are deterministic simulations. No field changes,
network or live services are used.

The gate uses ambient `python3` and two workers. Set
`BATON_CONTINUATION_DELIVERY_SUMMARY` to retain the collected/executed ledger,
measured duration and before/after source identities beside the log. Prepared
coverage extends existing registered modules `tests.manager.test_claude_agent`,
`tests.tools.test_same_job_retry` and `tests.tools.test_job_observation` in
`manager-pure` and `tools-pure`. Run those via `just test-one`, with at most two
modules concurrently and base/candidate runs sequentially. No registry changes
or whole-group run are required for this adapter and presentation correction.

### Inbox catch-up smoke

`sh v12/python/verify-inbox-catchup.sh` exercises real inbox/response owners and
both adapters with simulated provider processes, including every role's terminal
boundary, two bounded same-session continuations, no-op/caught-up cases, unable,
replay refusal, and owner CLI note/ruling posting during a running attempt.
The existing `tests.tools.test_worker_inbox` registry belongs to `tools-pure`;
adapter and attribution regression coverage also affects `manager-pure`. Run
base and candidate groups sequentially with `just test-group GROUP 2 SUMMARY`.
`BATON_INBOX_CATCHUP_SUMMARY` retains the focused ledger and source identity.
The portable gate resolves the prepared interpreter and uses exactly two child
processes; run `just setup` first when that environment has not been prepared.
No live provider, engine or deployment is involved. Rebuilt worker images are
required via `instance upgrade-runtime --worker-images`. D-i Work-thread and instance-wide
ruling delivery is unchanged.

### Review response attachments

`sh v12/python/verify-review-attachments.sh` runs on ambient `python3` with two
workers, real Git/stores/response custody and review preparation, and simulated
engine/provider boundaries. No field changes, network or live providers are
used. It checks byte/digest delivery through read-only inputs, size and manifest
refusals, immutable custody, preparation replay, owner continuation, same-Job
implementation/review retries and empty attachment lists. Set
`BATON_REVIEW_ATTACHMENTS_SUMMARY` to retain the JSON ledger with measured time
and before/after source identity, and retain the console log alongside it.
The new registered `tests.tools.test_review_response` module belongs to
`tools-pure`; shared collector and review prompt coverage also touches
`manager-pure`. Use `just test-one tests.tools.test_review_response` for the
prepared-interpreter module check. Existing test expectations are unchanged.

### Work prerequisite owner commands

`sh v12/python/verify-work-prerequisites.sh` uses ambient `python3` and two
workers to exercise the installed Work command dispatcher, real Authority and
Job stores, replay/cycle/authentication refusals, display IDs, and removal of a
no-nominated-Job dependency while the same scheduler stays running. Engine and
provider boundaries are deterministic fixtures; no field services are changed.
Set `BATON_WORK_PREREQUISITES_SUMMARY` to retain the accounting ledger with
measured duration and before/after source identities; retain the log beside it.
Coverage uses existing registered `tests.tools.test_parked_work_dependencies`
and `tests.tools.test_stable_work_id` modules in `tools-pure`. Prepared focused
verification is `just test-one tests.tools.test_parked_work_dependencies`.
Existing expectations are unchanged; this command wrapper uses the existing
scheduler refresh and does not change authority or scheduling semantics.

### Conclusion across pool generations

`sh v12/python/verify-generation-conclude.sh` runs on ambient `python3` with
two workers, real stores, Git custody and owner settlement/Start, and simulated
engine/provider boundaries. It covers held-unable cancellation after a pool
upgrade, retained commits, exact replay, settlement and same-Job review retry.
Removed or changed worker identities, missing live-generation attachments and
stale admission remain refusals. No field changes or live services are used.
Set `BATON_GENERATION_CONCLUDE_SUMMARY` to retain the accounting ledger and
before/after source identities beside the console log. The new module
`tests.tools.test_generation_conclude` is registered once in `tools-pure`;
`job_manager` is also affected by the scheduler correction. Use focused
`just test-one` for touched modules; existing expectations are unchanged.

### Main test cleanup: job manager, authority and packaged creation

`sh v12/python/verify-clean-job-manager.sh` runs the exact distinct failed,
erroring and unaccounted IDs from the admitted base's three group ledgers,
plus focused regressions for recovery response delivery and the source scan.
It uses ambient `python3`, two workers, real disposable stores/Git and simulated
engine/provider boundaries. It fails on failures, errors, skips, missing IDs,
child failure or source drift. Set `BATON_CLEAN_JOB_MANAGER_SUMMARY` to retain
its JSON ledger beside the console log; the ledger includes both source identities.

The packaged test additionally requires an actual built runtime. Run the complete
gate with `BATON_V12_STACK_DISTRO=/absolute/built/distro` and
`BATON_CLEAN_JOB_MANAGER_PACKAGED_REQUIRED=1`. Without a distro selection the
portable gate explicitly reports that ID as an environment prerequisite, outside
its passing coverage; it does not run or claim packaged coverage. With the required
flag, an absent selection fails immediately. A selected missing/invalid bundle
fails the test. Build with `just build /absolute/scratch/build` from `v12/`;
PyInstaller requires `objdump`, `objcopy` and the Python shared library on Linux.
Use executable disk-backed `TMPDIR` for just's shebang recipes. These prerequisites
are required gates, never additions to `OPTIONAL_SKIPS`.

### Owner-adopted review evidence

`sh v12/python/verify-adopted-review-evidence.sh` runs on ambient `python3`
with two workers, real Git/stores/custody and owner Start, and deterministic
engine/provider fixtures. It covers exact owner-adopted failed proposals with
and without attachments, visible absence reasons, wrong-candidate and unadopted
failed-evidence refusals, proposal integrity, and a finding-request whose review
answer concludes and reaches the resumed implementation. It also runs the two
manual-direction field-shape regressions. No field changes or live services are
selected. Set `BATON_ADOPTED_REVIEW_EVIDENCE_SUMMARY` to retain the JSON ledger
with collected/executed counts, duration and before/after source identities;
retain the console log beside it. The touched test module is the existing
`tests.tools.test_review_response` in `tools-pure`; use `just test-one` for its
prepared-interpreter check. Review input composition and the shared provider
prompt also affect `manager-pure`. No registry changes are needed.

An admitted owner Start authorizes response evidence only for the exact adopted
checkpoint and producer, including subsequent reviews of that checkpoint. The
producer's failed disposition stays historical; adoption is not a verdict.
Proposals still undergo sealed-byte, manifest and attachment validation.
Adopted non-proposals, missing response claims and empty attachment lists deliver
a read-only absence reason. Ordinary yielded request/handoff checkpoints still
deliver no implementation evidence. Unadopted failed response claims still refuse.

### Legacy packet admission

`sh v12/python/verify-legacy-admission.sh` runs packet admission, all five JoinedFlow
cases, and focused managed project-selection, partial-allocation and interrupted
receipt recovery cases. It includes a new-document missing-admission refusal.
It uses ambient worker Python >=3.13, two workers, disk-backed executable scratch,
real installation/catalog/Authority/Job owners, and simulated packaged runtime,
Git, engine and provider boundaries. No live services or deployment are selected.
Set `BATON_LEGACY_ADMISSION_SUMMARY` to retain the exact ledger with before/after
source identities; retain the console log alongside it. The existing registry
entries belong to `tools-pure`. Prepared-interpreter touched-module verification
uses `just test-one tests.tools.test_next_run tests.tools.test_next_run_managed tests.tools.test_next_run_flow`.

Managed legacy installation templates now require an explicit `project` object
beside `base` and `compose`: `project_uuid`, `team_uuid`, `project_name`, `team_name`
and `owner_participant`. Preparation installs each isolated instance and registers
that selected project/source through the supported catalog commands. It retains
the request UUID in the allocation and delivers installed admission operands in
the packet. Old templates without that selection refuse; no project is inferred.
The supervisor retains its existing refusal for new packets without admission.

The full managed module validates sudoers syntax with real `visudo`. A worker
without `/usr/sbin/visudo` may select an extracted distribution binary through
absolute `BATON_V12_TEST_VISUDO` (and its library search path if needed). Missing
validator remains a failure, never a skip or a simulated syntax acceptance.


### Operation-local status snapshots

`sh v12/python/verify-status-snapshot.sh` runs the exact collected IDs for the
snapshot regressions, shared status/TUI modules, one offline installed read,
and exact live-reclaim, nominated-Work admission, recovery-sweep and
managed-preparation adoption, integration representation and unreadable-deferral
regressions, plus supplied task readers, completed-review views and closure with
unused integration handles. Capacity
reads are checked as plain built-in documents on both live and detached stores.
It uses worker Python, two workers, real disposable stores and deterministic
provider/engine fixtures. It selects no whole logical group or live service.
Affected groups are `job_manager`, `tools-pure`, `authority`, `manager-pure` and
`integration`. The new `tests.job_manager.test_status_snapshot` module belongs
once to the parallel registry and to `job_manager`.
Set `BATON_STATUS_SNAPSHOT_SUMMARY` to retain the JSON ledger, source identities,
collected/executed counts and measured duration beside the console log. Prepared
focused verification uses `just test-one tests.job_manager.test_status_snapshot
tests.job_manager.test_status`. The selector-signature expectation adds the
optional Job set; existing behavioral expectations are unchanged.

### Wait states and visible deferrals

`sh v12/python/verify-wait-states.sh` selects exact test IDs for capacity WAITING,
owner Start after an answer, and live deferrals through status, publisher and TUI,
plus focused scheduler and decision regressions. It uses worker Python with
installed dependencies, one worker, disposable stores and simulated execution;
no live engine/provider or whole group is selected. Set
`BATON_WAIT_STATES_SUMMARY` to retain the JSON ledger with source identity,
collected/executed counts and elapsed time beside the log. Prepared checks use
`just test-one` with the same individual IDs from the touched modules
`tests.tools.test_wait_states` and `tests.tools.test_job_tui`. The new module is
registered once in `tools-pure`; `job_manager` is also affected. See
[WAIT-STATES.md](WAIT-STATES.md) for the state and action inventory.
### Installed command refusals

`sh v12/python/verify-command-refusals.sh` selects individual test IDs from
`tests.tools.test_command_refusals` in `tools-pure`. It covers the installed
entry-point inventory, parser and contract refusals, bounded unexpected errors,
explicit debug diagnostics, real isolated manager-lock contention and an
unescalated thread answer. Engine/provider fixtures are deterministic; no live
services or whole logical group are selected. The portable gate uses worker
Python and `/scratch` where available. Set `BATON_COMMAND_REFUSALS_SUMMARY` to
retain the collected/executed ledger, duration, interpreter and before/after
source identity, and retain its console log beside it. Prepared-interpreter
verification uses `just test-one` with the individual IDs in that module.
See [COMMAND-REFUSALS.md](COMMAND-REFUSALS.md) for the command inventory and
installed boundary contract.

### Work satisfied elsewhere

`sh v12/python/verify-satisfied-elsewhere.sh` selects individual test IDs for
owner delivery citations, closure replay/refusal, captured Work read/status,
assignment settlement and unchanged reviewed-candidate dispositions. It uses
ambient worker `python3`, installed dependencies and two child processes, real
disposable stores and deterministic fixtures; no provider, engine or deployed
instance is used. Set `BATON_SATISFIED_ELSEWHERE_SUMMARY` to retain the JSON
ledger, collected/executed counts, duration and before/after source identities.
Keep the console log with that ledger. Affected logical groups: `authority`,
`job_manager`, `tools-pure`; this gate selects no whole group or slow end-to-end
class. `tests.tools.test_satisfied_elsewhere` belongs once to the parallel
registry and `tools-pure`. Prepared-interpreter verification uses `just test-one`
with its individual new test IDs, on the final candidate only. Existing test
expectations and existing disposition outcomes are unchanged.

### Writer-trust scope smoke

`sh v12/python/verify-writer-trust-scope.sh` runs exact writer-proof and Linux
trust test IDs in `tests.manager.test_stopped_settlement` (`manager-pure`).
It uses the worker Python and installed dependencies, with simulated daemon and
host projections and real local path resolution; no live engine or provider is
used. It covers unrelated named/anonymous volumes, skipped container evidence,
protected bind/volume backing, ownership labels, and unknown metadata refusals.
Set `BATON_WRITER_TRUST_SCOPE_SUMMARY` to an external JSON path to retain the
accounting ledger and adjacent before/after source identity documents; retain
stdout/stderr as the log. Prepared-interpreter checks use `just test-one` with
the individual IDs from the touched module. No whole group is selected.
### Work-thread owner delivery

`sh v12/python/verify-work-thread-delivery.sh` selects exact individual test IDs
for Work owner posts in the combined inbox, phase start and mid-run delivery,
replay/restart, Job/Work isolation, bounds and existing main-thread behavior.
Affected logical groups: `job_manager`, `tools-pure`; no whole group or slow
class is selected. The portable gate uses worker `python3`, installed
dependencies, one worker and `/scratch` when available, with a deterministic
provider seam and no live engine. Set `BATON_WORK_THREAD_DELIVERY_SUMMARY` to
retain its JSON ledger and before/after source identities, and keep its console
log alongside them. `tests.tools.test_work_thread_delivery` is registered once
in the parallel registry and belongs to `tools-pure`. Prepared verification uses
`just test-one` with each individual ID from that module. Run the gate and these
IDs on the final candidate only; retain the evidence for static review instead
of routinely rerunning the gate. See [WORK-THREAD-DELIVERY.md](WORK-THREAD-DELIVERY.md).

### Converter identity in source and frozen builds

`sh v12/python/verify-convert-source.sh` selects individual test IDs from
`tests.tools.test_job_store_conversion` (`tools-pure`), including ConverterIdentity
and the conversion regressions. It uses plain `python3 -B` and installed worker
dependencies, with one worker and disposable local stores. It does not resolve
the prepared venv or build a frozen distribution. Set
`BATON_CONVERT_SOURCE_SUMMARY` to retain its JSON ledger and adjacent before/after
source identities; retain the console log alongside them. Run on the final
candidate only; do not routinely rerun this gate during review.

`sh v12/python/verify-convert-frozen.sh` is a separate host/release qualification
gate using the prepared interpreter and a fresh build selected through
`BATON_V12_STACK_DISTRO`. Build that distro on the host with `just build` first.
It selects the two individual IDs in `tests.tools.test_packaged_conversion`,
registered once in the parallel registry and only in `tools-packaged`. Missing
bundle or identity fails. Set `BATON_CONVERT_FROZEN_SUMMARY` to retain equivalent
evidence. The actual frozen command, with no checkout environment, checks the
converter identity and (09I: this build's Job store is schema 20 with no
converter from 19, 084L/DEP-3a) refuses convert at the format check, every
time, naming export, fresh install and load, with nothing copied or recorded and
the source intact. Neither gate
uses a live engine/provider or changes existing test expectations.

Packaging captures the SHA-256 of the converter source in the build stamp,
including dirty/no-Git source. Frozen conversion requires that exact digest;
source conversion hashes its current file and ignores stale stamps. Missing or
malformed identity refuses before touching conversion outputs.

### Store holder check (Job 04V)

The converter's WAL-fold holder check reads the kernel lock table named by
`tools.job_store_conversion.LOCKS` (`/proc/locks`). The shared `Fixture` in
`tests.tools.test_job_store_conversion` (also used by
`tests.tools.test_instance_maintenance.ConversionInUpgrade`) points it at a
simulated table, empty until `Fixture.lock(place, pid=..., spelling="hex"|"decimal",
device=..., inode=..., waiting=...)` adds a line. Cases that hold the store
with a real SQLite connection read the host table through `Fixture.host_locks()`.
The mount table seam `MOUNTINFO` stays the real `/proc/self/mountinfo` unless a
case calls `Fixture.mountinfo((point, "MAJ:MIN"), ...)`, which simulates a btrfs
subvolume whose superblock device differs from the file's `st_dev`.
The unreadable-table cases rely on `chmod 0` denying a non-root reader; the
module passes in full as a non-root user. Groups: `tools-pure`.

### Compact TUI worker header

`sh v12/python/verify-tui-header.sh` selects individual test IDs for the combined
instance-wide worker line (1, 4 and 13 workers), exact-attempt running evidence,
idle versus held/unavailable observations, overlapping bindings and closures,
safe-to-stop/switch answers, project filters, narrow terminals and retained CLI
detail. It includes existing decision, WAITING/owner-action and background
refresh regressions. No scheduling, snapshot schema or refresh threading changes
are selected. Worker counts deliberately do not follow the project filter.

Busy requires a confirmed running current attempt matched to a worker allocation;
held means allocated but not running; idle means no allocation. Missing runtime
observation and recovery-required allocations count as unavailable. Bound counts
workers with outstanding bindings, not the number of bindings; draining counts
closed workers and overlaps activity. Instance-wide safety UNKNOWN caused by
another worker's activity does not make an observed idle worker unavailable.
The safety and switch answers remain the authoritative report's answers.

The portable gate uses worker Python and installed dependencies, one worker,
deterministic snapshots and disposable stores; no live provider, engine or
whole-group run is selected. `BATON_TUI_HEADER_SUMMARY` retains its JSON ledger,
collected/executed counts, duration, interpreter and before/after source identity;
retain its log alongside. Affected logical group: `tools-pure`. Prepared checks
use `just test-one` with the same individual IDs from the touched TUI module and
shared observation regressions on the final candidate only. Existing test
expectations are unchanged; the existing test registry needs no changes.

### Verification failure causes

`sh v12/python/verify-failure-cause.sh` selects individual IDs covering missing
executables, failing test IDs, timeouts, structured unable responses, credential
redaction, bounded per-invocation tails, sealed-result reads, status/publisher/TUI,
review input and raw-log survival/unavailability. It also proves real Landlock
credential denial by direct read, symlink, process-root alias and a descendant,
plus fail-closed unavailable/enforcement/overlap and environment cases. Linux
Landlock ABI >= 3 is required; absence fails, never skips. Providers are deterministic
fixtures; verification children, custody and display code are real. No engine,
frozen-binary build, live provider or whole group is selected. Affected logical
groups are `manager-pure`, `tools-pure` and `job_manager`.

The portable gate uses worker Python and one test process. Set
`BATON_FAILURE_CAUSE_SUMMARY` to retain its JSON ledger with collected/executed
IDs, measured duration, environment and before/after source identity beside the
console log. Prepared-interpreter checks use `just test-one` with the individual
IDs selected in the gate, on the final candidate only. The new module
`tests.tools.test_failure_cause` is registered once in `tools-pure`. Existing
unable-response fixtures now supply the required category, reason, step and
known test IDs; their lifecycle and replay expectations are unchanged.

Work 024 correction coverage also runs the real `verify-tui-refresh.sh` gate
(ten individual IDs) under the verification Landlock boundary with a preset
`TMPDIR`, and checks that an actual denied read names the isolation boundary
in all failure surfaces. Sibling portable gates preserve delivered temporary
roots in both shell setup and Python temporary-directory allocation.

Work 024 regression correction adds real isolated-child checks for selected
Claude/Codex provider-home exclusion and missing working-directory startup.
The integration image copy inventory includes the isolation module, and the
boundary inventory records the sealed-result and retained-log readers' owners.
Focused correction evidence also selects individual IDs from job_control,
execution_limits, claude_agent, cancel_retained_proposal and design_approval,
plus the status-snapshot gate; no whole logical group or frozen build is needed.

### Selected Job main-thread inbox

`sh v12/python/verify-tui-thread.sh` selects individual test IDs for the
read-only main-thread screen, canonical read-only store adapter, interleaved
messages, owner decisions, answered requests, ruling history, full long bodies,
empty/unavailable threads, narrow terminals and selected-Job background refresh.
It also selects existing TUI refresh, compact worker-header and navigation
regressions from the touched modules. Affected logical group: `tools-pure`.
No whole group, live provider, engine or frozen build is selected. Existing
expectations and registry membership are unchanged.

The portable gate uses plain `python3 -B` with installed worker dependencies and
one worker. `BATON_TUI_THREAD_SUMMARY` retains its JSON accounting ledger with
collected/executed IDs, measured duration, interpreter and before/after source
identity; retain the console log alongside it. Run the gate on the final
candidate only and reuse its evidence for review. The selected individual IDs
cover both touched test modules without selecting slow end-to-end classes.
### Absolute owner instance selectors

`sh v12/python/verify-absolute-instance.sh` uses plain worker `python3 -B`, one
process and exact IDs in `tools-pure`, including all new tests and focused
regressions from affected command modules. It does not require the prepared
host venv or build a frozen distribution. Set `BATON_ABSOLUTE_INSTANCE_SUMMARY`
to retain the ledger and adjacent source identities; retain the console log.
The new `tests.tools.test_absolute_instance` is registered once in the parallel
registry and in `tools-pure`. Run on the final candidate only. See
[ABSOLUTE-INSTANCE.md](ABSOLUTE-INSTANCE.md) for the command inventory and the
real versus simulated boundaries. Existing expectations are unchanged.

### Dogfood image cleanup ownership

`sh v12/python/verify-dogfood-cleanup.sh` uses plain `python3 -B` and the
parallel runner's accounted shard machinery to select nine exact cleanup test
IDs in the existing `tests.manager.test_dogfood_image` module (`manager-engine`).
It runs the real class setup and cleanup against a deterministic Docker subprocess
simulation: tagged and dangling full cache hits preserve every prior ID and tag;
new final images alone are removed, without force or parent pruning. Inventory,
build, malformed-ID and removal failures are covered. Existing image-content
probe expectations are unchanged. No registry change is needed.

Set `BATON_DOGFOOD_CLEANUP_SUMMARY` to retain the JSON ledger and adjacent
before/after source identities; retain the console log with them. Run the final
candidate only. The worker gate requires neither Docker nor a frozen distro and
does not claim a live cache-hit build. The original image probes require a
separately selected Docker/network image build; do not select the whole module
or whole engine group in a worker without those prerequisites.

### Content-named runtime profiles and pool changes (02W)

New class `tests.tools.test_creation_while_serving.AddingOrRemovingASubscription`
(existing module, `tools-pure`; no registry change): a second Claude implementer
with another credential and bounds is configured and certified under its own
content name; a configuration naming an already certified profile name with
another digest is refused by `pool check` and the repeat `bootstrap` before
anything changes; an unpinned worker is removed and a worker bound by a live
Job is refused. Real installer, stores and composition; deterministic engine
and `git`. Changed expectations (fixed profile names become content names):
`tests.tools.test_pool`, `tests.tools.test_connected_creation`,
`tests.tools.test_creation_while_serving.InstalledCodexReviewer`, and the
`pool check` row of `tests/fixtures/command-entry-points.json`. Verify with
`just test-one` on those modules plus `tests.tools.test_command_refusals`,
`tests.tools.test_codex_selection` and `tests.tools.test_bootstrap`.

### Dedicated Claude worker credential

`sh v12/python/verify-worker-credential.sh` uses plain worker `python3 -B` and
up to 16 parallel runner workers. It selects the individual IDs collected from
the touched `tests.tools.test_user_credentials` module (`tools-pure`) and five
Claude mount regression IDs (`manager-pure`). No whole group or slow end-to-end
class is selected. The existing registry is unchanged. This follows the later
focused-selection instruction in the 01K execution contract; per-group accounting
lines describe only those selected IDs, not full-group coverage.

The fixture models server revocation while rotating an independent host login,
using the real source resolver, launch credential preparation and delivery owner.
It checks unchanged dedicated bytes, separate attempt deliveries, malformed and
near-expiry refusal before delivery, source privacy, exact selection and legacy
source compatibility. Mount facts and provider authentication are simulated; no
live provider, engine, frozen distribution or prepared-interpreter resolver is
used. The owner owns live authentication and revocation qualification.

The source tests also cover ambiguous registry members before any source read,
excessively nested JSON refusal, and deliberate operator replacement affecting
only future attempts while an existing attempt retains its original delivery.

Run on the final candidate only. `BATON_WORKER_CREDENTIAL_SUMMARY` retains the
JSON ledger, collected/executed IDs, duration, environment and before/after source
identities. Retain the console log beside them. The gate includes all touched
module tests, so those need no duplicate run on the same bytes.

### Terminal Jobs do not pin a removed worker (02X)

Three tests added to `tests.tools.test_creation_while_serving.AddingOrRemovingASubscription`
(existing module, `tools-pure`; no registry change): an implementer used only by
a terminal (owner-closed) Job is removed by `pool check` and the repeat
`bootstrap`, its binding and stages are kept, and the observed `status`, the
viewer and archive/restore still render the Job; a live Job's implementer is
refused by name (and the manager refuses the stranded configuration); a
recomposition whose live stage still needs the old profile is refused before
anything changes; a Job created with no `implementation_worker` after the
removal anchors to a configured implementer, never the removed one, and a
refused creation leaves `install-inputs.json` byte-unchanged. One changed expectation in
`tests.tools.test_stage_execution.EachJobBindsItsOwnDeploymentAndLine`: the
document validator now accepts a binding naming an unconfigured worker (history)
and refuses one configured in another role; `live_unproduced` refuses live ones
where the Job store is held. Verify with `just test-one` on those modules plus
`tests.tools.test_bootstrap`, `tests.tools.test_pool` and
`tests.job_manager.test_scheduling`. A replacement Run whose predecessor names a removed producer is refused by name when pinned and re-anchored only for a project-pool Job (`tests.tools.test_stage_execution.ReplacementOfARemovedProducer`).

### Credential custody before pool changes and start (032)

`sh v12/python/verify-032-credential-modes.sh` uses plain `python3 -B` and the
parallel runner (up to 16 workers) for the affected bootstrap, pool, stack and
user-credential modules. No whole group or slow end-to-end class is selected. It does not
resolve a prepared interpreter or build a frozen distribution. In a worker it
uses `/scratch` for temporary files and the supported `BATON_V12_STACK_TEST_ROOT`
when those settings are absent. Set `BATON_032_SUMMARY` to an external path
to retain the accounting ledger and adjacent before/after source identities;
retain the console log alongside them. Run on the final candidate only and
reuse this focused module evidence during review. The host runs scans and
whole groups at integration. Affected logical group: `tools-pure`.

The deterministic fixtures prove that a public registry or any public source
refuses by path and mode before bootstrap/install/start effects, private files
pass, foreign ownership refuses, and source contents are not read by preflight.
The installer/process effect boundaries are injected; no live credentials,
provider, engine or deployment are selected.

### Cancelled MANUAL Run status (023)

`sh v12/python/verify-023-cancelled-manual.sh` runs touched modules and focused
status/rollout test IDs with the parallel runner and plain `python3 -B`, using
at most four workers. It runs no whole groups and needs no prepared interpreter
or frozen distribution.
Affected groups are `job_manager` and `tools-pure`; the focused module selection
avoids unrelated slow end-to-end classes. `BATON_023_SUMMARY` retains the ledger,
source identities; retain the console log beside them.

The real stores, cancellation/settlement owners and shared status reader are
exercised with simulated engine/provider I/O. A MANUAL Run paused at
`awaiting-answer`/`answering` is cancelled and settled, then its JSON status,
text views and TUI show CANCELLED without owner actions or nonterminal attempts.
Archive visibility is also exercised in the display document. Completed shutdown
projects unfinished phases as cancelled only for status: stage/episode history
and execution evidence remain intact. Recorded failures keep their precedence,
including the existing failed-review replacement action (03P), whose exact
regression is included alongside the cancelled-phase checks.
The rollout precheck still refuses live/uncertain runtimes independently of the
terminal phase label. Existing cancellation tests now expect the projected
unstarted phase to be cancelled while its scheduling state remains queued;
completed-cancellation display tests now reject stale owner actions.

### Scheduler trace judgment namespace regression (03N)

`sh v12/python/verify-03N-flake.sh` uses plain worker `python3 -B` and at most
four parallel runner workers. Worker temporary files use `/scratch` when available.
It selects the four-Job integration schedule and
the deterministic shared-prefix fixture regression by exact test ID. The real
owners, independent judgments, dependency edge and serialized integrations remain
under assertion. Provider and engine boundaries are simulated. No whole logical
group, scans group, live provider, engine or frozen build is selected.

Set `BATON_03N_SUMMARY` to an external JSON path to retain the ledger, environment,
measured duration and before/after source identities beside the console log.
Affected test group: `tools-pure`; the touched module is `test_stage_execution`
and its joined consumer is `test_scheduler_trace`. Select their individual IDs
through the parallel runner for module coverage; reuse applicable gate evidence.
Repeated load qualification is accounted separately from this focused gate.
The namespace regression uses two different full identities with equal display
prefixes and preserves refusal of repeated private scratch-root reuse.

### Online snapshot and forward upgrade (02V)

`sh v12/python/verify-02V-upgrade.sh` runs on plain `python3 -B`, without a prepared
host environment or a frozen build. When system packages differ from the lock,
the gate downloads the five exact hash-locked runtime wheels into disposable
scratch storage and loads them on that same interpreter (network is needed only
for this dependency preparation). It selects the maintenance module and focused
runtime/conversion owner tests through the parallel runner's accounted shards,
the installed-command refusal/inventory and Work vocabulary modules and the exact direct-helper
documentation check, plus focused failed-start cleanup regressions. Real SQLite stores and runtime
publication are exercised with simulated process/engine/provider boundaries.
`BATON_02V_UPGRADE_SUMMARY` retains the focused ledger and before/after source
identities. Keep the console log beside them. Affected logical group:
`tools-pure`. Owner ruling 2026-12-14 supersedes the earlier full-group/scans
selection: this gate and pre-handoff checks select only focused IDs/modules,
with at most four parallel workers on plain `python3 -B`. The owner's full
batch is the integration check. This gate selects no whole group, requires
no host-prepared environment and builds no frozen distribution.

02V also gives the two finite-recursion subprocess probes in
`test_boundary_inventory.AdoptedHelperOriginsAreContextual` a 30-second bound:
their previous two-second bound included importing the inventory under 16-way
CPU contention. The termination assertions and probe programs are unchanged.

Snapshot regressions require no retained source transaction during filesystem
or cross-store operations (DESIGN DB-1/DB-4). A concurrent commit or replaced
source refuses the entire capture; retry obtains a common consistent cut once
the sources stay stable. This replaces the earlier test's expectation that a
capture spanning concurrent commits succeeds by retaining cross-store read
transactions. Successful snapshots still preserve all four stores consistently.

Job 03A adds `tests.manager.test_dependency_lock` (parallel registry,
`manager-pure`): `worker/dependency_lock.py` against simulated inventories and
every `worker/Dockerfile*`'s build-time check step. An accounted run whose
interpreter lacks the lock's runtime set at its versions prints
`[DEPENDENCIES] worker image dependencies differ from requirements.lock: …`
first in its accounting block. Affected groups: `manager-pure` (also
`test_claude_agent`, `test_codex_draft`, `test_integration_image`,
`test_worker_image`) and `tools-pure` (`test_installed_worker`,
`test_parallel_runner`, `test_environment`).

### Current-attempt pending owner questions (03R)

`sh v12/python/verify-03R-pending-action.sh` uses plain `python3 -B` and at
most four runner workers. It selects individual IDs from MainConversation and
the owner-Start regression in `test_owner_phase_start` (group `tools-pure`).
It runs no whole groups, slow classes, live providers/engines or frozen builds,
and needs no host-prepared interpreter. Real stores and owner operations are
exercised with deterministic provider/engine boundaries. Existing expectations
and test registries are unchanged.

The gate checks current open questions, delivered answers, same-phase
supersession (including finished successors), unrelated-phase isolation, and
status/TUI list, detail and thread history. Set `BATON_03R_SUMMARY` to retain
the JSON accounting ledger and before/after source identities alongside the
console log. Run on the final candidate only and reuse this evidence in review.

### Worker CLI build evidence (068)

`tests.manager.test_cli_build_evidence` (`manager-pure`) checks the adapters'
options against retained `--help` output of the newest builds, the build tables,
and catalog levels. It runs no CLI, Docker or provider. On a new CLI build,
capture its help into a new `fixtures/<provider>-<build>/` directory with a
provenance file; keep the old ones. What a real turn of a new build reports is
not a test: the owner checks new images with an ordinary Run after
`pool install-images`.

### Installed CLI help (01F)

`sh v12/python/verify-01F-cli-help.sh` selects the six exact IDs in
`tests.tools.test_cli_help` (logical group `tools-pure`, parallel registry).
It uses plain worker `python3 -B` and one worker, with no prepared-interpreter
lookup, frozen build, live instance, provider or engine. The gate covers the
entire new test module; do not duplicate it on the same final candidate.
Set `BATON_01F_SUMMARY` to an external JSON path and retain stdout/stderr beside
it; the gate writes collected/executed accounting, environment, duration and
before/after source identities. Run only on the final candidate.

The drift test obtains verbs from real parser trees, the installed dispatch
table and the manager/work early dispatch branches (including imported command
collections), independently of the help descriptions. It checks purpose lines,
nested verbs, accepted leaf operands and both option-selected Start/create
forms. A deliberately undocumented dispatch entry proves the guard fails.
The installed source entry is exercised without building a distribution.

### Failed implementation recovery refusal exits (03C)

`sh v12/python/verify-03C.sh` uses plain worker `python3 -B` and at most four
runner workers. It selects six individual IDs in the existing
`tests.tools.test_owner_phase_start` module (`tools-pure`), including the changed
regression and new pending-Start cancellation case. No whole slow class, group,
scans, live engine/provider, prepared interpreter or frozen build is selected.
The gate covers the touched tests and focused retry/replay regressions on the
final candidate only; reuse its evidence rather than rerunning those IDs.

Real stores and cancellation owners prove that a stale input binding names its
bound successor attempt and Run, refuses foreign consumption, and retains its
evidence. Installed Start diagnostics supply the exact instance selector; the
tests execute the named cancel-job and cancel-status commands and observe complete
shutdown and no pending Start. Engine/provider I/O is deterministic simulation.
Other failed-input custody refusals retain their category/code and gain the same
cancel/shutdown/replace guidance. Existing rejection expectations are preserved.
Set `BATON_03C_SUMMARY` to an external JSON path to retain accounting, environment,
duration and before/after source identities; keep the console log beside them.

### Direct integration credential endings (04I)

`sh v12/python/verify-04I.sh` uses plain `python3 -B`, at most four workers,
and individual test IDs. It covers the touched integration-port module,
selected managed-apply success/failure/restart and direct stage handoff cases,
and the store-decided sweep regressions. Affected groups: `tools-pure` and
`manager-pure` (Authority port and retirement owner). No whole group, scans,
live provider/engine or frozen build is selected. The real stores and owners
run against deterministic Authority/engine boundaries; composed stage cases use
the real Authority too. Runtime logs in these fixtures contain synthetic text.

New expectations require fence-before-retirement for refused/abandoned direct
attempts, committed pass before successful retirement, separate gate discharge,
retained hold evidence, refusal of live/uncertain/unresolved writers, no remint
after retirement intent, and removal of slots and lifecycle records on endings.
Managed apply now explicitly checks credential absence for ended members.
Set `BATON_04I_SUMMARY` to retain the ledger, environment, measured time and
before/after content identities beside the console log. Run on the final
candidate only; reuse its focused evidence during review.

### Attempt log paths and damaged shard reports (04K)

`sh v12/python/verify-04K.sh` uses plain `python3 -B` and at most four workers.
It selects individual IDs from the touched failure-cause and parallel-runner
modules (`tools-pure`), plus four boundary owner inventory IDs and focused
log retention/credential-symlink regressions. No whole group, live provider,
engine or frozen distribution is selected. `BATON_04K_SUMMARY` retains the
JSON ledger and adjacent before/after source identities; retain console output
alongside them. Run the final candidate only and reuse that evidence.

The snapshot tests exercise real log rooms and diagnostic composition, retained
provider selection across a reopened control store, and JSON snapshot consumers
(status, viewer and TUI detail). They require absolute paths only for observed
regular files, closed absence/inaccessibility states otherwise, and per-stream
shell-quoted follow commands. Consumers perform no log reads. No TUI index-row
change is needed: shared phase facts already feed the detail view. Shard tests
inject empty, malformed and unreadable reports after child completion, preserve
successful sibling accounting and check atomic report publication. Existing
credential isolation and failed-verification regressions remain selected.

### Worked Job/Run flow (02I, 01L S8)

`tests.tools.test_job_runs_workflow` drives one Job through the 00H shape on
the installed nouns: a reviewed Run held after its worker declared `unable`,
a stop and restart over the same stores (09I: the in-place conversion this
step ran retired with schema 19, 084L/DEP-3a), `job replace-run` while
`scheduler drain` holds admissions, one launch
after `scheduler resume`, the inherited review history and a fresh reviewer,
`job mark-done` naming the satisfying Run, the dependent Job's readiness, and
archive and restore. Every owner act goes through `tools.stack_command`, the
status read is the installed `status --json`, and the list and rows are the
TUI's and viewer's own. Simulated, and nothing else: the container engine, the
provider, the checkpoint profile, the installed runtime and the pre-01L stores
(the conversion suites' dropped-table shapes). No live qualification is
claimed. The module belongs to `tools-pure`; `tests.authority.test_run_selection`
(`authority`) gains the activation-history case the flow found.

### One retry operand (035)

`tests.tools.test_request_id` (`tools-pure`) holds every installed leaf to one
idempotency operand, `--request-id`, with one help text; the former
`--operation`, `--operation-id` and `--request` stay registered only to refuse,
naming `--request-id` (`run thread answer --request` names the phase request
answered and is kept). It also checks the cross-runtime spelling levels
(`cli_spelling` 2: S6 nouns with the former operand; 3: `--request-id`) and the
printed receipt's `request_id` field. The help and docs suites
(`test_cli_help`, `test_command_refusals`) skip a retired operand's hidden
action rather than require it in help. A test that drives an owner command
passes `--request-id`.

### Release worker images (04T)

`tests.tools.test_worker_image_delivery` (`tools-pure`, parallel registry) covers
the worker-context writer, the one worker-image build owner
(`tools/worker_image_install.py`), its `worker-images.json` record (`reference`,
`digest`, `cli_build`, `marker` per provider) and the installed
`pool install-images`, with an injected engine runner. `tests.tools.test_release`
(`tools-pure`) proves a build writes `worker-context/` and the runtime's record and
a release archives `distro/`, `worker-context/` and `INSTALL.md`; its fixture
commit carries the real recipes with a synthetic wheel lock
(`tests/tools/worker_context_fixture.py`), so no package index is reached.
`tests.tools.test_packaged_worker_images` (`tools-packaged` only, parallel
registry) unpacks a release-shaped tarball around the BUILT bundle and runs the
unpacked `pool install-images` with a SIMULATED engine script on PATH, then reads
the record back; `just test-packaging` runs it. `tests.tools.test_release_onboarding`
(04S S5, `tools-packaged` only) continues from the same tarball through installed
commands only: `pool install-images`, `instance bootstrap --example-inputs`, an
install without `--distro`, `account add` with a fake `claude` login CLI on PATH,
two `pool add-worker` calls, `pool check --instance`, catalog registration and
`job create --schedule` on the stopped instance, against a disposable git project.
`tests.tools.test_pool_apply` (`tools-pure`) covers the pool verbs in process on a
really installed instance with a recorded stand-in `git`. None of these use Docker, a
network or a provider; a real image build remains a host step.

## Verification read isolation

Task verification enforces Landlock BY DEFAULT (028/03Q); the documented
opt-out is `BATON_VERIFICATION_ISOLATION=off`, and any other value — unset,
the legacy `landlock`, or a typo — enforces the boundary. The boundary
denies credentials only (owner ruling 2026-12-15): everything else, including
`/tmp`, `/var/tmp`, `/proc`, `/sys` and the network, stays usable, so tests
need no confinement workarounds beyond the credential roots. Where `/proc` is
denied anyway (a stricter runtime), process accounting (`_issuing_domain`,
`_process_started`, `stack._proc`) is answered by the narrow mediated reader
the adapter delivers in `BATON_PROCESS_ACCOUNTING`; without one a denied read
stays unknown and fails closed. See
[LANDLOCK-VERIFICATION.md](LANDLOCK-VERIFICATION.md) for the exact rule set,
mount probing, credential-denial guarantees, the mediated reader, the plain-Python `verify-landlock-compat.sh` and
`verify-03Q-landlock-default.sh` gates and the `tools/landlock_sweep.py`
whole-gate sweep. Setting the variable alone does not isolate a shell:
compatibility sweeps must actually enter the boundary. Tests binding adapter
code must not consult the live worker exchange: bind an empty
`worker_inbox.channel` so fixtures read the same on hosts and inside confined
worker verification. Tests that observe processes read them through
`tools.stack._proc` (mediated when `/proc` is denied) and fail on an
unreadable state rather than count the process gone.

## Correction findings on the fresh path

A correction attempt that restores no provider context is told the opening
verdict's findings (Job 053, from the 04R Run that resubmitted one candidate 25
times). Coverage extends existing registered modules:
`tests.tools.test_stage_execution` (`tools-pure`) drives a composed fresh
correction through the real Claude adapter and checks its prompt, the journalled
delivery, a refused resolution and a colliding redelivery;
`tests.manager.test_claude_context` (`manager-pure`) checks both adapters'
prompts, each refusal of a mismatched or unusable document, and that a restored
correction keeps its bound feedback file with no second transport, and that a
context-serving correction turn that would open a new conversation is refused
before any provider runs; `tests.tools.test_native_handoffs` (`tools-pure`)
drives a native-handoff correction and checks its prompt carries the findings.
The fresh path's authority is the manager's delivery journal. The new
`provider_context` entries are owned and probed in
`tests.manager.test_boundary_inventory` (`scans`). No registry change. The adapter
bytes change, so a deployment needs new worker images.

## Correction-round holds (Job 054)

`tests.job_manager.test_correction_hold` is a new module in the `job_manager`
group, registered in `PARALLEL_MODULES` (per-test disposable stores, no engine).
It reuses `tests.job_manager.test_review_driver`'s real-custody `DriverCase`,
reached as a module attribute. It
covers the default allowance of 5, the configured allowance, the exhausted and
identical-resubmission holds, a changed resubmission, one owner round followed
by a second hold, both orders and a two-handle thread race of hold versus round,
and Runs without the field. The composed end-to-end case over the installed
owner CLI is
`tests.tools.test_owner_phase_start.OwnerPhaseStart.test_correction_hold_owner_continue_and_identical_resubmission`
(`tools-pure`). Changed expectations: `test_review_driver`'s ten-round
materialization case now configures `configured=10`; `test_job_control_command`'s
profile routing case expects the hold; `test_bootstrap` checks that
`correction_rounds` travels and is validated. Affected groups: `job_manager`,
`tools-pure` and `tools-packaged` (bootstrap input). No live provider, engine or
network is used.

The owner's continue after a hold is told the held verdict's findings (Job
054b): `provider_context`'s one governing-verdict resolver, shared by the fresh
path and the context guard, takes the later of a committed correction round and
a hold whose bound implementation episode precedes the attempt.
`OwnerPhaseStart.test_owner_continue_after_a_hold_is_told_the_held_findings`
covers the exhausted and identical-resubmission holds and a later hold under the
0-round profile, and
`test_owner_continue_after_a_round_then_a_hold_is_told_the_held_findings` a hold
after a correction round (never the round's stale findings), both in
`tests.tools.test_owner_phase_start` (`tools-pure`). No registry change.

### Repaired design inventory and absolute selectors (04U)

`sh v12/python/verify-04U.sh` runs `verify-01l-design.sh` and
`verify-absolute-instance.sh` sequentially, reporting failure if either fails.
Both use plain `python3 -B`, one worker and exact existing test IDs; no prepared
interpreter, whole group, frozen build, live provider or engine is selected.
The design gate selects six documentation/registry IDs (`scans`, `tools-pure`)
and three structural checks; the absolute-selector gate selects 24 IDs
(`tools-pure`). No test module or expectation changed.

The installed CLI inventory is checked against the third (installed) column,
including nested Job/Run leaves, metadata and the documented `--request-id`
convention. Former spellings alone do not satisfy it. The removed
`OwnerMarkedDoneArchive.test_owner_marked_done_archives_restores_and_open_job_refuses`
is covered by three current `ArchiveWork` methods in `test_terminal_job_archive`:
`test_archivable_job_and_its_runs_leave_the_default_view_by_display_id`,
`test_restore_brings_the_job_and_its_runs_back`, and
`test_refused_without_terminal_outcome_naming_how_to_close`.

Set `BATON_01L_DESIGN_SUMMARY` and `BATON_ABSOLUTE_INSTANCE_SUMMARY` to external
JSON paths to retain each ledger and adjacent before/after source identities;
retain the combined console log alongside them. One final-candidate 04U run
supplies both focused gates' evidence; do not rerun them separately.

## Authoring shutdown deadline (Job 050)

The manager's shutdown budget re-reads the controller's requested absolute
deadline before every step and only lowers its own, and the controller's report
states the requested deadline when the manager's is later (the manager's value
kept as `manager_deadline`). `tests.manager.test_authoring_shutdown_deadline.FastContract`
(`manager-pure`) reproduces the rc.4 overshoot with an injected clock and checks
the report clamp. No registry change.

## Superseded attempt rows (Job 055)

An implementation attempt a correction round or the owner's continue after a
correction hold superseded reads why it ended, never the failure-cause shape.
The Run publishes the ADDITIVE `superseded_attempts` (`run_progress`), read
through the Worker Manager's verdict reader for the findings locator.
`tests.tools.test_correction_status.SupersededAttemptRows` (`tools-pure`)
checks each supersession, the unpublished fallbacks and that a real failure
keeps its shape on `status`, `job status` and the TUI detail;
`tests.tools.test_owner_phase_start.OwnerPhaseStart.test_superseded_attempts_say_why_they_ended`
(`tools-pure`) drives a real correction round, a hold and the owner continue and
checks the published facts and every surface. No registry change.

## TUI column header (Job 05D)

The Job index has a pinned header line of short column titles (abbreviated to
the column's width; a dropped column drops its title) and a rule beneath it; the
Run detail's phase rows get the same. `tests.tools.test_job_tui.ColumnHeader`
(`tools-pure`) checks alignment at wide and narrow widths, the dropped progress
title, pinning while the rows scroll and the detail phase titles. Changed
expectations in the same module: rows and the selected line moved down by the
two header lines (`JobUuidColumn`, `RecordedNames`, `TheList` case 02 and
`LayoutNomination.shown_rows`). No registry change.

## Parked `job create` and `job revise` installed (Job 015 cutover)

`tests.tools.test_job_capture_command.TheInstalledCommand` (`tools-pure`) drives
the installed router: parked `job create` and `job revise J` (history in `job
status J`), the help of both forms, create → revise → `job schedule J` binding
the current revision and the refused revise afterwards, and the role check moved
to scheduling (a parked create needs no worker). `EveryNamedCommandParses` now
parses the `create` step under the router too; the release-router helper in
`tests.tools.test_terminal_job_archive` selects `job create`'s parked form when
`--schedule` is absent. No registry change.

## Reviewer choice by worker identity (Job 05C-1)

`tests.tools.test_reviewer_identity` (`tools-pure`, registered in
`tools/parallel_test.py`) covers several things:
- the model catalog's glob matching, first-match rule and refusals;
- the identity frozen at pool activation;
- SCH-3b's rank order, over real job stores;
- the vendor floor (two Codex subscriptions never satisfy required diversity);
- the pre-05C provider preference of an older pool generation;
- the attempt identity status member and its detail line.

Changed expectations:
- `test_pool_apply`: every worker names a catalogued `--model`, and `pool check` lists each worker's identity;
- `test_sticky_worker_assignment` and `test_wait_states`: required-diversity causes name the vendor, and the add-worker fix names `--model`.
- `test_release_onboarding`: its add-worker calls name `--model`/`--reported-identity`.

09Y (owner ruling 2026-12-24, option B; DESIGN SCH-3c, Job 084 item 1) supersedes the three lines above: a worker
names no model, level or reported identity, and `pool add-worker`/`pool compose-worker` refuse those flags with one
structured refusal (the same command without them, `pool models`, the `pool set-tier` template). Changed
expectations:
- `test_pool`, `test_pool_apply`, `test_codex_selection`: the refusal and its exits; a composed selection names only
  provider and CLI build; the one recompose template names no model or level; `pool check` prints each worker's
  provider and account, then the tier map (no new readiness rule: a pool without a map still reads a worker's
  recorded model, as before); a worker's recorded model from an earlier build stays readable (`older_workers`,
  simulated); a bare removed flag (`--model` with no value, also before the worker id) and a dash-led value (`--model -1`) get the same refusal, and its printed retry is a command the parser takes. `InstalledPoolCase` maps tier 1 for claude and codex in
  `setUp` (`TIER_MAPPED`); the reasoning-level spelling rule is the tier-map entry's (`choice_problem`).
- `test_connected_creation`: its compose-worker fixture names no model and writes a claude tier-1 map entry;
  the infeasibility case removes it first.
- `test_release_onboarding`: its add-worker calls name no model flags.
- `test_cost_tier.TheJobTier` (owner ruling 2026-12-24): a MANUAL research reservation journals the tier map's
  entry for its worker's provider at the Job's tier (start tier, then the owner's), the published context carries it
  as the `operation` member, other operations journal none, and a missing entry is refused naming `pool set-tier`.
- `test_claude_agent.AResearchOperationRunsTheTierMapsModel`: the report's provider argv names the delivered
  `operation` model; no context runs the worker's own; a malformed or other-provider member is refused.
- `test_stage_execution.OwnerPacedResearchTurns`: a research phase on a new model-free worker under a tier map
  launches the real adapter with the map's model, journals its delivery, settles completed and its attribution
  matches (deterministic provider; the instance's map simulated at `stage_execution._tier_map`).
  `provider_fixtures.identities(without=MODEL_MEMBERS)` composes that model-free worker.
- `test_pool_apply`: the removed-flag retry never drops one of the verb's own options (`--memory=16G`, `--cpus 2`).
- `test_cli_help.LivingDocsStateNoReleaseVersion`: `INSTALL.md` is MARKED; its move note keeps the explicit
  12.<release>.<patch> cut-off in one marked history section.

Review round 1 additions:
- `test_pool_apply.ANewRuntimeOrCatalogReMintsThePoolGeneration`: a generation activated without identity is re-derived by `pool refresh` (and `pool check` names it), then activated; a catalog overlay edit is picked up the same way.
- `test_pool_apply`: the unknown-model refusal names the instance overlay `<instance>/config/model-catalog.json`, and writing it admits the model.
- Review round 2: `test_pool_apply.TheOverlayCannotChangeAVendor`: an overlay relabelling a model's vendor, an overlay `providers` map and an `"*"` catch-all of another vendor are each refused at add-worker, `pool check`, activation (`ContractRefusal`) and creation (`BindingRefusal`), naming the overlay; a same-vendor catch-all only re-tiers. The overlay-fix test's entry now names the worker's provider vendor.
- `test_runtime_upgrade`: `instance upgrade-runtime` re-derives the configured pool generation.

## Cost tiers (Job 05C-2; automatic escalation removed by Job 06K)

`tests.job_manager.test_cost_tier` (`job_manager`, registered in `tools/parallel_test.py`) drives SCH-3c over the real
custody provider and Job store with a real pool activation and real reservations: the starting tier, its asked-for
nearest-lower fallback and never a higher tier (a DECISION naming `pool add-worker` and the owner's nomination), the
owner tier, untiered pools and pre-05C Runs, the review floor (a DECISION when no reviewer meets it, a wait when one is
busy), re-tiering on a new catalog version (rebinding implementation and re-picking a reviewer below the new floor),
no automatic escalation (no-progress rounds counted and shown with the owner's complete nomination commands, an
unchanged candidate taking the 054 hold at every tier), and the design-proposed tier.

Changed or added expectations:
- `test_job_capture_command`: `job create`/`job revise --tier --fit` record and validate; revise names the new operands.
- `test_job_runs_workflow`: `job replace-run --tier` journals the owner tier for the successor (09I: in its own
  pre-dispatch case, `test_replace_run_tier_is_journalled_and_bound_to_its_request`, where the successor without a
  frozen tier map is the 084L4 owner DECISION).
- `test_job_tui.ColumnHeader`: the TIER column (its `↑` marker removed by 06K), its absence without a tiered Run, and PRJ/TM titles.
- `test_pool_apply.PoolCheckSaysTheTiers`: each worker's tier; a pool with no implementation worker at the start
  tier is not ready (06K).
- Review round 1: rounds with empty findings never count as repeats (now in `test_cost_tier.NoAutomaticEscalation`).
- Job 06K (owner ruling 2026-12-17, no automatic escalation): `test_cost_tier.NoAutomaticEscalation` replaces
  `Escalation`: two no-progress rounds keep the tier; status, `job status J` (`work_show._tiers`) and the TUI detail
  carry the count and the owner's complete nomination commands, which the test runs through the installed CLI parser
  and `bash -n` and finds uncut in the rendered TUI phase at 200 and 80 columns; the repeated verdict the allowance
  holds on is counted; an unchanged candidate below the top takes the 054 hold; an owner `--tier` sets the
  replacement Run's tier. `TheImplementationTier` proves a tier-1 Run with only higher-tier workers holds DECISION
  naming `pool add-worker` and the nomination, never running on them. `TiersOfAnotherCatalogVersion` re-tiers on a
  new catalog version whose start tier is 3 (rebinding implementation, re-picking the reviewer below the new floor)
  and compares a nomination on one scale; `test_account_pause.TierRebind` keeps paused-account eligibility after
  that rebinding. Removed with the rule: the pending-escalation recovery test, the hard-excluded and top-tier
  unchanged-candidate tests and the untiered `escalate_unchanged` test; `OneModelAtTwoLevels` and the v1 round test
  no longer escalate; `test_job_tui`/`test_reviewer_identity` drop the `↑` marker; `test_job_control` reads the
  two-member streak.
- 06K review r2: the missing-tier DECISION carries separate `exits` (add-worker said without a command; cancel;
  re-run at the nominated tier), each command its own verbatim line in every view
  (`TheImplementationTier.test_without_the_runs_tier_no_higher_tier_is_used_and_the_run_holds_naming_the_nomination`);
  a binding above the Run's tier is dropped on every reservation, so a waiting tier-1 Run reserves the added tier-1
  worker, never its bound tier-2 one (`test_a_binding_above_the_runs_tier_is_dropped_and_the_run_reserves_its_own_tier`);
  recovery refuses a tier-2 target for a tier-1 Run
  (`test_recovery_never_recommends_or_binds_a_worker_the_next_reservation_would_drop`).
- 06K review r3: an earlier build's automatic `escalation` Run record is history, never authority
  (`TheImplementationTier.test_a_historical_escalation_record_is_never_authority`: owner tier 1, a base-era escalation
  record to 2 with the role rebound to the tier-2 worker; plan, recovery and status read tier 1 and the reservation
  takes tier 1, never 2).


### Owner ending of held direct integration (04L)

`sh v12/python/verify-04L.sh` runs exact new and touched IDs using plain
`python3 -B` and at most four workers. Affected logical groups: `tools-pure`
and `manager-pure` (retirement owner exercised by the port). No whole group,
slow class, live provider/engine, prepared interpreter or frozen build is used.
The installed `attempt end-integration` scenarios use real Authority, Run,
manager and coordinator stores with a simulated engine/provider. They prove
credential removal, unchanged target hold evidence, replay, and recovery after
an interruption following the Authority fence. Existing ordinary settlement
and successful direct-integration regressions stay selected. The diagnostic
test executes the 04I reporting tail for each ledger/drift combination.
Set `BATON_04L_SUMMARY` to an external JSON path to retain the accounting ledger,
environment, elapsed time, and adjacent before/after source identities; retain
the console log beside them. Run on the final candidate and reuse the evidence.

## TUI command help (Job 067)

`tests.tools.test_job_tui.CommandHelp` (`tools-pure`; no registry change) covers
the `:` command registry (`job_tui.COMMANDS`): the drift guard (every entry is
dispatched, listed by `:help`, explained by `:help <cmd>` and completed; an
entry missing its purpose, usage, help text or examples is refused at
construction; a fixture entry added to the registry reaches all four with no
other edit), every registered command dispatching from every screen, the help
page's content for each origin screen and its scrolling at four sizes,
`:help <cmd>`, `:help <unknown>` naming the closest commands, Tab completion,
the key tables against `_NAMED` and the bottom bars, and that help reads
nothing. `TheRealProgram.test_the_real_terminal_completes_with_tab_and_help_opens_its_page`
drives Tab and `:help` through the real curses loop on a pseudo-terminal.
Review round 1 additions: help, the command line and its answers while loading,
after a failed first read, with the selected project gone and below 60x8;
answers with wide and combining characters at 60x8, narrower and wider, never
losing the pointer; and every single-character key acting exactly on the
screens whose table lists it (`p` with and without a committed search).
Review round 2 additions: the exact below-minimum limits JOB-VIEWER.md states,
and the Details note against a PARKED Job with a cancelled Run and one without.
Changed expectations: `CommandMode`'s unknown-command answer is now
`unknown command :x — :help lists every command` (the one-line `:help` answer
is replaced by the page), and the 058 key-bar check also holds `HELP_KEYS`.
Deterministic snapshots only; no engine, provider or live instance.

## Cross-team mail: format and sending (Job 092 slice M1)

Two new modules, both in `tools-pure` and both registered PARALLEL in `tools/parallel_test.py`.

**`tests.tools.test_mail_envelope`** is pure, or uses files under the case's own temporary directory. It covers:
- the `baton.mail/1` member rules: a 16-id `in_reply_to` is accepted and a 17-id one refused; the byte cap and its
  split advice; the closed member set and duplicate members;
- that the largest message fits one discussion post;
- the post record and its classification;
- the private-mailbox check;
- publication: once, never replacing an existing name, then the move to `sent/`.

**`tests.tools.test_mail_send`** drives `mail setup|send|list|show` over one really installed fixture instance
(`test_connected_creation`), with its real Authority and owner authentication. HOME and XDG_CONFIG_HOME are the
case's own temporary directories. The receiving team is a registry entry and a mailbox under the case's root:
there is no second instance and no live mail. It covers:
- a send that captures a parked `mail`/`later` Job, and a `--job` send that continues its thread;
- an interrupted send, before and after recording, republishes identical bytes;
- an already published message only moves to `sent/`;
- the "publication not confirmed" wording;
- an idle team is registered at serve start, and `_serve` registers before it serves.

No engine, provider or Docker.

Changed registries: `tests/tools/test_command_refusals.py` `MODULES` and `tests/fixtures/command-entry-points.json`
gain the four `mail` leaves. `tests.authority.test_identity` pins `derived`, which moved from `job_load` to
`authority/identity.py`, to the former load rule.

## Cross-team mail: receiving (Job 092 slice M2)

**`tests.tools.test_mail_intake`** is in `tools-pure`, registered PARALLEL in `tools/parallel_test.py`. It uses the
fixture of `test_mail_send` (one really installed instance, its real Authority, HOME and XDG_CONFIG_HOME under the
case's root). Another team's messages are envelopes composed by `mail.envelope` and published into this team's
`new/` as its send would. A move is the real `job export` and `job load` into a second fixture instance under the
case's root. It covers:
- routing: a first message captures a parked `mail`/`later` Job titled with the subject; a later message and the
  reply to our own send go to the Job holding the thread; `regarding` attaches to the one open local Job; a closed
  holder continues on a new Job with the history copied; a `closes` message, then a later one, reopens the thread;
  five questions and one reply covering four leave one "for us";
- recording: an injected fault at every step (inside and after the transaction) gives one Job and one post; an
  interruption before and after the transaction, across export and load, gives one Job and one post, and the
  interrupted send's rerun there publishes its kept bytes; bad messages go to `bad/` with their reason;
- the manager: its intake and outgoing settlement, the hourly registry refresh, the mailbox lock against
  `mail receive`, a retired instance that never scans, the loop's hook;
- the reserved `mail-` and `mailr-` thread names in `job thread open|post`.

No engine, provider or Docker. Changed registry: `tests/fixtures/command-entry-points.json` (`mail receive`).

## Cross-team mail: two instances (Job 092 slice M6, first part; Job 0AA)

**`tests.tools.test_mail_two_instances`** is in `tools-pure`, registered PARALLEL in `tools/parallel_test.py` beside
`test_mail_running_job`. Team alpha sends with its real `mail send`, and team beta's real intake records the message,
so both instances' stores hold the exchange. HOME and XDG_CONFIG_HOME are the case's own, so there is one registry
for both teams, as on one host. It covers:
- two really installed fixture instances, each with its own stores and `mail setup`:
  - five questions answered by one reply, with both sides holding the whole exchange and agreeing on the turn;
  - an idle team registered at serve start and then receiving;
  - an interrupted send, stopped after and before recording, received once with the bytes it recorded;
  - an interrupted receive across a move (real `job export`, a fresh install, `job load --template`, `mail setup`
    there): one Job and one post per message, the old instance refused, and the reply from the loaded Job coming
    back to alpha;
- urgent cancel then `job replace-run` on the installed, serving receiver of `JoinedNomination`, through its own
  `mail receive`: the replacement's first attempt is delivered the message;
- a held phase receiving the message at its next launch, and mid-turn continuation (the same session resumed with the
  message inline), on the composed deployment of `test_native_handoffs.HandoffJobCase` and its actual `claude_agent`
  workload. That deployment is no installed instance, so its intake is `mail_intake.receive` over its Authority.

SIMULATED: the providers (scripted workers, or the composed deployment's process seam; for the mid-turn case the seam's
result record names its session, as a real provider's does). No engine, Docker or live provider. Transition receipts
(M5) are deferred.

The display (M4; Job 0AJ, slice M6 part 2). At each step of the installed-instance scenarios above (five questions,
idle team, interrupted send, the move, urgent replacement), the module's `Display` reads each instance's mail through
the product:
- the installed `status --instance` and `status --json`, through `test_terminal_job_archive.installed_command`;
- the publisher's warm reader, `test_mail_intake.publisher_reads`: `job_manager status --serve-reads` with the argv
  the stack builds. `test_mail_intake` uses the same helper;
- the TUI's `Session.frame` over that published file and the instance's discussion reader (`job_status.source`), with
  no terminal: the Jobs list MAIL cell and its blinking, the header, the `f` filter and the Messages tab.

It checks that the instance `mail` member and each Job's `mail` member are the same in `--json` and in the published
document, and that both sides agree: the sender shows `waiting` where the receiver shows `waiting intake` and then
`for us`. It also checks that the old instance after a move shows `mailbox not read here` with no count, and the TUI
`mail unknown`, while its Jobs keep their own counts. Right after a reply, a TUI still on the earlier publication
shows the published `5/5` in its list and on its Messages tab (0AF: the tab's count is the published member); the
next publication says `6/0` on both. The composed `HeldAndMidTurn`
receiver has no status or publisher of its own.

`tests.tools.test_job_export` also covers conversation Jobs in the 084S/09J format:
- `ExportAndLoad.test_092_a_parked_conversation_job_carries_its_mail_and_loads_with_template`: a parked one exports a
  null template and needs `--template`;
- `LoadedJobsSchedule.test_092_a_scheduled_conversation_job_carries_its_runs_template_and_its_mail`: a scheduled one
  carries its Run's template.

Both keep their `mail-<thread>` records, and each post's whole bytes, where `mail receive` and `mail send` look for
them.

Review r1 (0AA) changes:
- One `mail` command runner is shared: `test_mail_send.run_mail`, which `MailCase.run_mail`, `IntakeCase.receive` and
  the M2 move test call.
- `test_mail_intake.mail_jobs|posts|rows` are module functions, which `IntakeCase` and the two-instance module use.
- `test_mail_send`'s dispatch case still requires stderr to start with the refusal. A refused `mail send` leaks its
  opened Authority (a product defect, reported), so the case collects garbage first and records ResourceWarnings
  apart from stderr; any other warning fails it.


## Templates are files (Job 084A1)

`tests.job_manager.test_template_files` (`job_manager`) and `tests.tools.test_template_command` (`tools-pure`),
both registered PARALLEL in `tools/parallel_test.py`. The first is the golden test: each of the six packaged
built-in files (`job_manager/templates/*.json`) says what proposal 2.10 says, declares its role contract's outputs,
order and caps, and yields byte-for-byte the former declarations and phase names (canonical digests pinned);
design-code/1's four-stage file is its one listed difference. It also drives every validator refusal of DESIGN
SCH-1c (bytes, members, names, outputs and their order, serial dependencies, one producer per review and one review
per producer, the last stage as the delivery review, approvals, roles, worker-template references) and the install
identity rule. The second drives `template add|check|list|show` through the installed dispatcher over a minimal
instance selector. Changed expectations elsewhere: `tests.tools.test_command_refusals` inventories
`template_command` (`tests/fixtures/command-entry-points.json` gains the four `template` leaves). Pure; no store,
service, engine or provider.

## The frozen stage lookup (Job 084A2)

`tests.job_manager.test_stage_lookup` (`job_manager`), registered PARALLEL in `tools/parallel_test.py`. For each of
the six built-ins it holds `stage_roles`' answers (lane, producer, review, pair, delivering stage, delivery review,
owner approval, next stage, names) to the answers the former code gave, read from that code where it still exists
(`cost_tier`'s kinds, `templates.phase_names`) and quoted where the lookup replaced it (the former
`assignment_role`, `episodes._stored_pair`'s design mapping). It proves each new resolution and its submission
carry their stages' frozen records (gates built from them); a genuine pre-084A2 resolution (records in neither copy)
is consumed for every built-in, its submission returned unchanged and read through its pinned template; records in
one copy only, in some stages only, edited or malformed are refused; a retry reads its lineage root's records and a
directly submitted resolution its submitted records; and `_stored_pair` over real disposable stores (built-ins, an
opened design continuation, a reserved Job not yet submitted, raw submissions including an operation stage). Schema
19 is asserted unchanged. `tests/job_manager/fixtures.py` gains `template_resolution`, `template_row` (the one
template-row writer: real resolution and its own digest by default) and `fresh_attempt_row` (the one retry-row
writer); `test_status`, `test_native_handoffs` and `test_creation` write through them. No engine or provider.

## The tier map setting (Job 084B1a)

`tests.tools.test_tier_map` (`tools-pure`), registered PARALLEL in `tools/parallel_test.py`. Over a minimal
instance selector it drives `pool set-tier` through `pool.main`: set, replace and remove one entry (the provider
goes with its last entry, other pool settings are kept), the read-only print, and the one capability function
`model_catalog.tier_entry`. Any `model@level` is kept as stated (an unknown model, another vendor's model, a suffix,
an unlisted level, a third provider); a catalogued model only adds a vendor/family hint. The same entry again and
removing an absent one change nothing even while the stack serves; a change with the stack live is refused naming
the instance's stop and start commands. Every refusal (level spelling, no model or level, no reported identity, a
negative tier, a provider that is not an id, `--remove` with a pair, an incomplete entry) changes nothing and names
commands that parse once their placeholders are filled. Changed elsewhere: `tests/fixtures/command-entry-points.json`
gains `pool set-tier` (read by `tests.tools.test_cli_help` and `tests.tools.test_command_refusals`). Nothing reads
the map yet (084T freezes it in the pool generation). No store, service, engine or provider.
Review r1: an entry is checked by the one selection check a worker's takes (`next_run_bindings.choice_problem`,
which `provider_choice` now calls); a change holds `stack.admission`; a tier that is not a number and an identity
starting with `-` keep runnable fixes; an unreadable catalog is said as such. Review r2: every printed fix is
replayed with its placeholders filled and must succeed; a misspelt level and a missing identity are named together;
a supplied identity is always printed attached (`--reported-identity=ID`); a non-ASCII digit tier is refused. `test_pool_apply.printed_commands` is
the shared printed-command reader (`InstalledPoolCase.fixes` and `test_tier_map` call it).

## Tier and provider per assignment; binding sets (Job 084T)

`tests.tools.test_binding_sets` (`tools-pure`), registered PARALLEL in `tools/parallel_test.py`. The one feasibility
function (`cost_tier.binding_sets`, `cost_tier.infeasible`) over plain workers and a tier map: Drift's Research at
tier 2 and Implementation at the default tier 1 on one Claude worker with the review on Codex; the infeasible pair
(Claude tiers 1-2, Codex tier 1; producer and delivery review at tier 2) has no set and names the stage, its tier and
the provider lacking it, or the delivery review's provider rule; a stage naming `provider` binds a worker of it; no
review floor; no nearest-lower tier; the owner's tier as every unnamed stage's default. Over a real disposable Job
store, pool activation and `scheduler.reserve`: the first dispatch binds the whole set, each attempt journals its
tier and the map's selection (`cost_tier.assigned_selection`, what the assignment context delivers), the infeasible
pair is a DECISION naming `pool set-tier` and reserves nothing, a generation without a tier map applies no selection,
and the frozen map is validated with its tiers. No engine or provider.
