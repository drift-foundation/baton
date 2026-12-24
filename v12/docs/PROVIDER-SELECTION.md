# Explicit provider selection and retained homes

Every worker but the deterministic publication worker selects a provider. It
names no model or reasoning level (owner rulings 2026-12-20/21, Job 084,
superseding Job 06D's worker flags): the instance's tier map names the
`model@level` and reported identity each assignment runs. A selected worker is single-worker
deployment `/7`, with a shared `baton.worker-tool-policy/2`, provider adapter
`/2`, runtime profile `/2` and worker launch payload `/6` inside the existing
exchange wrapper. Existing deployment `/4`–`/6`, launch and policy `/1`
documents still read, and such a worker is NOT READY in `pool check`.
Publication workers remain provider-free.

Composition requires the provider and the CLI build: `pool compose-worker`
accepts `--provider` and the existing `--cli-build`, and refuses
`--requested-model`, `--reasoning-level` and `--reported-identity` (as `pool
add-worker` refuses `--model`, `--reasoning-level` and `--reported-identity`),
naming `pool models` and `pool set-tier`. There is no model or level default
or fallback: an assignment's selection takes them from the tier map.

The provider policy package is shared by the manager and worker image. Its
closed realization table binds the argv, environment, credential location and
mode, home mount, managed entries and participation sources to the adapter
digest. Changing a selector changes the worker profile identity; it does not
change the shared Job tool policy. Admission still enforces that Job identity.
A pool's separation class is derived from its selected providers and selectors.

### Reasoning level

Every assignment runs a model at a reasoning level, both from the instance's
tier map (`pool set-tier PROVIDER TIER MODEL@LEVEL --reported-identity ID`;
DESIGN SCH-3c, owner rulings 2026-12-20/21, Job 084). There is no default. The
assignment's selection carries the level as `reasoning_level`, and Baton passes it verbatim on every
fresh and resumed turn, after the model argument and before any service tier:
Codex `-c 'model_reasoning_effort="<level>"'`, Claude `--effort <level>`.
Baton does not check the level against its model catalog: the provider CLI is
the authority, and a level the CLI refuses fails the start with the CLI's own
refusal. Status, the TUI and the commit trailers (`Model`, `Model-Level`)
record exactly the model and level passed (`model@level`), and the cost tier
follows that pair. Like the service tier, the level changes the runtime
profile and adapter digests, and requested is not observed: no build
evidences the level a provider served. The retained help of the newest builds
evidences the spelling: Claude Code 2.1.351 lists `--effort <level>` with
`low, medium, high, xhigh, max`; Codex 0.178.0 names `-c
model_reasoning_effort` but marks `-c` "Deprecated. Override a legacy
configuration key." and has no dedicated `exec` flag to use instead. The
catalog bundled in Codex 0.178.0 lists `low`, `medium`, `high`, `xhigh`, `max`
and `ultra` for gpt-6.3-astra and gpt-6-astra, each with default `low`, and
one more level, `persistent`, for gpt-6.3-astra only (retained projection
`python/tests/manager/fixtures/codex-0.178.0/bundled-models.projection.json`);
Baton passes any of them, and no release tier places `persistent`.

A worker names no model and no level: the tier map (`pool set-tier`) names the
model@level each assignment runs, and `pool check` prints it. A model or level
a worker recorded under an earlier release is read only while no tier map is
set; nothing is stopped or rewritten.

### Optional service tier

A selection may carry one optional member, `service_tier`, beside the model.
`pool compose-worker --service-tier <tier>` sets it. It is accepted only where
the closed table `provider_policy.SERVICE_TIERS` names it for that provider and
exact CLI build; today that is `fast` for Codex 0.169.0, 0.174.0 and 0.178.0, which adds exactly
`-c 'service_tier="fast"'` after the model argument and before the prompt.
Any other value, provider or build refuses. Nothing selects a tier
automatically, and no tier is a fallback for another.

Unset is spelled by omitting the member. A selection without it produces the
same selection, runtime profile, adapter and argv bytes as before, so every
existing digest is unchanged. A selected tier is part of the selection, appears
in the runtime profile and in the adapter's `argv_policy`, and therefore
changes the profile and adapter digests: it is a different execution identity.
The worker takes the tier only from its validated selection, and its argv is
compared with the manager's as for the model.

Requested is not observed. Attribution records `service_tier.requested` from
the selection and `service_tier.observed` as absent, with outcome `missing`;
no build has a declared source for the tier a provider actually served, and
argv, configuration echoes and the selection itself are never read as one.
The tier adds no hold cause. The retained 0.169.0 `exec` help evidences
`-c <key=value>` with a TOML value. It does not evidence that this build
recognizes `service_tier`, or how the key combines with
`--ignore-user-config`; both stay qualification observations. Codex 0.178.0's
help does not name the key either, and its bundled model catalog calls this
tier `priority` (display name `Fast`). The production
realization supports explicit selection but does not select fast mode.

### The assignment's selection (Job 084B3)

What an attempt runs travels in its assignment context: the read-only
`handoff.json` the host publishes beside `task.json` on every attempt of a
template stage, composed before launch and journalled under the attempt, so a
restart or replay reads the same bytes. Its `stage` member names the stage
(`key`, `name`, `role`, `kind`, frozen `instructions`), the outputs it writes
(`produces`), the selection it runs (`tier`, `provider`, `model`, `level`,
`reported_identity`) and, for a producer, whether its checkpoint is
`intermediate` or `delivering`. The task, the input manifest and the Job input
identity are the Job's and are the same for every assignment of the Run.

Host and adapter check that member against one shared contract
(`provider_policy.assignment`). Every stage lists the outputs it writes: those
of the input manifest the attempt is served (the Run's one output
declaration, with the Job's candidate cap) that its kind writes.
One rule (`provider_policy.attribution.assigned`) applies the stage's model,
level and reported identity to the worker's validated delivery and recomposes
the whole delivery (command policy, runtime profile, a content-derived profile
name and both digests), so the
argv check, launch and attribution read one consistent document; a stage naming
another provider than the worker's is refused. The adapter's argv and its
attribution record, the host's recorded selection
(`model_attribution.selection_of`) and the commit trailers all read that one
selection, and attribution is judged against the reported identity it names.
The adapter branches on the stage's `kind` (never a role word), writes the
outputs `produces` lists, tells the provider the stage after the Job's task
(not on a context-served restore, whose prompt is the manager's bound
composition), and for an `intermediate` checkpoint skips its own verification
and returns the candidate with verification `not-run`, reason `intermediate
checkpoint`, even under a managed verification gate; its prompt says a later
stage continues from its changes. A report operation is recognised by its task
schema, never by a role word. Until the tier map is read per assignment (Job 084T) the selection
is the worker's own and `tier` is the stage's own; the release catalog's tier
placements are not read.

## Attribution

Before a selected provider turn, the adapter probes that program's `--version`
with disconnected stdin, a five-second bound and bounded anonymous-pipe
capture. The probe is not reported as a model invocation. The turn uses the
exact selected model argument. Its terminal bytes are retained through the
existing attempt-log source; no new collector or provider-text parser is used
for monitoring.

`baton.model-attribution/1` records the original attempt, Job, phase, provider,
requested selector, mapped identity, selected and measured CLI builds, sorted
contributors and their declared source fields, and the exact output hash and
attempt-log locator. It records no usage quantities, generated content or model
roles. Only a complete supported terminal success record contributes models;
unknown fields, prompts, errors and configuration echoes do not.

The mapped identity present among contributors with the exact selected build
is `matched`. An evidenced different identity or build is `conflicting`.
Missing, malformed, partial, oversized or unmeasurable evidence is `missing`.
The host independently checks the frozen claim against the bound selection and
complete retained log before checkpoint publication or verdict recording.
Missing/conflicting/invalid evidence holds the ending and opens no dependent
stage. A passing verifier does not override it. Immutable manager records bind
accepted attribution to its frozen result and checkpoint/verdict.

Publication recovery qualifies the original producing attempt's retained
`result.json` and log, bound to the exact retained output and candidate. The
admission records that evidence; the provider-free publisher carries a digest
reference to it, not a new producer claim. Custody and review handoff recheck
the original bytes and attribution. Replays cannot replace the binding or
repeat publication effects. Legacy recovery takes its previous path.

Status and monitor retain requested/reported/build/outcome diagnostics after
runtime cleanup. An attribution hold reports its typed missing/conflicting/invalid
cause and says owner action is needed; observation creates no owner record. Legacy attempts say `not selected (account default)`.

## Retained home

The manager derives `job-work/<authority-and-Job digest>/<worker digest>/home`
beside instance workspace storage. Structured canonical identities prevent
path interpolation and concatenation collisions. A private manager record
outside the mounted home names its plain authority/Job/worker identity, current
holder and creation state. Only `home` is mounted, at `/run/baton/provider-home`.

Homes are excluded from source, workspace, launch, credentials, context storage
and repository roots. They are not input/output artifacts, custody, or cleanup
roots. Separate Jobs and workers get separate empty homes. Correction and
manager restart retain the same worker's home. A new holder requires positive
runtime cessation and settled cleanup at least as recent as recorded activity.
Unknown or stale evidence defers start for the manager's next ordinary pass.
It does not create an owner-decision item.

A durable preparation ending with no recorded start intent is positive evidence
that this holder never started a runtime. A successor may acquire that home;
the manager refuses any delayed start of the ended attempt, including inside
the start transaction. A requested start without confirmed cessation stays held.

Claude uses a reference to the existing read-only credential delivery. The
shared preparation helper also supports a first-use seed for a future selected
adapter. The host manager resolves the configured source and copies it once,
before launch. It keeps an initialization receipt outside the mounted home;
the helper also keeps path-bound lifecycle metadata inside the home. Later
starts validate those receipts and credential metadata without opening the
credential, source, or source registry. Provider-refreshed contents are preserved.
Missing credentials, damaged/missing receipts, and interrupted initialization
produce an explicit recovery condition; there is no automatic reseeding or
migration of old unmarked seeded homes. A separate Job/worker gets its own seed.
Qualification setup uses `tools.qualification_credentials.prepare_selected`
with a separately selected source configuration, never a manual per-Job copy.
The private selected source configuration is needed only on first initialization;
no source writeback or credential hash is produced. The production managed-entry list
holds exactly the worker-instruction entry described below; the helper replaces
it by exact digest at every start and rejects credential/provider-state
collisions.

Retained home state alone does not select session resumption. No resume/session
argument is added because a home is nonempty. Diagnostics identify the worker,
holder and retained state; ambiguous session activity remains unknown. Resume is
selected only by the manager's journalled best-effort decision below (Job 05K).

## Worker instructions and execution-context label

Every provider turn under a selected provider policy receives two things from
Baton, and nothing else:

- **Worker instructions.** The exact bytes of `docs/V12-WORKER-INSTRUCTIONS.md`,
  from a byte-identical packaged copy in `provider_policy` (a test fails when
  the two differ). They are the adapter's one managed home entry,
  `.claude/CLAUDE.md` for Claude, placed before the provider starts and
  replaced at every start. Files the provider writes in its home are left alone.
- **Execution-context label.** A short fixed text at the front of the prompt,
  followed by one blank line and the unchanged task prompt. It says the run is
  a native v12 worker, names the launch role (`implementation` or `review`),
  names the worker-instruction file and its digest, and says which host-only
  procedures in the source tree's `AGENTS.md` and `docs/HOST-INTEGRATION.md`
  do not apply. It carries no Job, attempt or protocol identifier.

Baton does not remove or hide the source tree's `AGENTS.md`. The label is how
a worker is told how to treat it. The label states applicability only: it
grants no permission and is not a security boundary.

The label template digest, its role list and the managed entry are members of
the adapter document, so they are inside the adapter digest that admission, the
attempt record and the provider delivery carry. The worker reports the role and
the digest of the label it prefixed; the manager recomputes both from the
admitted adapter and the worker's configured role at the ending. A missing or
different report holds the result as `context-label-missing` or
`context-label-mismatch`, in the same way as an attribution hold, and status
shows the role, both digests and whether the label was reported.

A role outside the list, a changed template, or absent, changed or oversized
packaged instructions refuse before any provider process. An adapter composed
by an earlier build is refused, not reinterpreted. Launches without a selected
provider policy, context-reuse workers and provider-free workers are
unchanged: same prompts, no label, no managed entry.

Best-effort session resume (Job 05K, owner ruling 2026-12-16; DESIGN §9). Owner
ruling 2026-12-24: a worker is used like a person in one continuous chat. Every
template stage is sticky and resumes its own session, a review stage exactly like a
coder or researcher stage; a MANUAL operation follows the same rule by its frozen
stage key. A session belongs to one worker in one stage of a Job: a stage resumes only
its own earlier rounds on the same worker, never another stage's session, and a session
is never shared or copied between workers or stages. Every attempt of a stage (a
correction, a review's next round, a retry, an owner continue) is delivered
`provider-resume.json` beside its task: the manager's journalled decision to resume
the immediately preceding attempt of that stage's settled provider session (Claude
`session_id`, Codex `thread_id`), with the digest of its proved transcript, or to start
fresh and why (first attempt, worker changed, no settled session, different vendor,
unproved transcript, no reviewed checkpoint to restore the line to). The session is
resumed in the worker's retained per-Job HOME (Claude `--resume <id>`, Codex `exec
resume … <thread_id>`). When the stage's worker changed (a reassignment, a tier
nomination) the attempt starts fresh with "worker changed (<from> to <to>)" and nothing
is copied. The prompt is byte-for-byte the fresh turn's (label, task, handoff, findings,
attachments, inbox), so a resumed review is given the new candidate as the next message
of its own conversation.
Owner ruling 2026-12-16 (design K): one container per attempt, and the resume runs in
place. It is an ordinary attempt on the Job's line with the turn's full bound; nothing
of the workspace is copied. The worker dispatches only the resume vector, and only when
its HOME holds exactly the decided transcript bytes (otherwise the ordinary fresh vector
runs). The resumed turn counts only when it and its response repair end with a complete,
successful, non-error result in the requested session, a valid response and an accepted
attribution. Anything else (refusal, other session, timeout, error result, failed
repair, attribution the worker does not accept, worker restart, lost ledger) is a failed
resume: the worker answers it at once, without a response check, inbox catch-up, Git
history capture or any publication. The manager decides it from the session ledger before
it records that answer, journals its own abandonment record ("resume discarded:
<reason>"), ends the attempt through the existing abandoned ending and returns the line
to the correction's base checkpoint with the existing `restore_abandoned_correction`.
The episode then ends `resume-discarded` and exactly one fresh successor attempt of the
same correction round runs over the restored line with its own full bound. Neither the
discarded resume nor its successor is a correction round or a no-progress attempt, and
`job status` and the TUI show two rows. There is no in-container fallback and no second
dispatch after a worker restart.
A line that cannot be restored yet (a destroyed repository, entries the reset cannot
remove) opens no successor: the manager retries on every tick, and status prints the
two exits as complete commands (`job cancel <J> --run <R> --instance <instance.json>
--reason <reason>`, then `job replace-run <J> --instance <instance.json> --expect-run
<R> --request-id <id> --reason <reason>`).
A producer's resume is offered only to a correction whose line has a reviewed checkpoint
to return to. A first writer, its retry, and an owner continue after a correction-round
hold start fresh with "no reviewed checkpoint to restore the line to". A review writes no
line (its checkpoint is mounted read-only), so its failed resume has nothing to restore:
the manager ends the attempt the same way, ends its attachment without a verdict, and one
fresh successor reviews the same checkpoint.
A transcript holds whatever the session saw, secrets included: Baton does not filter
secrets from transcripts (owner ruling 2026-12-24). It never leaves the HOME of the worker
whose stage made it. The transcript is resumed when every line is one strict JSON object
within the size bounds, every string at one of the provider's current-conversation
positions names this session (Claude: each record's top-level `sessionId`; Codex: the
`session_meta` `payload.id`; nothing else), and at least one record binds the session
there; record types and member names a newer provider build adds are accepted. Identity
is matched by position, never by member name: a forked Codex rollout's `forked_from_id`
naming its parent, Codex's `world_state` integer shell `session_id`s, a Claude record's
`threadId` and any id inside a payload or tool data are content and are not compared. A transcript that fails is not edited or resumed: the attempt
starts fresh, and status shows `WARNING: context not resumed: transcript unproved:
<check> (<why>)`, the check being the source HOME, the holder's cessation, the
transcript's location or the transcript itself; a decided resume that the worker's own
check of the transcript ran fresh is a `WARNING: context not resumed` with the worker's
reason.
Stopgap until Job 05T (owner ruling 2026-12-16): an interrupted resume has no special
case. It is shown as "resume discarded: interrupted by restart" and the next attempt
runs fresh. A resumed attempt whose runtime is gone without an answer is ended like any
other (`run settle-attempt <run> --phase <phase> --attempt <attempt> --request-id <id>`,
then `run start-phase`). A manager that died after deciding a resume and before starting
the attempt needs no command: the restarted manager proves the attempt never started and
its preparing manager process ended, ends it, and the next attempt runs fresh. When that
process cannot be proved ended (it was recorded in another PID namespace, for example a
manager that ran inside a container) the attempt stays held and status prints the two
commands that leave the hold, each naming the held Run: `job cancel <job> --run <run>
--instance <instance.json> --reason <text>`, then `job replace-run <job> --instance
<instance.json> --expect-run <run> --request-id <id> --reason <text>`. The same
holds for a manager that died inside a restore between a Git command's launch record and
its process-group record: that command never ran and the restore is repeated.
A Run's allowance (`resume-allowance/1`) is reserved when the resume is decided and
reconciled once at the attempt's ending. A Run whose controls were admitted before
`resume-allowance/1` keeps its frozen walls, reserves nothing and always starts fresh.
Attribution binds the outcome to the manager's decision and the worker's ledger:
Claude `/1` carries `resume` (`resumed` or `not-attempted`), valid only when the
ledger settled the same outcome and the retained stream's result is, or is not, in
the requested session; a Codex launch record carries `resumed_session` only with a
ledger that settled `resumed`, whatever the stage. A resumed turn whose
attribution the worker does not accept is a failed resume; so is one the ledger proves
and the host rejects (judged once, before its answer is recorded, and that journalled
judgement is also the recorded outcome: discarded, line restored,
one fresh attempt). If the judgement cannot be journalled or its record cannot be
verified, the ending is refused before the answer is observed and asked again on every
tick; status then prints the same two commands (`job cancel`, then `job replace-run`).
A fresh attempt the host rejects is held. The worker writes a `provider.session` log line
before each invocation and one after it (outcome, session, usage, cost, elapsed time) and the manager settles the attempt's record from
it. `job status`, the attempt list and the TUI detail show resumed, fresh with its
reason, or "resume discarded: <reason>", cost, time and tokens, marked incomplete or unavailable when not measured
whole (a priced turn beside an unpriced one is the known subtotal, marked incomplete).
Legacy qualified-context workers keep their own restore path.

What deterministic tests show is what Baton composed, placed, passed and
bound. They do not show that the pinned CLI loads the home file by itself, or
that a model read or followed the label. The label names the file so that
delivery does not depend on automatic loading. Model-visible confirmation
belongs to the separately selected qualification turn.

## Evidence and qualification boundary

Deterministic fixtures simulate providers and engines while exercising real
local admission, worker execution, Git fixture repositories, freezing, custody
and handoff. Synthetic path-table fixtures test shared-policy admission; the
production-mapping pipeline also runs with deterministic providers. Neither is
native engine or provider qualification. No container/image/provider
qualification is implied, and existing installations require separately
selected packaging and qualification before native use.

The Claude 2.1.247 `modelUsage` contributor list is **drafted and unqualified**.
The written account in
`work/records/2026/09/finding-v12-production-context-qualification-preparation/review-2026-09-22T03-24-23Z.md`
and that dossier's FINDING entry for run 234686 describe successful terminal
fields with two `modelUsage` keys and no direct model member.
`REVIEW-EVIDENCE-235117.json` records the original output digest and checks;
it does not itself name the field and is not retained raw output.
The original temporary `provider-1.json` (SHA-256
`defc5df0fd333f646e8798c6df68b64bb91cdcf414324dfb3694ad5e7f16c556`)
is unavailable. An attested description and digest do not satisfy raw-output
provenance. The owner explicitly permits this draft for deterministic source
work; **native use remains gated on qualification** that validates the sources
against actual output from the exact CLI build and retains those raw bytes in
the dossier by path and digest. All fixtures are synthetic. Codex has no
qualified participation sources here.

Selected retained-home workers currently leave provider-session activity
unknown: a retained home is not an empty baseline. Home retention alone does not
imply session resumption (see the best-effort resume above). The CLI build is measured by the worker; the host validates
its binding but does not independently run the CLI. The supervised review wrapper,
version-probe format/bound and terminal-size bound still require qualification.


## Codex adapter join: evidence and remaining gates

The Codex adapter and entry use the shared worker lifecycle, instruction label,
managed-entry preparation and result metadata. Its argv and version decoder
are grounded in the retained Codex 0.169.0 offline inventory. Empty prompts,
leading hyphens and exact exec subcommand words refuse before invocation. The
version probe must match the admitted build before a turn can start.

The bound `context_label.roles` is the single role source: Codex serves fresh
implementation only. Composition, configuration revalidation and the worker
check it. The logical delivered credential slot is `codex`; this names the
Baton mount, not the vendor credential file. Claude keeps its existing slot
and legacy context path.

The production Codex realization uses the retained 0.169.0 lookup and selected
successful detached probe: `HOME=/run/baton/provider-home`,
`CODEX_HOME=$HOME/codex`, credential `codex/auth.json`, managed worker instructions
`instructions/WORKER.md`. These are part of the adapter identity. The explicit
prompt label requires reading the delivered instructions; placement does not
claim automatic vendor loading. The closed environment ignores ambient Codex
configuration. Composition supports fresh implementation only. This source
mapping does not qualify a built native worker image or select execution.

The host automatically seeds each new Job/worker home once, from the configured
source registry's exact provider/reference pair. Codex file delivery is explicit
and byte-valued: `UserCredentialSources.resolve_file` preserves every byte,
including whitespace and multibyte content. Delivery, first seed, retained-file
validation and qualification copying all enforce **1 through 1,048,576 bytes**.
An empty file is incomplete. Oversized files refuse without truncation or content
in diagnostics. Legacy string-token bounds and Claude delivery remain unchanged.
Restart preserves refreshed bytes without opening the original source; lost or
invalid initialized credentials require recovery, never silent re-seeding.

Failed first-initialization recovery is an explicit host API, never startup:
`worker_manager.provider_home.recover_failed_initialization(mount, control,
receipt_id=..., decision_id=...)`. Use the exact retained `HomeMount`, its control
store and the external receipt identity. The API checks their admitted selection
and home binding, exclusive home custody, a durable failed-preparation fence
proving no runtime ever started, and an unchanged metadata snapshot of the home.
It does not read credential contents. Legacy incomplete receipts without this
snapshot, changed homes, successful initialization and other runtime states
retain their hold. A directory restored after mutation still has changed ctime.

Withdrawal keeps the original receipt and runtime proof in one immutable
`credential-withdrawal-<receipt_id>.json` beside the home, outside its mount.
Repeated/concurrent identical decisions return that audit. Before transferring
custody, a separately authorized call with the same operands plus
`authorize_retry=<new-decision-id>` records permission for a subsequent first
initialization. Withdrawal alone permits no retry; authorization does not read a
source or launch anything. The next initializer rechecks the snapshot and writes
a new receipt linked to the old receipt and authorization. Normal claim/runtime
and credential-access authority still apply. Never remove receipt files by hand.

Codex 0.169.0 invocation observation requires bounded complete UTF-8 JSONL,
unique JSON members, thread.started/turn.started framing and one final
turn.completed with the evidenced usage shape. Ordinary activity payloads are
opaque: editing/tool families, item ordering, tool exit statuses and generated
prose do not decide invocation completion or substantive success. Item envelopes
still require an id/type; malformed framing, duplicate lifecycle boundaries,
truncation and explicit error/turn.failed/error-item signals hold. A nonzero
provider process exit remains an execution fault. The source-defined reroute
error remains a refusal even after the final agent message. Retained fixtures
are historical exact-build evidence; synthetic mutations do not claim new live
coverage. No activity-family catalogue is required.

A completed invocation permits the worker to verify and publish its claim under
the existing contract. It does not make that claim true. Independent review must
inspect the exact candidate and verification evidence against the task; neither
provider exit zero nor the worker's disposition accepts the work. Verification
failure and structural handoff/custody/attribution holds remain effective.

Terminal completion is separate from attribution and candidate acceptance.
The observed stdout contains no participation source. Private session
turn_context.model records CLI configuration only; it is neither contributor
proof nor independently attested backend identity. No session ingestion is
added; the only resume is Job 05K's best-effort `exec resume` of a recorded thread. The owner-selected Codex exception uses `baton.model-attribution/2`, explicitly
labelled `configured-model`, with `actual_participation: unknown` and empty
contributors. It does not reinterpret `/1` records. The host selects this basis
from the admitted Codex selection; Claude continues to require `/1` participation.
The supported Codex builds are 0.169.0, 0.174.0 and 0.178.0; Claude participation is declared for 2.1.247, 2.1.339 and 2.1.351. The worker images install the newest of each (0.178.0 and 2.1.351); the older ones stay supported for existing workers and records. The 0.174.0 CLI emitted the expected JSONL frames in an isolated Docker run against a loopback Responses API fixture. Claude Code 2.1.339 likewise emitted the per-model usage keys against a loopback Messages API fixture. These checks exercise the installed binaries and their output formats. Live authentication and backend behavior require separate evidence.

For 0.178.0 and 2.1.351 the retained evidence is help and version output only
(`python/tests/manager/fixtures/codex-0.178.0` and `claude-2.1.351`): every
option the adapters pass is still declared. No turn of either build is retained:
the owner checks new images with an ordinary Run after `pool install-images`.

The adapter captures the actual call vector as a safe invocation receipt in
`provider.invocation`: argv prefix, exact prompt UTF-8 digest/length, full argv
digest, producing selection/phase, measured CLI build, context/instruction digest,
validated environment policy and exit status.
It contains no prompt content or private environment paths. This is
adapter-recorded and host-validated, not independently host-observed execution.
The host compares the result claim to that complete retained receipt and validates
the selection, CLI build, immutable image, adapter/profile and attempt bindings.
A missing receipt, image/build/configuration proof, changed receipt or failed/
incomplete framed stdout holds configured-model acceptance. Frozen result and ending owners
bind that evidence to the retained candidate; recovery revalidates both streams.

Codex host acceptance additionally requires a retained `baton.launched-image/1`
receipt from exact-container engine inspection at reconciliation. It records
container `Id`, immutable `Image`, positive `State.StartedAt`, assignment labels
(including attempt and generation), admitted image/profile/selection identity
and host recording time. Create argv, labels alone, and a successful start
request do not supply this proof. A fast-exited container can supply positive
start history. A removed container without a retained receipt remains unknown.

When a selected registry digest differs from the engine image/config ID, the
adapter inspects the selected image and requires the same observed `Id` plus a
matching `RepoDigests` digest. This resolution comes from the engine, never the
profile or worker metadata. Unavailable resolution or a different image holds
Codex acceptance. Later absence cannot erase retained proof; contradictory
observations retain the original receipt and record a separate conflict hold.
A later engine resolution may append an immutable supplement bound to the first
receipt; either observation order works before assessment freezes. It cannot
upgrade an already frozen assessment. One attempt means one runtime start:
changed `StartedAt`, including a same-container restart, holds acceptance.
Podman bare hexadecimal image IDs are normalized only from engine inspection.
Contract refusal while retaining evidence records a content-free durable refusal
hold and leaves the lifecycle observation intact. An unwritable control journal
cannot promise persistence of either evidence or lifecycle; it must be repaired
before normal management continues.

The host journal operation locator and receipt digest bind the evidence to the
frozen assessment, ending and original-producer recovery candidate. Recovery
never substitutes the publisher's image. Replay preserves the first receipt;
changed evidence cannot silently upgrade a frozen assessment. These holds do
not change cessation or token-release rules. Claude `/1` and legacy unselected
attempts have no new image-receipt requirement. Diagnostics distinguish admitted
image, engine-observed image, receipt locator and host acceptance. CLI measurement
remains adapter-recorded and host-validated, not independently host-measured.
An unqualified or unknown CLI build has an incomplete reroute observation and
no claim to the qualified 0.169.0 observation surface.

A structurally complete exec --json stream with no exact-build mismatch error item
is labelled "no reroute observed". It never proves rerouting absent: missing and
equal server model headers are indistinguishable here. The source-defined
`model rerouted: ... -> ... (HighRiskCyberActivity)` error item refuses acceptance,
even with exit zero and valid configuration. Generated text is not this event.
Another build must requalify the observation surface. JSONL splits only on LF;
legal Unicode separators inside strings remain content. Requested model and service tier never supply
observed participation. Claude terminal and attribution behavior is unchanged.

The selected detached probe established authentication and instruction digest/
role for its selected copy and image, not native worker qualification. Production mapping and deterministic credential recovery/size handling are
implemented. Finished-image/offline engine qualification, real editing/verification/handoff evidence and native joined execution with explicitly qualified Claude remain
outstanding. Actual Codex contributors remain unknown; shared-login/refresh
service behavior is not established by synthetic tests. No new provider call or build is
implied by terminal parsing. Provider-selected
integration is a separate open issue and is not enabled by the Codex guards.

Reviewer uncertainty is a separate explicit report, never a fourth verdict.
The ordinary worker instructions offer `baton.review-uncertainty/1`; the host
binds its retained findings and exact candidate and delivers one durable owner
item to the configured decision recipient. Missing routing or invalid evidence
holds explicitly. No automatic retry, correction or acceptance is inferred.
The native clarification response path remains separate. See
[review uncertainty and owner recovery](REVIEW-UNCERTAINTY.md) for the closed
contracts, read-only owner queue and bounded D1 withdrawal command. Deterministic
coverage does not qualify a particular live Claude build/image or composed run.
