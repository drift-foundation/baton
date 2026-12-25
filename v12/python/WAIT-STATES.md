# Waiting, queued work and owner actions

Owner ruling 2026-12-11 (Work 021) selects **WAITING**, one word, for a
ready phase whose only current impediment is reserved worker/principal capacity.
It supersedes the earlier wording that called this case QUEUED. BLOCKED is not
a synonym for a busy pool.

| Display state | Meaning |
| --- | --- |
| WAITING | Eligible workers exist, but their effective capacity is reserved. No owner Start is needed. |
| QUEUED | Admission is owed and a worker that exists can take it: waiting only for a resource that can become available (owner ruling 2026-12-16, Job 05B). The existing scheduling meaning is unchanged. |
| DECISION | A named external action is needed. Detail includes the action and command; Owner Start also appears on the index line. A ready phase that can never be admitted with its frozen inputs is a DECISION, never QUEUED (below). |
| BLOCKED | A dependency or recorded hold requires action; not ordinary capacity contention. |
| HANDOFF | A phase's agent has exited with no recorded refusal and Baton is recording the phase's end (normally seconds to a minute), named with how long ago the agent exited. No timer changes the word: a HANDOFF that stays is itself the alarm (owner 2026-12-24, Job 0AN). |
| ADMITTED / PROGRESS | Recorded admission / execution evidence takes priority over waiting work. |
| UNKNOWN | The available observations do not establish a more specific state. |

Existing failure, cancellation, budget, approval, answer, assignment, review,
integration and closure headlines retain their precedence and meaning. See
[phase control and decisions](DECISION-STATUS.md) for the action inventory.
The lowercase execution state `waiting` (an already dispatched attempt) is
unrelated to the new uppercase capacity display state.

The canonical status document adds optional stage fields `capacity_wait`
(`null` or `{state: "WAITING", reason, workers}`) and `owner_start_required`
(boolean). Capacity uses the scheduler's eligibility rules, including profiles,
independence, bound roles and provider selection. Reservations by other Jobs are
included even in a Job-scoped read. A missing eligible worker, admission drain,
closed worker or recovery-required allocation is not proof of a capacity-only
wait. Read observations authorize no dispatch; reservation still revalidates
under its transaction. The scheduler's `queued` state and owed `admit` act are
unchanged. Older exports without these facts retain their existing interpretation.

Job 05B (owner ruling 2026-12-16): QUEUED means one thing, waiting for a
resource that exists and can free up. A ready phase whose candidate set the
scheduler's frozen filters leave empty can never be admitted as frozen, so the
status read carries an optional `admission_impossible`
(`{state: "DECISION", filter, stage_id, cause, fixes, message}`) from
`scheduler.admission_impossible`, and the shared classifier makes it an owner
DECISION. `filter` names what emptied the set: `profile` (no pool worker
carries the frozen profile), `independence`, `nominated-provider`,
`provider-diversity` (required diversity against the producer's provider),
`answer-destination`, `bound-worker` (the Run's bound worker left the pool or
was retired), `closed-workers` or `retired-workers`. Busy capacity, including a
busy bound worker, stays WAITING. It is derived on read from the frozen stage
and the active pool, so Runs stored before this build are classified with no
migration. Detail shows the cause and the fix commands that exist on this
build; the index reads `never admitted: <filter>`. The scheduler's own admit
refusal says the same sentence. Creation and `job schedule` refuse the same
shape before any effect (`creation_ports._admissible_review`).

Job 05U (owner ruling 2026-12-16, DESIGN SCH-6b): an account paused for this
instance (`account pause`) is a resource that exists and can free up, so it is
a wait. When every worker that could take a ready phase now (its bound worker,
its addressed reviewer, or every worker open to a first assignment) delivers a
paused account, `capacity_wait` is
`{state: "WAITING", reason: "account <A> is paused", detail, workers, paused: [{account, at, actor, reason, operation_id, resume}], causes: [{kind, reason, detail, fix}], fixes}`
where `fixes` are the exact `account resume` commands (empty, with a `note`,
when the store is not inside an installed instance). `causes` is the list a
renderer shows: one `account-paused` entry per account with its resume as
`fix`, and one `account-unresolved` entry per held worker whose credential
mapping is not resolved to a broker account, with the command proven to
register it (or `fix: null` and, in `detail`, the plain statement that no
supported command does and what to do instead). Each cause is rendered
with its own fix (`job_observation.wait_causes`); an observation without
`causes` is ordinary busy capacity, one `capacity` cause with no fix. Another
remedy adds its cause to this list and its label to
`job_observation.WAIT_LABELS`. The observation is computed by
`account_pause.observed` over reservation's own eligibility (deployment
exclusions, a tier re-pick, an addressed answer, locks, closure, an underway
Run during a drain), also from a Job-scoped snapshot. The installed
`job status J` lists these phases under `waiting`, and the Run headline is
WAITING even when its design approval is still pending launch. The headline is WAITING,
the index reads `account <A> is paused`, the phase position is
`WAITING; account paused`, and detail shows who paused it, when, and each
command on its own line, never wrapped or cut. `admission_impossible` is not
set for it. With another unpaused candidate that is free, nothing waits. The
scheduler's admit refusal says the same sentence.

Round 3 (owner rules U1-U3, 2026-12-16). Two more waits a pause causes are
published in the same member:

- **Busy capacity beside a paused account.** When some candidates are paused
  and every other candidate is busy, `reason` is
  `Waiting for worker capacity; account <A> is paused` and `causes` starts
  with the `capacity` cause (no fix) followed by one `account-paused` cause
  per account with its resume. The phase position stays
  `WAITING; worker capacity`; detail shows both causes and the command.
- **A held attempt that takes no pool reservation** (a recovery analysis, a
  derived-result judgment, an integration preparation child). The pause gate
  (`account_pause.admit_unpooled`) refuses its fresh admission and journals
  what it waits on (`account.pause-wait`, in the refusal's own transaction).
  `account_pause.held_attempts` derives the live ones on read: never admitted,
  still owed (a recovery analysis only while its failure is
  `analysis-intended`, so REC-8 expiry ends the wait), and held by a pause
  that is open NOW, so a resume ends the wait with no further write. The
  projection publishes each on the phase it belongs to (the failed phase for
  an analysis, the parent integration phase for a preparation, the Run's first
  phase that is not completed for a judgment) as `capacity_wait` with an
  extra `attempt: {attempt_id, role, worker_id}` member, whatever that phase's
  own state is. A reader shows such a wait for any phase state
  (`job_observation.waits_now`): the Run headline is WAITING unless a failure,
  an owner decision, a cancellation or another phase in progress outranks it
  (a FAILED Run says `WAITING: account <A> is paused` as its reason), the
  phase keeps its own position, and detail shows the cause and its resume.
  The cause text comes from the pause journal, never from refusal prose.

`job status J` lists these under `waiting` for the Job's current Runs (the
Authority's Run selection), each entry naming its `run`.

Round 4 (owner rules U2', U4', U3, 2026-12-16).

- **One selection, proven per delivery.** The gate is asked at every
  delivery, pooled or not, with the mapping the registry resolves then. A
  pooled attempt's decision is derived from its reservation
  (`allocation.reserve:<attempt>` and the identities frozen as of it); the
  credential reader is bound to the journalled accounts
  (`account_identities.Delivery`, `UserCredentialSources.resolve(canonical=)`).
  Only an attempt whose control-store runtime is past `not-started` is not
  asked. A refusal travels as `account_pause.Held`, an ordinary hold and never
  a recorded ending.
- **Round 5: the read is bound per reference and journals its own hold.**
  `_Bound` hands the registry reader
  `canonical = {"accounts": frozenset, "plain": frozenset}` built from the
  attempt's journalled selection (`plain`: its unresolved references, and the
  references the gate's own validated registry read holds as plain sources,
  which the journal names nowhere). A brokered reference turned plain, a
  plain one turned brokered, another account, and a reference the registry
  no longer names raise `SelectionChanged(actual=...)`. `_Bound` journals the
  `identity` wait itself (`actual`, the live `accounts`/`unresolved`, the
  gate's own `fix`/`advice`,
  `proof: "refused at materialization, before any byte was delivered"`) and
  raises `Held`; a store that cannot take the row does not stop the hold. A
  reference the selection itself journals as unresolved and that is still
  missing is the reader's ordinary refusal, as before. `single_worker` keeps
  the launch document of a held delivery for the next pass to adopt, and
  `_credential` answers `(None, None)` for a never-started attempt on any
  path but the launch.
- **Round 6: each (provider, reference) pair is bound to its exact target**
  (owner rule 2026-12-16; replaces round 5's `canonical` sets and its
  by-name unresolved exemption). `account_identities.gate` builds, from the
  same read it validates, `bound = {(provider, reference): target}` with
  target `("broker", account)`, `("plain", realpath, "dev:inode")` (`lstat`
  only; `absent` when there is no file) or `("unresolved",)`.
  `admit_unpooled(bound=)` journals it as the `bound` member of the selection
  document (`[[provider, reference, [target...]], ...]`, sorted). A pooled
  selection derived from its reservation had no document: the first pass
  that validates it journals `account-pause-admission:<attempt>` with the
  reservation's role, worker, accounts and instant plus `bound`. Later
  passes compare their own binding with the journalled one
  (`bound_changes`); a difference is the same `identity` hold, its message
  and `advice` naming each changed pair (`changes_said`), so a change the
  aggregate accounts do not show is said once and not cleared and held in
  turn. `_Bound` hands the map to `UserCredentialSources.resolve(canonical=)`
  (a selection document without `bound` uses the binding of the gate's read
  of that pass). The reader raises `SelectionChanged` for: a pair not in the
  map, another broker account, another real path, a brokered/plain switch,
  another `dev:inode` or no file at the `fstat` of the descriptor it opened
  (`_proved_read(proved=)`), a missing entry, a missing, unreadable or
  invalid registry, and an unresolved-bound pair that now resolves. An
  unresolved-bound pair that is still missing is its ordinary refusal.
- **Round 7 (owner rulings 2026-12-17).** *Merge rule:* `admit_unpooled`
  makes the `:resolved` decision only when this pass's binding has exactly
  the journalled keys and every journalled pair that is not
  `("unresolved",)` has an identical target now; it journals `bound` as the
  journalled map with only the formerly unresolved pairs replaced
  (`decide(..., now=merged)`). Otherwise it falls through to the `identity`
  hold with `changes_said`. *No dead end:* `account_identities.cancel_exit`
  builds `{"cancel", "replace"}` with `command_errors.installed_line`
  (`job cancel J --run R --instance I --reason ...` (`--run R` since round
  8); `job replace-run J --instance I
  --expect-run R --request-id ID --reason ...`; J is the Run's Work identity
  from the Job store, the request id is derived from the held attempt), or
  `{"note"}` when no instance or Job can be named. The gate
  (`admit_unpooled(leave=)`) and `_Bound._held` journal it as the wait
  record's exits and state them in the `Held` message after the restore
  exit (`leave_said`). Round 8 replaced the record member and the WAITING
  wording, below.
- **Round 8 (owner rulings 2026-12-17, final).** *Empty binding (P1):*
  `_bound_document` journals a binding of no pair as `[]`; `bound` is absent
  only from a selection decided without a binding (before round 6, or by a
  caller that supplied none). Whenever the journalled selection has `bound`,
  `bound_changes(was, now)` compares this pass's binding as a map with a
  missing or empty one as `{}`: at the gate's `changed`/`same`, at the
  `:resolved` precondition (`mergeable`), and in `_Bound`, whose canonical
  map is the journalled one, `{}` included. A journalled pair the pass does
  not name is a change, so the pass is held and the admitted target (a plain
  file's path and `dev:inode`) is never discarded by an empty read.
  *Structured exits (P2):* the wait record and the `account-changed` cause
  carry `exits` (`account_pause.exits_of`): `[{"label": "restore" |
  "cancel" | "re-run", "command": <str or None>, "text": <prose>}]`, one
  `restore` entry per restoring command (`_repair`'s `repair.steps`) or one
  with `command` None. `_changed` writes prose only into `detail`.
  `job_observation.wait_causes` passes `exits` on (`text` and `label`
  through `_status_text`, `command` through `_command_text`) and
  `wait_facts` prints, per exit, `Exit (<label>): <text>` and then
  `Run exactly as shown: <command>`; `documents.py` states the contract.
  *Pinned cancel (P3):* `cancel_exit` builds `job cancel J --run R
  --instance I --reason ...`, R the held Run.
- **Job 06F rounds 4 and 5 (owner method 2026-12-17).** *Class A, one
  examination:* `user_credentials.examine(kind, value, what)` examines and
  parses every source and value an attempt is bound to (`directory` by
  open and `fstat`, `file` by `lstat`, `descriptor` an opened one by
  `fstat`, `endpoint`, `client`, `registry`). It answers a comparable
  identity, `absent` (only `FileNotFoundError` or `NotADirectoryError`) or a
  `user_credentials.Hold(cause)`, which equals nothing, itself included; as a
  binding target it is `("unexaminable", cause)`. `broker_target`,
  `account_identities._registry` and `_plain_target` (admission, gate and
  second decision), `UserCredentialSources.resolve` and `proved` (the read)
  and `credential_broker.access_only` (which passes its opened descriptors,
  or its open's `OSError`, to `proved`) all use it; none catches an
  examination failure of its own. `held_registry` no longer refuses an
  entry's endpoint or client id: a bad value holds its own pair.
  `account_pause.unexamined` is the one predicate; `same_target` is False when
  either side is one, so it never passes the gate, the `:resolved`
  precondition (`mergeable`) or `_Bound`'s canonical map. Every
  `account.pause-wait` record of such a hold carries `unexamined: ["reference
  P:R: <cause>", ...]`; `_journal_wait` puts `cannot be examined: <causes>`
  at the head of its `advice` and `_changed` at the head of its `detail`. It
  is never journalled as a binding: when none is journalled yet,
  `admit_unpooled` holds the attempt at admission with `cause: "identity"`,
  `admitted: false`, `expected` the asked mapping (no `at`), `fix: null`,
  `advice` the cause, `proof: "refused before its admission"` and `exits`
  cancel and re-run only; `_changed` publishes it as reason `worker <W>'s
  credential source cannot be examined`. *Class B, one bound on each final
  output:* `account_pause.bounded(text)` is applied once to each output after
  it is composed: `Held.__init__` (the message), `_journal_wait` (`advice`),
  `_bounded_wait` on what `_changed`, `waiting` and `joined` return (reason,
  detail, each cause's reason and detail, a cause's detail so that the
  `WAITING: <detail>` line `job_observation.wait_facts` prints is within the
  bound; the shared observation model itself imports nothing). A text within
  `contracts.errors.MESSAGE_LIMIT` is unchanged. Past it, a word longer than
  `VALUE_LIMIT` is said as head, tail, length and digest and prose still past
  the bound is cut with `[...]`; a backticked command is whole or replaced by
  `UNPRINTED`, and `exits` keep every command whole. Job 05R bounds
  `contracts/errors.py` itself; these are the call sites to reconcile.
- **A changed mapping is a wait with its own cause.** The refusal journals an
  `account.pause-wait` record with `cause: "identity"`, the asked identity
  (`role`, `worker_id`, `accounts`, `unresolved`), the admitted one
  (`expected`), `fix`, `advice`, `delivered: false` and `proof`.
  `held_attempts` publishes it as `capacity_wait`
  `{state: "WAITING", reason: "worker <W>'s account mapping changed", detail, workers, paused: [], causes: [{kind: "account-changed", reason, detail, fix, expected, actual, exits}], fixes, attempt}`
  (label `account mapping changed` in `WAIT_LABELS`); a pooled entry is shown
  only while its attempt is the phase's current one. The next ask that passes
  journals `cause: "cleared"` before delivering, which ends the wait on read.
- **Proven non-delivery.** Every `account.pause-wait` record of a refusal, a
  pause or a changed mapping, carries `delivered: false` and its `proof`
  (`refused before its admission`, `refused before the runtime start`).
  `account_pause.undelivered(store, attempt)` is true
  while the newest wait record of the attempt is not `cleared`. The recovery
  pass uses it to re-enter an analysis whose launch state is `unknown` instead
  of holding it until expiry; REC-8 still ends it at the Job deadline.
- **Selection read.** `job status J` reads current Runs from
  `authority.job_runs` whether or not a nomination exists and never falls back
  to the nomination. When that read fails, `waiting` holds one UNKNOWN entry
  whose detail names `baton-v12-stack status --instance I` and says no
  supported command repairs a Run selection. The `job` router, which pins the
  selection and refuses on an unreadable one for every act, lets this one
  read-only row through (`item_selector.unread_selection`), so the installed
  command reports the UNKNOWN instead of refusing before its leaf.

A MANUAL implementation that yielded a finding/clarification and has a matching
reviewer answer can need a new owner Start even when its *old* attempt was allowed.
The published flag joins the current request and answer, excluding escalation,
already continued requests and pending Start. Existing manual-control gates and
unselected named phases still use the same action classifier. Detail shows:

```
Owner Start required
run start-phase JOB --instance <instance> --phase implementation --request-id <stable-operation-id>
```

Substitute the installed instance, exact Job/phase and a fresh stable operation
identity; the viewer is read-only and never runs this command.

Outstanding `stages[].deferral[]` entries appear in phase detail with act,
message, attempt and episode. This includes older episodes with still-outstanding
settlement. Settled historical reasons do not appear as current deferrals, and
an unreadable deferral axis is reported explicitly. The index shows a short
act/message reason (48 characters maximum); open detail for the full message.
Owner Start takes priority in that short explanation. Messages are display text,
never classifiers for capacity or authorization.

`sh v12/python/verify-wait-states.sh` selects individual deterministic test IDs.
It checks real scheduler/store reads, scoped capacity observations, publisher
transport, CLI text, TUI index/detail and owner-action regressions. Provider and
engine behavior are simulated; no field instance or live provider is used.
Set `BATON_WAIT_STATES_SUMMARY` to retain the ledger, source identities and time.
