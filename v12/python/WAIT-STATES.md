# Waiting, queued work and owner actions

Owner ruling 2026-12-11 (Work 021) selects **WAITING**, one word, for a
ready phase whose only current impediment is reserved worker/principal capacity.
It supersedes the earlier wording that called this case QUEUED. BLOCKED is not
a synonym for a busy pool.

| Display state | Meaning |
| --- | --- |
| WAITING | Eligible workers exist, but their effective capacity is reserved. No owner Start is needed. |
| QUEUED | Admission is owed; no capacity-only wait has been established. The existing scheduling meaning is unchanged. |
| DECISION | A named external action is needed. Detail includes the action and command; Owner Start also appears on the index line. |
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

A MANUAL implementation that yielded a finding/clarification and has a matching
reviewer answer can need a new owner Start even when its *old* attempt was allowed.
The published flag joins the current request and answer, excluding escalation,
already continued requests and pending Start. Existing manual-control gates and
unselected named phases still use the same action classifier. Detail shows:

```
Owner Start required
manager start-phase --instance <instance> --job JOB --phase implementation --operation <stable-operation-id>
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
