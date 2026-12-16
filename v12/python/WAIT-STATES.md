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
