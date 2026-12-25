# The read-only Job viewer

`tools/job_viewer.py` shows what V12 is running. It is the smallest thing that
fixes "parallel Jobs are invisible", and it is deliberately not more than that.

## Running it

For an installed instance, default status and TUI read durable Job facts through
`baton_v12.job_manager.read_status`, the same API used by `manager status`.
They work while every service is stopped and no `status.json` exists:

```sh
"$DEST/distro/baton-v12-stack" status --instance "$DEST/instance.json"
"$DEST/distro/baton-v12-stack" tui --instance "$DEST/instance.json"
"$DEST/distro/baton-v12-stack" status --instance "$DEST/instance.json" --json > export.json
```

The JSON export serializes that read on demand; neither default client consults
an older export. Reads open existing stores read-only, perform no runtime refresh,
and start no manager, publisher, worker, engine or provider. The document's
`observed_at` describes the read; nested worker activity keeps its original
source observation time. A new read is not new worker activity.

For an instance, `monitor` reads the same shared durable read as `status` and
`tui`, also with every service stopped (W385263, M386429). For file diagnostics
and replay, `status --snapshot` and `monitor --snapshot` read the instance's
publisher file, and the standalone viewer keeps its file interface:

```
python3 tools/job_viewer.py --status export.json
```

One Job in detail:

```
python3 tools/job_viewer.py --status status.json --job job-a
```

One published artifact, bounded and read once:

```
python3 tools/job_viewer.py --status status.json \
    --job job-a --stage job-a/implementation --artifact result
```

Refreshing: `--ticks N` performs N bounded reads `--interval` seconds apart
(default 1.0, one tick; the interval must be finite and greater than zero).
Re-run the `status` command on the same cadence and the viewer follows the
file. There is no daemon and no serving process here.

**Publish the status document atomically.** Write to a temporary file beside
it and rename — a plain `>` redirection truncates in place, and the viewer can
catch it mid-write. It survives that (see disconnection below) but it will
report a refusal it did not need to see.

## Seeing live state, not just what was submitted

`job_manager ... status` **without** `--control` reads submitted and recorded
Job state and marks itself `canonical: false` — the viewer renders that as "the
manager was NOT read". That is honest, and it is not the same as observing what
is running. For the canonical read-only observation, pass the manager control
store, and add `--observe` for the durable exchange read:

```
python3 tools/job_manager.py --store /path/to/jobs.sqlite \
    --incarnation <incarnation> --authority-uuid <uuid> \
    status --control /path/to/control.sqlite \
    --observe tools.stage_execution:observing_factory \
    > status.json
```

`observing_factory` reads its deployment document from
`BATON_V12_STAGE_EXECUTION_CONFIG`. It is the **observation** factory — not
`tools.stage_execution:factory`, which is the serving one and would act.

`--observe` reconstructs the attempt's durable launch and exchange files and
therefore requires `--control`; the command refuses the combination rather than
silently downgrading it. Note the runtime axis in a status document is as fresh
as the serving loop that last advanced the store — `status` performs no runtime
refresh, because that would record what it saw, and a read that mutates the
control store is not a read.

## What it shows

- Every Job in the snapshot, with its phases and exact stage/work identities.
  Only admitted attempts expose their attempt, offer and episode identities.
- `duration`, computed **only from recorded source times** — the attributed
  provider invocation's own `started_at` and `ended_at`. It says `running Ns`
  only while no ending is recorded. See below.
- `activity` — the bytes this manager has **observed** of the worker's
  native session stream, and when it received them; `unknown` where it
  has observed nothing. See below.
- Held, failed and operator-action reasons, including which stages a blocked
  stage is waiting on, and — for a failed stage — the ending the **worker
  itself declared**, when the manager sealed one. See below.
- Frozen output artifacts with their sizes and manager-supplied locators, or
  an explicit `unavailable`.

## What it will not do, and why

**It performs no act.** No submit, claim, cancel, serve, reconcile or clean;
no serving factory is constructed. Refresh reads — that is the whole verb list.
An operator surface that could act is a control plane, and this one was asked
not to be. A test walks the module's identifiers (not its prose) to hold this.

**It has no second backend.** `job_manager/projection.py:status` is the read
path. There is no SQL, no projection and no observer here. A viewer with its
own reader would be a second answer to "what is running", and the two would
disagree on the day it mattered.

## Why a failed stage used to say only `cause unknown`

A stage reads `failed: stage ended exceptionally; cause unknown` when nothing
in the snapshot says what happened. That sentence used to cover two different,
*host-known* endings: a provider turn that hit its bound, and a candidate whose
own verification failed. Both were sealed in the frozen result and neither
reached a line.

The diagnostic producer now composes a **worker-declared axis** beside the
cause (`attempt_diagnostics.worker_declaration`), and both views read it:

```text
  implementation: exceptional; worker declared unable: the provider did not
    finish (provider timed out) at a 1h00m provider bound (job-default);
    verification not attempted
```

Three rules hold that line honest, and they are the reason it is a separate
axis rather than a cause:

- **A declaration is not a cessation.** It says what the worker answered and
  what this manager sealed of it. It never says a container stopped, who
  stopped it, or that anything did; `cause`, the explicit `unknown` and the
  absent-record list are unchanged beside it, and a manager cancellation or
  revocation keeps reporting itself.
- **A declaration is not an acceptance.** `verification ended 0` is the
  worker's own command reporting on itself — not a review, not a verdict and
  not a merge.
- **Only evidence that binds is read.** The typed members come from the
  worker's `result.json` *inside the frozen candidate tree*, read against the
  byte count and content digest this manager measured when it sealed the tree,
  and against an artifact identity that names this exact attempt. Missing,
  changed, foreign or unreadable evidence leaves the members `unknown` with a
  bounded reason — the sealed disposition beside them still answers. The
  worker's prose `recap` is never parsed, and no path, locator or provider
  message reaches a line: every rendered word is a closed vocabulary value, an
  integer in a declared range or a boolean.

Only a sealed `unable` disposition speaks here. `completed`, `plan-rejected`
and `cancelled` render exactly as they did.

`baton-v12-stack attempt diagnostics <status.json>` reports the same axis
member by member with its provenance, under the same positive allowlist as
every other axis.

**It invents nothing.** Every value comes from the snapshot or is spelled
`unknown`. The tempting thing for a viewer is to compute a plausible number
when a real one is missing — elapsed from the wall clock, activity from the
fact that polling returned — and each of those reports the *viewer's* behaviour
as if it were the *Job's*.

**Staleness is about the observation, not about the read.** A snapshot carries
two clocks: when this program received the bytes, and when the manager actually
looked. Re-reading an unchanged document does not make it fresher, and the view
goes `!! STALE` once the *observation* reaches 15 seconds. The shared status/monitor threshold is inclusive and independent of
refresh
interval. File publication age is checked as well as source observation age.

**Activity is the manager's observation, and its instant is the manager's
receipt time.** W61599 owns the trusted provider-safe source; this view reads
what the status document already carries at `runtime.activity` and adds no
reader of its own.

Three renderings and no fourth:

- nothing observed — no runtime, no activity member, or a recorded attempt with
  no count — is **`unknown`**. A known zero is displayed as `0 B`. Counts
  must name the stage current attempt; a foreign attempt is unknown.
- a **live** stage shows the count, and `observed Ns ago` beneath it.
- a **terminal** stage — `completed`, `changes-requested`, `exceptional` —
  shows the count, and `last at <instant>` beneath it, **never a relative age**.

The count sits in the fixed-width column and the timing goes on its own
continuation line, as `reason` already does:

```text
  implementation   completed        elapsed 0s       activity 1.40 MiB job-a/implementation
      activity last at 2026-09-15T13:22:04.117Z
```

That is a correction rather than a preference. With both on one line the
ordinary 100-column list cut the end of the timestamp **and the entire stage
id**, on ordinary valid counts, in the renderer the plain CLI uses — and the
stage id is the thing an operator opened the list to copy somewhere else.

**A count this view cannot hold is `unknown`.** Accepted counts are bounded by
the producer's own domain (`0 < n ≤ 2**53 - 1`) *before* any conversion, because
the conversion is what fails: a status document carrying `bytes_observed:
10**400` is valid JSON well inside the input bound, and formatting it raised
`OverflowError` past the last-good-snapshot handler. The trusted producer cannot
emit such a value; this is about what a consumer must survive.

That last distinction is the point rather than a detail. Owner ruling M174788
makes the instant the moment *this manager recorded an observation*, and an
update admitted while the operation was live may arrive after it completed. A
relative age beside `completed` invites reading a finished attempt as a running
one, and it gets worse with time: the apparent freshness improves as the clock
moves while nothing is running.

## Why a frozen duration does not say `running`

The worker records the provider **process's** own `ended_at` when that process
exits, and *then* runs its verification command. Between those two facts the
invocation duration has stopped moving while the stage is genuinely still
open — and every shared surface printed `running 15s`: a frozen figure under a
live word, getting more convincing as the clock moved.

The label follows the invocation and nothing else:

```text
  implementation                    running 30s      activity 1.40 MiB job-a/implementation
      provider timeout in 30s

  implementation                    provider ran 15s activity 1.40 MiB job-a/implementation
      provider invocation ended after 15s; this stage has not ended
      stage timeout in 1m00s
```

- an invocation with **no recorded ending** reads `running Ns`, and the figure
  moves with the manager's own observation clock.
- a **recorded ended** invocation reads `provider ran Ns`, past tense and
  naming the provider rather than the stage. Under a stage that has not ended
  it also carries one sentence saying exactly that, on its own continuation
  line so the fixed columns keep the stage id.
- timing that is absent, malformed, in the future, stale or attributed to
  another attempt reads `duration unknown`. A planned phase also has unknown
  duration; absence of execution evidence never means `not started`.

`provider ran Ns` is a claim about a **process**. It does not say the stage or
the Job ended, completed, succeeded or was accepted — the state, timeout,
reason and activity axes beside it report what they always did, and an ended
process stops limiting the stage, so the stage's own admitted deadline is what
remains. `just status`, the viewer list and the viewer detail print the same
words from the same interpretation (`tools/job_observation.py`), because a
surface that composed its own label is one that can disagree with the other
two on the day it matters.

**A count is not proof of useful work** (approver ruling M61707). Repeated noise
grows it, a long quiet model call leaves it unchanged, and nothing in this
program — refresh, refusal, ordering or selection — branches on it. The viewer
does not edit the provider.

**It does not hide its own age.** A snapshot is exactly as fresh as the moment
it was observed, and the view shows both the manager's `observed_at` and how
long ago this program read it. At 15 seconds it says `!! STALE`; a failed
read says `!! DISCONNECTED` and keeps the last good reading *under* the warning
rather than replacing it with an empty screen. `canonical: false` is reported
as "the manager was NOT read", because that is the difference between "nothing
is running" and "nobody looked".

## Bounds

| bound | value | why |
|---|---|---|
| snapshot input | 16 MiB | **refuses** rather than truncating — a dropped tail would silently omit Jobs, which is the failure this viewer exists to fix |
| locator read | 64 KiB | bounded, on explicit detail only, and **visibly** truncated; there is no idle log tail |
| poll | 1 s default, finite and > 0 | the loop sleeps between reads; a failed read does not become a hot retry, and a zero or non-finite interval is refused rather than spun on |
| stale | 15 seconds | shared with status, independent of polling, applied **inclusively** at 15 seconds |

These bound what this program holds and shows. They are not protocol limits and
change nothing about the manager's own input rules.

Drill-down selects an artifact **by identity out of the snapshot** — Job, stage
and `output_name` — and reads the locator the manager published there. There is
no path operand, `file:///...` is understood as a locator rather than as a
filename, a relative reference is never resolved against wherever the viewer
happens to be running, and only a regular file opened without following a link
is read. No raw transcripts are exposed.

A read that fails, or a document that is truncated, oversize or not a status
document at all, leaves the last good view on screen under a conspicuous
`!! DISCONNECTED` warning and retries on the ordinary tick. The nested shape is
validated before a document is allowed to replace a good one, so a
schema-tagged but malformed body cannot throw the view away and then fail to
render. In detail mode, "no readable observation yet" is reported as exactly
that — a Job genuinely missing from a *readable* snapshot still refuses. The command does
not exit because it caught its source mid-write.

## Measured cost

`cost-168118.py` / `cost-168118.json` in the Work dossier, 20 deterministic
Jobs, 1 s polling, 60 s idle, driving the **selected refresh adapter**
(`_source_from`, re-reading the status file each tick) through parse, staleness
and render:

- **0.025 CPU-seconds including children** over 60.0 s wall — **0.0409 % of one
  core** against a 1 % target
- child CPU 0.0 s; 60 refreshes, 0 failures; slowest single source read 0.4 ms
- 39129-byte input document; host `slryzen`, Linux 6.17.0, CPython 3.13.7

**What this does not measure:** periodic canonical status *production*. Writing
that document is `job_manager ... status`, a separate command with its own
cost, and calling this a whole-pipeline figure would be a claim the harness
cannot support. The earlier `cost-167908.json` remains in the dossier; the
numbers above are this run's, and the figures quoted in the first handoff
(0.023 / 0.039 %) did not match the file that was retained with them.

Refresh latency is held by a test rather than a stopwatch: a changed
observation is visible after exactly one tick, so at 1 s polling one interval
is the worst case for *noticing* — which is a statement about the loop, not a
measured wall-clock bound.

## Not in scope here

Rich telemetry (W39649) and labels (W29408) are separate v13 work. Managed
execution evidence is W161230. If an observation this viewer needs does not
exist, that is a finding for the provider's existing owner — not a reason to
grow a second backend here.

Status and monitor share `tools/job_observation.py` for outcomes, gates, failures,
reported operations, attempt-bound native-byte activity and freshness. Operation
state is reported evidence, not a current provider tool; exchange attempt binding
is explicitly unverified where the snapshot cannot establish it. No reader adds
collectors or interprets raw logs. JSON schemas and service-health checks remain
unchanged (W385263).

### Phase names

Every phase row leads with its workflow's own phase name. A Run created from a
template shows the display name its retained selection recorded for each stage
(a retry reads its lineage's original selection, never today's registry) — on
`design-code/2`: Design, Design review, Code implementation, Code review — so a
design revision reads "Design", never "implementation running". A MANUAL phase
keeps the distinct name its stage identity declares (`<name> · <role>`), and a
host phase its declared name marked `(host)`. A Run with no recorded template
phase name — admitted before templates named phases, or by plain submission —
keeps its role-derived label, marked `(role)` rather than
relabelled. The raw stage kind and stage id stay beside the name everywhere:
they are the persisted identities that commands such as `run start-phase
--phase <kind>` take. Retries and owner reruns keep the phase name while that
phase's attempt count moves independently.

### Planned phases and admitted attempts

Both `just status` and the monitor use the pure `tools/job_observation.py`
interpretation of `baton.v12.job-status/9`. Plan position and admission are
independent. Admission has three answers:

- **admitted**: an allocation bound by episode and assignment id to the row's
  attempt id; or, for the live episode, an `admit` receipt in `performed` or
  `adopted` state whose detail says `canonical_state: committed`; or a `claim`
  receipt whose result state is `claimed`.
- **not admitted**: a cancellation target for the exact stage, episode and
  attempt in state `retired-before-admission`.
- **unknown**: everything else. A row, its opening or ending, a stage state,
  a refused offer, a gate, and missing evidence prove neither admission nor
  non-admission.

Job 007: the stage's optional `claim` member is the canonical observation's
claim held by the live episode's own offer. A status reads the Job store and
the control store as separate snapshots, so a claim can be observed while the
Job snapshot does not yet carry the admit receipt. Restart adoption does
record committed receipts; the mismatch is transient. The viewer reports that
claim as evidence (`job_observation.claim_admits`) only when ALL hold: the
snapshot is canonical; exactly one episode row names the current episode and
attempt, and it is open (`ended_state` and `ended_at` present and null), so
contradictory or duplicate rows are ambiguous history and never evidence; and
the stage's `offer_id`, the claim's `offer_id` and that row's `offer_id` are
the same. It is a fact, not admission: the headline and the Run word do not
change. Detail then says `claimed by its own offer (Worker Manager); admit
receipt absent from this snapshot`. An UNKNOWN index row says why with the
explanation first and the phase after it, so truncation keeps the explanation:
`claimed by own offer, admit receipt absent · <phase>` or `admission evidence
missing · <phase>` for a non-terminal phase reported past admission without an
admission fact; otherwise the headline reason.

### One Run word (07F)

A Run's word has ONE derivation, `job_observation.run_word`, from ONE input
set (the read document, the Run and its acting Job row), and every reader takes
it from there unchanged: the TUI and viewer rows, `stack status`, `status
--json` (`run_word` and `run_reason` on each Job row, for every row with a Run)
the installed `job status J` (`runs[].headline`, with its waits and tiers from
the same document) and `job cancel` (`run.word`, `run.reason`, beside the
`cancellation` and `control` reports taken from that same read). They all read
through ONE status read, `job_status.read`: `status` and `status --json`, the
publisher behind the TUI and the viewer, `job status J` and `job cancel`; no
other module calls `read_status` or composes the stores and the exchange
observer (`tests.manager.test_source_boundary.OneStatusReader`). A scoped read
(`job status J`, `job cancel`) uses the whole read's own loaders, filtered by Run
identity (`baton_v12.run_scope`). Only a record that BELONGS to a Run is
filtered: a row by its own `*_id` columns, a journalled act by its subject (a
top-level operand or result member); one that belongs to another Run and not
to J is left out. A deployment-wide record (the workspace group's
configuration, provider-context profiles, account pauses, worker locks) always
comes along, even when it lists another Run's live work inside it. So
it stays fast and no other Job's records can change it. First match wins, per
Run:

1. terminal or decision: the Run's final disposition, FAILED, CORRECTING, a
   closed prerequisite (BLOCKED), DECISION, ANSWER RECORDED, CANCELLED,
   CANCELLATION REQUESTED. Failure comes first (DESIGN's failure-first rule):
   a retained FAILED stays FAILED beside a pending recovery decision, which its
   detail names. Otherwise a recovery decision of this Run is DECISION whatever
   its other phases do: a pending or held `kind=recovery` owner decision, or
   one only its Job row records (an unreadable ending record, an answered
   ending pending after runtime loss, a failed credential initialization, a
   review uncertainty item of THIS Run, never a predecessor's). Any other
   phase action while another phase of the Run is admitted or running keeps
   the Run moving; the action stays in its detail.
2. confirmed running: IN PROGRESS. Positive runtime evidence of the current
   attempt is running even when its admission evidence is missing.
3. hold: WAITING, an attempt held by a paused account or a changed account
   mapping, whatever its stage state (a claimed stage too).
4. admission: ADMITTED, including a queued phase on a committed capacity
   reservation before its offer receipt (not a released or recovery-required
   allocation).
5. HOST, design approval, budget, a frozen review or an exited agent with a
   recorded refusal (BLOCKED), an exited agent with none (HANDOFF), a capacity
   wait (WAITING), AWAITING ASSIGNMENT; then QUEUED.
6. UNKNOWN, always with a reason by phase: a running word without running
   evidence, or `reported <state>; admission evidence missing` for a phase in
   an execution state without an admission fact.

`status --json` uses the same vocabulary as the TUI (no separate
CODING/REVIEW/WORKING, STOPPING, READY or UNCERTAIN words). No surface puts
another word in place of the Run's: an open Job whose Run was cancelled shows
`PARKED · CANCELLED` (with the resume hint on a `Job: PARKED; ...` line), and
an owner-closed Run shows `CLOSED · <its word>`. An old observation keeps its
word; the STALE banner and `evidence_state` say its age. Nothing is stored
between reads.

Only admitted rows are called attempts. Detail shows other reserved rows as
“reserved identity — admission unknown”. Earlier admitted attempts retain their
allocation, ending and exactly bound cancellation evidence; other facts are
unknown. The list counts admitted attempts. Runtime summaries count admitted
attempts in nonterminal phases, separately from recorded runtimes.

Every admitted attempt of a phase also carries its own recorded cause lines
(W102482): detail and the TUI show, per attempt, only evidence the document
already retains and binds to that exact attempt, each line naming its source —
the recorded worker fault detail, the worker-declared ending with its
verification exit status (`worker declaration:`; the worker's own verification
command and a failing test ID are reported only when recorded, and this
producer records neither), the live attempt's exchange-terminal fault or
adapter refusal code (`exchange terminal:`), the terminal a settlement removal
retained (`settlement removal retained:`), and recorded private-verifier
operations with their command and exit status (`private verifier`). An attempt
none of them explains reads `no specific diagnostic recorded`. No log is
parsed and no cause is inferred; the live attempt answers only on an
exceptional phase, because a declaration explains nothing on a successful or
unrelated stage. A non-current attempt's diagnostic and removal are read from
the stage's optional `attempt_cause_history` member, where the producer
retains them beside that attempt's own runtime identity; the current
attempt's keep travelling in `attempt_diagnostics` and `removal`, and a
recorded fault is held against its own attempt's runtime, never against the
runtime the stage currently reports.

Every fact must name or be published under its exact attempt. Allocations match
both episode and assignment id; receipts match the live episode; cancellation
targets match stage, episode and attempt id; diagnostics and activity match
attempt id. Provider invocation evidence additionally passes the existing scope,
operation, command digest, sequence and chronology checks. Earlier-attempt stops
never label a later attempt.

**Command accepted (reported)** means the exchange receipt records acceptance,
with its instant. **Execution started** and **provider started** require a valid
attributable provider invocation record. Runtime identity, reported operation
states, activity and **result recorded** do not prove start or that a model ran.
Non-provider phases have no attributable execution-start fact in this snapshot;
their duration is unknown. No provider wording is shown without an invocation.
Valid invocation durations remain `running Ns` or `provider ran Ns`.

The position words are **planned**, **ready**, **admitted**, **in progress**,
**waiting for an answer**, **answered — held**, **changes requested**, and
**done**. Execution states without admission read **unknown (reported state:
state)**. **in progress** additionally requires positive running evidence for
the current attempt: its runtime axis observed alive (`running`,
`cancel-requested`, `stopping`). An observed agent exit (`quiescent`,
`destroyed`, `absent`) — status zero, nonzero or a signal — reads
**agent exited**, and a stale running/answering phase state cannot override it; the
reason carries `agent exit observed; …` with the recorded outstanding refusal
of the owed act when one is published. `not-started`, `start-requested`,
`uncertain` and a missing observation are neither progress nor an exit: the
row reads **not confirmed running** and the reason `agent not confirmed
running; runtime <axis>` (W306793). At the Job level, PROGRESS is shown only
while some current attempt is confirmed running. With none, an observed exit
and no recorded refusal is **HANDOFF** while Baton records the phase's end,
however long: a HANDOFF that stays is itself the alarm, and no timer changes
the word. Its sentence is `<phase name>: agent exited N min ago; recording its
hand-in`, N measured from the exit as first observed (the live allocation's
`exited_since`, kept across the runtime's destruction) to the snapshot's
`observed_at`; when that instant is not known, `N min ago` is left out. A
recorded refusal is BLOCKED naming it. The sentence is shown below the headline
and leads the row's sub-row; an unconfirmed
runtime reads UNKNOWN with that phase's sentence, and exit zero alone never
marks a Job DONE. **Failed** denotes an exceptional ending; **stopping (state)** denotes
a stop request or order with cessation unconfirmed; **stopped** requires recorded
cessation; **cancelled before start** requires the exact attempt's
`fenced-unstarted` target. Cancellation of the Job remains a separate line.

Job headlines summarize the same observation in status, monitor list and monitor
detail. A failed phase takes precedence over an owner decision. An owner hold
shows its reason immediately below the headline. Next in order are CANCELLATION
REQUESTED, IN PROGRESS, ADMITTED, then QUEUED. ADMITTED means admission
is confirmed and no phase has progressed to active execution. A cancellation
request alone does not establish cessation. BLOCKED includes a chain of closed
gates when an external dependency holds up all remaining work. After ADMITTED,
a review whose attempt froze its result without a usable report makes the Job
BLOCKED, with that review's `Review held: …` sentence below the headline, and
the phase row reads `held`. That hold outlasts its runtime: once the attempt
stops, the row reads `stopped` and the Job stays BLOCKED with the same sentence.
A review still answering with no frozen result is
in progress while its runtime is confirmed running, because its verification
may still be running.
Phase rows still show the stopped attempt, active worker or named dependency.
A closed gate on an unidentified dependency leaves the Job headline unknown.
An attempt removed by `settlement-remove` reads `stopped` and is never dispatched
again (W386766, DESIGN REC-10). Its reason line says what the product recorded:
`Stopped — <fault> after <operations> (no manifest). Runtime removed by
settlement: "<reason>".` when the exchange's ending was retained before the
removal, or `Stopped — runtime removed by settlement. Original ending unknown.`
for a removal that predates that retention. These two are shown only once the
attempt's runtime record confirms the removal (`destroyed`, cleanup settled). A
removal that is only declared keeps the attempt's ordinary row and reason and adds
`settlement removal declared, not confirmed: runtime <state>, cleanup <state>`.
A retained failure keeps the Job FAILED, whatever the cancellation target history,
with `Cancellation also recorded: …` on the line below; an unknown ending whose
Job cancellation completed reads CANCELLED.
When every phase of an ordinary Job is complete, the headline depends on the
review verdict (W385263, M386422):
- **ALL PHASES COMPLETE** is shown when completion is all that is established.
- **INTEGRATE** (formerly READY FOR INTEGRATION) is shown when the review stage's published
  `review_verdict` is the accepted verdict bound to this Job's own review
  attempt. Its candidate must also be the line's retained, importable
  (integration-eligible) checkpoint. An accepted verdict whose candidate is not
  importable reads `ALL PHASES COMPLETE · REVIEW ACCEPTED`.
- **DONE** is shown only after the owner records the existing target commit.
- **NOT INTEGRATED** is shown after the owner records the final decision not to
  integrate the accepted candidate (W386746). Its line names the candidate, its
  checkpoint and the owner's reason. The review verdict and every phase row stay
  as they were. A Job has at most one of DONE and NOT INTEGRATED.

The verdict is read once, by `job_manager.review_verdicts.matching`. It is
published on the review stage as `review_verdict`: `null` when the store was
read and no verdict matches, and absent when no control store was read. A
missing verdict, or a verdict for another attempt or checkpoint, never reads as
accepted.

To record that the accepted candidate will not be integrated (final for the Job;
an identical retry returns the same receipt, a different decision is refused
naming the existing one):

```sh
baton-v12-stack job decline-integration <J> --run <job_id> --instance <instance.json> \
    --candidate <accepted head commit> --reason "<the owner's reason>"
```

To record the target commit, after integrating the accepted candidate:

```sh
baton-v12-stack job record-integration <J> --run <job_id> --instance <instance.json> \
    --candidate <accepted head commit> --commit <target commit> --repository <target repository>
```

This works with every service stopped:
- **Checks before anything is written.** The Job must be ordinary and every
  phase complete. Its accepted candidate must be retained and importable, and
  `--candidate` must be that candidate's head. `--commit` must exist in
  `--repository` with the same tree; this first form records exact-tree
  integrations only.
- **The receipt.** It is persisted in the Job store, and an identical retry
  prints it unchanged. A different commit or candidate for the same Job is
  refused. The status document carries the receipt as the Job's `integration`
  member. Status, monitor and TUI then read DONE, with the phases and the
  verdict still shown.

MANUAL Jobs close only through `close-job`, as before.

A review held because its worker had no usable report shows one of
`Review held: review report missing`, `Review held: review report empty`,
`Review held: review report malformed`, or `Review held: no usable report` on
its phase row in status, list and detail. The held conclusion carries the same
reason. These words come only from the current attempt's sealed, re-measured
review log; qualifying older logs use the last sentence. Missing or changed
retained evidence is unknown and supplies no sentence. Attribution holds appear
first when both facts are evidenced, and stale snapshots keep their stale marker.
This diagnostic does not change the Job headline or authorize further execution.

## The read-only TUI (W386308)

`tui` uses the same interpretation and words as `monitor`, kept on screen and
navigable. The instance command queries the durable read API on each refresh.
The standalone `--status` form reads an explicitly named export. Both are
read-only, and quitting leaves every Job as it was.

```sh
"$DEST/distro/baton-v12-stack" tui --instance "$DEST/instance.json"
python3 -m tools.job_tui --status "$DEST/state/status.json"      # the same program over a named document
```

- **Header** (every page, two rows): row 1 is the tabs `[J Jobs][W Workers][? Help]`
  on the left (each tab's key first, bold and underlined; `J`, `W` and `?` open
  them from any page, and `Tab`/`Shift-Tab` cycle them) and, right-justified, the host's load and memory and the
  `--version` line; row 2, right-justified, is the page's own words (the
  counts, a Job's name and headline) and the instance's team and project. A
  narrow terminal drops the host first, then shortens the version; on row 2 the
  team and project go before the counts shorten. When the Job list lacks just
  one row for its rows, the rule under the column titles gives way; a Run's
  Details lacking room give up its summary, then its reason, before its Phases
  list or pane. More head lines than that (admission, workers, roles) can still fill a 60x8
  screen.
- **List**: one row per Job in the snapshot's own order, with its recorded
  display name and headline. Duplicate names are shown as supplied, without ID
  suffixes. Older records without a usable name show their Job ID. Long names
  are clipped to leave room for the status. A reason appears beneath the row
  when there is one. The header counts Jobs and how many
  need a decision.
- **Work ID first**: a row whose Work carries a compact operator-facing Work ID
  (assigned at capture, e.g. `W1846`) leads with it -- on a backlog Work row by
  itself, and on a Job row ahead of the three-character Job UUID prefix, which
  stays the secondary execution reference. The ID is display and selection
  syntax for CLI commands (`job status W1846`); selection inside the TUI
  still keys on full identities. Works from a snapshot an earlier producer
  published have no compact ID and render as before.
- **Detail**: the selected Job's headline, reason and summary, then two tabs,
  `[1 Phases]` and `[2 Messages N/M]` (see *Details tabs and panes* below). The
  Job's information (full Job ID for CLI commands, project, progress, labels)
  is the Phases list's first row. The detail shows a phase's name before its
  role when it has one.
- **Keys**: `↑`/`k` and `↓`/`j` move; `PgUp`, `PgDn`, `Home`, `End` jump;
  `Enter` opens the selected Job (`m` opens it on its Messages tab); `Esc` goes
  back; `r` reads the snapshot now;
  `q` or `Ctrl-C` quits. In the index, `/` edits a search and Enter commits it.
  With a nonempty committed search, `n`/`p` navigate matching visible rows with
  wraparound. Without one, `n` leaves selection in place; while editing, it is text.
- **Selection** is the Job's or phase's identity and survives refresh. One that
  is no longer in the snapshot is shown as `… — not in the current snapshot`
  until you move.
- **Freshness**: `!! STALE` when the observation is at least 15 seconds old,
  `!! DISCONNECTED` with the cause when a read fails (the last good content
  stays), and `not read yet` before the first good read.
- It refuses, with exit 2, when standard input or output is not a terminal;
  `monitor` is the plain-text view. `--interval` sets the seconds between
  reads (default 5).

Ordinary creation records `display_name` in its durable creation receipt. The
status projection reads that receipt in the same snapshot as the Job rows and
publishes the optional `display_name` member. The TUI reads that member only;
names never select Jobs, and no name backfill or store write occurs on refresh.

### Details tabs and panes (09R)

A Job's Details have two tabs; `1` and `2` open them, `Tab`/`Shift-Tab` cycle
them, and the bottom key line starts with them (`1 phases  2 messages | J jobs
W workers  ? help |`), so a narrow screen keeps the tab keys.

- **1 Phases** is two panes stacked full width. The top is a compact list, one
  row per attempt of each phase in the order they opened: `#`, phase, worker,
  started, took, status and outcome
  (`REJECT · 5 findings`, `proposal · 14 files`, `handoff` for a yielded
  attempt); only explicitly marked findings are counted, so `Accepted. No
  findings.` counts none. Worker, started and took come only from that exact
  attempt's own evidence: the worker its provider-session record names, the
  start of its attributed provider invocation (only the phase's current attempt
  carries one) and its measured provider time (or that invocation's time); `—`
  where the evidence is absent, never an episode's, offer's or acceptance's
  time and never the phase's current worker. Its first row is the Job's information. The bottom is
  the selected row in full: its head line and, for the phase's current attempt
  only, what it owes the owner, then **Asked** (the Job's brief; for a later
  producer round, the corrections the previous review requested; for a review,
  the producer result it judges with its attached file names) and **Result**
  (the report or verdict, each marked finding numbered as a block of its own,
  each attached file). `↑↓`/`j k` move the list and show the row below; `Enter`
  gives the bottom pane the keys (its rule turns to `=`); `Esc` returns to the
  list. `d` shows the selected phase's diagnostics instead. Only the selected
  row is laid out, and every phase summary, list row, phase pane, mail body and
  message is formatted once per content (an id and a content digest) and width,
  so a later frame or an unchanged refresh formats nothing again.
- **2 Messages N/M** is the Job's whole conversation in time order: owner and
  worker posts, mail, guidance inherited from the Run this one replaced
  (`inherited from an earlier Run`), and the Run's main thread, each whole. Tags
  come only from recorded evidence: `during 2 · review` when the message was
  recorded inside that attempt's execution (from its attributed provider
  invocation's start to that invocation's end or, without one, the attempt's
  terminal record; only an attempt with no terminal record is still running),
  `delivered to 3` when that attempt's launch delivery carried it (mail), else
  `between phases`. Mail
  addresses the Job, not a phase. `N` counts the new mail (incoming mail no
  reply of ours answers yet; `job_tui.new_mail`, the count the Jobs list's MAIL
  column is to reuse) and `M` every message; the label blinks while `N` is
  above zero. It opens at the newest message and follows new ones until you
  move. Only the messages in the window are laid out.
- **A focused pane** (a phase after `Enter`, Messages, a Job without a Run) takes
  vim's keys: `j`/`k`, `Ctrl-d`/`Ctrl-u` half a page, `Ctrl-f`/`Ctrl-b` a page,
  `gg`/`G` top and end, `]`/`[` the next and previous section (finding, file or
  message); `/` searches, `n`/`N` go to the next and previous match from the
  last match (moving the view starts again from the view), every match is
  highlighted, and a search that goes round an end says `search hit BOTTOM,
  continuing at TOP` (or `Pattern not found: x`). `?` is Help on every page,
  focused panes included; there is no `?` backward search (`/` then `N`). On
  lists `n`, `g` and `G` keep their list meanings. Every footer shows `J`, `W`
  and `?`, also after a committed search; a notice (a search wrap, `Pattern not
  found`) sits above the key line, never in its place, and its row is kept
  before the pane is placed, so the match stays shown. `n`/`N` go on from the
  last match only until any other key acts or the pane's content changes; then
  they start from the view.
- `i` (the Run's main inbox) works on both tabs; `d` (diagnostics) works on the
  Phases tab, and on Messages says to press `1`. The Phases and Messages tabs
  read only what Details already read: the snapshot, the recorded rounds, the
  Run's main thread and the Job's posts (`Authority.work_discussion`) with the
  attempts' launch deliveries; nothing is stored. A source that cannot read posts or
  the thread says so on the Messages tab and shows the rest.

### Command mode and the workers page (03T)

`:` opens a vi-style command line on the bottom row (Enter commits, Esc
cancels, Backspace edits). `:workers` opens the workers page and `:jobs`
returns to the Job list. The command line works on every screen and changes
nothing about Job list semantics or selection.

Command help (067). `:help` opens the help page: every command with its
one-line purpose, then the single-key bindings of the screen `:help` was
opened from and the keys every screen answers. `:help <command>` shows that
command's usage, what it does and examples. `↑↓`, `PgUp`/`PgDn` and
`Home`/`End` scroll the page; `Esc` returns to the screen it was opened from,
with its selection as it was. On the command line `Tab` completes a command
name (and the command name after `:help`) and shows its purpose, or names the
candidates, on the row above. No answer is a dead end:

- an unknown command answers `unknown command :x — :help lists every command`;
- `:help <unknown>` answers `no help for :x — closest: :… — :help lists every
  command`, naming the nearest commands;
- an operand a command does not take answers `usage: :jobs — :help jobs
  explains it`.

These answers stay on the bottom row until the next key. They are laid out by
display cells; when one does not fit, the echoed word is shortened with `…`,
never the closest commands or the `:help` pointer. The command line, its
answers and the help page work in every state: while the first snapshot loads,
after a failed first read and when the selected project has disappeared.

Below the supported minimum of 60 columns by 8 rows they are still painted, as
far as the terminal has room (columns x rows):

- an answer that does not fit even with its echo shortened shows the pointer
  alone. `:help lists every command` is whole at 25 or more columns on any
  height, and wrapped but whole at 15-24 columns from 3 rows, 11-14 columns
  from 4 rows and 9-10 columns from 5 rows. On anything smaller it is
  incomplete: 20x2 shows only `:help lists every` of it. An answer to `Tab` shares
  the screen with the line being typed, so at 25 or more columns it needs 2
  rows; on 1 row only the typed line shows;
- the help page drops its two-row header and freshness line below 8 rows and scrolls
  its lines above the key bar, so every line is reachable from 2 rows. On 1
  row (30x1, for example) it shows only its key bar, cut to the width. Below 8
  columns some of its lines are cut.

Enlarging the terminal shows the whole answer or page again without retyping.

The help page says what each key does on the screen it was opened from:
`p` goes to the previous hit only on the Job list with a committed search, and
everywhere else shows the next project, as `P` does.

Every command lives
in one registry in `tools/job_tui.py` (`COMMANDS`: name, purpose, usage, help
text, examples and its dispatch), which the dispatcher, both help pages and
completion read; an entry without its help is refused when the module loads,
so a command cannot exist without help. The key tables the page lists are
`BINDINGS` (per screen) and `EVERYWHERE`. The `?` key opens the same help page
(the Help tab); its last section is the row and cell legend. Every command is navigation only: the TUI stays
read-only, and the bottom bars still carry keys only.

The workers page is read-only and reads the same published status snapshot as
the list; it opens no store and performs no act. It shows, per published
worker: its id; its role (**implementer**, **reviewer**, **design** — a worker
whose eligibility is design alone — or **publication**), read from the
published pool facts; the provider the pool document names for it (when one is
named) and its profile and participant; its state (**busy**, **idle**,
**held**, **unavailable**, with **draining** marked beside a closed worker) —
exactly the classification the compact header counts; its bound Job (the
Work's compact display ID, labelled Job, beside the Run UUID, labelled Run, and
the stage kind) — for an idle worker still holding an outstanding binding the
same Job display ID and Run are joined from the snapshot's Work and Run data,
with the bound role; and the time in its current state. Below the worker line
the header carries a separate per-role line (e.g. `Roles: implementers 3/6
busy · reviewers 1/6 busy`) over the same classification, so the counts are
not clipped at ordinary widths; snapshots an earlier producer published carry
no pool facts and render without it, exactly as before.

Time in state is measured only from the recorded instant the worker entered
its displayed state, never from the wall clock: a busy worker from its
live allocation's `running_since` (the observation row that began the current
running stretch; time held before it never counts as busy); a held worker
whose attempt never started from its allocation's `reserved_at` (the
reservation is when it became held), and one whose attempt ran and stopped
from the allocation's `execution_runtime_since` (when it stopped) — without that
row it reads `held · since reservation`; an idle worker from its
`last_released_at` (falling back to its pool generation's `activated_at`).
A state with no recorded instant — busy without `running_since`, or
unavailable — reads `an unknown time`.

Every displayed field travels in the published status document: each entry of
`admission_control.workers` carries `pool` (its latest pool-generation row —
`generation`, `lane`, `participant`, `profile_name`, `profile_digest`,
`eligible_kinds`, `activated_at` — plus the optional `provider` the
generation's own pool document names) and `last_released_at` (the worker's
last recorded allocation release, or null), beside the existing allocations,
bindings, closure and safety members. Each live allocation there carries
`execution_runtime_since` and `running_since`, computed only by the status
read (`attempts.execution_entry_instants`) from the newest 64 `observations`
rows of that attempt through the `(runtime_attempt_id, manager_seq)` index, so
its cost stays flat as history grows and the manager's tick path is untouched;
null when no row in that window records the transition. Viewers never reach
back into a store for them.

### Main conversation

Every Job has an implicit `main` conversation. `manager thread --instance
/path/to/instance.json --job JOB` reads it without starting services. Use `thread
note --body TEXT --request-id ID` to append a note, or `thread answer --request
REQUEST --phase PHASE --checkpoint CHECKPOINT --body TEXT` to answer one open
owner question (with the same instance and Job options). Notes do not schedule
work. Answers remain recorded awaiting delivery until the manager resumes the
same Job. These commands share `job_manager.main_thread` with library clients.

Each attempt may show an inbox sequence: delivery only, with comprehension and action unknown. This is the last fetched sequence claimed by the worker and validated against manager publications, not a scheduling signal. An absent member means no fetch evidence is recorded.

### Design approval

Jobs created with `baton.v12.job-template.design-code/1` show **Awaiting design
approval** after independent design acceptance, with the reviewed revision and
approval epoch. **Design approved** means the receipt is committed and the code
continuation is pending; it does not mean a runtime has launched. A pre-launch
replacement or withdrawal on a bound ruling chain returns the headline to
**Awaiting design approval**. Status and TUI share this interpretation.

The JSON `design_approval` member retains the approval receipt, current epoch,
recorded invalidation message IDs, opened episode identities and launch
authorization. The receipt's design verdict remains separate from the current
code stage's `review_verdict`. Write the approval document with `run approval R`
and approve exactly it with `run approve R --document FILE` (see QUICKSTART).
An exact historical retry returns its receipt without changing this status.

To withdraw a standing ruling through the owner CLI:

```sh
baton-v12-stack run thread withdraw JOB_UUID --instance /absolute/instance/instance.json \
  --request-id stable-withdrawal-id --supersedes RULING_MESSAGE_ID
```

Each replacement/withdrawal event has its own stable operation identity. Retrying
it across restart does not advance the epoch again. In A0 → B1 → A2, restoring
A0's text at A2 still requires fresh approval at epoch 2. A same-text ruling that
replaces nothing is unrelated and does not invalidate the approval.


### Project display and filtering

`status`, `monitor` and `tui` accept mutually exclusive `--project UUID`,
`--unassigned` and `--all-projects` (the default). The standalone `job_viewer`
and `job_tui` accept the same options. In the TUI, `p` cycles All projects,
Unassigned and the known project UUIDs; the active filter is displayed above
the rows. Changing filters clears an excluded selection. Refresh preserves the
selected Job UUID even when names duplicate or rows reorder.

Rows show Job name, project, team and the existing status headline. Detail
headings include Job name and project; plain-text details and JSON retain full
identities and binding provenance. Missing legacy names appear as Unnamed with
their Job ID. Confirmed unbound records appear as Unassigned. Older snapshots
without binding information show Binding unavailable and do not match Unassigned.

Installed reads consult the catalog read-only, including registered projects
with no Jobs. A known empty project produces an empty result; an unknown UUID
refuses. If the catalog cannot be read, retained admission identities remain
filterable and lookup failure is explicit. Without a catalog, an unseen UUID
cannot be classified as empty. Low-level `job_manager status` accepts
`--authority-store PATH` for this optional catalog read. No viewing operation
creates, migrates, repairs or reassigns a binding.

### Large TUI snapshots

The installed TUI accepts complete snapshots up to 16 MiB by default. To select
another finite reader budget, use:

```sh
baton-v12-stack tui --instance /path/to/instance.json --max-snapshot-bytes 33554432
```

`--max-snapshot-bytes` accepts an integer from 1 through 1,073,741,824. It applies
to both normal instance reads and exported-file replay, before JSON parsing.
File replay reads at most the limit plus one detection byte. The instance API
still produces its complete serialized observation before the reader checks it;
this option is not a bound on producer memory or total Python heap usage.
Decoded objects and prepared views require additional memory. Choose a budget
appropriate to the machine; it is never an unlimited-read switch.

No Job or Work is discarded to fit the budget. Existing archive/project filters
operate on the complete accepted snapshot; identities, detail and refresh retain
their normal behavior. Oversize, malformed, unavailable or failed display reads
remain explicit. A failed refresh keeps the previous complete view and its
observation time, marked DISCONNECTED; a later successful read recovers normally.
The option changes only this invocation's reader budget, not stored data or any
instance configuration. The plain viewer and worker-visibility reader share the
16 MiB default; their commands do not expose the TUI override.

Job detail also shows retained credential-free verifier observations, attributed
by producer attempt, verifier attempt and operation. Setup refusal before command
launch, command exit and recorded timeout are distinct. Approved argv/cwd and a
bounded, quoted stdout/stderr excerpt accompany retained local locators. The
normal artifact selection/open operation can read these streams after container
cleanup. Provider and credential-bearing worker logs are not diagnostic inputs.
Historical verifier operations remain separately labelled; missing records,
missing or changed files, storage truncation and excerpt truncation are explicit.
Older executions without stream-locator receipts report evidence unavailable;
viewing them neither reruns verification nor reconstructs facts from log text.


TUI Job headline typography is uppercase on both index and detail screens.
It displays IN PROGRESS as PROGRESS, including MANUAL and ARCHIVED compounds,
and uses DESIGN APPROVED and AWAITING DESIGN APPROVAL. This formatting does
not change shared headline identities, label filter keys, stored lifecycle
states, Job titles or explanatory text.
