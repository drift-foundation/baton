# Running the persistent v12 stack beside v11

W183883. Four recipes in `v12/justfile` start, stop, inspect and watch a
persistent v12 scheduler that runs **alongside** a running v11. They share no
service, store, configuration or port with v11, and none of them submits a Run,
calls a provider or touches version control.

**Jobs, Runs and attempts** (01L, owner 2026-12-15). A **Job** is one durable
backlog item with a stable display ID such as `00H`; code and stored records
call it Work (`work_id`). A **Run** is one bounded execution of a Job, with its
own Run UUID; code and stored records call it a Job (`job_id`, the Job store).
An **attempt** is one admitted phase execution inside a Run. "Instance" means
this deployment. Lists show each Job once; its Runs and attempts appear in
detail. The CLI realignment (01L slice S6) is landing in steps. Its first step
(S6a) moved the service, instance, store, attempt and admin verbs to their
final nouns: `scheduler serve`, `instance prepare-stop|lossless-stop|resume-execution|credential-sweep`,
`pool close-worker|reopen-worker|retire-worker` (and, 02Y, `pool lock|unlock`), `admin run-store|authority-store|writer-preflight|upgrade-display-ids|recovery-manifest|recovery-check`
and `attempt logs|diagnostics`. The second step (S6b) put every Job verb on
`job VERB J`, where J is the Job's display ID (or full `<8 hex>-W<n>` ID) as
the first operand: `job list|status|label|unlabel|labels|tag|untag|tags|discussion`,
`job thread open|post`, `job prerequisite add|remove`, `job prerequisites|dependents`,
`job record bind|read|cite|verify`, `job decisions|candidate|rounds|approve|reject|integrated|satisfied-elsewhere|close`,
`job create [--schedule]|revise|submit|schedule`, and the Run verbs that act on the Job's
current Run: `job mark-done|cancel|cancel-status|take-manual-control|record-integration|decline-integration`.
A Run UUID is never accepted where J goes; the refusal names the Job that owns
it. The `work`, `record` and `disposition` families are gone. An old spelling
is refused with the exact new command; the full map is in
`python/COMMAND-REFUSALS.md`. Every other command, flag, schema name and path
below keeps its current spelling for now: the remaining `manager` verbs take
`--job` as a Run UUID, until the later S6 steps ship the target verbs of
[DESIGN section 15](DESIGN.md#15-operator-surfaces-and-durable-records). The
third step (S6c) put every Run verb on `run VERB R`, R being the Run's full UUID
as the first operand: `run add-phase|start-phase|finish-phase|settle-attempt|withdraw-start|reassign-worker`,
`run approval|approve|recover-answered`, `run thread read|note|ruling|withdraw|answer`,
`run publication-inspect|decide|status`, `run settlement-preview|settlement-remove R` and
`run settle-stopped|settlement-status [R]`, plus `run recovery-item|recovery-decide`,
`run credential-recovery-withdraw` and `run review-uncertainty-items` with their
existing selectors; replacement is `job replace-run J --expect-run R` (same
text, acceptance and source; new text or a newer base is a new Job, see "Redo
work in a new Job"), and a fresh attempt keeps all its operands as `run fresh-attempt R`. The 045 host verbs
are `job open-host-run J` and `run add-host-phase|start-host-phase|note-host-phase|finish-host-phase R`;
an unadmitted replacement is withdrawn with `job withdraw-replacement J --expect-run R`.
Instance lifecycle is `instance start|stop|publish|repository|upgrade-runtime|bootstrap`
and the admission drain is `scheduler drain|resume|drain-status` (01L S6e);
deployed justfiles are rewritten for the runtime each upgrade or deploy installs.

**One retry identity: `--request-id` (035; owner RULINGS 2026-12-13).** Every
owner and operator command that changes something takes `--request-id ID`: a
fresh UUID you generate; the same id with the same arguments replays the
original result; the same id with different arguments refuses. The former
spellings `--operation`, `--operation-id` and `--request` are not aliases: each
refuses, naming `--request-id` (`run thread answer --request` still names the
phase request being answered, which is not a retry identity). The receipt a
command prints names your id `request_id`. Stored receipts and identities are
unchanged; this is spelling only. A runtime's `identity` reports
`cli_spelling: 3` once it takes `--request-id`; deploys and upgrades speak each
runtime's own spelling, so a drain sent to an older runtime keeps its operand.
Job archive/restore as described there is likewise target behavior until its
slice ships; this page documents the commands installed today.

094 (owner 2026-12-22): a Run's Details in the TUI read in plain words. Each
phase has one head line (state, round N, elapsed time, worker provider and
model@level); the selected phase then shows every round of its exchange in
order: the implementer's time, cost and outcome with its whole report (the
recap of its sealed result and the files its retained response lists), then
the review's verdict with its whole findings (`findings.txt` of the verdict's
retained `findings` output). Everything is wrapped and scrolls; nothing is cut.
A report or findings file that is missing or unreadable is said with its path.
`d` shows or hides every phase diagnostic exactly as before (attempt and
verdict identities, times, log paths, lifecycle steps, model and token
detail). `job rounds J [--run R] [--json]` prints the same story, read-only;
`--json` is schema `baton.job-rounds/1`. Both read the recorded exchange of
the one Run selected (`job_observation.run_rounds`); the status document
carries none of it. The TUI over a status file (`--status`) cannot read it and
says so.

The TUI counter column, status/viewer summary and Job detail show the Run's
progress as `phase/attempt/round`, for example `review/7/0`, `impl/2/1` or,
for a Run whose template named its phases, `Code review/7/0`
(phase/attempt/round: the active phase, else the last finished; that phase's
attempt number (every worker launch: retries, restarts, start-phase and
corrections); review rounds that requested changes). The active phase is one
with a live attempt that has not ended (a phase queued or blocked between
review rounds is not active, so the last finished phase shows); a phase that has not started is never shown, so a Run
with nothing started shows a blank cell, and an ended Run shows its last
finished phase. A host Run shows `host/<phase>` for its open host phase, or
`host`. `?` marks only a contradiction or damaged part, for example two phases
active at once or `review/?/0`, never zero. The TUI's `?` key opens Help, which ends with this legend. A review round is a recorded changes-requested verdict or finding request;
its correction/continuation is not counted a second time. Acceptance resets the
round count. A replacement Run starts its own counts; earlier Run counters remain
in Job detail. Counts are observations, not an automatic escalation rule. The
counter is its own column just before the status, which stays the row's last
field (in `status` and the viewer list too). Narrow terminals pay for it by
shortening project and team first, then the name; only a row that still does
not fit wraps, and its state words are never cut. A store that cannot answer
for a Job's rounds shows `?` for that Job; the status read itself goes on.

**An installed deployment is standalone: its own directory is the interface.**
Bootstrap takes two operands and builds the distribution itself; after that,
nothing but the destination is needed.

```sh
cd v12
just setup                                   # ONE TIME: the build environment
PROJECT="<project>"                          # your project's name
INSTANCE="${BATON_INSTANCES_ROOT:-$HOME/baton-instances}/$PROJECT/instance"    # where it is installed
just bootstrap inputs.json "$PROJECT"        # ONE TIME: builds and installs

cd "$INSTANCE"
just start          # the scheduler and its snapshot publisher
just status         # process health, snapshot freshness, Jobs
just monitor        # the read-only view; Ctrl-C to leave it
just stop           # only the processes this deployment owns
just repository     # what its repositories actually are, read-only
just identity       # what this build IS, in full
```

The installed `--help` lists every command with its purpose. Each family's
`--help` also lists delegated verbs, and `VERB --help` shows its operands,
including parent options that must precede the verb. Use:

```sh
baton-v12-stack --help
baton-v12-stack manager --help
baton-v12-stack job --help
baton-v12-stack run start-phase --help
baton-v12-stack job create --help
```

`run start-phase --help` shows both ordinary owner Start (selected by
`--request-id`, with `--body`, `--candidate`, `--evidence`, `--provider` and
`--verification`) and the research-container form. `job create --help`
shows the parked form, ordinary creation and `--mode manual`; help with either selector gives
the same complete forms. No store, instance or running service is needed for help.

### Quick capture: parked `job create` and `job revise` (Job 015)

`job create` without `--schedule` records a **parked** Job: a title, an
objective, optional labels and its project, and no Run. It needs no worker and
no running manager; a parked Job can be captured on an instance whose pool has
no worker yet. `job schedule J` later starts its first Run, and that is where a
stage no configured worker serves is refused, naming `pool add-worker`
(owner ruling for the 015 cutover; `job create --schedule` checks the same).

```sh
"$INSTANCE/distro/baton-v12-stack" job create --instance "$INSTANCE/instance.json" --title 'Quick idea' \
    --objective 'What the Job must achieve' --label idea --request-id "$(uuidgen)"
"$INSTANCE/distro/baton-v12-stack" job create --instance "$INSTANCE/instance.json" --from ideas.txt
"$INSTANCE/distro/baton-v12-stack" job revise J --instance "$INSTANCE/instance.json" \
    --objective 'The sharper text' --request-id "$(uuidgen)"
"$INSTANCE/distro/baton-v12-stack" job status J --instance "$INSTANCE/instance.json"
```

`--instance` may be omitted when the installed command's own instance is meant:
every installed verb (`status`, `monitor` and `tui` included) then runs on the
instance whose `distro/` holds the command. A command with no instance of its
own (an unpacked release's) refuses, naming `--instance`; `status`, `monitor`
and `tui` never fall back to `BATON_V12_STACK_ROOT` or the XDG state root. A
stack verb takes its `--instance` after the verb: `baton-v12-stack tui --instance I`.
`baton-v12-stack` reads `--instance` once, before the command runs: it resolves
the path as the kernel does (a project link such as `~/baton-instances/baton`,
or `..`) to the instance's real path and hands the command that path. It refuses
`--instance` given twice, abbreviated (`--inst`) or without a value, and prints
the corrected command. No option of any command may be abbreviated.
`--project` names the
project (UUID or name) and may be omitted when the instance has one. `--from
FILE` records many Jobs: JSON (a list, or `{"jobs": [...]}`, each with `title`,
`objective`, `request_id` and optional `labels`, `project`) or plain text, one
Job per block separated by a line holding only `---`, each block starting with
`title:`, `request-id:` and optional `project:`/`label:`/`labels:` header lines,
then a blank line and the objective. The file is checked whole first; each Job
is then recorded under its own request id and reports created, replayed or
refused, and rerunning the file replays the recorded ones.

`job revise J` records a new title, objective or both as the next objective
revision; every earlier revision stays readable in `job status J`
(`objective_history`), and `job schedule J` binds the current revision. Revision
is for parked Jobs only: once a Job has a nominated Run, `job revise` refuses and
names the exits (an owner ruling on the Run with `run thread ruling R`, or a
successor Job with `job create` and `job close J`); a closed or archived Job keeps
its text. The same `--request-id` with the same text replays.

The other command families are `pool`, `catalog`, `scheduler`, `instance`,
`admin` and `attempt`; each noun's `--help` lists its verbs. `attempt
diagnostics --help` describes its single status-document operand. `job --help`
includes `status`, discussion (`thread open`, `thread post`, `discussion`),
tags (`tag`, `untag`, `tags`), labels (`label`, `unlabel`, `labels`, `list`),
prerequisites (`prerequisite add|remove`, `prerequisites`, `dependents`),
records (`job record bind|read|cite|verify`), owner decisions and closure, and
creation and scheduling. `manager --help` includes owner
control, settlement, recovery, integration and admission commands, and names
the new spelling of every verb that moved. Retired
`archive-job` and `restore-job` are identified as such and point to Job-wide
`job archive J` and `job restore J`.

A host-fixed Job (one whose only Runs are MANUAL host Runs) closes with one
owner command, which finishes any open host phase as `superseded`, ends the
host Run and records the satisfied-elsewhere citation (SATISFIED):

```sh
baton-v12-stack job close <J> --instance <instance.json> --participant <owner-participant> --request-id <new-uuid> --outcome satisfying --evidence <commit> --rationale <text>
```

To stop host work on a Job without closing it (for example a Job labelled for
later), end its host Run. Any open host phase finishes `superseded` and the
host Run closes, both recorded and attributed to the owner; the Job, its phase
and its labels are untouched, so a parked Job is listed as PARKED again;
`--reason <text>` records why (default: composed). A
rerun answers "already no open host Run" (exit 0); `job open-host-run <J>`
reopens it later. `job cancel <J>` on a host Run refuses and prints this
command. On a closed Job it refuses naming `job archive <J>`, which ends the
host Run. The instance
defaults to the command's own installed instance.

```sh
baton-v12-stack job end-host-run <J>
```

A closed Job then archives with one command, which also ends a host Run the
Job still has open:

```sh
baton-v12-stack job archive <J>
```

A Job is closed (`job close`, `job satisfied-elsewhere`), finished or archived
only when every Run of it is terminal: COMPLETED by you, integrated, declined,
DONE, superseded, closed, or -- once nothing executes -- cancelled or failed.
Otherwise each of these commands refuses, does nothing, and prints per Run
`job cancel <J> --run <R> --reason <text>` for a live Run (a worker executes it
or execution is still owed) and `job complete-run <J> --run <R> --message
<text>` for any other (INTEGRATE, a Run you hold after `job
take-manual-control`, or one held after an identical resubmission; `job
record-integration` names it too when the kept candidate is gone). No command
closes such a Run for you. The one exception is a MANUAL host Run: closing or
archiving the Job ends it. `job complete-run` records a Run that is not live
COMPLETED with your free-text message (a commit or anything else), attributed
to you, on an open or closed Job; it needs no commit proof or kept candidate. A
FAILED Run may be completed the same way when its work was done elsewhere.
Status, `job status`, the TUI and the viewer show COMPLETED with the message,
and `job decisions` shows closure due for every terminal Run (a cancelled one
too, whatever verdict it had), never INTEGRATE. A live Run refuses
naming `job cancel`; the same `--request-id` replays the original receipt, even
after you opened another Run, and a rerun with the same message answers
`already completed`. A Job that was closed -- or closed and archived -- before
this rule while a Run was not terminal is not finished silently: `job finish
<J>` refuses naming that Run's `job complete-run`. Once every Run is terminal,
`job finish <J>` succeeds in one command without candidate proof: it cites the
main commit that delivered the Job (`--commit <C>`, or the newest commit naming
it), else your `--message <text>` (else your completion message; for a Job whose
only Runs are ended host Runs, the last of them); with neither it names both
forms. A Job that never had a Run (parked, created or loaded) has nothing to
cite, so `--message` closes it satisfied-elsewhere with your message as its
reason and your own statement (`owner-statement`) as its evidence, even when a
commit on main names the Job (`--commit` cites one explicitly). Give
`--message` or `--rationale`, not both. A worker held only by terminal Runs can be
removed with `pool remove-worker`:

```sh
baton-v12-stack job complete-run <J> --run <R> --message "Delivered on main at <commit>"
baton-v12-stack job finish <J>
baton-v12-stack job finish <J> --message "Not needed: superseded by <other Job>"
```

A Job at INTEGRATE has an accepted candidate; status, the TUI and
`job status <J>` (its `runs` member) name the command that hands over its bytes.
`job candidate <J> --diff <file>` is read-only: it finds the candidate from the
Job's records (the accepted review verdict and the line repository its
checkpoint record names, opened only as Baton's own line repository), creates
`<file>` new with mode 0600 holding exactly `git diff --binary <base> <head>`
(Git's defaults), and prints the base, head, tree, author, trailers, the changed
paths (checked against the retained path set) and the file's sha256; `--json`
prints one document instead. Git runs with its working directory and work tree
pinned to the line repository, so nothing in the caller's directory changes the
bytes. It refuses, writing nothing, when `<file>` already exists (choose a new
file or remove it), when its directory is missing or not writable (create it or
choose a writable one), lies inside the instance directory, or changes while
the candidate is read; while the Run has no accepted candidate yet (it names
`job status <J>`); when the Run finished without one, or its line record or line
repository is gone (it names `job cancel`, `job cancel-status` and
`job replace-run`, in that order); and, naming no command, when the line
repository is a symbolic link, has no `.git` of its own or no longer holds the
recorded candidate, since a replacement Run would reopen it.
Its instance defaults to the command's own installed instance.

```sh
baton-v12-stack job candidate <J> --diff /tmp/candidate.diff
```

The owner's usual command once a fix is committed on main is `job finish`,
which takes only the Job ID (owner ruling 2026-12-16). It records the outcome
main proves and archives the Job: an accepted Baton candidate found on the
Job's source branch (also inside a batch commit) is recorded integrated; a host
fix closes satisfied-elsewhere with the commit its host phase recorded, or the
newest commit whose subject ends with a list naming the Job, e.g. `(057, 058)`;
an already closed Job whose Runs are all terminal just archives. Main is looked for in the repository
this instance recorded, else the Job's source mirror and each local-path
`origin` behind it, all read only; `--repository <path>` names it instead and,
once a finish succeeds, is remembered for the instance. Anything main cannot
prove refuses and changes nothing, naming where it looked and the fixes as
commands, `--repository <path>` or `--commit <commit>` (and a not-terminal
Run's own exit). When main names the Job
but holds other bytes than the reviewed candidate (a host fix or an edited
batch), the refusal names `job complete-run <J> --run <R> --message <text>`
and then `job finish <J> --commit <C> --repository <R>`, which closes the Job
`satisfied-elsewhere` with that commit and archives it; finish never ends or
declines a Run itself. The commands:

```sh
baton-v12-stack job finish <J>
baton-v12-stack job finish <J> --commit <commit>
baton-v12-stack job finish <J> --repository <path-to-the-repository-holding-main>
```

`job finish`, `job archive`, `job restore` and `job decisions` default the
instance to the command's own installed instance, the participant to the
installed owner binding, the request id to a new one (printed on stderr) and
the rationale. Reruns answer `already ...` and exit 0. `job decisions J`
names the owner act due on one Job and agrees with its status: a Run at
INTEGRATE is `integration-due`. `job create` takes its control and Authority stores from its
instance (the command's own by default); `--control` and `--authority` are
optional, and a value naming another store refuses.

Ask any installed command what it is, with nothing else available at all:

```sh
"$INSTANCE/distro/baton-v12-stack" --version
baton 12.<release>.<patch> (3c0dd082)
```

Releases are numbered `12.<release>.<patch>` (owner ruling 2026-12-19, Job
07J); a re-cut of the same release bumps the patch. There are no new rc
releases; the earlier rc-named ones stay readable as history. The
version lives in ONE place, the plain text file `v12/python/VERSION` (one
line): a patch release changes that file and nothing else, and `just
release` takes no version -- it releases what that file says. The package
metadata reads it, the build embeds it in the stamp the bundle carries, and
`--version` and every TUI page header (`baton-v12-stack tui`, at the right
end of the header's first row, after the tabs and the host's load and memory)
print that exact string. On a narrow terminal the host part goes first, then
the version line gives way: first its commit detail, then the commit, then
itself; the tabs, and the page's own words on the second row, stay whole. The commit and the dirty flag beside it are
**captured when the bundle is packaged** and travel inside it, so `--version`
answers on a host with neither this checkout nor a repository tool, and later
edits here cannot change what an installed build reports. A build made where
the repository could not be read says `source commit unknown` — never a clean
tree it could not observe. Dirty builds are allowed: the commit identifies
their **base**, and the artifact manifest identifies the bytes.

Every installed command also answers `--version` — `baton 12.<release>.<patch> (3c0dd082)` —
from a captured stamp that needs neither this checkout nor a repository tool.

The destination carries its **own justfile**, so the same deployment is
addressed from anywhere without changing directory:

```sh
just --justfile "$INSTANCE/justfile" status
```

Every path in it is resolved from that file's own directory, never from where
you ran it. Beneath the simpler interface nothing was loosened: each recipe
still passes `--instance`, so the command still verifies the whole runtime
before deriving a path and still refuses to drive an instance that is not its
own.

From the checkout, the same four take at most the project name and dispatch to
that deployed interface — `just status "$PROJECT"` — and the command
underneath is the same program:

```sh
"$INSTANCE/distro/baton-v12-stack" status --instance "$INSTANCE/instance.json"
```

**Where the runtime check lives, and what it cannot reach.** The command
verifies its own instance — the whole one-folder manifest — before anything is
derived, so a changed library, a changed frozen asset or an unbound extra file
is refused. A self-contained deployment cannot prove its own *launcher's* bytes
before that launcher runs; nothing inside it is outside it. That one check
belongs to the build (`just test-packaging`, against the real bundle) or to
something you run from outside the deployment.

**Running from this checkout instead** is the older form, kept for developing on
the stack itself. It takes no instance path, reads four exported operands, and
is what the rest of this document describes after the installation sections:

```sh
cd v12
just setup                          # ONE TIME: the dedicated Python environment
just bootstrap inputs.json          # ONE TIME: the deployment itself, in place
just test-bootstrap                 # check the setup helper itself
just start      # the scheduler and its snapshot publisher
just status     # the environment, process health, snapshot freshness, Jobs
just monitor    # the read-only view; Ctrl-C to leave it
just stop       # only the processes this stack owns
```

### Which Python is which

There are two, and they never meet:

* **The build/development environment** — `just setup` creates it outside the
  checkout (`$XDG_STATE_HOME/baton-v12-venv`), with `python/requirements.lock`
  installed under `--require-hashes`. It is what `just build` builds *with*,
  what `just test-*` runs the suites under, and what the older source-run form
  of `just start` executes. **No installed deployment uses it.**
* **The installed runtime** — `distro/` beside the instance: the application,
  the interpreter, the dependency libraries and the frozen package resources,
  all copied there by `just bootstrap`. That is what a started deployment runs,
  which is why work can continue in this checkout — and in that virtual
  environment — while job runs execute.

Deleting or rebuilding the virtual environment does not touch a running
deployment; rebuilding the bundle does not change an installed one either,
because an instance records the digest of the runtime it was prepared with and
refuses a different one. Nothing here upgrades a deployment in place.

### Which lock is which

Also two, and also unrelated:

* **`<destination>/<project>/instance/.bootstrap.lock`** is held by `just bootstrap` across
  custody, copy and publication while it *installs*. It coordinates bootstraps
  that both take it, and nothing else; the selector is published exclusively so
  the last step is safe regardless.
* **`<destination>/<project>/instance/state/…` admission**, held by `just start`, is what keeps
  two *starts* of an already-installed instance from spawning two schedulers.

A bootstrap and a start never contend for the same lock, because installing and
running are different operations on different files.

## `just setup` — the prepared Python environment

**Run this first, once.** It is deliberately a separate command:
`start`/`stop`/`status`/`monitor` *use* the environment it prepares and install
nothing. A command that installed dependencies as a side effect of starting a
scheduler is one you cannot reason about.

```sh
cd v12
just setup                          # uses python3
just setup /usr/bin/python3.13      # or name the interpreter, POSITIONALLY
```

The interpreter is a **positional** argument. `just setup PY=/usr/bin/python3.13`
does not work and is not a variable override: `just` forwards the whole
`PY=/usr/bin/python3.13` string as the path, and setup then refuses a path that
does not exist — which is a broken remedy handed to exactly the operator whose
default Python was too old.

What it does, and each part is a rule rather than a convenience:

- **A dedicated virtual environment**, created with `python3 -m venv`. Not the
  system interpreter's site packages.
- **Held to the declared minimum.** `python/pyproject.toml` says
  `requires-python = ">=3.13"`, and that file is read rather than restated here.
  An older interpreter is refused and nothing is built.
- **Locked dependencies with their hashes enforced.** It installs
  `python/requirements.lock` with `--require-hashes`, so pip refuses any
  artifact whose SHA-256 is not the one this distribution pins, wherever the
  index found it. This matters concretely: the ambient interpreter on a
  development machine resolved `jsonschema` 4.19.2 while the lock pins 4.26.0,
  and a green run against the wrong validator is exactly what this prevents.
- **No activation, ever.** Every recipe resolves the interpreter's absolute path
  and runs it directly, and the stack's own children inherit it — so the
  manager and publisher run under the same environment without anyone
  remembering to `source` anything.
- **No ambient fallback.** If the environment is missing, `start`, `stop`,
  `status` and `monitor` refuse and name `just setup`. They never quietly run
  against whatever the machine happens to have.

**Where it lives.** `${XDG_STATE_HOME:-~/.local/state}/baton-v12-venv`, outside
the checkout — downloaded distributions do not belong in the working tree.
`BATON_V12_VENV` moves it.

**Repeating it is safe.** A prepared environment is re-verified and left alone;
one installed from an older lock is reinstalled. Anything else at that path — a
directory this setup did not create, one built somewhere else and moved here, or
one whose interpreter is too old — is **refused with its path named and is never
deleted**. It also never touches the stack's runtime state: `just setup` and
`just start` own different directories.

**If the index is unreachable**, setup fails and prints the exact command, so it
can be run wherever the artifacts are available:

```sh
<env>/bin/pip install --no-cache-dir --disable-pip-version-check \
    --require-hashes --ignore-installed -r v12/python/requirements.lock
```

## `just bootstrap` — the deployment itself

`just setup` prepares the interpreter. **This prepares the deployment**: the
Authority this stack serves under, the Jobs its Runs are bound to, the routes
and capability grants those Jobs need, the external state layout, and the
stage-execution configuration document the manager composes from.

```sh
cd v12
PROJECT="<project>"                          # your project's name
INSTANCE="${BATON_INSTANCES_ROOT:-$HOME/baton-instances}/$PROJECT/instance"    # where it is installed
just bootstrap /path/to/inputs.json "$PROJECT"
```

**Two operands: the input document and the project's name.** The second is a
name and never a path: the installation goes to the project's own directory,
`<destination>/<project>/instance`, a real directory with no timestamp in its
name and no link selecting it
([Name the installation by its project](#name-the-installation-by-its-project)).
**The destination is the folder the project's directory is placed in**:
`BATON_INSTANCES_ROOT` when that is set, else `~/baton-instances`. Naming
another folder changes only that folder, never the `<project>/instance` under
it (owner ruling 2026-12-17).
The command builds the one-folder runtime from the current source itself — there is
no separate build step to remember and no third operand to get right.

Naming a prebuilt distribution is an **optional development form**, for when you
want to install exactly the bundle you just built rather than a fresh one:

```sh
just build                                  # produces python/build/out/distro/
just bootstrap /path/to/inputs.json "$PROJECT" python/build/out/distro
```

The input document and the distribution are paths, and both are resolved
**where you typed them**, not relative to `v12/python` where the recipe body
runs.

**Without a destination** — `just bootstrap /path/to/inputs.json` — it composes
the deployment where the input document's `state_root` says and installs
nothing: no runtime, no selector, no deployed justfile. That is the older form,
kept for developing on the stack itself.

Installing copies the one-folder runtime to `$INSTANCE/distro/`, composes the
deployment beside it, and writes **one** `$INSTANCE/instance.json` plus a
**`$INSTANCE/justfile`** — the deployed interface every command below uses.
Everything else under that destination is DERIVED from it — `db/` for the
stores, `repo/` for the repositories, `workers/<worker_id>/storage` for each
worker's mutable storage, `logs/`, `state/` and `deployment-state/` — so no two
documents can disagree about where this deployment's state is.

A destination is **prepared once**. An existing runtime or selector there is
refused, never replaced; an owned path that is a link out of the destination is
refused before anything is created; a destination inside this checkout is
refused outright, because the whole point is that work can continue here while
job runs execute.

Two bootstraps preparing the same instance serialize on
`<destination>/<project>/instance/.bootstrap.lock`. **That lock coordinates bootstraps that both
take it, and nothing else**: it is not a defence against anything else writing
into the destination, which is why the selector is published *exclusively* --
created under a name that cannot be replaced, from a temporary this attempt
owns. Whichever attempt gets there first owns the instance, and the other is
told rather than overwriting it. An entry the bootstrap did not create is never
followed, truncated, reused or removed.

### The lifecycle, from the destination

An installed deployment is operated from its own directory and needs nothing
else — no operand, no exported variable, no prepared virtual environment, not
this checkout at all:

```sh
cd "$INSTANCE"
just start
just status
just monitor 3        # 3s between refreshes
just stop
just repository       # what this deployment's repositories actually are
just identity         # what this build IS
```

The same deployment from anywhere, without changing directory:

```sh
just --justfile "$INSTANCE/justfile" status
```

From this checkout, the wrappers take the **project name** — not a path, and
not its `instance.json` — and dispatch to that deployed justfile:

```sh
cd v12
just status "$PROJECT"
```

Only the bundled command underneath takes a selector:

```sh
"$INSTANCE/distro/baton-v12-stack" status --instance "$INSTANCE/instance.json"
```

### The repositories this deployment works in

**The two-operand bootstrap prepares them, from this checkout.** Do not
pre-clone anything, and do not name a source in the input document: the source
is the repository that contains the `v12/justfile` you are running — found from
the distribution itself, not from the directory you happen to be standing in.

```sh
just bootstrap /path/to/inputs.json "$PROJECT"           # prepares them
```

Options go in the fourth operand, after an empty third — `just` binds bare
positionals in order and has no option forwarding, so an option written
straight after the project would be taken as the distribution path. The
recipe refuses that rather than acting on it. Options are written this way:

```sh
just bootstrap /path/to/inputs.json "$PROJECT" "" "--no-repositories"
just bootstrap /path/to/inputs.json "$PROJECT" "" "--repository-source /other/checkout"
just bootstrap /path/to/inputs.json "$PROJECT" "" "--destination /srv/baton-instances"
```

The fourth operand is read by the installer's own option table before anything
is built. An option is taken only in full and only once (`--dest` is not
`--destination`), the recipe's own operands (`--inputs`, `--project`,
`--distro`) are not taken from it, and `--destination <folder>` names only the
folder: the last line installs into `/srv/baton-instances/$PROJECT/instance`.
The installer is handed the validated folder, the validated project and the
remaining options, so nothing in the fourth operand replaces the project's
placement. `--example-inputs` installs nothing, so the recipe does not take it.
A request that is refused says everything that is wrong with it and prints the
recipe's fixed form, `just --justfile <checkout>/v12/justfile bootstrap
<inputs.json> <project>`, with its words to fill in (owner ruling 2026-12-17):
nothing you typed is put back into a printed command.

**Every path you type is resolved once**, where you typed it, to its full path;
every later step uses that full path. Nothing expands
a `~`: unquoted, your shell has already made it your home directory; quoted, it
is a directory called `~`.

or call the helper directly, where the options are ordinary options. The
operands are relative to `v12/python`, which is where that `cd` leaves you --
`build/out/distro`, not `python/build/out/distro`, which is the path the
recipe uses because the recipe resolves it from `v12/`:

```sh
cd v12/python && PYTHONPATH=src:. "$(python3 -m tools.environment interpreter)" \
    -m tools.bootstrap \
    --inputs /path/to/inputs.json --project "$PROJECT" \
    --distro build/out/distro --no-repositories
```

`--project` is what installs, into `<destination>/<project>/instance`;
`--destination <folder>` names another folder than the instances root, and is
never the instance directory itself.

The interpreter is the prepared one, as everywhere else here: the code comes
from the checkout through `PYTHONPATH` and the dependencies come from the
environment `just setup` made. Ambient `python3` has neither.

An input document that still carries `repository_source` is refused by name
with that said, rather than quietly ignored.

It creates three roles under the instance directory,
`<destination>/<project>/instance`, each an independent `--no-local` clone with
its own object store:

| Role | Path | What it is |
| --- | --- | --- |
| `integration_target` | `<destination>/<project>/instance/repo/target.git` | where a reconciled result is imported |
| `integration_workspace` | `<destination>/<project>/instance/repo/workspace` | integration's own preparation area |
| each worker's `nominated_source` | `<destination>/<project>/instance/repo/source-<worker_id>` | what that worker's Runs work in |

Then it **proves** them before the deployment is composed: each must identify
itself as a repository, no two may be one repository or one directory, none may
borrow objects from elsewhere, and the target must already hold every Run's
`line_declared_base` and the configured `integration_target_reference`.

The source is the **installer's** business: it never appears in the
configuration the manager reads, and a deployed instance never needs the
checkout it was installed from to exist.

**What a clone carries, and what it does not.** The prepared repositories hold
the commits your checkout has — not the edits you have not committed. A build
from a dirty tree says `dirty` in its version, and the repositories it prepares
still contain the committed base. If you want uncommitted work in a
deployment's repositories, that is a separate decision about repository copying
and it has not been made here.

**Leave the three paths out of your input and they are derived** as above. Name
them and they must be exactly those paths — an input that asks for preparation
*and* names something else is refused, before anything is created, with both
sides shown. Each worker's `workspace_storage` is derived as
`<destination>/<project>/instance/workers/<worker_id>/storage` when absent and
must resolve inside the instance directory when you name one; two workers of the same deployment sharing a
path inside it is your business and is left alone. Your credential registry
(`credential_sources`) is yours and is never moved.

**With `"" "--no-repositories"`, nothing is cloned** and the install says so.
That is a valid state — the deployment starts, schedules and never reconciles —
and it is what a freshly installed instance without those selections is in. It
is not a prepared integration, and nothing reports it as one.

Ask the deployment what is actually there, read-only and without running a
repository tool:

```sh
cd "$INSTANCE" && just repository
```

That prints the workspace and the target — each with whether it is inside this
instance, whether it exists, whether it carries a repository layout and the
`HEAD` it holds — plus the configured reference and every declared base, and it
says explicitly when a workspace is not a repository yet and what that costs.

A deployment reconciles only when `integration_target`,
`integration_workspace` and `integration_observer` are **all three**
configured. Those first two the bootstrap can prepare; the observer
participant, the import reference and each Run's immutable base are yours to
choose.

The selector is validated before anything is derived from it: it must be read
from the destination it names, and every path it carries must be the one that
destination derives and must resolve inside it. **And the runtime is verified before
anything is derived from the selector**: the command digests its whole bundle
and refuses if it is not the one this instance was prepared with, so a changed
library, a changed frozen asset or an unbound extra file in the distro is
refused. What no self-contained deployment can check is its own launcher's bytes
before that launcher runs — nothing inside it is outside it — and that one check
belongs to the build (`just test-packaging`) or to something you run from
outside the deployment. A frozen command also refuses to drive an instance that
is not its own. `just monitor` only reads (for an instance, the shared durable
read), so leaving the monitor does not stop scheduling — that is
`just stop`.

The older form — no instance path, four exported operands, run from this
checkout — still works exactly as it did, and the rest of this document
describes it.

It selects **nothing**. You supply one `baton.v12.stack-bootstrap/1` document
naming this deployment's production selections; everything derivable is derived,
and a selection that is missing is refused **by name** rather than filled in
with a fixture. It submits no Run and executes nothing.

**Nothing durable happens until every check has passed** — the input document,
the derived identities, the emitted configuration under the *manager's own*
rules, this root's existing record, and the checkout boundary. The configuration
it would write is handed to `stage_execution.held_configuration`, the same
validator the manager uses, so a worker document missing its adapter, profile,
credentials, workload, workspace or launch members is refused by name **before**
an Authority exists — not discovered afterwards.

**The input document is closed.** A member nothing reads is refused rather than
accepted and quietly dropped: the two are indistinguishable to you until the
deployment behaves differently from what you asked for. The supported optional
selections are `integration_target`, `integration_target_reference`,
`integration_workspace`, `integration_observer`, `integration_instructions`,
`integration_preparation`, `result_judgment_workers`, `recovery_verification`
and `correction_rounds` (see [Correction-round holds](#correction-round-holds)).

**Present means present.** A selection you supply travels verbatim, including
one the validator will reject — an explicit `null` is refused in the consumer's
own words rather than quietly dropped and defaulted, which would turn an invalid
request of yours into a different valid one. An absent member stays absent, and
that is a different thing from an explicit `false`.

### What it derives, so you do not name it

Principals (`Authority.principal_of` — never spelled twice), this instance's
Authority identity, each Run's Job,
the `impl`/`rview`/`integration` route handlers, the `verify`/`review`/
`approve`/`integrate` grants in each Job's own scope, the whole layout under
one `state_root`, the configuration document, and the four exports below.

It writes `baton.v12.stage-execution-deployment/1` only when there is one Run
**and** one worker per role, because `/1` permits exactly one worker per role;
anything larger is `/2` with `job_bindings`. Within a binding the implementation and review Job
IDs are **the same Job** — the review-cycle provider keys one line by one
`(authority, work)` pair, so a deployment with two Jobs there could never
attach its review — which is why the input names `work_id` once.

**An installation with no Runs is `/2` with an empty `job_bindings`**, and it
carries no global Job, declared base or canonical target at all: those are
facts about a Run, and a document that named them beside an empty binding list
would be two answers to "what does this serve".

### A fresh installation has zero Jobs

OWNER-FRESH-INSTALL-20260916.md. Installing prepares an **instance** — the
runtime, the empty stores, the profiles, the routes and this instance's own
Authority identity. It does not prepare a workload. So the input document names
**no Run**, **no Job**, **no declared base**, **no canonical target** and **no
producer assignment**, and nothing here invents one: no placeholder Job, no
seed Run and no grant is composed to satisfy a validator.

**The Authority identity is generated, never named.** It is minted once, at
install, and persisted at `<state_root>/authority-identity.json`; every later
operation reuses it, and two destinations are two instances rather than two
names for one. An input document that carries `authority_uuid` is **refused by
name** with that said — a second place for a fact the instance owns is how the
two drift apart.

```json
{
  "schema": "baton.v12.stack-bootstrap/1",
  "state_root": "/var/lib/baton-v12/deployment",
  "checkpoint_profile": "git",
  "integration_profile": {
    "profile_kind": "git",
    "profile_version": 1,
    "integrator_participant": "baton.integrator",
    "instructions_digest": "sha256:0000000000000000000000000000000000000000000000000000000000000000"
  },
  "retention_policy_digest": "sha256:0000000000000000000000000000000000000000000000000000000000000000",
  "retention_disposition": "retain",
  "pool_generation": 1,
  "policy_generation": 1,
  "receipt_participants": {
    "verification": "baton.verifier",
    "review": "baton.reviewer",
    "approval": "baton.approver"
  }
}
```

Everything above this line is an **instance** selection: which profiles this
deployment runs under and which participants its receipts are written as.
Nothing above this line is about a Run.

**That is the whole document.** It parses, it is every required selection and
nothing else, and a focused check reads it out of this file, installs it and
drives the real lifecycle over it — so an example that stops being runnable
stops the checks too. Substitute your own participants, your own retention
policy digest and your own integration instructions digest; those two digests
are yours to choose rather than members you may omit.

**No `workers`.** A worker is configured with the Run it serves: its
`deployment` carries a digest-sealed input manifest naming an Authority and a
Job, so it is neither writable before the instance exists nor an instance
selection. An installation configures no execution capacity, and `just start`
runs the real scheduler and publisher over empty stores — honest zeros from
actual store reads, not a dummy success branch.

### The Run boundary, and what it still costs

A Run arrives later, as a `jobs` entry in a repeated bootstrap, and **every rule
that ever applied to one still applies**: distinct `job_id`s, a `work_id` that
is one Job on both axes, a `source_worker_id` naming a configured
implementation worker, a declared base that is a commit in the target, and a
binding that may not silently change once it is made.

**A worker arrives WITH its Run, and that is not a limitation to work
around.** Each worker's `deployment` is the single-worker launch document
`v12/python/DEPLOYMENT.md` specifies, and that document carries an
`input_manifest` which is **digest-sealed** over a `work_ref` naming an
Authority and a **Job**. So a worker document is written against an identity
that already exists — the one this destination persisted at install — and it
names the Job it will serve. Supplying `workers` and `jobs` together in the
same repeated bootstrap is therefore the ordinary path, not a workaround.

**An empty pool serves.** An earlier draft of this section said a manager
cannot serve without a pool, and that is **superseded**: an instance that
configures no execution capacity attaches no worker and runs the real
scheduler and publisher over its own stores. What it refuses to do is pretend.
If that instance's stores hold a Run, an active pool generation, a live stage
allocation or a live control offer — work it configures nobody to serve — it
**refuses by name, at startup and on every resume**, and expires, abandons,
repairs and executes exactly nothing:

```
this deployment configures no execution capacity and this instance holds work
it could not serve, so it refuses at startup rather than reporting an idle
stack: 1 live control offer(s) (…). Nothing was expired, abandoned, repaired
or executed …
```

### Reconfiguring an instance that is already installed

**Not with the two-operand command.** That one installs, and it refuses a
destination that already holds a runtime — *there is already a runtime at
…/distro; nothing here upgrades a deployment in place*. Repeating it does not
update anything.

The supported path is the **one-operand** form, with an input document whose
`state_root` **is the destination**:

```sh
just stop                                    # from the destination
just --justfile /path/to/checkout/v12/justfile bootstrap /absolute/updated-inputs.json
just start                                   # from the destination again
```

**`state_root` alone is not enough, and the helper will tell you so.** The
INSTALLATION derives paths under the destination that a one-operand repeat
composes from your input alone — `integration_target` and
`integration_workspace`, and each worker's `workspace_storage` and
`nominated_source`. A repeat that stopped naming one of them would quietly
unconfigure where integration works while the selector, the runtime and the
identity all stayed exactly the same. So it is **refused**:

```
refused: this root is already configured with integration_workspace and this
document does not name it. A repeated bootstrap preserves what is there …
Copy the current values out of /home/you/baton-instances/<project>/instance/deployment.json into your input
document … Nothing was changed.
```

`updated-inputs.json` is therefore the instance document above, plus:

- `"state_root": "/home/you/baton-instances/<project>/instance"` (the destination, written out as an absolute path),
- every derived selection **copied out of
  `$INSTANCE/deployment.json`** — `integration_target` and
  `integration_workspace` as they stand there,
- and whatever you are now configuring: the `workers` that will serve, and the
  `jobs` they are bound to. A worker's `deployment` carries its own
  `workspace_storage` and `nominated_source`; copy those from the same file
  for a worker that is already configured.

It then recomposes the deployment **in place**: same layout, same Authority
identity read back from `authority-identity.json`, same `instance.json`, same
destination `justfile`, same runtime bytes, and the same effective paths. The
Authority, the Jobs and the grants it already holds are preserved, and a
binding that would CHANGE is refused rather than moved.

**This is a copy step, not a merge.** Nothing here reads your previous
configuration and fills the gaps in for you: a document that silently inherited
what it does not say would make "what this deployment selects" two files
instead of one.

**Stopped, then started.** The emitted configuration is read when the manager
composes, so an instance serving under the old one keeps serving it until it is
restarted. There is no dynamic onboarding of a worker into a running manager in
this build, and none is implied.

### What you must name

```json
{
  "schema": "baton.v12.stack-bootstrap/1",
  "state_root": "/var/lib/baton-v12/deployment",
  "checkpoint_profile": "…",
  "integration_profile": {"profile_kind": "…", "profile_version": 1,
                          "integrator_participant": "baton.…",
                          "instructions_digest": "sha256:…"},
  "retention_policy_digest": "sha256:…", "retention_disposition": "retain",
  "pool_generation": 1, "policy_generation": 1,
  "receipt_participants": {"verification": "baton.…", "review": "baton.…",
                           "approval": "baton.…"},
  "workers": [{"worker_id": "impl-a", "role": "implementation",
               "participant": "baton.…", "deployment": { … }}],
  "jobs": [{"job_id": "job-a", "work_id": "…", "line_declared_base": "…",
            "canonical_target_id": "…", "source_worker_id": "impl-a"}],
  "native_handoff_routing": {"reviewer": "baton.…",
                             "decision_recipient": "baton.…"}
}
```

`native_handoff_routing` is **optional** (W385331): when a deployment will
admit Runs under the handoff-capable `/3` template, it names the configured
review worker's participant that an implementer's question may be addressed to
and the human owner an unresolved question escalates to — never one address for
both, never an implementation participant. The bootstrap composes the Authority
routing policy from it and grants that reviewer `answer-handoff` in each bound
Job's own scope; it never travels into the execution document. Omitted, no
routing is configured and a handoff-capable Run is refused at preparation. See
"Native handoffs" below.

`jobs` is **optional** and `authority_uuid` is **refused**; the rest is the
instance. See "A fresh installation has zero Jobs" above for the form that
names no Run at all.

Each worker's `deployment` is the single-worker launch document
`v12/python/DEPLOYMENT.md` specifies — its image digest, adapter identity,
profile and policy digests, credential registry, slots and profile, nominated
source, task document, input manifest and workspace capacity. The bootstrap
carries it through verbatim and adds only `participant`, `principal`,
`authority_store`, `authority_uuid` and `launch_role`.

**Implementation and review may share neither participant nor principal.**
Independence is the whole reason a review exists, and a deployment that could
never produce one is refused before anything is opened.

### Repeating it

Safe, and idempotent. An Authority that already exists is reused; a Job already
bound as the document binds it is left alone.

It keeps its own record, `bootstrap.json`, beside the configuration, written in
one shape whichever variant is emitted — so a deployment prepared as `/2` and
repeated as `/1` is still comparable Run by Run. A binding that **changed** — a
different Job, declared base, canonical target, producer or Authority — is
refused, and so is a Run that simply **stops being named**: a Run that is no
longer mentioned is not thereby unconfigured, since its Job, its grants and
whatever it has already produced are all still there.

That record has to be **evidence**, not just a recognizable file. Its whole
shape is validated — the Authority it names, a bindings **mapping**, and every
binding in it carrying its Job, declared base, canonical target and producer —
because a record that does not say what is bound cannot say that something
changed. An **empty** mapping is an answer, not a malformed record: an
installation binds no Run, and "this root holds no bindings" is a thing the
record has to be able to say. And the configuration beside it is read and **related to it**: a
`deployment.json` that is missing, corrupt, or that binds anything the record
does not, means the state here is unknown.

Any of that — a corrupt or incomplete record, a configuration that cannot be
read, or the two disagreeing — refuses the repeat **before the Authority is even
opened**. Unknown state is not proven-absent state, and nothing here overwrites
what it cannot identify. Both documents are published atomically, so an
interrupted write cannot turn a known configuration into partial JSON.

No migration feature is offered: if you mean a different deployment, give it its
own `state_root`.

### `just test-bootstrap` — checking the helper itself

```sh
cd v12
just test-bootstrap                            # uses /var/tmp
just test-bootstrap /srv/scratch               # or name the root, POSITIONALLY
BATON_V12_STACK_TEST_ROOT=/srv/scratch \
    just test-bootstrap                        # or export it once
```

**Precedence is your own order**: an explicit operand, then an exported
`BATON_V12_STACK_TEST_ROOT`, then `/var/tmp`. A root you select explicitly is
**never silently passed over** — if it is unwritable, inside the checkout, or on
a memory filesystem, you are told by name rather than quietly given another one.

It runs `tests.tools.test_bootstrap` under the prepared interpreter, bounded by
`timeout --kill-after=10s 180s`, and **its exit status means something**: a
failing case and a timed-out run both reach you as a failure.

`ROOT` is where the fixtures put their disk-backed material. It defaults to
`/var/tmp` and needs to be **real storage outside the checkout** — the accepted
validator refuses a configured mutable root inside the working tree, and the
workspace boundary refuses one on a memory filesystem, so a host whose `/tmp` is
a tmpfs cannot be used. Nothing is installed; if the prepared environment is
missing it says `just setup`, like every other recipe here.

### What is still yours to choose

`bootstrap` refuses, by name, anything it cannot derive. The full list — image
digest, adapter identity, profile and policy digests, credential slots and
profile, per-Run workload material, target repository and line, workspace gid,
retention policy — is in
`work/records/2026/09/finding-v12-stack-launcher/DEPLOYMENT-INPUTS-185653.md`,
with what the accepted code actually requires for each.

### Capacity, stated rather than implied

`bootstrap` reports what is **configured**: workers by role, the Runs, each
Run's producer, and the distinct canonical targets. Each Run binds one producer,
one Job, one declared base and one target, and Runs sharing a target are
serialized at integration. A producer count is not a promise that arbitrary
Runs traverse review and integration at once.

## The four operands `just start` reads, when it is run from this checkout

**These are the older form's operands.** An installed instance carries all four
in its own selector and needs none of them exported.

`just bootstrap` prints these ready to paste. They are listed here because
`just start` reads them from the environment, and because **nothing is defaulted
into the checkout** — an external state root exists precisely to keep runtime
state out of the tree, and a defaulted store would put it straight back.
`just start` refuses and names every missing one at once rather than making you
discover them one run at a time.

```sh
# Where the Job store lives. Absolute, outside the checkout.
export BATON_V12_JOB_STORE="$HOME/.local/share/baton-v12/jobs"

# The Worker Manager control store. Absolute, outside the checkout.
export BATON_V12_CONTROL_STORE="$HOME/.local/share/baton-v12/control"

# The Authority this Job store belongs to: 32 lowercase hex characters.
# It namespaces every episode identity the store derives, is persisted on
# first open, and a later open naming a different one refuses.
export BATON_V12_AUTHORITY_UUID="<32 lowercase hex>"

# The stage-execution deployment document: which workers exist, under which
# roles, with which profiles. This is the fixed worker configuration.
export BATON_V12_STAGE_EXECUTION_CONFIG="$HOME/.config/baton-v12/deployment.json"

# Optional. Where this stack keeps its own process records, published
# snapshot and logs. A source start or stop defaults it to the XDG state
# directory; a source status, monitor or tui reads it only when exported,
# and says on stderr which root it reads.
export BATON_V12_STACK_ROOT="$HOME/.local/state/baton-v12-stack"
```

The deployment document's schema, its roles and its per-worker requirements are
`v12/python/DEPLOYMENT.md`'s, not this launcher's. This launcher validates that
the file is named and exists; the deployment validates what is in it, and a
document it refuses is a refusal you will see in `manager.log` — and, since the
correction below, in the output of `just start` itself.

### What a valid deployment document has to name

Stated here so the gap is visible rather than deferred to a manual. The closed
member list is `stage_execution`'s own (`_MEMBERS`), and **which members are
required depends on whether this deployment binds a Run**. An installation
binds none; the two shapes are named in the last column.

| Member | What produces it | Instance with no Run |
| --- | --- | --- |
| `authority_store`, `authority_uuid` | a v12 Authority store holding every configured participant, with `verify` / `review` / `approve` / `integrate` granted in the bound Job's scope, and a route handler for each worker's outgoing route | required; the grants come with the Jobs, so an instance that binds none holds no grant |
| `integration_store`, `state_root` | created by the composition on first start; both must be absolute and **outside the checkout** | required |
| `checkpoint_profile`, `integration_profile`, `retention_policy_digest`, `retention_disposition`, `receipt_participants`, `pool_generation`, `policy_generation` | deployment policy, digest-bound | required |
| `workers` | one per `implementation` / `review` / `integration` role — `/1` permits exactly one each — and each a complete single-worker launch document (image, profile, participant, principal, credential slots) | **the empty list**; no execution capacity is configured |
| `job_bindings` | one entry per bound Run, on the `/2` document | **the empty list**, which is what says "this binds nothing" |
| `job_work_id`, `review_work_id`, `canonical_target_id`, `line_declared_base` | the Job, target and line this deployment is bound to | **absent**, and refused if present: they are facts about a Run |

**Superseded:** an earlier version of this table said every member above was
required of every document. It is not, and the closed schema now refuses the
mixture — a global Job beside an empty `job_bindings` is two answers to "what
does this serve".

Two things are worth knowing before you build one:

- **Composition needs no engine and no provider.** Opening the Authority,
  minting and authorizing the five sessions, certifying each worker's profile
  and activating the pool all happen with no container started and no provider
  called. That is what makes an empty configured stack a real, checkable idle
  state rather than a hopeful one.
- **A relocated deployment is a fresh one.** The control store records the
  workspace storage it was configured with, and moving the storage is refused
  rather than reconfigured — every attempt already allocated under the first
  store would become unfindable.

### Name the installation by its project

An instance is named by the project it serves and lives at
`~/baton-instances/<project>/instance` (owner rulings 2026-12-12 and
2026-12-15, Job 061). Bootstrap installs straight into that directory. It is a
real directory: no timestamp in its name, and no link that selects it.

**The destination of an installation is a folder, and the project's name places
it there** (owner ruling 2026-12-17): the instance is always
`<destination>/<project>/instance`. The destination is `BATON_INSTANCES_ROOT`,
else `~/baton-instances`, unless `--destination <folder>` names another; it is
never the instance directory, and nothing replaces the `<project>/instance`
under it. So a project name is one directory name.

```sh
cd v12
PROJECT="<project>"                          # your project's name
INSTANCE="${BATON_INSTANCES_ROOT:-$HOME/baton-instances}/$PROJECT/instance"    # where it is installed
just bootstrap /path/to/inputs.json "$PROJECT"
just status "$PROJECT"
```

The layout is `baton-instances/<project>/{instance/, snapshots/<date>-pre-<version>/}`.
Service start and stop are separate operator actions. From this checkout,
`just deploy`, `just channel`, `just start`, `just stop`, `just status`,
`just monitor` and `just instance` take the project name, `just bootstrap`
takes it as its project, and `just releases` prints it. `just instance` only
makes the check the others make and prints the instance's real directory. The name is looked up under
`BATON_INSTANCES_ROOT` (default `~/baton-instances`), never in the checkout.

**No recipe takes a path** (owner ruling 2026-12-17). A word with a `/` in it
is refused as it stands, and so is `..`: nothing in it is tidied, resolved or
followed. An instance kept under another directory is selected by pointing
`BATON_INSTANCES_ROOT` at the directory that holds its project directory, and
then by its project name. The installed command and the instance's own
justfile still take paths (`just --justfile "$INSTANCE/justfile" status`).

**A project name** is lowercase letters, digits, `.`, `_` and `-`, starts with a
letter or a digit, is at most 63 characters, and is not `current`
(`^[a-z0-9][a-z0-9._-]{0,62}\Z`, the whole word). A directory under the
instances root whose name is not a project name is selected by no recipe.
`just releases` lists an installation it holds and says so: for a timestamp
directory with the link below, for any other name as an invalid project name.
Nothing renames or moves an installation (owner ruling 2026-12-17).

**The instance never moves.** Its stores, configuration and records hold
absolute paths, so every upgrade replaces the runtime where the instance stands
([Upgrade in place](#upgrade-in-place-just-deploy)). There is no directory per
version, no migration to a new instance and nothing to switch afterwards.

**An installation made under a timestamp directory** (the retired convention,
for example `~/baton-instances/20261206T232154Z/instance`) keeps that real path
for the same reason. Do not move or rename it. Give it its project name once,
with a link beside it:

```sh
ln -s -- 20261206T232154Z "${BATON_INSTANCES_ROOT:-$HOME/baton-instances}/<project>"
```

`just deploy <project> <version>` then names it by project, and `just releases`
lists it by project with the directory it is kept at. **This is the one link a
recipe follows**: a link directly under the instances root, under a project
name, whose target is exactly the name of a timestamp directory beside it that
holds an installation. A link to anything else (another project's directory, a
longer path, a directory outside the root, an empty timestamp directory) is
refused. The recipes take the project name, also as the project of a
repeated `just bootstrap`; they do not take the timestamp directory itself.
An installed command that records a path (`snapshot --output`) needs the real
one. `just instance` checks the name as every recipe does and prints it, in
both layouts:

```sh
INSTANCE=$(just instance "<project>")
```

**The retired names.** `just promote` and the `current` link are retired:
`~/baton-instances/current` of the timestamp convention, and
`<project>/current` of the layout before it. `just promote` only refuses, and
prints the fixed forms of the deploy, the bootstrap and the link. No recipe
follows either link. `current` is not a project name, and neither is a timestamp
(`20261206T232154Z`); a real directory named `current` is refused too, like any
other invalid name. A `<project>/instance` that is itself a link is refused.

**A refusal says what is wrong and prints the command's fixed form** (owner
ruling 2026-12-17). A word that is not a project name is refused in one
sentence, `invalid project name '<word>': <why> (a project name is one
directory name matching [a-z0-9][a-z0-9._-]{0,62}, not 'current')`, followed
by the recipe with its words to fill in, such as `just --justfile
<checkout>/v12/justfile deploy <project> <version|staged-id>`, and by
`just releases`. Nothing you typed is put back into a printed command, no link
is followed, and your text is never read another way to guess what you meant.
Every printed command names this checkout's justfile by its real absolute path,
so it runs from the repository root or any other directory once its words are
filled in.

`BATON_INSTANCES_ROOT` must be absolute as you typed it. A relative value is
refused as it stands, because a recipe does not run in the directory you typed
it in. **Nothing expands a `~`** (owner ruling 2026-12-17): unquoted, your shell
has already made it your home directory; quoted
(`BATON_INSTANCES_ROOT='~/instances'`), it is a directory called `~`, a relative
value, and is refused like any other.
The root is resolved once to its real path, one component at a time, before
anything under it is read: a root whose path, or the target of a link on that
path, names `current` or a timestamp is refused. Each of these refusals prints
`export BATON_INSTANCES_ROOT=<absolute-directory>`, with the directory to fill in.

An installed command or a justfile you address by a path through a retired link
still runs while the link exists, because to it that is only a path, so remove
the link; `just releases` reports each one that is still there. This lists the
running processes that still name it, and removes it only when the search ran
and found none and the path is still a link (`pgrep` exits 1 for none; anything
else leaves it, and so does a file or directory that has taken its place):

```sh
LINK="${BATON_INSTANCES_ROOT:-$HOME/baton-instances}/current"
pgrep -af -- "$LINK/"; [ $? -eq 1 ] && [ -L "$LINK" ] && rm -- "$LINK"
```

### The runtime prerequisite

`baton_v12` lives under `v12/python/src`, because `pyproject.toml` declares
`package-dir = {"" = "src"}`. Every child needs that on `PYTHONPATH`:

```sh
cd v12/python && PYTHONPATH=src:. "$(python3 -m tools.environment interpreter)" \
    -m tools.job_manager --help
```

The recipes set it, and `tools/stack.py` builds it **absolutely** for the
manager, the publisher and the publisher's own `job_manager status` subprocess.
An operator's own `PYTHONPATH` is kept, after it. This is stated because the
first cut of these recipes omitted it: the manager died on
`ModuleNotFoundError: No module named 'baton_v12'`, `monitor` could not have
started either, and `start` reported success anyway.

The **code** comes from the checkout through `PYTHONPATH`; the **dependencies**
come from the prepared environment. That split is deliberate: `just setup`
installs `requirements.lock`, not this distribution, so what runs is the tree
you are looking at, resolved against the pinned validator.

**A missing configuration is not an idle stack.** `start` refuses when the
document is absent rather than reporting a comfortable idle, because a stack
with no worker configuration cannot serve anything and saying otherwise would
hide the gap.

## What `start` actually runs

Two processes, both owned by this stack:

| Process | What it is |
| --- | --- |
| `manager` | `scheduler serve` over your stores, with `tools.stage_execution:factory` — the accepted scheduler, not a stand-in |
| `publisher` | writes `status.json` under the state root every few seconds, atomically and compact; archived Jobs with their Runs and Job rows go to `status-archive.json` beside it, which every file reader merges back (046) |

The publisher exists because the viewer reads a **document**, and
`JOB-VIEWER.md` requires atomic snapshot publication for refresh. It belongs to
`start` rather than to `monitor` so that **quitting the monitor cannot stop
scheduling** — the monitor only ever reads a file.

**Starting selects no work.** No Run is submitted, and an empty configured stack
is a valid idle state. `start` ends by saying so and how many Jobs the instance
holds (`this start submitted no Job; N Jobs present`), naming the instance as
you typed it.

`start` is repeatable: a second `just start` reports the processes already
running rather than starting a second manager. It is also **safe to run
concurrently**: one exclusive lock (`$BATON_V12_STACK_ROOT/lifecycle.lock`)
covers the whole ownership transition, so two starts cannot both spawn, and a
stop cannot interleave with a start. A lifecycle operation that cannot get in
within 30s refuses and changes nothing. The lock is a kernel lock rather than a
file you have to clean up: killing a start releases it.

### `start` waits for the stack to actually come up

It does not report success because the kernel forked something. Before it
prints `ready:`, **three** things must hold:

- every owned process is still running;
- every manager **this start spawned** has printed its own serving
  acknowledgement, naming this start's incarnation; and
- the publisher has written a status snapshot **during this start**, valid and
  freshly observed.

**Why the acknowledgement is separate from the snapshot.** The publisher runs
`job_manager status --observe tools.stage_execution:observing_factory`, and
`observation_from` builds a reader out of a held configuration — it composes no
deployment. `operations_from`, which the *manager* runs, opens the Authority,
mints and authorizes five sessions, runs three worker preflights, opens the
integration store and activates the pool. So a manager that never got there —
delayed, stopped, or still opening the Authority — coexists perfectly happily
with a publisher reading a valid empty store. A snapshot is evidence about the
observer. Only the serving loop can speak for the serving loop, so it says so
itself, once, on stderr, after initialization:

```
serving initialization complete: incarnation='v12-stack-...' operations='tools.stage_execution:factory'
```

That line lands in `manager.log`, and `start` requires one naming **this**
start's incarnation, written after this start opened the log — so neither
another manager's line nor a previous run's can answer for it.

**A manager that was already running is checked too, not assumed.** An earlier
start does not necessarily prove anything: it may have been interrupted while
its manager was still opening the Authority, or it may have unwound and
deliberately *retained* a live process it could not stop. So a live manager is
reused only when its acknowledgement holds for that identity **now**. If it does
not, `start` waits for it — bounded — and then refuses. It is never killed and
never duplicated: this start did not admit it, so the refusal names it and tells
you to `just stop` and `just start` rather than taking it away. `just status`
reports the same fact as a `serving` line at any time.

One consequence worth knowing: the acknowledgement lives in `manager.log` and
nowhere else, deliberately — a cached copy would be a second place the truth
could live. If you truncate or delete that log, the evidence is gone, and the
next `start` will wait and then refuse rather than assume. `just stop` and
`just start` recovers.

So an import failure, a refused operand, a deployment document the composition
rejects, a manager that never initializes, or any early exit produces a
**non-zero** `just start` carrying the child's own last words from its log. A
stale snapshot from a previous run does not count, and neither does a document
copied into place: it must be fresh by its own `observed_at`. If the wait times
out, the stack is unwound: processes this start put up are stopped, and a record
is cleared **only for a process positively established as gone** — one still
running, or one whose visibility was lost, keeps its record so `just stop` can
still find it.

Every failed admission unwinds, not only a refused one. If the publisher fails
to spawn after the manager was admitted, the manager is taken back and the
original error reaches you unchanged — and one process that cannot be taken back
never stops the others being accounted for.

### When ownership cannot be established

If a record is unreadable, or `/proc` cannot be read for the pid it names,
`start` **refuses and starts nothing**. It does not replace the process and it
does not signal a pid it cannot identify — a record you cannot read may name a
manager that is running right now, and starting a second one over it is exactly
how the first becomes unstoppable.

Recovery is yours to perform, and the refusal names the two paths you need: the
retained record and the process's log. Once you have established that nothing is
running, remove the record. Nothing here removes it for you.

## What `stop` does and does not do

It signals only the processes this stack owns, waits, and escalates to `KILL`
only after a grace period. **Stores, logs and evidence are retained** — stopping
is not cleaning up.

A repeated `just stop` is not an error; it reports `not running`.

If a process will not die, or a record's ownership cannot be established, `stop`
says so, **leaves the record in place** so a later stop can find it again, and
**exits non-zero**. It does not report success it did not achieve, and a caller
acting on the exit status is not told a stack was stopped that was not.

### `stop` stops supervisors, and says what that does not settle

The manager is a supervisor. Attempts it opened live in runtimes it does not
own, and a manager that had to be `KILL`ed cannot have reconciled anything on
its way out. So supervisor exit is **not** evidence that execution finished, and
it is not evidence that a restart is safe.

Every `stop` therefore prints a runtime line, read from the last published
snapshot:

```
runtime   2 open episode(s), 1 with a recorded runtime, as of 3.1s ago
          stopping a supervisor does not stop a runtime, and this is the last
          RECORDED answer rather than a fresh one
```

and, when that snapshot is absent, unreadable or **stale**:

```
runtime   unknown: the last snapshot is 412.0s old, so what is still executing
          was NOT resolved here
```

`unknown` is the honest answer there, not zero: a stale document describes a
world the manager has since moved on from.

A `stop` also reports `unresolved` — and exits non-zero — when a process it
signalled can no longer be *seen*. Losing visibility is not the same as
watching something exit, so the record stays and the stack is not called
stopped.

### What counts as a readable snapshot

Before anything reads Runs or episodes out of the published document, it is
validated the way the viewer validates one: the status schema, a canonical
observation, a readable `observed_at`, and the nested shape of jobs, stages and
episodes. Anything else is reported `unreadable` — never walked, and never
counted as zero. Two ages are reported because they answer different questions:

```
snapshot   fresh (observed 1.2s ago, written 0.4s ago)
```

`observed` is how old the **manager's reading of the store** is; `written` is
how old the file is. A document copied into place is new by the second measure
and old by the first, and the first is the one that says whether this describes
the world now.

**Pid reuse is handled rather than hoped about.** Every record stores the
process's own start time from `/proc`, and a process is signalled only when the
pid *and* that start time both still match. A recorded pid that now belongs to
something else — including anything of v11's — is reported as stale and is never
signalled.

## Reading `just status`

Default `status` and `tui` query the durable Job and Run read API, including when the
manager and publisher are stopped and `status.json` is absent. They display
recorded Runs, retained results and decisions without starting any service or
refreshing a runtime. The read time does not replace worker activity timestamps.
An old exported snapshot never overrides newer durable facts.

`status --json` exports the same Job and Run read as JSON on demand. For an instance,
`monitor` uses the same shared durable read as `status` and `tui` (W385263,
M386429). It needs no publisher file and never shows a retained export over a
newer durable fact; `--todo` still filters to open MANUAL Runs. `status --snapshot`
and `monitor --snapshot` explicitly select the periodic publisher's file for
diagnostics/replay. A `--root` monitor and the standalone
`job_viewer --status FILE` or `job_tui --status FILE` replay their files.
The periodic publisher, its atomic writes, and start/readiness checks are
unchanged. The snapshot freshness line below describes that file separately
from the default durable Job and Run read.


```
manager    running pid 12345
publisher  running pid 12346
snapshot   fresh (observed 1.2s ago, written 0.4s ago)
jobs       0 observed (canonical=True)
serving    acknowledged
runtime    0 open episode(s), 0 with a recorded runtime, observed 1.2s ago
```

`serving` is a **separate fact from `running`**: a manager process can exist
without its deployment having composed, so the two are reported separately and
an unacknowledged manager says so.

Each line distinguishes states that are easy to conflate:

- **`absent`** — no record at all; nobody started this.
- **`stale`** — a record naming a process that is not there. Different from
  absent, and worth noticing.
- **`unknown`** — there is a record, or a pid, and we could not establish who
  owns it. Not absence, and not a licence to start over it. `just status`
  prints the record's path beside it.
- **snapshot `absent`** vs **`stale`** — nobody has published yet, versus the
  publisher has stopped refreshing.
- **jobs `absent` / `unreadable`** — "nobody looked" and "we looked and could
  not tell". **Neither is reported as an empty pipeline**, because zero Runs is
  a fact and these two are not.

## Logs

`$BATON_V12_STACK_ROOT/manager.log` and `publisher.log`. If `start` fails, it
quotes the tail of the relevant log in its own refusal; the file is the rest of
the evidence. The publisher also writes the reason a `status` read was refused
to its log, which is where a deployment that does not compose becomes visible.

## `work` — the Job labels of this deployment's Authority

A **Job label** is one plain cross-cutting value carried by a Job: an opaque
lower-case key, not a `name=value` tag, inheriting nowhere, and read by nothing
in the scheduler. The bundled `work` subcommand is the supported surface over
it (W29401, over W29400's authority behaviour). Every verb takes
`--authority-store` and `--authority-uuid`; the two reads open the store
read-only, so asking a serving deployment what it carries takes no write lock
on it.

```sh
S="$INSTANCE/distro/baton-v12-stack"
UUID=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1]))["authority_uuid"])' \
       "$INSTANCE/authority-identity.json")
A="--authority-store $INSTANCE/db/authority.sqlite3 --authority-uuid $UUID"

# add or remove labels. --label is repeatable; --request-id makes the
# request replayable, and reusing it for a different request is refused.
"$S" job label   19b4f145-W1 $A --participant baton.slaw \
                          --request-id labels-1 --label v12 --label release-foo
"$S" job unlabel 19b4f145-W1 $A --participant baton.slaw \
                          --request-id labels-2 --label release-foo

# read one Job's live set and the journal that produced it
"$S" job labels 19b4f145-W1 $A

# which Job carries all of one set and none of another
"$S" job list $A --label v12
"$S" job list $A --label v12 --without-label archived
```

### Job prerequisite edges

The instance-selected owner commands use the existing Authority prerequisite API:

```sh
"$S" job prerequisites 00P --instance "$INSTANCE/instance.json"
"$S" job prerequisite add 00P --instance "$INSTANCE/instance.json" \
    --requires 00R --request-id "$ADD_UUID"
"$S" job prerequisite remove 00P --instance "$INSTANCE/instance.json" \
    --edge "$EDGE_UUID" --request-id "$REMOVE_UUID"   # 00P: the edge's dependent Job
```

Use your installed instance selector path. Generate and retain a UUIDv4 for each
mutation before dispatch (`python3 -c 'import uuid; print(uuid.uuid4())'`).
`--request-id` is the retry identity (the former `--request` and `--operation-id` refuse). Exact retries return the
committed receipt; changed operands under that identity refuse. Mutations
require installed owner authentication. Cycles, unknown Jobs and unknown edges
return the Authority's refusal. Additions follow the existing parked-Job rule;
a nominated dependent can lose an edge only through the manager's allocation fence.

The read shows canonical and display Job IDs, active edge IDs, prerequisite
phase (`state`), nominated Run and readiness `reason`, including “has no
nominated Run”. Its `graph` also retains removed edges and their receipts.
To release a migrated dependency such as 00P waiting on 00R, read 00P, then remove
the returned edge ID. Removal invokes the scheduler's dependency refresh, so
admission and status see the released gate without restarting services. Other
unsatisfied prerequisites and admission gates still apply. This operation neither
nominates nor launches a Run, and requires no direct store access.

Every Job operand J above also accepts the **compact operator-facing Job
ID** the Job was assigned at capture (shown first in the TUI and in `job
list`'s `display` member), e.g. `0AB`. It resolves by exact match to
the one full canonical identity; receipts and journals always carry the full
identity, so retries converge whichever spelling they used.

The Job's own discussion and tags use the same reference through the
instance-selected verbs (`--instance`, installed owner authentication for
mutations; no verb here nominates or schedules anything):

```sh
"$S" job thread open 0AB --instance I --thread main --request-id "$(uuidgen)"
"$S" job thread post 0AB --instance I --thread main --body "scope question" \
                      --request-id "$(uuidgen)"
"$S" job discussion  0AB --instance I            # read-only, ordered posts
"$S" job tag         0AB --instance I --tag release=2026.12 --request-id "$(uuidgen)"
"$S" job untag       0AB --instance I --tag release --request-id "$(uuidgen)"
"$S" job tags        0AB --instance I            # read-only, current set
```

A tag is `key=value` -- the one place that spelling is taken apart; a label
stays one opaque key. Threads, posts, tags and labels belong to the Job from
capture and stay readable under the same Job ID through nomination,
execution, completion and archive, without being copied or reattached.

**What the operands mean, and what they refuse.**

- `--label` is **one label per operand, repeatable**. It is 1–64 characters,
  starts with an ASCII letter or digit and continues with ASCII letters,
  digits, dots, underscores or hyphens; it is normalized to lower case, so
  `--label Release-Foo` and `--label release-foo` are one key. A `key=value`
  tag, a comma-joined list and every other OR-like spelling are **refused**:
  a label is one opaque key and nothing here takes one apart. Two operands
  that are one key after normalization are refused too — a caller who wrote
  two things meant two things.
- On `list`, repeated `--label` is **all-of** and repeated `--without-label`
  is **none-of**, and the two compose. Repeated operands never mean OR. An
  empty filter is every Job. Requiring and excluding one label is refused.
- `--participant` and **no `--actor`**: the session is minted for that
  participant and the authority takes the decision's principal from the
  binding. The act needs the `manage-work-labels` capability **in the Job's
  own scope**; holding the Job, handling its route or being its claimant
  authorizes nothing.
- `--request-id` is the operator's one handle on the whole request. An exact
  retry replays and prints the same bytes — after an intervening change or a
  revoked grant too, because the answer is the committed result of the
  request's own acts: its `labels` member is the set the request's last act
  left, as committed, never a fresh read. What the Job carries *now* is
  `job labels`'s answer. The same identity with a different verb, Job,
  participant or label set is refused, and nothing is done.
- Repeated labels are **separate authority acts** under identities derived
  from that one, performed in sorted order. A request refused part-way — at
  the 32-label bound, say — has completed the acts before the refusal and
  keeps them: it exits 2 with the refusal and no JSON summary, and `work
  labels` shows what landed. An exact retry under the same identity replays
  the completed acts and performs the rest, so repairing what the refusal
  names and repeating the request finishes it with no second effect.
- A label a Job already carries (or a removal of one it does not) **succeeds**
  and reports `changed: false`. That is agreement, not a conflict, and it
  writes no event.
- Labels are permitted **whatever the Job's phase, and after it is closed**:
  a label change is archive metadata and reopens, reschedules and
  re-authorizes nothing.

**Not these labels.** v11's `baton label` / `baton unlabel` bind a *thread* to
a Job — a relation between two records — which is why the verbs here are
spelled `label-work` and `unlabel-work`. The Worker Manager's own `labels` are
OCI runtime labels, the container execution identity a runtime is discovered
and fenced by. Neither is reachable from this subcommand.

### `job create --schedule` on a running instance

The same `job create --schedule` command works whether the instance's manager is
stopped or serving. Do not stop the stack to submit a Run.

While a manager serves, it is the instance's only owner, so the command does not
create the Run itself. It records the request in the Run Store and the serving
manager performs the creation, normally within a second or two, and then serves
the Run without restarting. The command prints the same creation answer either
way.

- By default the command waits up to 30 seconds for the manager's answer
  (`--wait-seconds N` changes this).
- If the answer has not arrived, the command prints a
  `baton.v12.template-job.creation-pending/1` document with `state: pending`, the
  `request_id` and the `job_id`, and exits **3**. Nothing is lost: run the same
  command again to read the status.
- `--no-wait` returns as soon as the request is recorded, with the same pending
  document and exit 0.
- Repeating a request never creates a second Run or Job. Once the Run exists,
  the repeat prints the recorded creation answer.
- If the manager refuses the request (for example no configured worker can serve
  it), the command reports the manager's reason and exits non-zero. Fix what is
  named and run the same command again; the request is queued again.
- A request reserves its Run identity the moment it is recorded, whether the
  manager is serving or stopped. The same task name with a different statement,
  scope, acceptance or template is then refused as a different creation, even if
  the first request is still pending or a manager stopped before answering it.
  Running the first request's command again creates that one Run. Use another
  `--task` or `--job-id` for the different one.
- `--no-wait` always reports the recorded request as pending (exit 0) when a
  manager is serving; it does not check whether the manager has answered yet.

Every ordinary Run is created under **its own Job**, named from the instance's
Authority and the Run identity. Two Runs on one instance never share a Job.
`binding.job_work_id` in the answer names it.

### `job create --schedule --label` — a Job's create-time labels

`job create --schedule` takes the same repeatable `--label`, and it applies **only
when that creation makes the Job**, in the act that makes it — so a reader
never sees the Job for an instant without the labels it was created with.

```sh
"$S" job create --schedule --store … --incarnation … --authority-uuid $UUID … \
     --template implementation-review/4 --label v12 --label w29401
```

The labels are part of the caller's intent, so an exact retry replays the
creation and a second request under the same Run identity naming other labels
is refused as the different creation it is.

Every ordinary Run now has its own Job, so a first creation always makes it and
its labels apply. The rule below still governs a Run identity whose Job exists
already, such as one created before per-Run Jobs.

If the Run's Job **already exists**, a creation that states
labels is **refused by name** — whether the Job carries none of them, some,
all of them or more — and the refusal says to use `job label` instead
and then to repeat the creation without `--label`: that Job is shared by
every Run bound to it, and a creation neither relabels Job it did not make
nor reports labels it did not apply. The refusal reserves nothing, so the same
Run identity stays free for the creation the guidance names. The one creation
that reuses an existing Job *with* labels is the creation that minted it: the
Job's creation record names the minting act, so a creation interrupted after
it made the Job (at its binding, say) is finished by running the same request
again, exactly as its refusal promises. A creation that states no `--label`
behaves exactly as it did before this option existed.

The minting act's operation identity is `template_job.create.work:` followed
by the canonical digest of `{"job_id": …, "work_id": …}` — 96 characters of
the Authority's opaque grammar for *every* Run id, so a Run id of any length
or spelling mints exactly as it did before labels existed, and a reader holding
the Run id can recompute which creation made the Job.

Past the reservation there are three distinct answers, and each refusal says
which it is and what actually works next:

- the creation's own minted Job still carrying exactly what it minted: the
  interrupted creation finishes;
- the creation's own minted Job relabelled since by an authorized act: the
  refusal says so, names the minted and the carried sets and the exact acts
  that restore the minted set — the `job unlabel` of the extra labels
  first, then the `job label` of the missing ones, in that order
  because a Job holds at most 32 labels and the Authority refuses an
  addition at that limit until a label is removed — after which the same
  request finishes; or create under a new Run identity without `--label`.
  Repeating without `--label` under the *reserved* identity is a different
  intent and collides, as it must;
- Job another act made, found only after this creation reserved (it appeared
  between the pre-reservation check and the authorization): the reservation
  exists and cannot complete, the refusal names the Job's recorded minting
  operation, and a **new Run identity** without `--label` is required. It never
  claims that nothing was reserved.

## Native handoffs — a question is not a candidate

W385331, first slice. A Run admitted under the handoff-capable template
`baton.v12.job-template.implementation-review/3` (bound to the descriptor
`baton.v12.development-role-contract.native-handoff/1`) lets an implementer
stop at a **clarification request** or a within-scope **finding request**
instead of submitting, and lets the configured reviewer answer it in its own
invocation, after which the SAME admitted task resumes on the exact retained
checkpoint with no human relay. Nothing about `/1` or `/2` changes: a Run
resolved against either has no handoff branch at all, its workers are delivered
nothing new, and every ending reads exactly as it did.

**What the worker returns.** The `/3` implementation role declares two
outputs, `proposal` and `handoff`, and OWES only `handoff`: the bounded
`baton.native-handoff/1` document on that output's `result_metadata` says which
of four things the invocation was — `final-submission`, `clarification-request`,
`finding-request` or (on the review role's `response` output) `response`. The
provider is told one more path it may write, `handoff/request.json` inside the
reserved handoff output of its working copy; the adapter binds the retained
head, the cited evidence and the continuation note into the versioned document
and refuses a malformed request rather than publishing it. A yield skips the
task's verification command on purpose: a yielded checkpoint is retained
evidence, not an acceptance proposal.

**What the host does, in order.** After the runtime is quiesced and its outputs
frozen and retained, the ending CLASSIFIES the declared handoff BEFORE any
publication. A request is committed to the Authority under the live producer
assignment (`request_handoff`; author, generation and claim event are the
binding's, never the worker's), addressed only to the configured reviewer; the
checkpoint is then frozen and the claimed head is cross-bound against it; the
Run store journals the yield (`native.yield`); the route moves to the reviewer
while the gate still holds. The implementation stage projects `awaiting-answer`
— not `completed`, not `exceptional`, not a verdict — and its dependent review
stage's gate opens for a RESPONSE only. Undeclared, mixed, missing or foreign
handoff evidence holds the ending with its evidence intact; it never falls back
to legacy success.

**What an attempt is told.** The deployment publishes one read-only
`handoff.json` beside `task.json` (`baton.native-handoff-context/1`) whenever
the Run's template has a handoff branch: a fresh implementer learns the
configured recipient; a reviewer over a yielded checkpoint learns the pending
request and the checkpoint it is about; a resumed implementer learns the exact
question it stopped at, the exact reply, and **the exact continuation note its
previous turn wrote** — resolved out of the yielding attempt's accepted custody
when the yield is recorded, proved against the digest the committed request
names, journalled on the yield record, and re-proved at delivery; a missing or
tampered continuation refuses the yield or the delivery rather than being
omitted. The adapter places that note read-only at `handoff/continuation.txt`
in the resumed working copy and quotes it in the prompt. What each attempt was
delivered is journalled in the control store under the attempt
(`native-handoff.delivered`), which is the fact the review ending dispatches on
and the reply is bound to. Workers never see a host store.

**What a reply earns.** The reviewer's `response` is a clarification or
discovery interpretation and never an accepted technical review: it mints no
verification, review, approval or integration receipt, and the review stage
projects `answered` rather than `completed`, so the integration's gate stays
shut. Before any reply commits, the host binds it to the review attempt's fixed
assignment and to the exact pending request that attempt was delivered — same
Job, same Run, same addressee, same request identity, digest and checkpoint —
and the Authority binds the Job and Run again under its own rules; a response
from an invocation that was asked nothing, or citing another Job's or Run's
request however the same reviewer is granted there, is refused with nothing
committed. An `answer` is committed as the one reply to the exact pending
request (by identity and by digest), earns a recorded `continuation` effect,
holds the line for one continuation writer, and `advance_continuation` opens
fresh episodes for both stages under the Run's own continuation allowance —
spending no correction round and moving no deadline. An exact retry of a
committed continuation — a crashed ending's re-entry, a deferred conclude — is
answered with the same receipt from the original yield, spends nothing and
opens nothing; only a NEW yield asks for a second continuation, and the
allowance refuses it. An `escalate` earns a recorded `held` effect addressed to
the configured decision recipient (never the same reviewer), is journalled once
per yielding episode (`native.hold`) and reread on every later tick rather than
raised again, and leaves the execution held.

**Composing the workers.** `pool compose-worker --template
baton.v12.job-template.implementation-review/3` composes a worker whose input
manifest declares exactly the `/3` role contract's own output descriptors —
`proposal`, `findings`, `logs`, `handoff`, `response`, each with the contract's
type, media and limits, none required — and whose role-instructions identity
names `/3`. The template is required on every worker composition (`pool
compose-worker`, `pool add-worker`, `--worker DOC` included; a publication
worker names `output-publication-review/1`, the recovery template its lane
serves) and on every Run (`job create --schedule`, `job schedule`; a MANUAL Run
names `baton.v12.manual-research/1`): there is no default (07U, 080). A worker
composed for another template -- every earlier release's `pool add-worker`
worker was composed for `/1`, declaring `proposal` alone -- cannot be given a
`/3` Run: `job create --schedule --template implementation-review/3` refuses
BEFORE the reservation, the Job and the binding, naming every selected worker
whose declared outputs are not the result `/3` binds (compared for every
template: a worker declaring the handoff outputs serves no baseline template,
whose Runs carry no handoff context), with its in-place rebuild
(`pool add-worker W --template implementation-review/3`, plus `--checkout
<checkout>` for a worker bound to a repository record, which is read again),
and leaves nothing
durable behind; the deployment
holds the same compatibility again when it selects a worker for a `/3`
stage. A template this build does not carry is refused by
name before anything is written.

**100 MiB proposals.** Select `baton.v12.job-template.implementation-review/4`
for both `pool compose-worker --template` and `job create --schedule --template`.
Its descriptor is
`baton.v12.development-role-contract.native-handoff.proposal100m/1`.
It preserves `/3`'s workflow and increases only the proposal output's total byte
limit to 104857600. Other outputs retain their 1048576-byte limits; the
100-entry ceiling, allowed media types and forbidden-link policy are unchanged.
Both worker publication and manager custody enforce the declared limit. A `/3`
worker cannot serve a `/4` Run; compose both implementation and review workers
for the selected revision. Defaults and previously admitted Runs do not change.
`pool set-candidate-cap SIZE` instead sets one instance cap (INSTALL.md): each
Job first scheduled afterwards declares it where it is larger than its template's
own and keeps it; workers are unchanged and serve every Job.
This selection does not retry or repair publication of an already failed Run.

**Configuration.** The bootstrap input selects the routing once, as the
optional object `native_handoff_routing` with `reviewer` (a configured review
worker's own participant, never an implementation participant) and
`decision_recipient` (the human owner, never the same address). Both
addresses are held to the Authority's own participant grammar and routing
validator at preflight, and that selection is proved before the installer
admits a runtime, clones a repository or writes anything, so a malformed
address is refused with no effect and a refused repeat leaves the installed
selection unchanged; `just
bootstrap` composes the Authority policy `native_handoff_routing`
(`baton.native-handoff-routing/1`) from it and grants the reviewer
`answer-handoff` in each bound Job's own scope, exactly as it grants the
receipt actors theirs — and grants it no `review`. The selection never travels
into the execution document. The control profile `native-handoff/1` carries
every ceiling of `documentation/1`, zero correction rounds and ONE resolved
continuation. A handoff-capable Run in a deployment with no routing is refused
at preparation, before a provider turn is spent. The worker image must carry
this revision's adapter; an older image refuses a declared `handoff` output
by name. Authority schema version 7 adds `work_message` and
`work_message_transition`; a retained store at 6 is refused, not migrated —
an ordinary fresh-schema step under DESIGN's no-migration ruling, which the
independent review classified as needing no separate owner decision.

## Boundaries

This launcher does not migrate a backlog, does not copy v11 Work, and is not a
competing coordination authority: **v11 remains the project's Work coordination
home**. Any v12 local execution authority is separate and explicitly named by
`BATON_V12_AUTHORITY_UUID`.

It performs no version-control operation, starts no disposable proof run, and
does not touch v11 services, stores or configuration.

### Upgrade a configured worker image

Stop the instance and wait for its attempts to settle. An open Run can stay on
the instance. Select the existing implementation or review worker by its pool
ID, the immutable engine IDs of its current and replacement images, the exact
CLI version, and the replacement image's matching v12 source directory.

```sh
"$INSTANCE/distro/baton-v12-stack" pool upgrade-image \
  --instance "$INSTANCE/instance.json" --worker-id "$WORKER_ID" \
  --from-image "$CURRENT_IMAGE_ID" --image "$NEXT_IMAGE_ID" \
  --cli-build "$CLI_VERSION" --source "$SOURCE_CHECKOUT/v12"
```

The command compares the installed adapter and entrypoint with the selected
source, then runs the provider's version command in the replacement image with
networking disabled. `pool check` compares each configured image's Baton files
with the worker code the installed runtime was released with and names a
worker whose image differs (`stale worker image`) with this command filled in. It records the measurement under the instance and updates
both the installation inputs and the active configuration. The next service
start activates the new pool generation. Prior attempts keep their evidence.
If publication is interrupted, retry the same command. An unresolved intent
holds startup. An upgrade that cannot distinguish which of several workers
owns an open stage's original profile reports that ambiguity.

The worker's delivered verifier layout names its image, profile and adapter,
and the manager adopts an existing one only if it matches byte for byte. The
command therefore moves the old image's layout aside, to
`<launch home>/verifier-layout.retired/<sha256>.json`, and the next start
delivers the new one. A layout naming any other image is refused. A switch that
completed before this retirement existed is recovered the same way: rerun the
same command. It finds the recorded receipt, leaves the receipt and the
configuration untouched, and retires only the stale layout.

An observed CLI version qualifies the build identity. A Claude build still
needs a qualified contributor evidence source for its turn to pass attribution.

#### A team's own worker image (toolchain)

Baton's worker images carry the provider CLI, Baton's adapter, git and
Debian's `python3`, and nothing project-specific. A team whose Jobs need a
compiler, language packages or other dependencies builds its own image ON TOP
of the release's provider image and switches its workers to it with
`pool upgrade-image` (owner ruling 2026-12-18: each team owns its toolchain).
The one set of instructions is
[INSTALL.md, A team's own worker image](../INSTALL.md#a-teams-own-worker-image-toolchain),
which a release ships: the Dockerfile on the release's `reference`, the rules
for keeping Baton's layer, and the per-worker switch, whose `--source` is the
release's `worker-context/`. Job 075 (planned) replaces the per-worker switch
with one named image alias, and records each Run's image identity and labels
so the work a faulty tool produced can be found.

#### Upgrade in place: `just deploy`

An instance stays at one absolute path for its whole life
([Name the installation by its project](#name-the-installation-by-its-project)),
and an upgrade replaces the runtime inside it (owner rulings 2026-12-12 and
2026-12-17). There is no other upgrade path: no directory per version and no
second instance to move to. Owner commands use the real `instance/instance.json`
selector.

From the checkout's `v12/`, an upgrade is a check of the name, a snapshot and
one `just deploy`, in that order:

```sh
PROJECT=acme VERSION='12.<release>.<patch>'     # your project's name; the version to deploy, as `just releases` lists it
INSTANCE=$(just instance "$PROJECT") &&
"$INSTANCE/distro/baton-v12-stack" snapshot --instance "$INSTANCE/instance.json" \
  --output "$(dirname "$INSTANCE")/snapshots/$(date -u +%F)-pre-$VERSION" &&
just deploy "$PROJECT" "$VERSION"
```

The `&&` chain is the guard, and the check comes first. `just instance` makes
the check `just deploy` makes of the instances root and the project name, and
prints the instance's real path, which is the one its records hold, also behind
a project link; the snapshot checks its `--output` against that same path. A
root that is relative or that a retired name leads to, a name that is no
project name, or an instance that is not there is refused by it, before the
snapshot, and a snapshot that fails stops before the deploy.

**One instances root for every step.** `just instance` and `just deploy` both
read `BATON_INSTANCES_ROOT` from the environment, and nothing else in the block
reads it. If your instances are not under `~/baton-instances`, set it once
before the block with `export BATON_INSTANCES_ROOT=/absolute/path`. A value
that is set but not exported reaches neither step, and both use the default.

1. **Snapshot** to `<project>/snapshots/<date>-pre-<version>`, named for the
   version it precedes. The stack keeps running. `just deploy` does not take the
   snapshot itself, so take it first. A snapshot that already exists under that
   name is verified and kept, not retaken: if work ran since, give `--output`
   another name, such as `<date>-pre-<version>-2`.
2. **`just deploy`** verifies the release's checksum and refuses while anything
   is executing, naming the drain command. It then stops the stack, runs the new
   runtime's `instance upgrade-runtime` (which takes the in-place store steps),
   starts the stack, and checks `identity` against the release manifest. A rerun
   finishes an interrupted upgrade. [Releasing](RELEASING.md#recipes-job-04a)
   has the worker-image and channel rules.
3. **Worker images are replaced when the worker code changed** (Job 0AD).
   Before the stop, deploy reads each worker image's files under `/opt/baton`
   (a team image too, by its files, never its name) and compares them with the
   release's `worker-context/`. When any differs, or any adapter changes, it
   builds the release's worker images (`pool install-images`) and passes
   `instance upgrade-runtime --worker-images` the plan moving every provider
   worker to them; it prints `stale worker images under <version>: ...`. An
   `instance upgrade-runtime` run by hand without `--worker-images` over a
   stale image is refused before anything changes, naming the steps:
   `<distro>/baton-v12-stack pool install-images --request-id <new-uuid>
   --state <new state directory> --context <release>/worker-context`, a team
   image rebuilt on the new `reference`, then the `<plan.json>` and
   `<distro>/baton-v12-stack instance upgrade-runtime --instance <instance.json>
   --distro <distro> --worker-images <plan.json>`. A deploy moves a worker on a
   team image to the release's image; rebuild the team image on it and switch
   back with `pool upgrade-image`. `pool check` names every worker whose image
   still carries other worker code than the installed runtime's
   (`stale worker image`) with its exact `pool upgrade-image`.

The layout is `baton-instances/<project>/{instance/, snapshots/<date>-pre-<version>/}`.
Version, commit, runtime manifest and file checksums live in each snapshot's
`snapshot.json`. These commands replace ad hoc `recovery/release-*/rollout.sh` procedures.

**Rollback.** `just deploy "$PROJECT" <previous-version>` puts the previous
runtime back, in place, while that version still serves the stores. Deploy
refuses a version older than the stores before it stops anything, and names a
version that serves them. Past that point the way back is the snapshot taken
before the deploy. It holds every store and the configuration at one common
cut, with each file's original path, checksum and mode in `snapshot.json`, and
the replaced runtime stays beside the new one as
`instance/distro.retired-<digest>`. No command restores a snapshot yet
(`snapshot --verify` only checks one). Restoring by hand is a whole-instance
act on the stopped stack: every store, the configuration, and the runtime the
snapshot names. The snapshot holds each store as one standalone SQLite file,
with everything committed already in it, and keeps no `-wal` or `-shm` file, so
there is none to restore. Move the replaced store's own `-wal` and `-shm` aside
together with it: one left behind would be read against the restored file. It
discards everything recorded after the snapshot. Never restore one store
without the others, and never over a serving instance. A store conversion is
not rolled back after its cutover
([below](#a-release-that-needs-a-store-conversion); DESIGN DEP-3).

A snapshot is safe while the stack runs:

Without `--output` it picks a timestamped name in `$(dirname "$INSTANCE")/snapshots`
and prints it. The block below names one, so pasting it makes exactly one snapshot and
verifies that one:

```sh
# Retain this absolute path for replay or verification:
"$INSTANCE/distro/baton-v12-stack" snapshot --instance "$INSTANCE/instance.json" --output "$(dirname "$INSTANCE")/snapshots/2026-12-13-pre-12.<release>.<patch>"
"$INSTANCE/distro/baton-v12-stack" snapshot --instance "$INSTANCE/instance.json" --verify "$(dirname "$INSTANCE")/snapshots/2026-12-13-pre-12.<release>.<patch>"
```

Snapshot uses SQLite online backup for Authority, Run (physical Job), control
and integration stores, without retaining transactions across stores or file
operations. Source change counters must remain unchanged over the capture;
these overlapping stable intervals establish a common cross-store cut. Readers
and writers may continue during the copy, but a concurrent commit or store
replacement refuses publication of the entire snapshot. Retry when writers are
briefly idle; a busy instance may require another attempt. Each output is a standalone SQLite file, including committed WAL
pages, with no required WAL sidecar. Configuration publication and lifecycle
changes are excluded during capture. A busy store refuses safely; retry the same
command after the named contention ends. Incomplete or changed captures are never published
as a completed snapshot.

The copy includes `deployment.json`, `install-inputs.json`, `bootstrap.json`,
`instance.json` (including runtime identity), `authority-identity.json`, and every
credential source registry named in the configuration. Registries must be mode
0600; their copies retain that mode in a private snapshot directory. The manifest
records each original path, checksum and mode. Provider credential payloads named
by a registry are not copied. Workspaces, repository mirrors and logs are excluded
by default. `--include-data` adds `repo`, `workers`, `deployment-state` and `logs`
only on a stopped, settled instance, and refuses symlinks in those trees. Retain
the matching distro separately for disaster recovery. Copy the entire snapshot
directory offsite with permissions preserved.

For recovery testing on an isolated offline copy, the database files can be
restored with plain file copy; no SQLite replay or checkpoint is needed. Copy
configuration to its recorded paths and preserve modes (`cp -p`), including any
external registry paths listed in the manifest. Never copy old stores over a
serving instance, or over an instance whose store conversion has cut over.
`snapshot --verify` refuses another instance's snapshot, modified bytes, unsafe
paths, or changed permissions. It performs no restore. There is no downgrade
converter: rollback is the two cases under [Upgrade in place](#upgrade-in-place-just-deploy).

#### A release that needs a store conversion

When a release changes a store format that needs a one-time converter,
`just deploy` refuses before it stops anything, and `just releases` marks that
version `needs a store conversion (not in place)` for the instance. No upgrade
in place crosses a store conversion, and this guide gives no command for one
(owner ruling 2026-12-17). The packaged `upgrade` verb this section used to
prescribe is not a supported path: it could not reach its own snapshot.

A team crosses such a release by exporting its Jobs from the old instance and
loading them into a fresh instance of the new version: `job export`, then
`job load` (Job 06C). Export on the old instance, install the new version
fresh and load there ([INSTALL.md](../INSTALL.md#move-to-a-later-release)).
Otherwise the instance stays on a version that `just releases` marks
`deployable`, and `just deploy <project> <version>` of such a version upgrades
it in place as above.

### Add or remove a subscription (worker)

W02W. A subscription is one provider credential serving one or more workers.
Adding or removing one changes `install-inputs.json` and is applied by the
one-operand `bootstrap` repeat; the manager reads it at its next start.

`pool check`, bootstrap preflight (including installation), and stack start
prove the credential registry and **every source file it names** with the same
private-file rule used at launch: an ordinary file owned by the effective user,
with no group or other permission. Use mode `0600` for the registry (for example
`config/credential-sources.json`) and each user-scoped source. A refusal names
the exact path and offending mode or owner before any write or process change;
it does not repair permissions or print credential contents. Run `pool check`
before stopping the serving stack. Start checks again, so a later permission
change cannot silently pass the earlier preflight.

**Add.** Register the account with
`"$INSTANCE/distro/baton-v12-stack" account add <account> --instance "$INSTANCE/instance.json" --request-id <new-uuid>`
(Job 04S; it logs in only when the broker needs it), then, with the instance
stopped, add the worker in one command (04S S4):

```sh
"$INSTANCE/distro/baton-v12-stack" pool add-worker claude-implementer-2 --instance "$INSTANCE/instance.json" \
  --request-id <new-uuid> --role implementation --account <account> \
  --template implementation-review/4
```

A worker names no model (owner rulings 2026-12-20/21, Job 084): the tier map
(`pool set-tier`) names the `model@level` each assignment runs, and `pool
add-worker` and `pool compose-worker` refuse `--model`, `--requested-model`,
`--reasoning-level` and `--reported-identity`, naming `pool models` and `pool
set-tier`. The model catalog
(`v12/python/src/baton_v12/job_manager/model-catalog.json`, bundled with the
release) gives a mapped model's vendor and family as a hint. `pool check` lists
each worker's provider and account, then the tier map.

The release catalog is part of the installed runtime and is never edited in
place (an edited `distro/` makes every command refuse). To add or re-tier a
model for one instance, write `$INSTANCE/config/model-catalog.json` with the
same schema:

```json
{"schema": "baton.v12.model-catalog/1",
 "models": [{"pattern": "gpt-7-nova*", "vendor": "openai", "family": "nova", "tier": 2, "fitted_for": []}]}
```

This entry is for a Codex worker: an entry's `vendor` must be the one the
release catalog gives the worker's provider (`codex` is `openai`, `claude` is
`anthropic`). Vendor decides required reviewer diversity, so the overlay can
never change it: it may not carry `providers`, and an entry naming another
vendor for a worker it matches (a relabelled or catch-all pattern) is refused
at add-worker, `pool check`, activation and creation, naming the entry. Its
entries override or extend the release catalog by pattern (tier, family,
model, `fitted_for`, new models); it is checked on every read. A new worker with that model can then be added. For workers
already configured, apply the edit with
`"$INSTANCE/distro/baton-v12-stack" pool refresh --instance "$INSTANCE/instance.json"`
and restart the stack: a worker's identity and cost tier are frozen in its
pool generation, so the configured generation must be re-derived (`pool check`
reports a stale one). `instance upgrade-runtime` re-derives it itself.

**Cost tiers (05C, 05Q, DESIGN SCH-3c).** The release catalog (version 2)
has three tiers: 1 everyday, 2 strong, 3 hard. Tiers are non-negative ordered
integers with no fixed maximum: an instance overlay may place pairs at a new
tier. Tier 0 is reserved: an overlay may define it, and it is used only when
explicitly asked (`--tier 0`, a design tier 0 or `"start_tier": 0`), never as
a fallback. A Run starts at the instance's
start tier, the catalog's `start_tier` (1 in the release) unless the overlay
`$INSTANCE/config/model-catalog.json` sets its own (a tier it places); it uses a
lower tier only when asked. The owner names one: `job create … --tier N` or `job revise J --tier N`
while the Job is parked, or `job replace-run J … --tier N` for a retry. A
design phase may propose one (`tier`, `tier_reason` in its assignment).
Nothing moves a Run's tier automatically, and a Run never runs on a worker
of a higher tier: with no worker at its tier it holds DECISION naming
`pool add-worker` and the nomination. `job status J` counts the Run's
no-progress rounds and prints the complete commands that retry it at the
next tier (`job cancel J --run R`, then `job replace-run J … --tier N`); a reviewer
is always of at least the reviewed attempt's tier, and an instance with no
such reviewer shows the Run as DECISION naming `pool add-worker`. `--fit KIND`
records a Job's task kind (shown, not yet used). The index's TIER column shows
only the Job's tier number (tiers are per Job; owner 2026-12-20, Job 083); the
Job detail lists, per phase (implementation, review, ...), the worker that
served it: provider and `model@level`.

Every assignment runs a model at a reasoning level, the `model@level` the
instance's tier map (`pool set-tier`) names for its provider and tier; the
release places none (Job 084T), and a worker names neither (owner rulings
2026-12-20/21, Job 084, superseding 06D's worker flags). Baton passes the level
verbatim and does not check it against the catalog; the provider CLI decides
which levels it accepts and its refusal is reported at start. `pool models`
lists Baton's recommended choices (Fable, recommended start high, and Opus;
Astra and Sol), a recommendation only: any `model@level` may be mapped. A model
and level a worker recorded under an earlier release run only while no tier map
is set ([Provider selection](PROVIDER-SELECTION.md#reasoning-level)). The tiers are those
the frozen tier map names; the catalog's tier placements are no longer read, and
the catalog keeps model identity, vendor, family and level evidence as hints that
gate no tier-map entry (Job 084T). Untiered and unknown workers no longer exist:
with no binding set for the Run's tier it holds DECISION naming `pool set-tier`
and `pool add-worker`.

A `--tier` on `job create`, `job revise` or `job replace-run` is recorded
against the instance's current catalog. After an overlay edit run `pool
refresh`; the stack need not be running. If the active pool generation is
still the older one, the tier is accepted for the refreshed pool and the
receipt says which pool generation it waits for (`tier_awaits_pool_generation`):
the Job's Runs reserve no worker (DECISION, naming the restart) until the next
start activates that pool, so the tier is never applied on the old scale.
Before `pool refresh` the command refuses, naming it. This holds for every
edit that changes a model's tier, also one that leaves the list of tiers as
it was (moving a model from tier 1 to tier 3): the scale is the configured
pool generation's, not the tier list. Repeating a completed
request with its `--request-id` replays the tier it recorded, whatever the
catalog says now and even after the Job was scheduled. A request id names one
whole request: `job create`, `job revise` and `job replace-run` replay only
when the command and every argument are the same, omitted ones included
(`--project`, `--tier`, `--fit`, `--title`, `--objective`, `--label`,
`--expect-run`, `--reason`). Anything else under that id is refused before
anything is recorded, and the refusal names the argument that differs; repeat
the command as first given, or use a fresh `--request-id`.

Every tier a Run records names the catalog version it was recorded under; a
record without one is from an earlier release's four-tier catalog (version 1, 1 cheap ..
4 premium). Status and the Job detail mark such tiers `(catalog v1)`,
and a Run continuing on the new catalog restarts at the start tier. Tiers of
two catalog versions are never compared: a `--tier` or design tier named under
the old catalog is ignored (name it again with `job revise J --tier N`); `--tier`
while the configured pool has not been refreshed onto the current catalog is
refused with the `pool refresh` command, before the Job is changed (after the
refresh it is accepted and waits for that pool's activation, as above); and
the review of an old-catalog attempt uses reviewers at or above the start tier.

It composes the worker with this build's defaults (the image fields from the
`pool install-images` record named by `--images DIR` on the first worker, the
account's registry and slot, participant `worker.<worker-id>`, the instance's
own task document and record), appends it to `install-inputs.json`, runs
`pool check`'s faults and applies the change with the one-operand `bootstrap`
repeat. The first worker of an instance also names `--images`, `--network`,
`--workspace-group` and `--verification`; later workers inherit them. Each
worker is applied on its own: no role is required of a pool (owner
2026-12-15). A worker's role restricts nothing (owner 2026-12-22): any worker
serves any stage, never reviewing its own work, so a Run is refused when it is
scheduled (`job schedule`, `job create --schedule`) only when no set of
workers can run every stage, naming the stage and the fix; a parked `job
create` needs no worker (owner ruling, 015 cutover). `pool check --instance`
still reports a missing `implementation` or `review` role as NOT READY; that
check is not yet role-free. A
serving instance refuses, naming `instance stop`; the same
`--request-id` replays. `--worker DOC` adds a document composed by hand with
`pool compose-worker` (name `--credential-sources
"$INSTANCE/config/credential-sources.json"` there, the registry `account add`
writes):

```sh
"$INSTANCE/distro/baton-v12-stack" pool compose-worker --deployment "$INSTANCE/deployment.json" \
  --worker-id claude-implementer-2 --role implementation --participant field.claude-implementer-2 \
  --credential claude=operator-file:<reference> … --template implementation-review/4 --into /abs/claude-implementer-2.json
```

`compose-worker` names every runtime profile by its content, as
`<provider>-<sha256 hex of the profile without its name>` (the derivation
`pool upgrade-image` uses), for every provider, role and bound. Two workers
whose profiles differ therefore never share a name, and two identical ones
share one name and one digest.

**Remove.** `pool remove-worker <worker-id> --instance "$INSTANCE/instance.json"
--request-id <new-uuid>` drops the worker from `install-inputs.json` and applies
it the same way; `pool check --instance` still reports a role left without a
worker (not yet role-free, see above), and a Run is refused when it is scheduled
only when no set of the remaining workers can run every stage (owner rulings,
015 cutover and 2026-12-22). To stop new Runs reaching it first, `pool close-worker
<worker-id> --instance … --request-id … --reason …`. W02X: only LIVE Runs
pin a worker. A Run that is done, closed or declined (as its Run store records
it) keeps its binding and history, still naming the removed worker as its
`source_worker_id`, and status, the viewer and archive/restore still render it;
it no longer blocks the removal. An implementation worker that a live Run names
as its producer stays configured until that Run is terminal.

**Recompose.** Replacing a worker's document under the same `worker_id` with a
different runtime profile (for example new resource bounds) is a pool change
too. While a live stage of that worker still needs its old profile, it is
refused; wait for the stage to settle, or select the change with
`pool upgrade-image`.

`pool check --instance "$INSTANCE/instance.json"` reports the installed pool's
faults and its readiness to schedule (an implementation and a review worker,
distinct participants, every mapped account registered and not needing login).

**A hand-edited install document: check it while the stack is still serving, then apply:**

```sh
"$INSTANCE/distro/baton-v12-stack" pool check --inputs /abs/updated-inputs.json
just stop                                     # from the destination
"$INSTANCE/distro/baton-v12-stack" instance bootstrap --inputs /abs/updated-inputs.json   # one-operand repeat
just start                                    # from the destination
```

`pool check` is read-only and opens the control and Run stores with read-only
handles. It refuses, naming the worker, when:

- a worker's runtime profile name is already certified in this instance under
  a different digest (the manager would refuse to start with
  `profile.certify:runtime:<name> is already recorded with a different kind or
  signature`). Recompose that worker with this build's `pool compose-worker`;
- two configured workers name one profile name with two digests;
- a removed worker is still pinned: it holds a Run role binding of a Run that is
  not done, closed or declined, or an unreleased stage allocation. The refusal
  lists `<job-id>/<role>` and `stage <id>`. Wait for those Runs to settle, or
  reassign the role, and check again;
- a removed implementation worker is the producer of a Run that is not
  terminal (`job '<id>' names the producer '<worker>' … and the Run is not
  terminal`);
- a recomposed worker's live role binding or unreleased allocation still needs
  its old runtime profile (`worker '<id>' cannot be recomposed …`), the rule the
  manager would otherwise apply only at its next start, after `just stop`.

The repeat `bootstrap` runs the same check before it creates a root, clones a
source or writes a configuration, so a refused change changes nothing. The
manager also refuses at start a configuration in which a live Run's producer is
not configured.

### Recover an answered implementation whose runtime is gone

With the instance stopped, run the corrected host command:

```sh
baton-v12-stack run recover-answered RUN --instance INSTANCE/instance.json --episode N --attempt ATTEMPT --manifest sha256:DIGEST --head COMMIT
```

Select the digest from the answered exchange and the full commit from the retained proposal. The command verifies the installed owner's local account, the original reservation, writer exclusion and the candidate, then runs only that attempt's ordinary ending. Success prints the selection and settlement with its checkpoint. An identical retry returns the same receipt. Start the instance normally to dispatch ordinary review. For a stopped instance running an older host, the reviewed source command can perform this one ending with the prepared interpreter from `v12/python` using `PYTHONPATH=src:. python -m tools.stack_command run recover-answered R` with the same operands (the Run moves from `--job` to R). The instance's installed runtime and workers remain in place.

### Standing owner rulings

Use the installed manager's thread commands with the same `--instance` and `--job` as a thread read.

    run thread ruling RUN --instance INSTANCE --request-id KEY --body 'Full rule'
    run thread ruling RUN --instance INSTANCE --request-id NEW_KEY --supersedes MESSAGE_ID --body 'Full replacement rule'
    run thread answer RUN --instance INSTANCE --request REQUEST --phase STAGE --checkpoint CHECKPOINT --standing --body 'Decision and standing rule'

Repeat `--supersedes` for multiple earlier rulings. The thread read lists their message IDs, text and current status under `rulings`. A standalone ruling has no scheduling effect. A plain targeted answer retains its original scope. Use the same operation key and operands to retry a standalone ruling.


## Correction-round holds

Every implementation-review Run has a finite correction-round allowance (Job
054, owner decision 2026-12-15). A Run admitted under a control profile keeps
that profile's allowance; every other Run uses the install input
`correction_rounds` (an integer from 0 to 100, carried verbatim into the
manager's deployment document beside `correction_policy`), and **5** when the
input names none. Changing it takes effect on the next verdict of every
unprofiled Run; nothing per Run is stored, so Runs admitted before this release
read the default too.

A Run **HOLDS for the owner** instead of re-dispatching the implementer when:

- a `changes-requested` verdict arrives and the Run has used its whole
  allowance (automatic correction rounds, counted over its replacement
  lineage); or
- an implementation attempt that followed a `changes-requested` verdict froze
  the same commit, or the same tree, as the candidate that verdict rejected.
  It holds immediately, before any review is dispatched on it.

The hold is a durable record in the Run store. Status and the TUI show the Job
as DECISION with the message `Correction HOLD: <why>; rounds used U of A
(<origin>); last verdict …; findings …; continue one round, revise the
direction, or cancel`, and these three exits, each printed as its own exact
command (never chained):

```sh
# continue one round: exactly one more owner-directed round of the held producer stage (and its review)
baton-v12-stack run start-phase <run-uuid> --instance <instance> --phase <held-producer-stage> --request-id <fresh-uuid> --body <guidance>
# revise the direction first (a ruling schedules nothing; then continue as above)
baton-v12-stack run thread ruling <run-uuid> --instance <instance> --body <revised-direction> --request-id <fresh-uuid>
# or cancel: end the Run
baton-v12-stack job cancel <job> --run <run-uuid> --instance <instance> --reason <reason>
```

`<held-producer-stage>` is the stage the hold record binds (the template's
producer, `implementation` in `implementation-review`); the printed command
names it from the record, never a fixed stage name. The allowance `A` is the
Run's control profile's `correction_rounds`, else the deployment's
`correction_rounds` install input (default 5), as described above; `<origin>`
says which.

Every reader names the same hold and exits (08W):

- `status`, the TUI and `job status J` (`runs[].reason`, which also carries
  each exit as `<label>: <command>`);
- `job decisions J`: `owner_action` is `correction-hold`, `due` is the hold's
  message with its commands, and `run.correction_hold` carries the rounds, the
  allowance, its origin and the exits as argv data;
- `job candidate J --diff F` refuses while the hold waits for the owner,
  naming the hold and its three exits. It never advises cancelling and
  replacing the Run, which would discard the reviewed rounds.

To read what the held Run produced before choosing, `job candidate J --draft
--diff F` writes the Run's latest **unaccepted** candidate (its line's current
frozen checkpoint) to the new file `F`, read-only: nothing is recorded, the
output is labelled `DRAFT -- NOT ACCEPTED, NOT IMPORTABLE`, and
`job record-integration` still refuses it. Only an accepted candidate
(INTEGRATE, `job candidate J --diff F`) is importable.

An owner Start spends no automatic round, so if its candidate is rejected
again the Run holds again: each continue admits exactly one round. A verdict
racing the hold has exactly one outcome — the hold and the correction round
from one rejected checkpoint refuse each other inside the Run store's lock.

## Held unable attempts

An answered `unable` attempt can retain an attribution hold after its provider
failed. This is failed evidence, not a candidate or review verdict. Inspect the
exact Run, phase and attempt in status before choosing either path below. Use
the installed executable and instance selector for that deployment.

Recovery happens at three levels. Retrying an **attempt** (settle it, then
start the phase again) stays inside the same Run. Ending a **Run** (owner
cancellation, below) leaves its Job open, listed as PARKED; it
neither closes the Job nor marks it done. A **replacement Run** for the same
Job, with the same objective and acceptance, is requested with
`job replace-run <Job ID> --instance … --expect-run <Run UUID>
--request-id <fresh UUID> --reason …`;
the Job keeps its display ID, name and history, and the earlier Run stays
listed in the Job's detail. Closing the Job is a separate owner disposition.

### Redo work in a new Job

`job replace-run` is only for the same text, acceptance and source (DESIGN
JR-2), and `job schedule` starts only a Job that has never had a Run: a
cancelled Job is listed PARKED, but it had a Run, so `job schedule` refuses
it. To redo work with a new objective, new acceptance or a newer base after a
cancelled or failed Run, create a new Job whose objective says `supersedes <old
id>` and finish the old Job naming it (owner ruling 2026-12-20, finding D46).
That is the supported path, not a workaround:

```sh
baton-v12-stack job create --instance <instance.json> --title <title> --objective '<objective> (supersedes <J>)' --request-id <new-uuid>
baton-v12-stack job finish <J> --instance <instance.json> --message 'Superseded by <new Job>'
```

then schedule the new Job. `job finish` needs every Run of the old Job
terminal (see the closure rule above). With a message and no delivering
commit it closes the old Job satisfied-elsewhere, shown SATISFIED with the
message as its reason although that Job delivered nothing, so the message names
the new Job. A `job schedule` of a Job that already has a Run, and a `job
replace-run` naming new text, acceptance, scope or source (`--objective`,
`--acceptance`, `--source-commit`, ...), are refused with these commands as
exits on the same instance; the `job schedule` refusal also names `job
replace-run` of the Job's current Run for a same-text rerun. A brief of up to 32 KiB is the objective itself; a longer one belongs in a committed repository file
the objective names ([write a Job](effective_baton/write-a-job.md)).

To abandon the Run, the existing owner cancellation is sufficient:

```sh
baton-v12-stack job cancel J --instance /absolute/instance.json --reason 'abandon failed attempt'   # J: the Run's Job
```

The serving manager finishes retirement when exact custody, retained output,
runtime cessation and writer exclusion are proven. This also works when
`settle-attempt` already retained cleanup and released the allocation. Retained
commits and prior review history stay preserved; cancellation publishes nothing.
The cancellation report must reach `shutdown: complete`; unresolved proof keeps
its specific refusal visible. A completed cancellation no longer asks the owner
to resolve the historical unable attribution hold. Dependent admission cannot
mistake this cancellation for a successful implementation or accepted review.

To retry a failed review, first settle its exact stopped execution, then explicitly
start the review again on the same Run:

```sh
baton-v12-stack run settle-attempt RUN --instance /absolute/instance.json --phase review --attempt ATTEMPT --request-id settle-review-1
baton-v12-stack run start-phase RUN --instance /absolute/instance.json --phase review --request-id retry-review-1
```

Settlement requires an exited or absent exact runtime; it does not stop a running
provider. It preserves the unable result and attribution failure and releases
execution capacity. It does not retry or accept the review. `start-phase` creates
one fresh attempt on the retained candidate with the configured independent
reviewer. It preserves prior rounds, verdicts and the Run's clocks. Existing
cancellation, deadline, final-disposition, provider and writer-safety gates still
apply. Reuse the same operation and operands after a lost reply: both owner
operations replay safely. No new recovery verb or field deployment is required.

Portable deterministic coverage: `sh v12/python/verify-held-unable-retirement.sh`.
The provider-deadline/authentication fault-classification alternative is a proposal
in DESIGN, not an installed behavior change.

The owner can post `run thread note` and `run thread ruling` while the
stack serves a running attempt; stopping services is unnecessary. The next
inbox publication tick delivers the entry without interrupting the provider.
Every role catches up at phase start and before returning. The response retains
agent handling claims in `attachments/inbox-catchup.json` and a separate worker
comparison in `attachments/inbox-exit.json`. At most two same-session catch-up
turns share the original invocation deadline; remaining omissions are reported
as `unread_at_exit`, not silently treated as applied. Rebuilt worker images
installed through `instance upgrade-runtime --worker-images` deliver this behavior.
